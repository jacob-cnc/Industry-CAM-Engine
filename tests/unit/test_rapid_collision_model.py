"""validation/rapid_collision: what is there before a block runs, and the
face-band-edge rule.

Owner ruling 2026-12-11 (audit 1.6): the WHOLE bar is raw up to its front
face (Stock face Z), superseding the 2026-11-12 rule that stock in front of
Z0 stood only across the band the block faces. The operator chooses how much
of the face to machine; what is not faced is leftover - never an error, but
material for the collision checks. A feed cutting into it within one nose
radius of the face band's edge is the face operation forming that edge
(decision 2026-12-11, option (a)); anything else into it is refused.
"""
from types import SimpleNamespace

import pytest
from shapely.geometry import box

from validation.cut_regions import CanonMove
from validation.rapid_collision import (HIT_ERROR, _replay, band_at_start, leftover_at_start,
                                        leftover_doc_dia, material_at_start, operator_findings)


def _pr(face_passes, x_start, pilot=0.0):
    st = SimpleNamespace(pilot_hole_dia=pilot, diameter=4.0, z_start=0.05, z_end=-0.5,
                         x_start=x_start, face_at_z0=False)
    return SimpleNamespace(stock=st, face_passes=face_passes)


def test_no_face_passes_the_whole_bar_still_stands_to_its_front():
    """Was 'nothing in front of Z0' (2026-11-12); the whole-bar ruling."""
    g = material_at_start(_pr([], 2.95, pilot=2.87), True)
    assert g.bounds == pytest.approx((2.87 / 2, -0.5, 2.0, 0.05))


def test_id_material_in_front_of_z0_is_the_whole_bar_pilot_to_od():
    """Was 'pilot to X start only' (2026-11-12); the whole-bar ruling."""
    g = material_at_start(_pr(["face"], 2.95, pilot=2.87), True)
    front = g.intersection(box(0, 0.0001, 10, 1))
    x0, _, x1, z1 = front.bounds
    assert (2 * x0, 2 * x1, z1) == pytest.approx((2.87, 4.0, 0.05))


def test_od_face_band_is_x_start_to_stock_od():
    g = material_at_start(_pr(["face"], 0.0), False)
    front = g.intersection(box(0, 0.0001, 10, 1))
    x0, _, x1, _ = front.bounds
    assert (2 * x0, 2 * x1) == pytest.approx((0.0, 4.0))


# --- the face-band-edge rule -------------------------------------------------

def _plan(side, doc_dia=0.04):
    """Face roughing + Finish with Facing with a partial face band: OD Face
    limit X .400 on a 1.4 bar, ID Face limit X 1.300 on a 1.5 bar with a .4
    pilot; Stock face Z .050; DOC doc_dia (diameter). Returns (plan
    stand-in, tool)."""
    from models.params import FacingParams
    from models.profile import MachiningMode
    from pipeline.model_builder import build_from_fields
    from tests.integration.test_tool_reach import BAR, CNMG
    od = side == "od"
    rows = ([{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}] if od
            else [{"type": "line", "x": 0.8, "z": 0.0}, {"type": "line", "x": 0.8, "z": -0.6}])
    tool = CNMG if od else BAR
    facing = FacingParams(True, True, 0.05, 0.4 if od else 1.3, 1.4 if od else 0.4, 0.05)
    profile, stock, rough, _f = build_from_fields(
        segments=rows, stock_dia=1.4 if od else 1.5, x_start=0.0, z_start=0.0, z_end=-0.6,
        mode=side, pilot_hole_dia=0.0 if od else 0.4, doc_dia=doc_dia, feed=0.008,
        strategy="staircase", fin_allowance=0.01, peck_enabled=False, peck_length=None,
        spindle_rpm=900, finish_passes=1, finish_feed=0.003, tool_def=tool, facing=facing)
    return SimpleNamespace(stock=stock, roughing_params=rough, profile=SimpleNamespace(
        mode=MachiningMode.ID if not od else MachiningMode.OD), face_passes=[]), tool


def _check(side, moves, doc_dia=0.04):
    pr, tool = _plan(side, doc_dia)
    mat = material_at_start(pr, side == "id")
    reports = _replay(moves, {tool.tool_number: tool}, mat, leftover_at_start([pr]),
                      band_at_start([pr]), leftover_doc_dia([pr]))
    return operator_findings(reports)[0], tool


