"""A one-pass program is a valid input (owner 2026-11-19).

The engine's normal program is rough -> cleanup -> finish, with the finish
allowance as the band between roughing and the final surface. The operator may
not want to rough and then finish - the owner's case was a bore opening .193 to
.194, .001" on the diameter, one cut - so both ends of the allowance range have
to produce exactly ONE surface-making pass:

  allowance 0                 the finish pass makes the surface with the
                              roughing tool at the roughing feed (issue #31).
                              No cleanup pass.
  allowance >= whole removal  the finish pass makes it alone, at the finish
                              feed. No roughing, no cleanup.

Before this, allowance 0 emitted the finished diameter twice over (three times
on an OD: roughing, cleanup AND finish), an OD was BLOCKED_BY_ERROR by a gouge
flagged on the approach to that duplicate, and an allowance covering the whole
removal crashed with a RuntimeError out of the empty material-to-rough zone.
"""

import pytest

from models.moves import MoveType, PassType
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from models.validation import PipelineStatus, Severity
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute

ID_TOOL = ToolDef(1, 0.008, 55.0, 0.10, ToolOrientation.ID_FRONT_RIGHT,
                  ToolDirection.RIGHT, ToolType.BORING)
OD_TOOL = ToolDef(1, 0.0156, 80.0, 0.5, ToolOrientation.OD_FRONT_RIGHT,
                  ToolDirection.RIGHT, ToolType.TURNING)

OK = (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS)


def _plan(*, mode, x_profile, x_start, allow, depth=-0.400, doc=0.020,
          stock_dia=None, strategy="staircase", passes=1, tool=None, finish_tool=None,
          od_x_start=0.0):
    """Execute a straight OD turn / ID bore at one finish allowance.

    ``x_start`` is the diameter the cut starts from: the pilot on an ID, the
    stock on an OD. On an OD the stock IS that diameter, so the removal is
    x_start -> x_profile; leaving stock larger would put material outside the
    cut and no allowance could ever cover the whole removal. The OD's X start
    FIELD is ``od_x_start`` (default 0) with Z start 0: the face is already
    finished, so nothing is faced. (An X start outside the contour start posts
    too since issue #24: test_zero_allowance_x_start_outside_the_contour_now_posts.)
    """
    tool = tool or (ID_TOOL if mode == "id" else OD_TOOL)
    if stock_dia is None:
        stock_dia = x_start if mode == "od" else 1.5
    profile, stock, roughing, finishing = build_from_fields(
        segments=[{"type": "line", "x": x_profile, "z": 0.0},
                  {"type": "line", "x": x_profile, "z": depth}],
        stock_dia=stock_dia, x_start=(od_x_start if mode == "od" else x_start),
        z_start=(0.0 if mode == "od" else 0.05), z_end=depth,
        mode=mode, pilot_hole_dia=(x_start if mode == "id" else 0.0),
        doc_dia=doc, feed=0.006, strategy=strategy, fin_allowance=allow,
        peck_enabled=False, peck_length=None, spindle_rpm=800,
        finish_passes=passes, finish_doc_dia=0.002, finish_feed=0.003,
        tool_def=tool)
    return execute(profile, stock, tool, roughing, finishing, finish_tool=finish_tool), tool


def _surface_passes(plan, x_profile):
    """Every planned pass whose cut lies on the finished profile line."""
    return [p for p in (list(plan.roughing_passes) + list(plan.cleanup_passes)
                        + list(plan.finish_passes))
            if any(abs(m.x - x_profile) < 1e-6 for m in p.moves)]


# --------------------------------------------------------------------------
# allowance 0 -> the contour pass makes the surface, and nothing repeats it
# --------------------------------------------------------------------------

