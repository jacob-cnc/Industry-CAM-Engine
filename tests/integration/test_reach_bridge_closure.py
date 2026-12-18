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