def _plunge(side, shift):
    """A feed straight down to Z0 with the nose CENTRE on the band edge (r .200
    OD, .650 ID), so the nose reaches one nose radius past it into the
    leftover - as Finish with Facing comes down at Face limit X - then moved
    `shift` further into the leftover. Q2 nose centre = tip + (R, R), Q3 =
    tip + (-R, R)."""
    from tests.integration.test_tool_reach import BAR, CNMG
    R = (CNMG if side == "od" else BAR).nose_radius
    tip = 0.2 - R - shift if side == "od" else 0.65 + R + shift
    n = (CNMG if side == "od" else BAR).tool_number
    return [CanonMove("finish", n, False, [(tip, 0.1), (tip, 0.0)], "")], R


@pytest.mark.parametrize("side", ["od", "id"])
def test_a_plunge_forming_the_face_band_edge_is_the_face_operation(side):
    moves, R = _plunge(side, 0.0)              # the nose reaches R past the edge: allowed
    pr, tool = _plan(side)
    assert tool.nose_radius == R
    # it does cut the leftover (so the rule is what lets it through)
    from validation.rapid_collision import _sweep
    from validation.tool_body import tool_body
    cut = _sweep(tool, moves[0].pts, tool_body(tool, 1.0).cut).intersection(
        leftover_at_start([pr]))
    assert cut.bounds[2] - cut.bounds[0] == pytest.approx(R, abs=1e-4)
    errors, _ = _check(side, moves)
    assert errors == [], errors


SMALL_DOC = 0.02      # dia: .010 on the radius, under the .016 / .0157 nose radius,
                      # so the face-band-edge clause is the one that decides


@pytest.mark.parametrize("shift,doc", [(0.001, SMALL_DOC), (0.016 + 0.001, SMALL_DOC),
                                       (0.016 + 0.001, 0.04)])
@pytest.mark.parametrize("side", ["od", "id"])
def test_the_same_plunge_further_out_is_refused(side, shift, doc):
    """PR #41 review: _plunge(side, 0) already puts the nose one radius past
    the edge, so the boundary probe is shift = .001 (the nose 1R + .001 into
    the leftover), refused while the DOC is under the nose radius. A shift of
    one more nose radius (2R + .001 thick) is deeper than DOC .040 too: the
    strip is never added to the DOC (no double allowance)."""
    moves, _ = _plunge(side, shift)
    errors, tool = _check(side, moves, doc)
    assert len(errors) == 1, errors
    e = errors[0]
    assert e.startswith("A feed (finish)") and "face material left in front of the face" in e
    thick = tool.nose_radius + shift
    assert f"takes {thick:.4f} of face material" in e
    assert f"depth of cut {doc / 2:.4f} on the radius (DOC {doc:.4f} dia)" in e
    leftover = "X0.0000-X0.4000, Z0.0000 to Z0.0500" if side == "od" else \
        "X1.3000-X1.5000, Z0.0000 to Z0.0500"
    assert f"That face material ({leftover})" in e
    # a feed: widen the band or change X start / the first point; never "move the approach"
    assert "Widen the face band" in e and "change X start / the profile's first point" in e
    assert "move the approach" not in e


@pytest.mark.parametrize("side", ["od", "id"])
def test_the_band_edge_boundary_is_exact(side):
    """With the DOC under the nose radius: exactly one nose radius into the
    leftover passes; .0005 more is refused."""
    assert _check(side, _plunge(side, 0.0)[0], SMALL_DOC)[0] == []
    assert len(_check(side, _plunge(side, 0.0005)[0], SMALL_DOC)[0]) == 1


# --- the depth-of-cut clause (owner ruling 2026-12-14) -----------------------

def _step_in(side, z_tip):
    """A roughing step-in at constant Z into the leftover, well clear of the
    face-band-edge strip: OD -X from r .180 to .100 (band edge r .200), ID +X
    from r .670 to .740 (band edge r .650). The leftover stands to Z .050, so
    the cut's thickness normal to the feed is .050 - z_tip."""
    from tests.integration.test_tool_reach import BAR, CNMG
    t = CNMG if side == "od" else BAR
    a, b = (0.18, 0.10) if side == "od" else (0.67, 0.74)
    return [CanonMove("rough", t.tool_number, False, [(a, z_tip), (b, z_tip)], "")]