@pytest.mark.parametrize("mode,x_profile,x_start", [
    ("id", 0.600, 0.500),
    ("od", 0.900, 1.000),
])
@pytest.mark.parametrize("strategy", ["staircase", "offset_contour"])
def test_zero_allowance_cuts_the_profile_exactly_once(mode, x_profile, x_start, strategy):
    result, _ = _plan(mode=mode, x_profile=x_profile, x_start=x_start,
                      allow=0.0, strategy=strategy)
    assert result.status in OK, [v.message for v in result.validations]
    plan = result.plan_result

    # Exactly one pass lands on the finished profile. An OD at DOC .020 used to
    # put a roughing level there as well (1.000 - 5 x .020 = .900 exactly), so
    # the finished diameter was cut twice before the finish pass cut it again.
    on_profile = _surface_passes(plan, x_profile)
    assert len(on_profile) == 1, (
        f"{len(on_profile)} passes cut Ø{x_profile}: "
        + str([(p.pass_type.value, p.x_level) for p in on_profile]))

    # The finish planner owns the finished surface (issue #31): no cleanup.
    assert plan.cleanup_passes == []
    assert len(plan.finish_passes) == 1
    assert on_profile[0].pass_type == PassType.FINISH
    # The program must still cut something.
    assert plan.tool_moves


@pytest.mark.parametrize("strategy", ["staircase", "offset_contour"])
def test_zero_allowance_still_reaches_final_size(strategy):
    """Dropping the finish pass must not leave the bore undersize.

    The finish pass is what lands on the part line - roughing stops a DOC
    short of it on an ID and plans no passes at all under offset-contour.
    """
    result, _ = _plan(mode="id", x_profile=0.600, x_start=0.500, allow=0.0,
                      strategy=strategy)
    plan = result.plan_result
    deepest = max(m.x for p in (list(plan.roughing_passes) + list(plan.finish_passes))
                  for m in p.moves)
    assert deepest == pytest.approx(0.600, abs=1e-6)


def test_zero_allowance_warns_which_feed_cuts_the_surface():
    """The operator has to know the surface comes off at the ROUGHING feed."""
    result, _ = _plan(mode="id", x_profile=0.600, x_start=0.500, allow=0.0)
    notes = [v for v in result.validations
             if v.severity == Severity.WARNING and "Finish allowance 0" in v.message]
    assert len(notes) == 1
    assert "roughing tool at the roughing feed" in notes[0].message
    # the finish panel's settings are named as unused (issue #31)
    assert "passes, spring pass, feed and speed are not used" in notes[0].message


def test_zero_allowance_ignores_the_finish_panel():
    """Allowance 0: the finish panel's tool, feed and spring pass are not used
    (issue #31): one finish-type pass, roughing tool, roughing feed, no change."""
    from models.params import FinishingParams
    profile, stock, roughing, finishing = build_from_fields(
        segments=[{"type": "line", "x": 0.600, "z": 0.0}, {"type": "line", "x": 0.600, "z": -0.4}],
        stock_dia=1.5, x_start=0.5, z_start=0.05, z_end=-0.4, mode="id", pilot_hole_dia=0.5,
        doc_dia=0.02, feed=0.006, strategy="staircase", fin_allowance=0.0, peck_enabled=False,
        peck_length=None, spindle_rpm=800, finish_passes=1, finish_doc_dia=0.002,
        finish_feed=0.003, finish_spring_pass=True, tool_def=ID_ROUGH)
    assert finishing.spring_pass
    result = execute(profile, stock, ID_ROUGH, roughing, finishing, finish_tool=ID_FINISH)
    assert result.status in OK, [v.message for v in result.validations]
    plan = result.plan_result
    (fin,) = plan.finish_passes
    assert not fin.is_spring_pass
    assert {m.feed for m in fin.moves} == {0.006}
    assert plan.finish_tool is None
    code = GCodeWriter().write(plan)
    assert _loaded_tools(code) == [ID_ROUGH.tool_number]
    assert "S800" in code and "F0.0030" not in code


def test_zero_allowance_od_is_not_blocked_by_a_gouge():
    """The duplicate roughing level's approach was flagged as a gouge."""
    result, _ = _plan(mode="od", x_profile=0.900, x_start=1.000, allow=0.0)
    gouges = [v.message for v in result.validations
              if v.severity == Severity.ERROR and "GOUGE" in v.message]
    assert gouges == []
    assert result.status in OK


# --------------------------------------------------------------------------
# allowance == the whole removal -> the finish pass alone
# --------------------------------------------------------------------------

