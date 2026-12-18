"""The OD face-chamfer comp entry and the zero-length-move drop, together.

Two changes meet in `planners/comp_contour.plan_comp_contour`:

* the commissioning stack (issues #24 / #31, owner 2026-12-10) enters an OD
  face chamfer straight down onto its start, falls back to the collinear entry
  when that would leave a face-edge sliver >= EDGE_SLIVER_LIMIT, refuses a cut
  steeper than 75 deg that has neither, and cuts a chamfer that arrives in two
  collinear pieces as one line (`_collinear_on`);
* the migration stack (#63, build123d 0.11) drops FEED/RAPID moves that go
  nowhere before arc merging and the comp rules (`drop_zero_length_straight_moves`).

Combined order (integration candidate): head-of-pass skip (which already drops
zero-length moves, so the entry decision never sees one) -> entry decision ->
drop -> arc merge -> chamfer one-line merge -> sharpen -> concave check.

The invariant these tests hold: a straight move that goes nowhere changes NO
decision. Wherever such a move is inserted, `plan_comp_contour` returns the
same plan as without it, or the same refusal. The one place the order matters
is the split chamfer: `_collinear_on` treats a zero-length piece as "not
collinear", so a duplicate between the two chamfer pieces would stop the
one-line merge and leave the short first piece to be run backwards after the
comp corner. Dropping first is what prevents that.
"""
import math
import re

import pytest

from models.moves import MoveType, ToolMove
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from planners.comp_contour import (EDGE_SLIVER_LIMIT, entry_corner_sliver,
                                   plan_comp_contour)

CHAMFER_X = 1.1          # the chamfer's face-side point (diameter)
CHAMFER_DR = 0.05        # chamfer depth, radial
WALL_END_Z = -0.6
STEP_X = 1.6
F = 0.003
START = (1.4, 0.001)     # OD X start outside the chamfer, just in front of the face


def _tool(nose, direction=ToolDirection.RIGHT, q=2):
    # T4 as the lathe's table has it: Q2, edge angles I95 J175.
    return ToolDef(4, nose, 80.0, 0.5, ToolOrientation(q), direction,
                   ToolType.TURNING, front_angle=95.0, back_angle=175.0)


def _feed(x, z):
    return ToolMove(MoveType.FEED, x, z, feed=F)


def _contour(angle, split):
    """Face chamfer at ``angle`` deg from the Z axis, wall, concave step, wall.
    ``split``: the chamfer arrives in two collinear pieces (the cleanup's
    face-level extension, then the offset edge)."""
    wall_x = CHAMFER_X + 2.0 * CHAMFER_DR
    dz = CHAMFER_DR / math.tan(math.radians(angle))
    moves = [_feed(CHAMFER_X, 0.0)]
    if split:
        # a short first piece: 10 % of the chamfer, shorter than R*tan(turn/2)
        moves.append(_feed(CHAMFER_X + 0.2 * CHAMFER_DR, -0.1 * dz))
    moves += [_feed(wall_x, -dz), _feed(wall_x, -0.4), _feed(STEP_X, -0.4),
              _feed(STEP_X, WALL_END_Z)]
    return moves


def _dup(move, eps=0.0):
    """A straight move that goes nowhere: arrives where ``move`` ended
    (``eps`` off, as build123d 0.11's duplicated tangent points are)."""
    return ToolMove(move.move_type, move.x, move.z + eps, feed=move.feed,
                    pass_type=move.pass_type, pass_index=move.pass_index)


def _with_dups(moves, where, eps=0.0):
    """Insert a zero-length duplicate after the move indices in ``where``
    (``"all"`` = after every straight move)."""
    out = []
    for i, m in enumerate(moves):
        out.append(m)
        if (where == "all" or i in where) and m.move_type in (MoveType.FEED, MoveType.RAPID):
            out.append(_dup(m, eps))
    return out


def _plan(moves, tool, start=START):
    return plan_comp_contour(moves, start, tool, False, 0.05, False, "Finish")


def _outcome(moves, tool, start=START):
    try:
        return _plan(moves, tool, start)
    except ValueError as exc:
        return exc


def _assert_same(a, b):
    if isinstance(a, Exception) or isinstance(b, Exception):
        assert type(a) is type(b) and str(a) == str(b), (a, b)
        return
    for f in ("comp_code", "nose_radius", "feed", "collinear", "face_entry", "lead_out"):
        assert getattr(a, f) == getattr(b, f), f
    for f in ("start", "entry"):
        assert getattr(a, f) == pytest.approx(getattr(b, f), abs=1e-9), f
    assert a.z_clear == pytest.approx(b.z_clear, abs=1e-9)
    assert a.edge_sliver == pytest.approx(b.edge_sliver, abs=1e-12)
    assert len(a.contour) == len(b.contour), (a.contour, b.contour)
    for ma, mb in zip(a.contour, b.contour):
        assert ma.move_type == mb.move_type
        assert (ma.x, ma.z) == pytest.approx((mb.x, mb.z), abs=1e-9)
        assert ma.feed == mb.feed
    assert a.sharpened == b.sharpened