@pytest.mark.parametrize("doc", [0.04, 0.06, 0.08])      # DOC + .001 under the .050 leftover
@pytest.mark.parametrize("side", ["od", "id"])
def test_a_feed_may_take_leftover_up_to_the_doc(side, doc):
    """Thickness normal to the feed vs the DOC on the radius (the field is a
    diameter): exactly DOC passes, DOC + .001 is refused - for a cut across
    Z (a step-in, thickness in Z) and along it (a plunge, thickness in X)."""
    d = doc / 2.0
    assert _check(side, _step_in(side, 0.05 - d), doc)[0] == []
    errors, _ = _check(side, _step_in(side, 0.05 - d - 0.001), doc)
    assert len(errors) == 1 and errors[0].startswith("A feed (rough)"), errors
    assert f"takes {d + 0.001:.4f} of face material" in errors[0]
    R = _plan(side, doc)[1].nose_radius
    assert _check(side, _plunge(side, d - R)[0], doc)[0] == []
    assert len(_check(side, _plunge(side, d - R + 0.001)[0], doc)[0]) == 1


def test_a_rapid_into_leftover_is_refused_whatever_the_doc():
    """The DOC clause is for feeds: a rapid taking far less than the DOC of
    the leftover is still a collision past the scallop allowance."""
    moves = _step_in("od", 0.05 - 0.005)
    rapid = [CanonMove("rough", m.tool, True, m.pts, m.block) for m in moves]
    errors, _ = _check("od", rapid, 0.1)
    assert len(errors) == 1 and errors[0].startswith("A rapid (rough)"), errors
    assert "face material left in front of the face" in errors[0]


def test_cut_thickness_is_normal_to_the_feed():
    from shapely.geometry import box as _box
    from validation.rapid_collision import cut_thickness
    cut = _box(0.0, 0.0, 0.3, 0.02)                 # .3 along X, .02 across
    assert cut_thickness(cut, [(0.4, 0.0), (0.0, 0.0)], None) == pytest.approx(0.02)
    assert cut_thickness(cut, [(0.1, 0.5), (0.1, -0.5)], None) == pytest.approx(0.3)


def test_the_rapid_message_offers_moving_the_approach():
    from tests.integration.test_tool_reach import CNMG
    moves = [CanonMove("rough", CNMG.tool_number, True, [(0.3, 0.03), (0.05, 0.03)], "")]
    errors, _ = _check("od", moves)
    assert "or move the approach so the tool clears it" in errors[0], errors


def test_a_finish_contour_through_the_unfaced_centre_is_refused():
    from tests.integration.test_tool_reach import CNMG
    moves = [CanonMove("finish", CNMG.tool_number, False, [(0.18, 0.02), (0.0, 0.02)], "")]
    errors, _ = _check("od", moves)
    assert len(errors) == 1 and errors[0].startswith("A feed (finish)"), errors
    assert "X0.0000-X0.4000, Z0.0000 to Z0.0500" in errors[0]


def test_a_rapid_crossing_the_leftover_is_refused():
    from tests.integration.test_tool_reach import CNMG
    moves = [CanonMove("rough", CNMG.tool_number, True, [(0.3, 0.03), (0.05, 0.03)], "")]
    errors, _ = _check("od", moves)
    assert len(errors) == 1 and errors[0].startswith("A rapid (rough)"), errors
    assert "face material left in front of the face" in errors[0]
    assert "X0.0000-X0.4000, Z0.0000 to Z0.0500" in errors[0]


def test_a_rapid_forming_the_edge_is_not_excused():
    """The rule is for feeds only: a rapid down the band edge whose nose
    reaches R into the leftover is refused."""
    moves, _ = _plunge("od", 0.0)
    rapid = [CanonMove("rough", m.tool, True, m.pts, m.block) for m in moves]
    errors, _ = _check("od", rapid)
    assert errors and errors[0].startswith("A rapid (rough)"), errors


def test_feeds_inside_the_band_are_unaffected():
    from tests.integration.test_tool_reach import CNMG
    moves = [CanonMove("face", CNMG.tool_number, False, [(0.7, 0.03), (0.22, 0.03)], "")]
    errors, _ = _check("od", moves)
    assert errors == [], errors
    assert HIT_ERROR > 0
