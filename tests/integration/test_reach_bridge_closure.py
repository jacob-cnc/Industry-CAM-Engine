"""A dip that tool reach bridges stays protected (integration candidate, 2026-12-18).

geometry/tool_reach.make_reachable leaves what the insert cannot reach UNCUT
(owner 2026-11-11) by bridging it with a line. For the A3 back arc
(test_arc_dip_closure) the bridge runs from the end of the Dia 1.0 wall to the
arc's end at Z-1.0, so the bridged contour ends at Z-1.0 - while the operation
depth (stock.z_end) is still the dip's, Z-1.0292, and build_zones protects the
stock behind the operation only from there back.

The band between the two (Dia 1.0-1.6, Z-1.0 .. -1.0292) was then neither part
nor retained stock, and roughing fed .013 into the uncut dip with status
SUCCESS_WITH_WARNINGS. build123d 0.10 hid the band: the bridged ring doubled
back along Z-1.0 and 0.10 built a face from it anyway, whose doubled edge
stopped roughing. Collapsing that span (the build123d 0.11 fix, PR #62) took
the accident away. The closure now runs at the operation depth, so part and
retained stock meet.
"""
import pytest

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType

from tests.integration.test_arc_dip_closure import _fields


def _zones():
    from geometry.tool_reach import make_reachable
    from geometry.zone_builder import build_zones
    from pipeline.model_builder import build_from_fields
    f, tool = _fields()
    p, s, r, _fp = build_from_fields(**f)
    bridged, uncut = make_reachable(p, tool)
    assert uncut, "the premise: tool reach bridges the dip"
    return build_zones(bridged, s, tool, r), s


@pytest.mark.parametrize("r", (0.55, 0.65, 0.75))
@pytest.mark.parametrize("z", (-1.005, -1.02, -1.028))
def test_the_bridged_dip_is_protected(r, z):
    from build123d import Vector
    zones, stock = _zones()
    assert stock.z_end < -1.0 - 1e-6           # operation depth is the dip's
    part = zones.finished_part
    assert part.is_inside(Vector(r, z, 0)), f"({r}, {z}) left unprotected"


def test_part_and_retained_stock_are_one_region():
    zones, _stock = _zones()
    assert len(zones.finished_part.faces()) == 1


# ----------------------------------------------------------------------
# Codex review of e1e5c74 (PR #73): can an UNBRIDGED contour end above the
# operation depth, so that the new clause changes its closure?
#
# Construction invariant: the only production StockDef comes from
# pipeline/model_builder.py, which sets stock.z_end = contour_z_end(profile)
# for the very profile it returns (the Z End field is a legacy argument and is
# ignored; a facing-only block's rectangle ends at stock.z_end by
# construction). The A3 rule then closes at the end vertex when it is the
# deepest point (= stock.z_end) or at contour_z_end - _DIP_CLOSURE_MARGIN
# (< stock.z_end) when it is not. Either way z_close <= stock.z_end and the
# new clause cannot fire. Only tool_reach.make_reachable hands build_zones a
# DIFFERENT profile; a bridge joins two points of the contour with a line, so
# it can raise contour_z_end, never lower it - which is the bridged-dip gap.
# These tests hold that for OD and ID, every end shape and explicit depth input.
# ----------------------------------------------------------------------