# Where a duplicate goes: the head of the pass (before the entry decision), the
# chamfer start, between the split chamfer's pieces, the chamfer/wall corner,
# the concave step corner, the end, and everywhere at once.
_SPOTS = {"head": (0,), "chamfer_end": (1,), "step_corner": (3,), "end": (5,), "all": "all"}
_SPLIT_SPOTS = {"head": (0,), "between_pieces": (1,), "chamfer_end": (2,),
                "step_corner": (4,), "end": (6,), "all": "all"}


def _cases():
    for nose in (0.0, 0.016, 0.031, 0.032):
        for angle in (30, 45, 60, 75, 80):
            for split, spots in ((False, _SPOTS), (True, _SPLIT_SPOTS)):
                for name, where in spots.items():
                    for eps in (0.0, 3.0e-10):
                        yield pytest.param(nose, angle, split, where, eps,
                                           id=f"R{nose}-{angle}deg-{'split' if split else 'one'}"
                                              f"-{name}-{'exact' if eps == 0 else 'eps'}")


@pytest.mark.parametrize("nose,angle,split,where,eps", list(_cases()))
def test_a_move_that_goes_nowhere_changes_no_decision(nose, angle, split, where, eps):
    """Same entry (straight down / collinear fallback / refusal), same contour,
    same sharpening, wherever the duplicate sits."""
    tool = _tool(nose)
    clean = _contour(angle, split)
    _assert_same(_outcome(_with_dups(clean, where, eps), tool), _outcome(clean, tool))


@pytest.mark.parametrize("nose,angle", [(0.016, 45), (0.031, 30), (0.016, 60), (0.032, 30)])
@pytest.mark.parametrize("eps", (0.0, 3.0e-10))
def test_split_chamfer_with_a_duplicate_between_its_pieces_is_cut_as_one_line(nose, angle, eps):
    """THE ORDERING CASE. `_collinear_on` reads a zero-length piece as not
    collinear; if the drop ran after the one-line merge (or not at all), the
    merge would stop at the duplicate and the short first piece - shorter than
    LinuxCNC's R*tan(turn/2) corner clip - would stay, to be run backwards
    after the corner."""
    tool = _tool(nose)
    clean = _contour(angle, split=True)
    cc = _plan(_with_dups(clean, (1,), eps), tool)
    assert not cc.collinear and cc.edge_sliver == 0.0          # straight-down entry
    assert cc.entry[0] == pytest.approx(CHAMFER_X, abs=1e-9)
    first = cc.contour[0]
    wall_x = CHAMFER_X + 2.0 * CHAMFER_DR
    assert first.move_type == MoveType.FEED
    assert first.x == pytest.approx(wall_x, abs=1e-9), "chamfer not cut as one line"
    need = nose * math.tan(math.atan2(CHAMFER_DR, CHAMFER_DR / math.tan(math.radians(angle))) / 2)
    length = math.hypot((first.x - cc.start[0]) / 2.0, first.z - cc.start[1])
    assert length > need


def test_without_the_drop_the_split_chamfer_merge_would_stop():
    """Documents WHY the order is drop -> merge -> one-line chamfer: the
    one-line merge on its own stops at a zero-length piece."""
    from planners.comp_contour import _collinear_on
    a = _feed(CHAMFER_X + 0.01, -0.005)
    assert not _collinear_on((CHAMFER_X, 0.0), a, _dup(a))


@pytest.mark.parametrize("angle", (76, 80, 83))
@pytest.mark.parametrize("where", ((0,), (1,), "all"))
def test_steep_chamfer_refusal_survives_duplicates(angle, where):
    """Fail closed stays fail closed: R.031, steeper than 75 deg, sliver over
    the limit, no collinear entry - refused with or without duplicates, same
    message."""
    tool = _tool(0.031)
    clean = _contour(angle, split=False)
    turn = math.atan2(CHAMFER_DR, CHAMFER_DR / math.tan(math.radians(angle)))
    assert entry_corner_sliver(0.031, turn) >= EDGE_SLIVER_LIMIT
    with pytest.raises(ValueError) as a:
        _plan(_with_dups(clean, where), tool)
    with pytest.raises(ValueError) as b:
        _plan(clean, tool)
    assert str(a.value) == str(b.value)
    assert re.search(r"deg from the Z axis", str(a.value))


@pytest.mark.parametrize("nose,collinear", [(0.031, False), (0.032, True)])
def test_live_t4_collinear_fallback_survives_duplicates(nose, collinear):
    """The live T4 (VNMG R.032) on a 45 deg face chamfer predicts a .0020
    sliver (at the limit), so the collinear entry is used; R.031 predicts
    .0019 and comes straight down. Either way, with or without duplicates."""
    tool = _tool(nose)
    clean = _contour(45, split=True)
    cc = _plan(_with_dups(clean, "all"), tool)
    assert cc.collinear == collinear
    assert (cc.edge_sliver >= EDGE_SLIVER_LIMIT) == collinear
    _assert_same(cc, _plan(clean, tool))


