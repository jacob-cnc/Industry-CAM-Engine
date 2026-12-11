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
                                        material_at_start, operator_findings)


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

def _plan(side):
    """Face roughing + Finish with Facing with a partial face band: OD Face
    limit X .400 on a 1.4 bar, ID Face limit X 1.300 on a 1.5 bar with a .4
    pilot; Stock face Z .050. Returns (plan stand-in, tool)."""
    from models.params import FacingParams
    from models.profile import MachiningMode
    from pipeline.model_builder import build_from_fields
    from tests.integration.test_tool_reach import BAR, CNMG
    od = side == "od"
    rows = ([{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}] if od
            else [{"type": "line", "x": 0.8, "z": 0.0}, {"type": "line", "x": 0.8, "z": -0.6}])
    tool = CNMG if od else BAR
    facing = FacingParams(True, True, 0.05, 0.4 if od else 1.3, 1.4 if od else 0.4, 0.05)
    profile, stock, _r, _f = build_from_fields(
        segments=rows, stock_dia=1.4 if od else 1.5, x_start=0.0, z_start=0.0, z_end=-0.6,
        mode=side, pilot_hole_dia=0.0 if od else 0.4, doc_dia=0.04, feed=0.008,
        strategy="staircase", fin_allowance=0.01, peck_enabled=False, peck_length=None,
        spindle_rpm=900, finish_passes=1, finish_feed=0.003, tool_def=tool, facing=facing)
    return SimpleNamespace(stock=stock, profile=SimpleNamespace(
        mode=MachiningMode.ID if not od else MachiningMode.OD), face_passes=[]), tool


def _check(side, moves):
    pr, tool = _plan(side)
    mat = material_at_start(pr, side == "id")
    reports = _replay(moves, {tool.tool_number: tool}, mat, leftover_at_start([pr]),
                      band_at_start([pr]))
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


@pytest.mark.parametrize("shift", [0.001, 0.016 + 0.001])
@pytest.mark.parametrize("side", ["od", "id"])
def test_the_same_plunge_further_out_is_refused(side, shift):
    """PR #41 review: _plunge(side, 0) already puts the nose one radius past
    the edge, so the boundary probe is shift = .001 (the nose 1R + .001 into
    the leftover); beyond the allowance there is no HIT_ERROR slack. A shift
    of about one more nose radius is refused too."""
    moves, _ = _plunge(side, shift)
    errors, _ = _check(side, moves)
    assert len(errors) == 1, errors
    e = errors[0]
    assert e.startswith("A feed (finish)") and "face material left in front of the face" in e
    leftover = "X0.0000-X0.4000, Z0.0000 to Z0.0500" if side == "od" else \
        "X1.3000-X1.5000, Z0.0000 to Z0.0500"
    assert f"That face material ({leftover})" in e
    # a feed: widen the band or keep the cut out of it; never "move the approach"
    assert "Widen the face band" in e and "Approach X / X start" in e
    assert "move the approach" not in e


@pytest.mark.parametrize("side", ["od", "id"])
def test_the_band_edge_boundary_is_exact(side):
    """Exactly one nose radius into the leftover passes; .0005 more is refused."""
    assert _check(side, _plunge(side, 0.0)[0])[0] == []
    assert len(_check(side, _plunge(side, 0.0005)[0])[0]) == 1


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