@pytest.mark.parametrize("mode,x_profile,x_start,allow", [
    ("id", 0.600, 0.500, 0.100),   # exactly the removal
    ("id", 0.600, 0.500, 0.250),   # more than the removal
    ("od", 0.900, 1.000, 0.100),
])
def test_allowance_covering_the_removal_plans_finish_only(mode, x_profile, x_start, allow):
    """Used to raise RuntimeError from the empty material-to-rough zone."""
    result, _ = _plan(mode=mode, x_profile=x_profile, x_start=x_start, allow=allow)
    assert result.status in OK, [v.message for v in result.validations]
    plan = result.plan_result
    assert plan.roughing_passes == []
    assert plan.cleanup_passes == []
    assert len(plan.finish_passes) == 1
    assert [m.x for m in plan.finish_passes[0].moves] == pytest.approx(
        [x_profile] * len(plan.finish_passes[0].moves))


def test_finish_only_warns_that_nothing_is_roughed():
    result, _ = _plan(mode="id", x_profile=0.600, x_start=0.500, allow=0.100)
    notes = [v for v in result.validations
             if v.severity == Severity.WARNING and "One-pass" in v.message]
    assert len(notes) == 1
    assert "nothing to rough" in notes[0].message
    assert "finish feed" in notes[0].message


# --------------------------------------------------------------------------
# the owner's actual job: a .194 bore opened .001 on the diameter
# --------------------------------------------------------------------------

@pytest.mark.parametrize("allow", [
    0.0,       # one finish-type pass, roughing tool and feed (issue #31)
    0.001,     # one finish pass, finish feed
])
def test_owner_194_bore_one_pass(allow):
    """.193 pilot -> .194 bore, .001 on the diameter, one cut.

    At a .008 nose this also used to abort in cutter-comp planning: the pass
    led .0005 out and .001 down across the bore mouth, and comp needs .0019
    before the corner at the wall. That lead is air and shorter than the nose
    radius, so the pass now enters straight down the wall line.
    """
    result, tool = _plan(mode="id", x_profile=0.194, x_start=0.193,
                         allow=allow, doc=0.020)
    assert result.status in OK, [v.message for v in result.validations]
    plan = result.plan_result

    assert len(plan.finish_passes) == 1
    assert plan.cleanup_passes == []
    assert plan.roughing_passes == []

    cut = plan.finish_passes[0]
    assert [m.x for m in cut.moves] == pytest.approx([0.194] * len(cut.moves))
    assert min(m.z for m in cut.moves) == pytest.approx(-0.400)

    # It has to post, and cut the bore once.
    code = GCodeWriter().write(plan)
    assert "X0.1940" in code
    assert code.count("; === FINISH PASS") == 1
    assert "; === CLEANUP PASS" not in code


def test_owner_194_bore_feed_matches_the_surviving_pass():
    """Roughing feed when the allowance is 0, finish feed when it is the removal."""
    rough_only, _ = _plan(mode="id", x_profile=0.194, x_start=0.193, allow=0.0)
    finish_only, _ = _plan(mode="id", x_profile=0.194, x_start=0.193, allow=0.001)

    feeds = {}
    for name, result in (("rough", rough_only), ("finish", finish_only)):
        plan = result.plan_result
        only = (list(plan.cleanup_passes) + list(plan.finish_passes))[0]
        feeds[name] = {m.feed for m in only.moves if m.move_type == MoveType.FEED}

    assert feeds["rough"] == {0.006}
    assert feeds["finish"] == {0.003}


# --------------------------------------------------------------------------
# refusals and the unchanged multi-pass path
# --------------------------------------------------------------------------

def test_zero_allowance_refuses_multiple_finish_passes():
    """Several finish passes need an allowance to divide between them."""
    with pytest.raises(ValueError, match="finish allowance is zero"):
        _plan(mode="id", x_profile=0.600, x_start=0.500, allow=0.0, passes=3)


def test_removing_nothing_at_all_is_an_error_not_a_crash():
    """Stock already at the profile and no allowance: nothing to cut."""
    result, _ = _plan(mode="id", x_profile=0.194, x_start=0.194, allow=0.0)
    assert result.status == PipelineStatus.BLOCKED_BY_ERROR
    assert result.plan_result is None
    errors = [v.message for v in result.validations if v.severity == Severity.ERROR]
    assert any("removes no material" in m for m in errors), errors