@pytest.mark.parametrize("q,dx", [(2, 0.0), (9, 0.032)])
def test_comp_off_chamfer_drop_survives_duplicates(q, dx):
    """Comp off (neutral tool): the tip-X entry onto the chamfer start is the
    same with duplicates."""
    tool = _tool(0.016, ToolDirection.NEUTRAL, q)
    clean = _contour(45, split=True)
    cc = _plan(_with_dups(clean, "all"), tool)
    assert cc.comp_code == "G40"
    assert cc.entry[0] == pytest.approx(CHAMFER_X + dx, abs=1e-9)
    _assert_same(cc, _plan(clean, tool))


def test_a_zero_length_arc_in_the_contour_is_still_cut():
    """The drop never removes an arc (a zero-length arc is a full circle);
    the chamfer entry logic does not either."""
    tool = _tool(0.016)
    clean = _contour(45, split=False)
    circle = ToolMove(MoveType.ARC_CCW, clean[2].x, clean[2].z, feed=F,
                      center_i=0.05, center_k=0.0)
    moves = clean[:3] + [circle] + clean[3:]
    cc = _plan(moves, tool)
    assert sum(1 for m in cc.contour if m.move_type == MoveType.ARC_CCW) == 1


# ----------------------------------------------------------------------
# End to end: the real pipeline, with duplicates injected into every contour
# pass the comp planner sees. The G-code must not change by a byte.
# ----------------------------------------------------------------------

class _FixedClock:
    """outputs.engine_version's datetime with now() pinned: the two generations
    compared must not straddle a minute in the Engine header. The writer and
    its branch@sha identity stay real (PR #73 review)."""
    class datetime:
        @staticmethod
        def now():
            import datetime as _dt
            return _dt.datetime(2026, 1, 1, 12, 0, 0)


# The one comment allowed to differ between two generations: the time taken.
_GENERATION_TIME = re.compile(r"; Generation time: \d+\.\d ms")


def _generate(nose, allow, strategy, z_start, inject, monkeypatch):
    import planners.comp_contour as comp
    from outputs.gcode_writer import GCodeWriter
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute

    real = comp.plan_comp_contour

    def with_dups(moves, start, *a, **k):
        return real(_with_dups(list(moves), "all"), start, *a, **k)

    monkeypatch.setattr(comp, "plan_comp_contour", with_dups if inject else real)
    seg = lambda x, z: {"type": "line", "x": x, "z": z}
    tool = _tool(nose)
    p, s, r, f = build_from_fields(
        segments=[seg(1.1, 0.0), seg(1.2, -0.05), seg(1.2, -0.4), seg(1.6, -0.4),
                  seg(1.6, -0.6)],
        corner_breaks=[None, None, {"type": "fillet", "radius": 0.010, "size": 0.0,
                                    "angle": 45.0}, None, None],
        stock_dia=1.7, x_start=1.7, z_start=z_start, z_end=-0.6, stock_back_z=None,
        mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006, strategy=strategy,
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=800,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False, tool_def=tool,
        x_park=2.0, z_park=1.0)
    res = execute(p, s, tool, r, f)
    assert res.plan_result is not None, [v.message for v in res.validations]
    code = GCodeWriter().write(res.plan_result)
    # only the generation-time comment may differ (the Engine header's clock is
    # pinned by the caller, its branch@sha kept)
    return res.status, [ln for ln in code.splitlines()
                        if not _GENERATION_TIME.fullmatch(ln)], res.plan_result


@pytest.mark.parametrize("nose", (0.016, 0.032))       # repo T4 CNMG / live T4 VNMG
@pytest.mark.parametrize("allow", (0.0, 0.002, 0.010))
@pytest.mark.parametrize("strategy", ("staircase", "offset_contour"))
@pytest.mark.parametrize("z_start", (0.05, 0.0))
def test_pipeline_gcode_is_identical_with_duplicates(nose, allow, strategy, z_start,
                                                     monkeypatch):
    import outputs.engine_version as ev
    monkeypatch.setattr(ev, "datetime", _FixedClock)
    status_a, code_a, plan = _generate(nose, allow, strategy, z_start, False, monkeypatch)
    status_b, code_b, _ = _generate(nose, allow, strategy, z_start, True, monkeypatch)
    assert status_a == status_b
    assert code_a == code_b
    # and the chamfer entry is the one the owner's rule picks for this nose
    passes = list(plan.cleanup_passes) + list(plan.finish_passes)
    assert passes
    sliver = entry_corner_sliver(nose, math.radians(45))
    for p in passes:
        assert p.comp_contour.collinear == (sliver >= EDGE_SLIVER_LIMIT)
