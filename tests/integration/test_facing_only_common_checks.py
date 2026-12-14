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
from hypothesis import HealthCheck, assume, example, given, settings, strategies as st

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


def _case_tool(side, q, nose, angles, size):
    return dataclasses.replace(_insert_tool(side, q), nose_radius=nose, front_angle=angles[0],
                               back_angle=angles[1], insert_shape=size[0], insert_ic=size[1])


def _run_case(side, tool, feed, xs, xe, zs, ze, allow, doc, approach_z, machine=None,
              park=(3.0, 3.0)):
    s = SIDES[side]
    facing = FacingParams(face_roughing=True, finish_with_facing=False, stock_face_z=0.0,
                          face_limit_x=0.0, approach_x=0.0, approach_z=approach_z,
                          feed_direction=feed, profile=False, rect_x_start=xs,
                          rect_x_end=xe, rect_z_start=zs, rect_z_end=ze)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[], stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=0.0, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=doc, feed=0.008, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False, tool_def=tool,
        facing=facing, stock_back_z=None, x_park=park[0], z_park=park[1])
    return pp.execute(profile, stock, tool, roughing, finishing, machine=machine)


# PR #50 review: the block passed this one and the gate refused the writer's
# return-to-park rapid X1.3800 Z0.0490 -> X0.0500 Z0.0490 (.0321 into the
# leftover face X0-X.4524): the block did not replay the writer's own motion.
# Owner ruling 2026-12-14 (option B): with no stock in the retract's Z range
# an OD return to park rises straight to park Z first, so it now passes.
PARK_CASE = dict(side="od", tool=_case_tool("od", 2, 0.008, (72.5, 107.5), ("C", 0.5)),
                 feed=FaceFeed.Z, xs=1.4, xe=0.4524, zs=0.0256, ze=-0.0053, allow=0.02,
                 doc=0.1, approach_z=0.049)


def _return_to_park(writer):
    """The writer-added motion after the last planned move."""
    last = max(i for i, e in enumerate(writer.emitted) if e.planned)
    return [e for e in writer.emitted[last + 1:] if e.move is not None]


def test_the_od_return_to_park_rises_straight_first():
    """Owner ruling 2026-12-14 (PR #50, option B): the review case passes,
    and its return to park stays at the finish's X, rises to park Z, then
    goes to park X - no traverse toward the centre across the face."""
    res = _run_case(**PARK_CASE)
    assert res.status in OK, _errors(res)
    w = GCodeWriter()
    w.write(res.plan_result)
    back = [(e.move.x, e.move.z) for e in _return_to_park(w)]
    assert back == [(1.38, 0.049), (1.38, 3.0), (3.0, 3.0)], back


def test_a_writer_rapid_into_the_leftover_is_refused_with_a_plain_message():
    """The block judges the motion the writer adds (PR #50 review): the
    pre-ruling return to park (across the face to X0.0500 at the clearance)
    is refused, naming the line, the leftover and the fix."""
    import validation.facing_only_body as fob
    from models.moves import EmittedMove
    res = _run_case(**PARK_CASE)
    w = GCodeWriter()
    w.write(res.plan_result)
    em = list(w.emitted)
    k = next(i for i, e in enumerate(em) if e.move is not None and "Return to park (1/3)" in e.comment)
    old = [(0.05, 0.049, em[k].comment), (0.05, 3.0, em[k + 1].comment)]
    for j, (x, z, c) in enumerate(old):
        em[k + j] = EmittedMove(dataclasses.replace(em[k + j].move, x=x, z=z), c, False)
    msg = " ".join(v.message + " " + v.recommendation
                   for v in fob.facing_only_body_check(res.plan_result, em))
    assert "'Return to park (1/3): retract X clear' from X1.3800 Z0.0490 to X0.0500 Z0.0490" in msg
    assert "(X0.0000-X0.4524, Z-0.0053 to Z0.0256)" in msg
    assert "Set X end to the centre" in msg and "park position" in msg