@pytest.mark.parametrize("mode,x_profile,x_start", [
    ("id", 0.600, 0.500),
    ("od", 0.900, 1.000),
])
def test_ordinary_allowance_still_roughs_then_finishes(mode, x_profile, x_start):
    """Regression guard: a normal allowance keeps all three stages."""
    result, _ = _plan(mode=mode, x_profile=x_profile, x_start=x_start, allow=0.010)
    assert result.status in OK, [v.message for v in result.validations]
    plan = result.plan_result
    assert plan.roughing_passes
    assert len(plan.cleanup_passes) == 1
    assert len(plan.finish_passes) == 1
    # Only the finish pass is on the profile; cleanup stands off by the allowance.
    assert [p.pass_type for p in _surface_passes(plan, x_profile)] == [PassType.FINISH]
    assert not any(v.severity == Severity.WARNING and "One-pass" in v.message
                   for v in result.validations)


# --------------------------------------------------------------------------
# Invariants with a separate finish tool (issue #14, kiro/f2-one-pass)
#
# Whatever the geometry: a one-pass program has exactly one pass that cuts the
# finished profile, it runs with the tool and feed the form asks for, it ends on
# the finished contour, and the program loads only tools that cut.
# --------------------------------------------------------------------------

import re  # noqa: E402

# Tools as the lathe's table has them (tests/fixtures/tool.tbl T1 / T4): edge
# angles I95 J175, and LinuxCNC Q3 (boring bar, corner +X-Z of the nose centre)
# and Q2 (RH OD turning, -X-Z). The enum member names are legacy; only the Q
# value matters (models/tool.py). The rs274 checks below sweep the real insert
# outline, which they can only do for a tool with edge angles.
_Q3, _Q2 = ToolOrientation(3), ToolOrientation(2)
ID_ROUGH = ToolDef(1, 0.008, 80.0, 0.10, _Q3, ToolDirection.RIGHT, ToolType.BORING,
                   front_angle=95.0, back_angle=175.0)
ID_FINISH = ToolDef(5, 0.004, 55.0, 0.10, _Q3, ToolDirection.RIGHT, ToolType.BORING,
                    front_angle=95.0, back_angle=175.0)
OD_ROUGH = ToolDef(4, 0.016, 80.0, 0.5, _Q2, ToolDirection.RIGHT, ToolType.TURNING,
                   front_angle=95.0, back_angle=175.0)
OD_FINISH = ToolDef(6, 0.008, 55.0, 0.5, _Q2, ToolDirection.RIGHT, ToolType.TURNING,
                    front_angle=95.0, back_angle=175.0)

# (mode, x_profile, x_start): the owner's .193 -> .194 bore, a deeper bore, an OD
ONE_PASS_CASES = [("id", 0.194, 0.193), ("id", 0.600, 0.500), ("od", 0.900, 1.000)]
FORMS = ["allowance_0", "allowance_is_removal"]


def _one_pass(mode, x_profile, x_start, form, strategy="staircase"):
    removal = abs(x_profile - x_start)
    allow = 0.0 if form == "allowance_0" else removal
    rough, finish = (ID_ROUGH, ID_FINISH) if mode == "id" else (OD_ROUGH, OD_FINISH)
    # OD X start field: 0 for allowance 0 (an X start outside the contour start
    # is refused there), the stock for the finish-only form. With X start 0 the
    # face planner adds face passes at the raised Z start, in air, with the
    # roughing tool, so the finish-only form would not be one tool any more
    # (pre-existing face-planner behaviour, outside this item).
    od_x_start = 0.0 if form == "allowance_0" else x_start
    result, _ = _plan(mode=mode, x_profile=x_profile, x_start=x_start, allow=allow,
                      strategy=strategy, tool=rough, finish_tool=finish,
                      od_x_start=od_x_start)
    assert result.status in OK, [v.message for v in result.validations]
    return result, rough, finish


def _loaded_tools(code):
    return [int(t) for t in re.findall(r"^N\d+\s+T(\d+)\s+M0?6\b", code, flags=re.M)]


