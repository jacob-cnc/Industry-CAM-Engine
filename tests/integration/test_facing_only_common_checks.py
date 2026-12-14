"""Facing-only blocks on the common move checks (audit 2026-12-10 item 1.5).

A facing-only block (Profile Off) used to run a second pipeline: a hand float
nose-in-rectangle check instead of Gate 2, and an insert-body check with its
own .004 graze rule while the program rapid gate refuses past HIT_ERROR .003
(PR #40 re-review: OD Q7 R.004 I60 J120, a .00366 contact passed the block
and was refused by the gate). Now its moves go through validate_all_moves and
Gate 3 like every block's, its rapids and leftover feeds are judged by the
gate's own replay, and its feed hits by the gate's contact rule.
"""
import dataclasses

import pytest
from hypothesis import HealthCheck, assume, given, settings, strategies as st

import pipeline.pipeline as pp
from models.params import FaceFeed, FacingParams
from models.profile import MachiningMode
from models.tool_policy import facing_orientations
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from tests.integration.test_facing_only_block import (OK, SIDES, _errors, _insert_tool, _run,
                                                      _run_tool)

COMMON = ("validate_all_moves", "validate_gcode_geometry")


def _profile_block():
    """An OD wall, Ø1.2 to Z-.6 on a Ø1.4 bar, the facing tests' CNMG."""
    tool = SIDES["od"]["tool"]
    facing = FacingParams(face_roughing=True, finish_with_facing=False, stock_face_z=0.05,
                          face_limit_x=0.0, approach_x=1.4, approach_z=0.1,
                          feed_direction=FaceFeed.X)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}],
        stock_dia=1.4, x_start=0.0, z_start=0.0, z_end=-0.6, mode="od", pilot_hole_dia=0.0,
        doc_dia=0.06, feed=0.008, strategy="staircase", fin_allowance=0.01,
        peck_enabled=False, peck_length=None, spindle_rpm=900, finish_passes=1,
        finish_feed=0.003, finish_spring_pass=False, tool_def=tool, facing=facing)
    return pp.execute(profile, stock, tool, roughing, finishing)


def _spy(monkeypatch):
    calls = {name: [] for name in COMMON}
    for name in COMMON:
        real = getattr(pp, name)
        monkeypatch.setattr(pp, name, lambda moves, *a, _r=real, _n=name, **kw:
                            calls[_n].append(list(moves)) or _r(moves, *a, **kw))
    return calls


@pytest.mark.parametrize("block", ["profile", "facing-only OD", "facing-only ID"])
def test_every_block_goes_through_the_same_move_validators(monkeypatch, block):
    """Structural: a profile block and a facing-only block both reach Gate 2
    (validate_all_moves) and Gate 3 (validate_gcode_geometry) with every move
    of the plan, and a facing-only block's moves are all emitted by the
    writer's per-move path (_emit_move), as validated."""
    calls = _spy(monkeypatch)
    if block == "profile":
        res = _profile_block()
    else:
        res, _tool = _run("od" if block.endswith("OD") else "id")
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    for name in COMMON:
        assert calls[name], f"{block}: {name} never ran"
    assert calls["validate_all_moves"][-1] == list(plan.tool_moves)
    if block == "profile":
        return
    emitted = []
    real = GCodeWriter._emit_move
    monkeypatch.setattr(GCodeWriter, "_emit_move",
                        lambda self, m, c: emitted.append(m) or real(self, m, c))
    GCodeWriter().write(plan)
    assert [id(m) for m in emitted if any(m is t for t in plan.tool_moves)] == \
        [id(m) for m in plan.tool_moves]


def test_facing_only_rapids_are_judged_by_the_gate_replay(monkeypatch):
    """The facing-only check's rapid verdicts come from the program gate's
    own replay (rapid_collision._replay), not a copy of it."""
    import validation.rapid_collision as rc
    seen = []
    real = rc._replay
    monkeypatch.setattr(rc, "_replay", lambda moves, *a, **kw: seen.append(list(moves))
                        or real(moves, *a, **kw))
    res, _tool = _run("od")
    assert res.status in OK
    assert seen and any(mv.rapid for mv in seen[-1]) and any(not mv.rapid for mv in seen[-1])