@pytest.mark.parametrize("side", ["od", "id"])
def test_the_block_check_replays_the_motion_the_writer_writes(monkeypatch, side):
    """Structural (PR #50 review): the body / gate check gets the block's
    motion exactly as the writer writes it - every planned move, and the
    park move and return-to-park lines the writer adds."""
    seen = []
    real = pp.facing_only_body_check
    monkeypatch.setattr(pp, "facing_only_body_check",
                        lambda pr, em, off=None: seen.append(list(em)) or real(pr, em, off))
    res, _tool = _run(side)
    assert res.status in OK
    written = GCodeWriter()
    written.write(res.plan_result)
    assert seen[-1] == written.emitted
    planned = [e.move for e in seen[-1] if e.planned]
    moves = res.plan_result.tool_moves      # all written but a move to where the tool is
    assert all(any(p is m for m in moves) for p in planned)
    assert [id(p) for p in planned] == [id(m) for k, m in enumerate(moves) if not (
        k and abs(m.x - moves[k - 1].x) < 1e-6 and abs(m.z - moves[k - 1].z) < 1e-6)]
    added = [e.comment for e in seen[-1] if not e.planned and e.move is not None]
    assert added[0] == "Move to park position" and any("Return to park" in c for c in added)
    # and the lines that move the controlled point, in order: G49, T M6, G43
    events = [(e.event, e.tool) for e in seen[-1] if e.move is None]
    assert events == [("G49", 0), ("tool", _tool.tool_number), ("G43", 0)]


@st.composite
def _rectangles(draw):
    side = draw(st.sampled_from(["od", "id"]))
    s = SIDES[side]
    q = draw(st.sampled_from(facing_orientations(MachiningMode(side))))
    feed = draw(st.sampled_from([FaceFeed.X, FaceFeed.Z]))
    edge = s["stock"] if side == "od" else s["pilot"]
    if side == "od":
        xs = draw(st.sampled_from([edge, round(draw(st.floats(0.82, 1.39)), 4)]))
        xe = draw(st.sampled_from([0.0, round(draw(st.floats(0.08, 0.7)), 4)]))
    else:
        xs = draw(st.sampled_from([edge, round(draw(st.floats(0.41, 0.78)), 4)]))
        xe = draw(st.sampled_from([s["stock"], round(draw(st.floats(0.9, 1.49)), 4)]))
    zs = round(draw(st.floats(0.006, 0.12)), 4)
    ze = round(draw(st.floats(-0.05, min(0.0, zs - 0.004))), 4)
    nose = draw(st.sampled_from([0.004, 0.008, 0.0157, 0.016, 0.031]))
    angles = draw(st.sampled_from([(95.0, 175.0), (60.0, 120.0), (72.5, 107.5), (5.0, 85.0)]))
    size = draw(st.sampled_from([("C", 0.5), ("custom", 0.0625), ("custom", 0.125), ("", 0.0)]))
    return dict(side=side, tool=_case_tool(side, q, nose, angles, size), feed=feed, xs=xs, xe=xe,
                zs=zs, ze=ze, allow=draw(st.sampled_from([0.0, 0.002, 0.010, 0.020])),
                doc=draw(st.sampled_from([0.02, 0.04, 0.06, 0.1])),
                approach_z=round(zs + draw(st.floats(0.02, 0.1)), 4))


GATE_KINDS = ("the rapid to", "the program's rapid", "Facing block: A feed (")


@pytest.mark.needs_rs274
@settings(max_examples=100, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much,
                                 HealthCheck.function_scoped_fixture])
@given(case=_rectangles())
@example(case=PARK_CASE)
def test_the_facing_only_check_and_the_program_rapid_gate_agree(monkeypatch, case):
    """For random facing-only rectangles: whatever the program rapid gate
    (check_rapids + operator_findings, the program as LinuxCNC runs it -
    the writer's park move and return to park included) refuses, the block
    refused first; and whatever the block refuses as a rapid or a leftover
    feed, the gate refuses too."""
    from validation.rapid_collision import check_rapids, operator_findings
    verdict = []
    real = pp.facing_only_body_check
    with monkeypatch.context() as m:
        # the block's own verdict, recorded; the plan kept so the gate can run
        m.setattr(pp, "facing_only_body_check",
                  lambda pr, em, off=None: verdict.extend(real(pr, em, off)) or [])
        try:
            res = _run_case(**case)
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


# --- tool-length offsets (PR #50 re-review) ---------------------------------
# Online, the gate runs the program with the active tool table: a G43 moves
# the controlled point by (old - new offset), so the first move after it
# starts somewhere else. The block judges the same start, from the same
# table (pipeline._machine_tool_offsets, cut_regions.apply_tool_length_offset).