@pytest.mark.parametrize("strategy", ["staircase", "offset_contour"])
@pytest.mark.parametrize("mode,x_profile,x_start", ONE_PASS_CASES)
@pytest.mark.parametrize("form", FORMS)
def test_one_pass_invariants(mode, x_profile, x_start, form, strategy):
    result, rough, finish = _one_pass(mode, x_profile, x_start, form, strategy)
    plan = result.plan_result

    # exactly one pass lands on the finished profile
    on_profile = _surface_passes(plan, x_profile)
    assert len(on_profile) == 1, [(p.pass_type.value, p.x_level) for p in on_profile]
    surface = on_profile[0]

    # ... it is the pass the form asks for, with that form's feed
    if form == "allowance_0":
        assert surface.pass_type == PassType.FINISH and plan.cleanup_passes == []
        want_tool, want_feed = rough, 0.006
    else:
        assert surface.pass_type == PassType.FINISH
        assert plan.roughing_passes == [] and plan.cleanup_passes == []
        assert plan.face_passes == []
        want_tool, want_feed = finish, 0.003
    feeds = {m.feed for m in surface.moves if m.move_type == MoveType.FEED}
    assert feeds == {want_feed}

    # ... its tip path (from where the pass starts, not only the move end points)
    # reaches the contour's start point and from there IS the finished contour:
    # straight down the profile diameter to full depth. Checking end points only
    # missed an OD pass that ran from X start straight to the far end - a cone.
    path = [(surface.x_level, surface.z_start)] + [(m.x, m.z) for m in surface.moves]
    starts = [i for i, (x, z) in enumerate(path)
              if abs(x - x_profile) < 1e-6 and abs(z) < 1e-6]
    assert starts, f"the pass never reaches the contour start X{x_profile} Z0: {path}"
    on_contour = path[starts[0]:]
    assert [x for x, _ in on_contour] == pytest.approx([x_profile] * len(on_contour)), path
    assert [z for _, z in on_contour] == sorted((z for _, z in on_contour), reverse=True)
    assert on_contour[-1][1] == pytest.approx(-0.400)

    # nothing in the program cuts beyond the finished profile (behind the face;
    # face passes run across Z0 and above it by design)
    every = [m for p in (list(plan.face_passes) + list(plan.roughing_passes)
                         + list(plan.cleanup_passes) + list(plan.finish_passes))
             for m in p.moves if m.move_type != MoveType.RAPID and m.z < -1e-9]
    if mode == "id":
        assert max(m.x for m in every) <= x_profile + 1e-9
    else:
        assert min(m.x for m in every) >= x_profile - 1e-9

    # the program loads exactly one tool: the one that cuts
    code = GCodeWriter().write(plan)
    assert _loaded_tools(code) == [want_tool.tool_number], code
    assert code.count("; === FINISH PASS") == 1
    assert code.count("; === CLEANUP PASS") == 0


CHAMFER_OD = [{"type": "line", "x": 1.1, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.05},
              {"type": "line", "x": 1.2, "z": -0.6}]


def _chamfer_od(allow):
    """OD with a .05 chamfer at the face, X start at the stock (no facing)."""
    profile, stock, roughing, finishing = build_from_fields(
        segments=CHAMFER_OD, stock_dia=1.4, x_start=1.4, z_start=0.05, z_end=-0.6,
        mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=800,
        finish_passes=1, finish_doc_dia=max(allow, 0.002), finish_feed=0.003,
        tool_def=OD_ROUGH)
    return execute(profile, stock, OD_ROUGH, roughing, finishing, finish_tool=OD_FINISH)


def _refusals(result):
    return [v for v in result.validations if v.severity == Severity.ERROR
            and "does not run through the profile's first point" in v.message]


@pytest.mark.parametrize("case", ["straight", "chamfer"])
def test_zero_allowance_x_start_outside_the_contour_now_posts(case):
    """Allowance 0 with an OD X start outside the contour start (no facing).
    The cleanup used to drop the contour's first point and run from X start
    straight to the next one (a cone, issue #14), so PR #21 refused these. Since
    issue #31 the finish pass cuts the final contour and always leads to the
    first point, so the safety net (pipeline._contour_start_missed) has nothing
    to refuse."""
    if case == "straight":
        result, _ = _plan(mode="od", x_profile=0.900, x_start=1.000, allow=0.0,
                          od_x_start=1.000, tool=OD_ROUGH)
        start = (0.900, 0.0)
    else:
        result = _chamfer_od(0.0)
        start = (1.100, 0.0)
    assert result.status in OK, [v.message for v in result.validations]
    assert not _refusals(result)
    assert result.plan_result.cleanup_passes == []
    (finish,) = result.plan_result.finish_passes
    path = [(finish.x_level, finish.z_start)] + [(m.x, m.z) for m in finish.moves]
    assert any(abs(x - start[0]) < 1e-9 and abs(z - start[1]) < 1e-9 for x, z in path), path


