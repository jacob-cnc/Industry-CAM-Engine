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

A dome starts at the centre (issue #45): its contour pass reaches X0 and every
cleanup / finish pass is connected end to end (contour_breaks), checked without
rs274; under rs274 the 60 dome cases of the settings grid run to the end.
"""

import pytest

from models.moves import MoveType, PassType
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
        spindle_rpm=800, finish_passes=1,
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
    assert contour_breaks(res.plan_result) == []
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


def contour_breaks(plan):
    """Where a cleanup / finish pass is not connected end to end (issue #45):
    each arc must run on its own circle from where the move before it ended -
    the I/K centre as far from that point as from the arc's end (and its
    radius). Walked twice: the planner's moves from the pass start (x_level,
    z_start), and the comp plan the writer emits from its start
    (comp_contour.start), after the comp entry, which must end there. Exact to
    1e-6, far tighter than LinuxCNC's .0028, so an arc LinuxCNC would run as a
    slight spiral shows up too."""
    from validation.pre_output_validator import arc_radii
    out = []
    for p in list(plan.cleanup_passes) + list(plan.finish_passes):
        name = f"{p.pass_type.name} {p.pass_index}"
        c = p.comp_contour
        entry_end = (c.start if c.collinear or c.face_entry else (c.entry[0], c.start[1]))
        if max(abs(entry_end[0] - c.start[0]), abs(entry_end[1] - c.start[1])) > 1e-9:
            out.append(f"{name}: comp entry ends at {entry_end}, contour starts at {c.start}")
        for what, pos, moves in (("moves", (p.x_level, p.z_start), p.moves),
                                 ("comp plan", c.start, c.contour)):
            for j, m in enumerate(moves):
                if m.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
                    r1, r2 = arc_radii(pos, m)
                    if abs(r1 - r2) > 1e-6 or abs(r1 - abs(m.radius)) > 1e-6:
                        out.append(f"{name} {what} {j}: arc to ({m.x:.4f}, {m.z:.4f}) from "
                                   f"({pos[0]:.4f}, {pos[1]:.4f}): r1 {r1:.6f} r2 {r2:.6f} "
                                   f"R {abs(m.radius):.6f}")
                pos = (m.x, m.z)
    return out


# Issue #45: a dome's contour starts AT THE CENTRE (the offset arc is tangent
# to the face level at X0). The cleanup used to start its first arc at X start
# + allowance with I/K measured from X0: LinuxCNC refused it (radius to end of
# arc differs from radius to start) or, under its .0028 tolerance (X start 0,
# small allowance), cut a slight spiral. It now feeds inward along the face
# level to X0 and comp's centre entry takes it in, as on the finish pass.
DOME = [{"type": "line", "x": 0.0, "z": 0.0},
        {"type": "arc", "x": 1.0, "z": -0.5, "radius": 0.5},
        {"type": "line", "x": 1.0, "z": -0.6}]
DOME_X_STARTS = (0.0, 0.6, STOCK)          # at the centre, over the dome, at the stock


def _dome_z_start(x_start):
    """Stock in front of Z0 (Z start .05) when the face band reaches the dome
    (X start 0) or faces nothing (X start at the stock: the face is at Z0).
    "Over the dome" (X start .6) runs with the face already at Z0: with stock
    in front, that X start leaves the unfaced centre Ø0-Ø0.600 for roughing,
    which the owner rulings 2026-12-11 / 2026-12-14 (audit 1.6, PR #41) refuse
    before planning (validation/pre_planning_validator.
    validate_face_band_reaches_profile; test_dome_x_start_over_the_dome_with_stock_in_front)."""
    return 0.0 if 0.0 < x_start < STOCK else 0.05


def _generate_dome(x_start, allow, strategy, z_start=None):
    profile, stock, roughing, finishing = build_from_fields(
        segments=DOME, stock_dia=STOCK, x_start=x_start,
        z_start=_dome_z_start(x_start) if z_start is None else z_start,
        z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006,
        strategy=strategy, fin_allowance=allow, peck_enabled=False, peck_length=None,
        spindle_rpm=800, finish_passes=1, finish_feed=0.003, tool_def=OD_TOOL)
    return execute(profile, stock, OD_TOOL, roughing, finishing)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_dome_x_start_over_the_dome_with_stock_in_front(strategy):
    """X start .6 with stock in front of Z0 (Z start .05): the legacy face band
    is Ø0.600-Ø1.400, so roughing would cut the unfaced centre deeper than the
    DOC. Refused before planning, naming the Face limit X that works."""
    res = _generate_dome(0.6, 0.010, strategy, z_start=0.05)
    assert res.status == PipelineStatus.BLOCKED_BY_ERROR
    msgs = [v.message for v in res.validations if v.severity.value == "error"]
    assert any("Set Face limit X to 0.010 or less" in m for m in msgs), msgs


def _dome_cases():
    for x_start in DOME_X_STARTS:
        for allow in ALLOWANCES:
            for strategy in STRATEGIES:
                yield pytest.param(x_start, allow, strategy, id=f"dome-x{x_start}-{allow}-{strategy}")


@pytest.mark.parametrize("x_start,allow,strategy", list(_dome_cases()))
def test_dome_contour_pass_starts_at_the_centre(x_start, allow, strategy):
    res = _generate_dome(x_start, allow, strategy)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    assert contour_breaks(plan) == []
    cleanup = _contour_pass(plan, allow)
    start = (0.0, allow / 2.0)               # the dome's top, offset by the allowance
    path = _path(cleanup)
    hits = [i for i, (x, z) in enumerate(path)
            if abs(x - start[0]) < 1e-9 and abs(z - start[1]) < 1e-9]
    assert hits, f"contour pass never reaches the dome's centre {start}: {path}"
    # every leg before it runs along the face level, then the dome arc
    assert all(abs(z - start[1]) < 1e-9 for _, z in path[:hits[-1] + 1])
    assert cleanup.moves[hits[-1]].move_type == MoveType.ARC_CW
    # and the writer starts the contour there, entering across the centreline
    c = cleanup.comp_contour
    assert c.start == pytest.approx(start, abs=1e-9)
    assert c.entry[0] < 0.0 and c.face_entry


# PR #46 review: a shallow tangent arc at X0 (R.5 to X.04, .0004 below the
# face) whose cleanup edge leaves the face level by only .0004435 - less than
# the general .0005 tolerance. It needs the inward leg as much as a dome does
# (it was refused, not fixed, while that tolerance decided).
SHALLOW = [{"type": "line", "x": 0.0, "z": 0.0},
           {"type": "arc", "x": 0.04, "z": -0.000400160, "radius": 0.5},
           {"type": "line", "x": 1.0, "z": -0.5}, {"type": "line", "x": 1.0, "z": -0.8}]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_shallow_tangent_arc_at_the_centre_is_reached(strategy):
    profile, stock, roughing, finishing = build_from_fields(
        segments=SHALLOW, stock_dia=1.2, x_start=1.2, z_start=0.05, z_end=-0.8, mode="od",
        pilot_hole_dia=0.0, doc_dia=0.06, feed=0.008, strategy=strategy, fin_allowance=0.005,
        peck_enabled=False, peck_length=None, spindle_rpm=1000.0, finish_passes=1,
        finish_feed=0.003, tool_def=OD_TOOL)
    res = execute(profile, stock, OD_TOOL, roughing, finishing)
    assert res.status in OK, [v.message for v in res.validations]
    assert contour_breaks(res.plan_result) == []
    (cleanup,) = res.plan_result.cleanup_passes
    c = cleanup.comp_contour
    assert c.start == pytest.approx((0.0, 0.0025), abs=1e-6)
    assert c.entry[0] < 0.0 and c.face_entry
    arcs = [m for m in c.contour if m.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW)]
    assert arcs and arcs[0].z < 0.0025 - 1e-4          # the tangent arc, cut from X0


# The 60 od_dome cases of the 810-case settings grid that found issue #45 (36
# stopped in rs274): stock 1.2, the grid's CNMG.
GRID_TOOL = ToolDef(4, 0.016, 80.0, 0.375, ToolOrientation(2), ToolDirection.RIGHT,
                    ToolType.TURNING, description="CNMG", front_angle=95.0, back_angle=175.0)


def _dome_grid_cases():
    for z_start in (0.0, 0.05, 0.1):
        for allow in (0.0, 0.004, 0.02):
            for strategy in STRATEGIES:
                for x_start in (0.0, 1.2):
                    for passes in ((1, 2) if allow else (1,)):
                        yield pytest.param(z_start, allow, strategy, x_start, passes,
                                           id=f"z{z_start}-fin{allow}-{strategy}-x{x_start}-p{passes}")


@pytest.mark.needs_rs274
@pytest.mark.parametrize("z_start,allow,strategy,x_start,passes", list(_dome_grid_cases()))
def test_dome_grid_runs_to_the_end_in_linuxcnc(z_start, allow, strategy, x_start, passes):
    from validation.cut_regions import run_rs274

    segs = [{"type": "line", "x": 0.0, "z": 0.0},
            {"type": "arc", "x": 1.0, "z": -0.5, "radius": 0.5},
            {"type": "line", "x": 1.0, "z": -0.8}]
    profile, stock, roughing, finishing = build_from_fields(
        segments=segs, stock_dia=1.2, x_start=x_start, z_start=z_start, z_end=-0.8,
        mode="od", pilot_hole_dia=0.0, doc_dia=0.06, feed=0.008, strategy=strategy,
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=passes, finish_feed=0.003, tool_def=GRID_TOOL, x_park=3.0, z_park=1.0,
        corner_breaks=[])
    res = execute(profile, stock, GRID_TOOL, roughing, finishing)
    assert res.status in OK, [v.message for v in res.validations]
    assert contour_breaks(res.plan_result) == []
    assert "PROGRAM_END" in run_rs274(GCodeWriter().write(res.plan_result), [GRID_TOOL])


@pytest.mark.needs_rs274
@pytest.mark.parametrize("x_start,allow,strategy", list(_dome_cases()))
def test_dome_runs_clean_in_linuxcnc(x_start, allow, strategy):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res = _generate_dome(x_start, allow, strategy)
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


@pytest.mark.needs_rs274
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