def _online(tmp_path, rows):
    """An online MachineConfig (hal/machine_config.resolve, as Generate
    resolves it) on the repo INI with a tool table of `rows`: [(ToolDef,
    X radius, Z)] - each row with the tool's own D / I / J / Q, so the
    program's runtime tool check passes."""
    import re
    from types import SimpleNamespace
    import hal.machine_config as mc
    d = tmp_path / "live"
    d.mkdir(parents=True, exist_ok=True)
    text = re.sub(r"(?m)^TOOL_TABLE\s*=.*$", "TOOL_TABLE = live.tbl", open(mc.REPO_INI).read())
    (d / "lathe.ini").write_text(text)
    (d / "live.tbl").write_text("".join(
        f"T{t.tool_number} P{t.tool_number} X{x:+.6f} Z{z:+.6f} D{2 * t.nose_radius:.6f} "
        f"I{t.front_angle:.1f} J{t.back_angle:.1f} "
        f"Q{int(getattr(t.orientation, 'value', t.orientation))} ;\n" for t, x, z in rows))
    return mc.resolve(stat=SimpleNamespace(ini_filename=str(d / "lathe.ini")), env={})


def test_a_live_offset_that_crashes_the_first_rapid_is_refused_by_the_block(tmp_path):
    """The re-review repro, without rs274: the nominal OD facing-only block
    (SUCCESS offline) with a live T4 at X1.2 (radius) Z3.5. G43 at park X3 Z3
    puts the controlled point at X0.6 Z-0.5, inside the bar; the first rapid
    to the clearance runs from there. Refused, naming the offset."""
    tool = SIDES["od"]["tool"]
    case = dict(side="od", tool=tool, feed=FaceFeed.X, xs=1.4, xe=0.4, zs=0.05, ze=0.0,
                allow=0.010, doc=0.04, approach_z=0.1)
    assert _run_case(machine=None, **case).status in OK                       # offline: zero
    assert _run_case(machine=_online(tmp_path / "a", [(tool, 0.0, 0.0)]), **case).status in OK
    res = _run_case(machine=_online(tmp_path / "b", [(tool, 1.2, 3.5)]), **case)
    assert res.status == PipelineStatus.BLOCKED_BY_ERROR
    msg = _errors(res)
    assert "after G43, T4's tool-table offset (X+1.2000 on the radius, Z+3.5000)" in msg, msg
    assert "controlled point at X0.6000 Z-0.5000" in msg, msg


def test_an_unusable_or_tool_less_live_table_refuses_the_block(tmp_path):
    """Fail closed, as the gate does: an online config that can't be read,
    or a live table without the block's tool."""
    from types import SimpleNamespace
    import hal.machine_config as mc
    tool = SIDES["od"]["tool"]
    case = dict(side="od", tool=tool, feed=FaceFeed.X, xs=1.4, xe=0.4, zs=0.05, ze=0.0,
                allow=0.010, doc=0.04, approach_z=0.1)
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")), env={})
    assert "can't be read" in _errors(_run_case(machine=broken, **case))
    other = dataclasses.replace(tool, tool_number=7)
    res = _run_case(machine=_online(tmp_path / "c", [(other, 0.0, 0.0)]), **case)
    assert "T4 is not in the active tool table" in _errors(res)


@st.composite
def _offset_cases(draw):
    case = draw(_rectangles())
    t = case["tool"]
    off = draw(st.one_of(st.just((0.0, 0.0)),
                         st.tuples(st.floats(-1.5, 1.5), st.floats(-3.5, 3.5))))
    other = dataclasses.replace(t, tool_number=t.tool_number + 10)
    rows = [(t, round(off[0], 4), round(off[1], 4)),
            (other, round(draw(st.floats(-1.0, 1.0)), 4), round(draw(st.floats(-1.0, 1.0)), 4))]
    return case, rows


def _program_gate(plan, machine):
    """The whole-program rapid gate exactly as Generate calls it online."""
    from validation.rapid_collision import (band_at_start, check_program_rapids,
                                            leftover_at_start, leftover_doc_dia,
                                            operator_findings, program_material)
    reports = check_program_rapids(
        GCodeWriter().write(plan), {plan.tool.tool_number: plan.tool}, program_material([plan]),
        ini_path=machine.ini_path, tool_table=machine.tool_table_path,
        leftover=leftover_at_start([plan]), band=band_at_start([plan]),
        doc_dia=leftover_doc_dia([plan]))
    return operator_findings(reports)[0]


@pytest.mark.needs_rs274
@settings(max_examples=50, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much,
                                 HealthCheck.function_scoped_fixture])