@pytest.mark.parametrize("od_x_start,refused", [
    (0.90099, True),    # review of PR #21: X0.9010 Z0 -> X0.9000 Z-.4, a taper
    (0.90004, True),    # inch X0.9000, but metric X22.861 vs X22.860: shows in metric
    (0.90001, False),   # prints X0.9000 / X22.860 in both units: the same program
])
def test_contour_start_safety_net_judges_as_printed(od_x_start, refused):
    """The safety net itself, on the allowance-0 finish pass with its lead to
    the first point taken out (what the cleanup produced before issue #24): a
    start mismatch that would show in the program, in either unit, is refused."""
    from dataclasses import replace
    from pipeline.pipeline import _contour_start_missed
    result, _ = _plan(mode="od", x_profile=0.900, x_start=od_x_start, allow=0.0,
                      od_x_start=od_x_start, tool=OD_ROUGH)
    pr = result.plan_result
    (finish,) = pr.finish_passes
    # a pass starting at (X start, Z0) that skips the first point
    legless = replace(finish, z_start=0.0, moves=[m for m in finish.moves if m.z < -1e-9])
    assert _contour_start_missed([finish], pr.profile, pr.stock) is None
    refusal = _contour_start_missed([legless], pr.profile, pr.stock)
    assert (refusal is not None) == refused
    if refused:
        assert "engine fault" in refusal.recommendation
        assert "X start" in refusal.recommendation and "finish allowance" in refusal.recommendation


@pytest.mark.parametrize("stock_dia,od_x_start", [
    (0.90099, 0.90099),   # review of PR #21 (refused there; posts since issue #24)
    (0.90004, 0.90004),   # inch X0.9000, metric X22.861 vs X22.860
    (0.90001, 0.90001),   # prints X0.9000 / X22.860 in both units
    (1.00000, 0.90000),   # X start exactly on the contour start (stock 1.0 roughed)
])
def test_zero_allowance_surface_pass_is_the_profile_as_printed(stock_dia, od_x_start):
    """Whatever the X start near the profile, the surface pass cuts only at the
    profile's printed diameter, in both units: no taper."""
    result, _ = _plan(mode="od", x_profile=0.900, x_start=stock_dia, allow=0.0,
                      od_x_start=od_x_start, tool=OD_ROUGH)
    assert result.status in OK, [v.message for v in result.validations]
    assert not _refusals(result)
    for unit in ("inch", "metric"):
        code = GCodeWriter().write(result.plan_result, unit_mode=unit)
        contour = code.split("; === FINISH PASS", 1)[1].split(" G40", 1)[0]
        comp_on = contour.split(" G42", 1)[1]
        cut = [l.split(";")[0].split()[1:] for l in comp_on.splitlines()
               if re.match(r"N\d+ G0?1 X", l)]
        start_x = "X0.9000" if unit == "inch" else "X22.860"
        # every compensated move that reaches the face or below (the cut, not the
        # entry in air above Z0) is at the profile's printed diameter: no taper
        cutting = [w for w in cut if float(w[2][1:]) <= 0.0]
        assert cutting and {w[1] for w in cutting} == {start_x}, contour


def test_x_start_outside_the_contour_still_posts_as_a_finish_only_pass():
    """The same job with the allowance = the removal posts as a finish-only pass."""
    result, _ = _plan(mode="od", x_profile=0.900, x_start=1.000, allow=0.100,
                      od_x_start=1.000, tool=OD_ROUGH, finish_tool=OD_FINISH)
    assert result.status in OK, [v.message for v in result.validations]
    assert len(result.plan_result.finish_passes) == 1
    assert not _refusals(result)


def test_an_allowance_with_x_start_outside_is_not_refused():
    """The check is for the rough-only program alone: with an allowance the
    finish pass still makes the surface (unchanged behaviour)."""
    result = _chamfer_od(0.002)
    assert result.status in OK, [v.message for v in result.validations]
    assert not _refusals(result)


def test_two_tool_program_with_an_allowance_still_changes_tools():
    """Regression guard for the tool-load rule: an ordinary allowance roughs
    with the roughing tool and changes to the finish tool exactly once."""
    result, _ = _plan(mode="id", x_profile=0.600, x_start=0.500, allow=0.010,
                      tool=ID_ROUGH, finish_tool=ID_FINISH)
    code = GCodeWriter().write(result.plan_result)
    assert _loaded_tools(code) == [ID_ROUGH.tool_number, ID_FINISH.tool_number]