@pytest.mark.parametrize("shape,ic", [("", 0.0), ("custom", 0.0625)])
def test_the_pr40_contact_the_gate_refuses_is_refused_by_the_block(shape, ic):
    """PR #40 re-review: OD Q7, Feed in Z, X start 1.4, X end 0, R.004 I60
    J120. The 45 deg pull-off off the first column runs .00366 into the face
    the next column takes: past the gate's HIT_ERROR .003, so the block
    refuses it too (it passed under the old .004 graze)."""
    tool = dataclasses.replace(_insert_tool("od", 7), insert_shape=shape, insert_ic=ic,
                               front_angle=60.0, back_angle=120.0, nose_radius=0.004)
    res = _run_tool("od", tool, feed=FaceFeed.Z, xs=1.4, xe=0.0)
    assert res.status == PipelineStatus.BLOCKED_BY_ERROR
    assert "the rapid to X1.3880 Z0.0150 runs T4 (Q7" in _errors(res)


@st.composite
def _rectangles(draw):
    side = draw(st.sampled_from(["od", "id"]))
    s = SIDES[side]
    q = draw(st.sampled_from(facing_orientations(MachiningMode(side))))
    feed = draw(st.sampled_from([FaceFeed.X, FaceFeed.Z]))
    edge = s["stock"] if side == "od" else s["pilot"]
    if side == "od":
        xs = draw(st.sampled_from([edge, round(draw(st.floats(0.9, 1.39)), 3)]))
        xe = draw(st.sampled_from([0.0, round(draw(st.floats(0.1, 0.7)), 3)]))
    else:
        xs = draw(st.sampled_from([edge, round(draw(st.floats(0.41, 0.7)), 3)]))
        xe = draw(st.sampled_from([s["stock"], round(draw(st.floats(1.0, 1.45)), 3)]))
    nose = draw(st.sampled_from([0.004, 0.008, 0.016, 0.031]))
    angles = draw(st.sampled_from([(95.0, 175.0), (60.0, 120.0), (72.5, 107.5), (5.0, 85.0)]))
    size = draw(st.sampled_from([("C", 0.5), ("custom", 0.0625), ("", 0.0)]))
    allow = draw(st.sampled_from([0.0, 0.010]))
    tool = dataclasses.replace(_insert_tool(side, q), nose_radius=nose, front_angle=angles[0],
                               back_angle=angles[1], insert_shape=size[0], insert_ic=size[1])
    return side, tool, feed, xs, xe, allow


GATE_KINDS = ("the rapid to", "Facing block: A feed (")


@pytest.mark.needs_rs274
@settings(max_examples=60, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much,
                                 HealthCheck.function_scoped_fixture])
@given(case=_rectangles())
def test_the_facing_only_check_and_the_program_rapid_gate_agree(monkeypatch, case):
    """For random facing-only rectangles: whatever the program rapid gate
    (check_rapids + operator_findings, the program as LinuxCNC runs it)
    refuses, the block refused first; and whatever the block refuses as a
    rapid or a leftover feed, the gate refuses too."""
    from validation.rapid_collision import check_rapids, operator_findings
    side, tool, feed, xs, xe, allow = case
    verdict = []
    real = pp.facing_only_body_check
    with monkeypatch.context() as m:
        # the block's own verdict, recorded; the plan kept so the gate can run
        m.setattr(pp, "facing_only_body_check", lambda pr: verdict.extend(real(pr)) or [])
        try:
            res = _run_tool(side, tool, feed=feed, xs=xs, xe=xe, allow=allow)
        except ValueError:                      # a settings refusal: no program
            assume(False)
    assume(res.plan_result is not None)
    plan = res.plan_result
    errors, _notes = operator_findings(check_rapids(GCodeWriter().write(plan), plan))
    said = " ".join(v.message for v in verdict)
    if errors:
        assert verdict, errors
    if any(k in said for k in GATE_KINDS):
        assert errors, said