@given(drawn=_offset_cases())
@example(drawn=(dict(side="od", tool=SIDES["od"]["tool"], feed=FaceFeed.X, xs=1.4, xe=0.4,
                     zs=0.05, ze=0.0, allow=0.010, doc=0.04, approach_z=0.1),
                [(SIDES["od"]["tool"], 1.2, 3.5)]))
def test_the_block_and_the_gate_agree_with_live_tool_offsets(monkeypatch, tmp_path_factory, drawn):
    """Random facing-only rectangles with random live X / Z offsets (positive
    and negative, per tool) on the online gate's own table: the block refuses
    whatever the gate refuses, and every rapid / leftover refusal of the
    block is the gate's too."""
    case, rows = drawn
    machine = _online(tmp_path_factory.mktemp("live"), rows)
    verdict = []
    real = pp.facing_only_body_check
    with monkeypatch.context() as m:
        m.setattr(pp, "facing_only_body_check",
                  lambda pr, em, off=None: verdict.extend(real(pr, em, off)) or [])
        try:
            res = _run_case(machine=machine, **case)
        except ValueError:
            assume(False)
    assume(res.plan_result is not None)
    errors = _program_gate(res.plan_result, machine)
    said = " ".join(v.message for v in verdict)
    if errors:
        assert verdict, errors
    if any(k in said for k in GATE_KINDS + ("after G43",)):
        assert errors, said


@settings(max_examples=60, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much,
                                 HealthCheck.function_scoped_fixture])
@given(case=_rectangles(), z_up=st.floats(0.05, 3.0), x_park=st.floats(0.0, 3.0))
def test_an_od_facing_only_return_never_crosses_the_face_below_park_z(monkeypatch, case,
                                                                       z_up, x_park):
    """Invariant (owner ruling 2026-12-14): after an OD facing-only block's
    last planned move, the writer's return to park changes X only at park Z
    (park Z above the clearance). Planned with the body check off, so every
    rectangle's program is looked at, refused or not."""
    assume(case["side"] == "od")
    z_park, x_park = round(case["approach_z"] + z_up, 4), round(x_park, 4)
    monkeypatch.setattr(pp, "facing_only_body_check", lambda pr, em, off=None: [])
    try:
        res = _run_case(**case)
    except ValueError:
        assume(False)
    assume(res.plan_result is not None)
    plan = res.plan_result
    plan = dataclasses.replace(plan, stock=dataclasses.replace(plan.stock, x_park=x_park,
                                                               z_park=z_park))
    w = GCodeWriter()
    w.write(plan)
    back = _return_to_park(w)
    last = max(i for i, e in enumerate(w.emitted) if e.planned)
    pos = (w.emitted[last].move.x, w.emitted[last].move.z)
    for e in back:
        if abs(e.move.x - pos[0]) > 1e-9:
            assert abs(e.move.z - z_park) < 1e-9 and abs(pos[1] - z_park) < 1e-9, (pos, e)
        pos = (e.move.x, e.move.z)
    assert pos == (x_park, z_park)


def test_a_park_position_whose_first_rapid_enters_the_bar_is_a_settings_error():
    """Park X 0 / Park Z .06 on the review case: in front of the face but
    inside the bar's diameter, so the first rapid from park runs the insert
    into the bar. A settings refusal in plain words - never "engine fault" -
    naming the park position, the rapid, the material and fixes that work."""
    res = _run_case(**PARK_CASE, park=(0.0, 0.06))
    assert res.status == PipelineStatus.BLOCKED_BY_ERROR
    err = next(v for v in res.validations if v.severity.value == "error")
    text = err.message + " " + err.recommendation
    assert "engine fault" not in text and err.category == "settings"
    assert "park position (Park X \u00d80.0000, Park Z +0.0600)" in err.message
    assert "inside the bar's diameter" in err.message and "settings problem" in err.message
    assert "the first rapid, from park to X1.3000 Z0.0490" in err.message and "into the bar near" in err.message
    import re
    z_need = float(re.search(r"Park Z to at least (\d+\.\d+)", err.recommendation).group(1))
    x_need = float(re.search(r"Park X outside the bar, \u00d8(\d+\.\d+) or more", err.recommendation).group(1))
    assert x_need > 1.4 and z_need > 0.06
    # each fix it names works
    assert _run_case(**PARK_CASE, park=(0.0, z_need)).status in OK
    assert _run_case(**PARK_CASE, park=(x_need, 0.06)).status in OK