# --------------------------------------------------------------------------
# As LinuxCNC runs it (rs274; skipped where LinuxCNC is not installed, run by
# the lathe-twin CI): to the end, no rapid into material that is still there,
# no gouge, and nothing left that the program should remove.
# --------------------------------------------------------------------------


@pytest.mark.needs_rs274
@pytest.mark.parametrize("strategy", ["staircase", "offset_contour"])
@pytest.mark.parametrize("mode,x_profile,x_start", ONE_PASS_CASES)
@pytest.mark.parametrize("form", FORMS)
def test_one_pass_runs_to_the_end_in_linuxcnc(mode, x_profile, x_start, form, strategy):
    from validation.cut_regions import compute_sections, parse_canon, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    result, rough, finish = _one_pass(mode, x_profile, x_start, form, strategy)
    plan = result.plan_result
    code = GCodeWriter().write(plan)

    canon = run_rs274(code, [rough, finish])          # raises unless it reaches the end
    assert "PROGRAM_END" in canon
    want = rough if form == "allowance_0" else finish
    assert [int(t) for t in re.findall(r"SELECT_TOOL\((\d+)\)", canon)] == [want.tool_number]
    cut_tools = {mv.tool for mv in parse_canon(canon) if not mv.rapid}
    assert cut_tools == {want.tool_number}

    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors

    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    # the single surface pass is the finish section, in both forms (issue #31)
    assert not sections.finish.is_empty
    assert sections.cleanup.is_empty
    if form == "allowance_is_removal":
        assert sections.rough.is_empty


@pytest.mark.needs_rs274
def test_owner_194_bore_generates_clean_through_the_program_tab(tmp_path):
    """The .194 bore in the allowance .001 form, generated the way the operator
    does it (Program tab -> Generate, frozen fixture tool table, T1), with the
    whole-program rapid check and the cut-region check both passing."""
    import copy
    from PyQt5.QtWidgets import QApplication
    from tests.integration import test_multiblock_program as mb

    app = QApplication.instance() or QApplication([])
    stock = dict(mb.STOCK, pilot_hole_dia=0.193, x_start=0.193, diameter=1.0, z_end=-0.4)
    block = mb._profile(1, [{"type": "line", "x": 0.194, "z": 0.0, "radius": 0},
                            {"type": "line", "x": 0.194, "z": -0.4, "radius": 0}],
                        tool=1, stock=stock, mode="id")
    block["params"]["roughing"]["fin_allowance"] = 0.001

    from gui.program_tab import ProgramTab, ProgramState
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(mb._resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy([block])})
        tab.set_state(ProgramState.READY)
        tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", None) or ""
        errors = list(getattr(tab, "_program_errors", []))
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        app.processEvents()

    assert code, "Generate produced no program"
    assert errors == [], errors
    assert code.count("; === FINISH PASS") == 1
    assert "; === ROUGHING PASSES" not in code and "; === CLEANUP PASS" not in code
    run, canon = mb.rs274(code, tmp_path)
    assert "PROGRAM_END" in canon, (run.stdout + run.stderr)[-400:]
    assert mb.tool_changes(canon) == [1]


# --------------------------------------------------------------------------
# Allowance 0 through the Program tab's own Generate (PR #32 review): the
# finish panel's tool is not resolved, checked or required, a saved finish
# tool is ignored and the allowance-0 Generate note says so.
# --------------------------------------------------------------------------

ZERO_ALLOWANCE_FINISH_TOOLS = [
    98,   # stale: not in the tool table (used to fail: "Tool T98 (finishing) ... is not in the tool table")
    1,    # exists but the wrong type for an OD block (T1 is a boring bar, Q3)
]