_OD = dict(stock_dia=1.8, pilot=0.0, mode="od", x_start=1.8)
_ID = dict(stock_dia=4.0, pilot=2.9, mode="id", x_start=2.9)
_UNBRIDGED = {
    # end vertex is the deepest point
    "od_ends_deepest": (_OD, [dict(type="line", x=1.0, z=0.0), dict(type="line", x=1.0, z=-0.6),
                              dict(type="line", x=1.6, z=-0.6)]),
    # end vertex above the deepest VERTEX (a step back out toward the face)
    "od_ends_above_vertex": (_OD, [dict(type="line", x=1.0, z=0.0),
                                   dict(type="line", x=1.0, z=-0.6),
                                   dict(type="line", x=1.4, z=-0.6),
                                   dict(type="line", x=1.4, z=-0.4)]),
    # end vertex above the deepest ARC point (an A3-style dip the tool reaches)
    "od_ends_above_arc": (_OD, [dict(type="line", x=1.0, z=0.0),
                                dict(type="line", x=1.0, z=-1.0),
                                dict(type="arc", x=1.6, z=-1.0, radius=-0.4)]),
    "id_ends_deepest": (_ID, [dict(type="line", x=3.2, z=0.0), dict(type="line", x=3.2, z=-0.5),
                              dict(type="line", x=2.9, z=-0.5)]),
    "id_ends_above_vertex": (_ID, [dict(type="line", x=3.2, z=0.0),
                                   dict(type="line", x=3.2, z=-0.5),
                                   dict(type="line", x=3.0, z=-0.5),
                                   dict(type="line", x=3.0, z=-0.3)]),
}


def _tool(mode):
    if mode == "od":
        return ToolDef(4, 0.0, 80, 0.4, ToolOrientation(2), ToolDirection.NEUTRAL,
                       ToolType.TURNING, front_angle=0, back_angle=0)
    return ToolDef(1, 0.0, 80, 0.4, ToolOrientation(3), ToolDirection.NEUTRAL,
                   ToolType.BORING, front_angle=0, back_angle=0)


def _built(case, z_end_input):
    from pipeline.model_builder import build_from_fields
    opts, segs = _UNBRIDGED[case]
    tool = _tool(opts["mode"])
    return build_from_fields(
        segments=segs, stock_dia=opts["stock_dia"], x_start=opts["x_start"], z_start=0.05,
        z_end=z_end_input, stock_back_z=-2.0, mode=opts["mode"],
        pilot_hole_dia=opts["pilot"], doc_dia=0.04, feed=0.006, strategy="staircase",
        fin_allowance=0.01, peck_enabled=False, peck_length=None, spindle_rpm=500,
        finish_passes=1, finish_feed=0.003, tool_def=tool), tool


@pytest.mark.parametrize("z_end_input", (-99.0, -0.1, -0.6, -5.0))
@pytest.mark.parametrize("case", sorted(_UNBRIDGED))
def test_unbridged_contour_never_ends_above_the_operation_depth(case, z_end_input):
    """stock.z_end is the profile's own contour depth whatever Z End says, and
    the closure is exactly the A3 closure: the new clause does not fire."""
    from dataclasses import replace
    from geometry.tool_reach import make_reachable
    from geometry.zone_builder import (_compute_closure_coords, contour_z_end,
                                       profile_to_radius_coords)
    (profile, stock, _r, _f), tool = _built(case, z_end_input)
    same, uncut = make_reachable(profile, tool)
    assert same is profile and not uncut            # nothing bridged
    assert stock.z_end == contour_z_end(profile)    # the invariant, exactly
    coords = profile_to_radius_coords(profile)
    with_clause = _compute_closure_coords(profile, stock, coords)
    # stock.z_end above everything: the clause can never fire -> the A3 closure
    without = _compute_closure_coords(profile, replace(stock, z_end=1.0), coords)
    assert with_clause == without
    z_close = min(c["z"] for c in with_clause)
    assert z_close <= stock.z_end + 1e-12


def test_bridged_contour_is_never_deeper_than_the_original():
    """The other half of the invariant: a bridge can only raise the contour's
    depth, so the gap the clause closes is never negative."""
    from geometry.tool_reach import make_reachable
    from geometry.zone_builder import contour_z_end
    from pipeline.model_builder import build_from_fields
    f, tool = _fields()
    p, s, _r, _fp = build_from_fields(**f)
    bridged, uncut = make_reachable(p, tool)
    assert uncut
    assert contour_z_end(bridged) >= s.z_end
