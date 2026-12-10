"""The cleanup pass reaches the profile's first point wherever X start is
(issue #24, F20).

With an OD X start outside the contour start (no facing there), the cleanup
used to run from X start straight to the contour's SECOND point: a face chamfer
was cut as a shallower bevel (the finish pass took the rest), and with no
finish allowance the pass was a cone (PR #21 refused those). It now feeds
inward along the face level to the first point; comp treats that leg as air
and enters at the contour start straight down: the wall line, or onto a face
chamfer's start (owner 2026-12-10, tests/integration/test_chamfer_drop_entry.py).

Invariant, for any X start inside / at / outside the first point: the contour
pass ahead of the finish (the cleanup; with no allowance the finish pass itself,
issue #31) passes through the contour start and from there IS the contour the
faced case (X start inside the first point) cuts. Under LinuxCNC's rs274 (CI):
the program runs to the end, no rapid runs into material, the cut-region check
finds no gouge and nothing left to remove.
"""
import shutil

import pytest

from models.moves import PassType
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute

# A right-hand OD turning tool as the lathe's table has T4: LinuxCNC Q2, edge
# angles I95 J175 (the rs274 checks sweep the insert outline from them).
OD_TOOL = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                  ToolType.TURNING, front_angle=95.0, back_angle=175.0)
OK = (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS)
STOCK = 1.4

SHAPES = {
    # (segments, first point X as drawn)
    "straight": ([{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}], 1.2),
    "chamfer": ([{"type": "line", "x": 1.1, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.05},
                 {"type": "line", "x": 1.2, "z": -0.6}], 1.1),
    "arc": ([{"type": "line", "x": 1.0, "z": 0.0},
             {"type": "arc", "x": 1.2, "z": -0.1, "radius": 0.1},
             {"type": "line", "x": 1.2, "z": -0.6}], 1.0),
}
X_STARTS = ("inside", "at", "outside")
ALLOWANCES = (0.0, 0.002, 0.010)
STRATEGIES = ("staircase", "offset_contour")

# X start exactly AT an arc's start with no allowance used to be refused: the
# cleanup's first move was the arc and the transition approached the arc's END.
# Since issue #31 the finish planner cuts that contour and leads to the first
# point, so it posts (no xfail any more).


def _x_start(shape, where):
    first = SHAPES[shape][1]
    return {"inside": 0.8, "at": first, "outside": STOCK}[where]


def _generate(shape, where, allow, strategy, z_start=0.05):
    segs, _ = SHAPES[shape]
    profile, stock, roughing, finishing = build_from_fields(
        segments=segs, stock_dia=STOCK, x_start=_x_start(shape, where), z_start=z_start,
        z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006,
        strategy=strategy, fin_allowance=allow, peck_enabled=False, peck_length=None,
        spindle_rpm=800, finish_passes=1, finish_doc_dia=max(allow, 0.002),
        finish_feed=0.003, tool_def=OD_TOOL)
    return execute(profile, stock, OD_TOOL, roughing, finishing)


def _cases():
    for shape in SHAPES:
        for where in X_STARTS:
            for allow in ALLOWANCES:
                for strategy in STRATEGIES:
                    yield pytest.param(shape, where, allow, strategy,
                                       id=f"{shape}-{where}-{allow}-{strategy}")


def _path(cleanup):
    return [(cleanup.x_level, cleanup.z_start)] + [(m.x, m.z) for m in cleanup.moves]


def _contour_pass(plan, allow):
    """The pass that cuts the contour ahead of (or, at allowance 0, as) the
    finished surface: the cleanup, or with no allowance the finish pass."""
    if allow == 0.0:
        assert plan.cleanup_passes == []           # issue #31: no cleanup at allowance 0
        (finish,) = plan.finish_passes
        return finish
    (cleanup,) = plan.cleanup_passes
    return cleanup


def _faced_contour(shape, allow, strategy):
    """(contour start, contour moves) of the faced case: X start inside the
    first point, where the pass's lead runs outward along the face to it."""
    res = _generate(shape, "inside", allow, strategy)
    assert res.status in OK, [v.message for v in res.validations]
    cleanup = _contour_pass(res.plan_result, allow)
    lead = cleanup.moves[0]
    return (lead.x, lead.z), [(m.move_type, m.x, m.z) for m in cleanup.moves[1:]]


@pytest.mark.parametrize("shape,where,allow,strategy", list(_cases()))
def test_cleanup_passes_through_the_contour_start(shape, where, allow, strategy):
    start, contour = _faced_contour(shape, allow, strategy)
    # with no allowance the contour start IS the profile's first point
    if allow == 0.0:
        assert start == pytest.approx((SHAPES[shape][1], 0.0), abs=1e-9)
    else:
        assert start[1] == pytest.approx(allow / 2.0, abs=1e-9)      # the face level

    res = _generate(shape, where, allow, strategy)
    assert res.status in OK, [v.message for v in res.validations]
    cleanup = _contour_pass(res.plan_result, allow)
    if allow == 0.0:
        # the finish planner's pass, with the roughing tool's feed (issue #31)
        assert cleanup.pass_type == PassType.FINISH
        assert {m.feed for m in cleanup.moves} == {0.006}
        assert res.plan_result.finish_tool is None
    path = _path(cleanup)
    hits = [i for i, (x, z) in enumerate(path)
            if abs(x - start[0]) < 1e-9 and abs(z - start[1]) < 1e-9]
    assert hits, f"cleanup never reaches the contour start {start}: {path}"
    # the LAST time the path is at the start (a zero-length lead repeats it)
    after = cleanup.moves[hits[-1]:]         # path[i] is the end of moves[i-1]
    assert [(m.move_type, m.x, m.z) for m in after] == [
        (t, pytest.approx(x, abs=1e-9), pytest.approx(z, abs=1e-9)) for t, x, z in contour]
    # every leg before the contour start runs along the face level
    assert all(abs(z - start[1]) < 1e-9 for _, z in path[:hits[-1] + 1])


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("shape", list(SHAPES))
def test_faced_programs_are_untouched_by_the_inward_leg(shape, strategy):
    """X start inside the first point: the cleanup leads OUTWARD to the contour
    start (the branch issue #24 leaves alone), never inward."""
    res = _generate(shape, "inside", 0.002, strategy)
    cleanup = _contour_pass(res.plan_result, 0.002)
    path = _path(cleanup)
    assert path[1][0] > path[0][0]


needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None,
                                 reason="LinuxCNC rs274 not installed")


@needs_rs274
@pytest.mark.parametrize("shape,where,allow,strategy", list(_cases()))
def test_cleanup_first_point_runs_clean_in_linuxcnc(shape, where, allow, strategy):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res = _generate(shape, where, allow, strategy)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [OD_TOOL])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