def _generate_zero_allowance(finish_tool):
    """(code, errors, notes, status) of an allowance-0 OD block whose saved
    finish tool is ``finish_tool``, generated through the Program tab."""
    import copy
    from PyQt5.QtWidgets import QApplication
    from tests.integration import test_multiblock_program as mb

    app = QApplication.instance() or QApplication([])
    block = mb._profile(1, mb.OD_SEGS, tool=4, finish_tool=finish_tool)
    block["params"]["roughing"]["fin_allowance"] = 0.0
    block["params"]["finishing"]["spring_pass"] = True     # also ignored at allowance 0

    from gui.program_tab import ProgramTab, ProgramState
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(mb._resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy([block])})
        tab.set_state(ProgramState.READY)
        tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", None) or ""
        errors = list(getattr(tab, "_program_errors", []))
        notes = list(getattr(tab, "_generate_notes", []))
        status = tab._status_label.text()
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        app.processEvents()
    return code, errors, notes, status


@pytest.mark.parametrize("finish_tool", ZERO_ALLOWANCE_FINISH_TOOLS)
def test_zero_allowance_generate_ignores_a_saved_finish_tool(finish_tool):
    _code, errors, notes, status = _generate_zero_allowance(finish_tool)
    # nothing about the finish tool stops Generate
    assert f"T{finish_tool}" not in status, status
    assert not any(f"T{finish_tool} (finishing)" in e for e in errors), errors
    # one Generate note: the ignored finish settings and the ignored saved tool
    zero_notes = [n for n in notes if "Finish allowance 0" in n]
    assert len(zero_notes) == 1, notes
    assert "spring pass, feed and speed are not used" in zero_notes[0]
    assert f"(T{finish_tool}) is ignored; T4 cuts the final contour" in zero_notes[0]


@pytest.mark.needs_rs274
@pytest.mark.parametrize("finish_tool", ZERO_ALLOWANCE_FINISH_TOOLS)
def test_zero_allowance_program_posts_with_t4_and_runs_to_the_end(finish_tool, tmp_path):
    """The program from the test above is handed on with no error, loads only
    T4, and LinuxCNC runs it to the end (audit 2.2: without rs274 this half used
    to return early and pass)."""
    from tests.integration import test_multiblock_program as mb
    code, errors, _notes, _status = _generate_zero_allowance(finish_tool)
    assert code and errors == [], errors
    assert _loaded_tools(code) == [4]
    assert "; === CLEANUP PASS" not in code and code.count("; === FINISH PASS") == 1
    run, canon = mb.rs274(code, tmp_path)
    assert "PROGRAM_END" in canon, (run.stdout + run.stderr)[-400:]
    assert mb.tool_changes(canon) == [4]


# The preview's "tool can't follow this fillet" badge uses the tool that cuts
# the final contour, by Generate's rule (PR #32 review): the roughing tool at
# allowance 0, whatever the finish panel holds.

STEP_OD = [{"type": "line", "x": 0.6, "z": 0.0, "radius": 0},
           {"type": "line", "x": 0.6, "z": -0.3, "radius": 0},
           {"type": "line", "x": 1.0, "z": -0.3, "radius": 0},
           {"type": "line", "x": 1.0, "z": -0.6, "radius": 0}]
# a concave R.010 fillet at the step (X.6 Z-.3), smaller than T4's R.016 nose
STEP_BREAKS = [None, {"type": "fillet", "size": 0.0, "angle": 45.0, "radius": 0.010}, None]


@pytest.mark.parametrize("allow,finish_tool,warned", [
    (0.0, 98, True),      # review case: T4 R.016 cuts the final contour; stale T98 is ignored
    (0.0, 4, True),       # same tool in both panels
    (0.010, 98, False),   # with an allowance the finish tool cuts it; T98 is unknown: no badge
])
def test_fillet_preview_uses_the_final_contour_tool(allow, finish_tool, warned):
    import copy
    from PyQt5.QtWidgets import QApplication
    from tests.integration import test_multiblock_program as mb

    app = QApplication.instance() or QApplication([])
    block = mb._profile(1, STEP_OD, tool=4, finish_tool=finish_tool)
    block["params"]["roughing"]["fin_allowance"] = allow
    block["params"]["corner_breaks"] = STEP_BREAKS

    from gui.program_tab import ProgramTab
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(mb._resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy([block])})
        assert tab.get_corner_breaks()[1] is not None
        tab._refresh_cb_state()
        status, message = tab._segment_list._vertex_notes.get(1, ("ok", ""))
    finally:
        tab.close()
        tab.deleteLater()
        app.processEvents()

    if warned:
        assert status == "tool radius", (status, message)
        assert "concave R0.0100" in message and "(0.0160) of T4" in message, message
    else:
        assert status != "tool radius", (status, message)
