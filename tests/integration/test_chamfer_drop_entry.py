"""An OD face chamfer with X start at or outside its start is entered straight
down onto its start (owner 2026-12-10, issues #24 / #31), unless that entry
would leave a face-edge sliver of .002 or more (then in line with the chamfer,
with a note).

Rule: the approach comes in at the X of the chamfer's face-side point, in front
of the face (+Z), then moves -Z only onto that point, then along the chamfer.
With comp on the programmed entry X is the contour point; with comp off the
imaginary tip goes where the nose's lowest X is on it (for OD corners Q1/Q2/Q6
the same X). Applies to the cleanup and the finish pass, any allowance, both
strategies, with the face already at Z0 (Z start 0) or not. It replaced the
collinear entry there; LinuxCNC comp takes the -Z-to-chamfer corner as an
inside corner, which needs R*tan(angle/2) of the entry move.

Under LinuxCNC's rs274 (CI): the program runs to the end, no rapid runs into
material, the cut-region check finds no gouge and nothing left to remove.
"""
import math
import re

import pytest

from models.moves import MoveType, ToolMove
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute
from planners.comp_contour import (COMP_ENTRY_MARGIN, EDGE_SLIVER_LIMIT, entry_corner_sliver,
                                   plan_comp_contour)

OK = (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS)
STOCK = 1.4
CHAMFER_X = 1.1          # the chamfer's face-side point (diameter)
WALL_X = 1.2
ALLOWANCES = (0.0, 0.002, 0.010)
STRATEGIES = ("staircase", "offset_contour")
Z_STARTS = (0.05, 0.0)   # facing not done in this block / face already at Z0


def _tool(nose):
    # T4 as the lathe's table has it: Q2, edge angles I95 J175.
    return ToolDef(4, nose, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                   ToolType.TURNING, front_angle=95.0, back_angle=175.0)


def _segments(angle):
    """Chamfer .05 radial, ``angle`` degrees from the Z axis, then the wall."""
    dz = 0.05 / math.tan(math.radians(angle))
    return [{"type": "line", "x": CHAMFER_X, "z": 0.0},
            {"type": "line", "x": WALL_X, "z": -dz},
            {"type": "line", "x": WALL_X, "z": -0.6}]


def _generate(allow, strategy, z_start=0.05, angle=45, nose=0.016, x_start=STOCK):
    tool = _tool(nose)
    profile, stock, roughing, finishing = build_from_fields(
        segments=_segments(angle), stock_dia=STOCK, x_start=x_start, z_start=z_start,
        z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006,
        strategy=strategy, fin_allowance=allow, peck_enabled=False, peck_length=None,
        spindle_rpm=800, finish_passes=1,
        finish_feed=0.003, tool_def=tool)
    res = execute(profile, stock, tool, roughing, finishing)
    assert res.status in OK, [v.message for v in res.validations]
    return res, tool


_WORD = re.compile(r"([XZ])(-?\d+\.\d+)")


def _xz(line):
    w = dict(_WORD.findall(line.split(";")[0]))
    return float(w["X"]), float(w["Z"])


def _entries(code):
    """(point before comp on, end of the -Z-only run after it, the first move
    that changes X) for every comp entry in the program, as emitted. The run
    is the entry move plus any further straight-down feed (the finish pass of
    an X start at the chamfer start arrives with one)."""
    lines = [ln for ln in code.splitlines() if ln.strip() and not ln.startswith(";")]
    out = []
    for i, ln in enumerate(lines):
        if re.search(r"\bG4[12]\b", ln.split(";")[0]):
            before = _xz(lines[i - 1])
            j, end = i + 1, before
            while abs(_xz(lines[j])[0] - before[0]) < 1e-9:
                assert _xz(lines[j])[1] < end[1], "the run must move -Z only"
                end = _xz(lines[j])
                j += 1
            out.append((before, end, _xz(lines[j])))
    return out


def _contour_passes(plan):
    return list(plan.cleanup_passes) + list(plan.finish_passes)


def _cases():
    for allow in ALLOWANCES:
        for strategy in STRATEGIES:
            for zs in Z_STARTS:
                yield pytest.param(allow, strategy, zs, id=f"{allow}-{strategy}-z{zs}")


@pytest.mark.parametrize("allow,strategy,z_start", list(_cases()))
def test_entry_comes_straight_down_onto_the_chamfer_start(allow, strategy, z_start):
    res, tool = _generate(allow, strategy, z_start)
    plan = res.plan_result
    passes = _contour_passes(plan)
    assert passes
    for p in passes:
        cc = p.comp_contour
        assert cc.comp_code == "G42" and not cc.collinear and not cc.face_entry
        # comp on: the programmed entry X IS the contour start
        assert cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)
        assert cc.z_clear > 0.0
        assert cc.z_clear - cc.start[1] >= 2 * tool.nose_radius + COMP_ENTRY_MARGIN - 1e-9
        first = cc.contour[0]
        assert first.move_type == MoveType.FEED
        assert first.x > cc.start[0] and first.z < cc.start[1]      # along the chamfer
    # the finish pass (or, at allowance 0, the one contour) starts AT the drawn chamfer
    final = passes[-1].comp_contour
    assert final.start == pytest.approx((CHAMFER_X, 0.0), abs=1e-9)

    entries = _entries(GCodeWriter().write(plan))
    assert len(entries) == len(passes)
    for (bx, bz), (ex, ez), (nx, nz) in entries:
        assert ex == pytest.approx(bx, abs=1e-9), "entry must be -Z only"
        assert bz > 0.0 and ez < bz                                 # from +Z, down
        assert nx > ex and nz < ez                                  # then along the chamfer


@pytest.mark.parametrize("angle", (30, 45, 60))
@pytest.mark.parametrize("nose", (0.004, 0.016, 0.031))
def test_chamfer_angles_and_nose_radii_post(angle, nose):
    """The -Z entry onto 30/45/60 deg chamfers is a corner comp can make for
    these noses (planning applies LinuxCNC's own R*tan(turn/2) test), and the
    chamfer is cut as one line from its start. Where that entry would leave a
    face-edge sliver of .002 or more the pass enters in line with the chamfer
    and says so (owner 2026-12-10)."""
    res, tool = _generate(0.010, "staircase", angle=angle, nose=nose)
    sliver = entry_corner_sliver(nose, math.radians(angle))
    writer = GCodeWriter()
    code = writer.write(res.plan_result)
    for p in _contour_passes(res.plan_result):
        cc = p.comp_contour
        if sliver >= EDGE_SLIVER_LIMIT:
            assert cc.collinear and cc.edge_sliver == pytest.approx(sliver)
            continue
        assert not cc.collinear and cc.edge_sliver == 0.0
        assert cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)
        need = tool.nose_radius * math.tan(math.radians(angle) / 2.0)
        assert cc.z_clear - cc.start[1] > need
        first = cc.contour[0]
        length = math.hypot((first.x - cc.start[0]) / 2.0, first.z - cc.start[1])
        assert length > need, "first chamfer move shorter than comp's corner clip"
    notes = [n for n in writer.notes if "sliver at the face edge" in n]
    assert len(notes) == (len(_contour_passes(res.plan_result))
                          if sliver >= EDGE_SLIVER_LIMIT else 0)
    assert all(f"; NOTE: {n}" in code for n in notes)


def test_sliver_threshold_both_sides():
    """R.016 at 45 deg (sliver .0010): straight down. R.031 at 60 deg (.0028):
    the collinear entry, with a one-line Generate note per pass naming it."""
    res, _t = _generate(0.010, "offset_contour", angle=45, nose=0.016)
    assert all(not p.comp_contour.collinear and p.comp_contour.edge_sliver == 0.0
               for p in _contour_passes(res.plan_result))

    res, _t = _generate(0.010, "offset_contour", angle=60, nose=0.031)
    passes = _contour_passes(res.plan_result)
    assert all(p.comp_contour.collinear for p in passes)
    writer = GCodeWriter()
    writer.write(res.plan_result)
    notes = [n for n in writer.notes if "sliver at the face edge" in n]
    assert [n.split(":")[0] for n in notes] == ["Cleanup", "Finish cutting pass 1"]
    assert all("0.0028" in n and "R0.0310" in n and "in line with the chamfer" in n
               and "\n" not in n for n in notes)


@pytest.mark.parametrize("angle", (76, 80, 83))
def test_steep_first_cut_with_a_large_sliver_is_refused(angle):
    """Steeper than 75 deg from the Z axis there is no collinear entry; with a
    predicted sliver >= .002 (R.031) the program is refused before output,
    naming the pass, the angle, the nose, the sliver and the fixes (PR #30
    review, 2026-12-10: fail closed)."""
    with pytest.raises(ValueError) as exc:
        _generate(0.010, "staircase", angle=angle, nose=0.031)
    msg = str(exc.value)
    assert msg.startswith("Cleanup: the first cut")
    assert "deg from the Z axis" in msg and "R0.0310" in msg and "sliver" in msg
    assert "no steeper than 75 deg" in msg
    r_max = float(re.search(r"nose radius of (\d\.\d+) or less", msg).group(1))
    turn = math.atan2(0.05, 0.05 / math.tan(math.radians(angle)))
    assert entry_corner_sliver(r_max, turn) < EDGE_SLIVER_LIMIT
    assert entry_corner_sliver(r_max + 0.0002, turn) >= EDGE_SLIVER_LIMIT - 1e-5


@pytest.mark.parametrize("angle,nose,collinear", [
    (75, 0.031, True),       # sliver .0029, collinear entry exists: falls back with notes
    (84, 0.031, False),      # sliver .0018 < .002: straight down, no note
    (86, 0.031, False),
    (80, 0.016, False),      # sliver .0013 < .002: straight down, no note
])
def test_steep_boundary_posts(angle, nose, collinear):
    res, _t = _generate(0.010, "staircase", angle=angle, nose=nose)
    writer = GCodeWriter()
    writer.write(res.plan_result)
    for p in _contour_passes(res.plan_result):
        assert p.comp_contour.collinear == collinear
        assert (p.comp_contour.edge_sliver > 0.0) == collinear
    notes = [n for n in writer.notes if "sliver at the face edge" in n]
    assert len(notes) == (len(_contour_passes(res.plan_result)) if collinear else 0)


@pytest.mark.parametrize("deg", (15, 30, 45, 60, 75))
@pytest.mark.parametrize("nose", (0.008, 0.016, 0.031, 0.047))
def test_entry_corner_sliver_matches_a_swept_nose(deg, nose):
    """The helper's formula against the nose swept with Shapely: down the
    entry offset line to LinuxCNC's inside-corner point, then along the
    chamfer offset; the thickest leftover at the face edge, normal to the
    chamfer. (z, r) radius space, chamfer start at the origin."""
    from shapely.geometry import LineString, Point, Polygon

    a = math.radians(deg)
    d, n, L = (-math.cos(a), math.sin(a)), (math.sin(a), math.cos(a)), 0.3
    centre = [(0.5, nose), (nose * math.tan(a / 2.0), nose),
              (L * d[0] + nose * n[0], L * d[1] + nose * n[1])]
    swept = LineString(centre).buffer(nose, quad_segs=512)
    wedge = Polygon([(0, 0), (L * d[0], L * d[1]), (L * d[0], 0.5), (0, 0.5)])
    left = wedge.difference(swept)
    chamfer = LineString([(0, 0), (L * d[0], L * d[1])])
    near = [g for g in getattr(left, "geoms", [left]) if g.distance(Point(0, 0)) < 1e-6]
    measured = max(chamfer.distance(Point(p)) for g in near for p in g.exterior.coords)
    assert entry_corner_sliver(nose, a) == pytest.approx(measured, abs=2e-6)


def test_x_start_between_the_chamfer_and_the_stock():
    """With the face already at Z0. With stock in front of Z0 (Z start .05)
    this X start leaves the unfaced ring Ø1.100-Ø1.300 for roughing, which the
    owner ruling 2026-12-14 refuses before planning
    (validation/pre_planning_validator.validate_face_band_reaches_profile)."""
    res, _tool_ = _generate(0.010, "offset_contour", z_start=0.0, x_start=1.3)
    for p in _contour_passes(res.plan_result):
        cc = p.comp_contour
        assert not cc.collinear and cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)


@pytest.mark.parametrize("allow", ALLOWANCES)
def test_x_start_at_the_chamfer_start_comes_straight_down(allow):
    """X start exactly at the chamfer start, any allowance (owner 2026-12-10)."""
    res, _tool_ = _generate(allow, "staircase", x_start=CHAMFER_X)
    for p in _contour_passes(res.plan_result):
        cc = p.comp_contour
        assert not cc.collinear and not cc.face_entry
        assert cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)
    entries = _entries(GCodeWriter().write(res.plan_result))
    for (bx, bz), (ex, ez), (nx, nz) in entries:
        assert ex == pytest.approx(bx, abs=1e-9) and bz > 0.0 and ez < bz
        assert nx > ex and nz < ez
    # the final contour comes down onto the drawn chamfer start
    assert entries[-1][1] == pytest.approx((CHAMFER_X, 0.0), abs=1e-9)


def _plan(tool, start=(1.4, 0.001)):
    moves = [ToolMove(MoveType.FEED, CHAMFER_X, 0.0, feed=0.003),
             ToolMove(MoveType.FEED, WALL_X, -0.05, feed=0.003),
             ToolMove(MoveType.FEED, WALL_X, -0.6, feed=0.003)]
    return plan_comp_contour(moves, start, tool, False, 0.05, False, "Finish")


def test_comp_off_sharp_tool_comes_down_at_the_chamfer_start():
    cc = _plan(ToolDef(4, 0.0, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                       ToolType.TURNING))
    assert cc.comp_code == "G40" and not cc.collinear and not cc.face_entry
    assert cc.entry == pytest.approx((CHAMFER_X, 0.0))


@pytest.mark.parametrize("q,dx", [(2, 0.0), (6, 0.0), (9, 0.032), (7, 0.032)])
def test_comp_off_nose_offset_puts_the_nose_on_the_chamfer_start_x(q, dx):
    """Comp off (a neutral tool): the tip X puts the nose's lowest X on the
    chamfer start's X; for Q2/Q6 that is the chamfer X itself."""
    tool = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(q), ToolDirection.NEUTRAL,
                   ToolType.TURNING)
    cc = _plan(tool)
    assert cc.comp_code == "G40" and not cc.collinear
    assert cc.entry[0] == pytest.approx(CHAMFER_X + dx, abs=1e-9)
    assert cc.face_entry == (dx > 0)       # then onto the chamfer start at its Z


def _runs_clean(res, tool):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    plan = res.plan_result
    code = GCodeWriter().write(plan)
    out = run_rs274(code, [tool])
    assert "PROGRAM_END" in out
    assert "cannot be reached" not in out
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes


@pytest.mark.needs_rs274
@pytest.mark.parametrize("allow,strategy,z_start", list(_cases()))
def test_chamfer_drop_entry_runs_clean_in_linuxcnc(allow, strategy, z_start):
    _runs_clean(*_generate(allow, strategy, z_start))


@pytest.mark.needs_rs274
@pytest.mark.parametrize("angle", (30, 45, 60))
@pytest.mark.parametrize("nose", (0.004, 0.016, 0.031))
def test_chamfer_angles_run_clean_in_linuxcnc(angle, nose):
    _runs_clean(*_generate(0.010, "staircase", angle=angle, nose=nose))


@pytest.mark.needs_rs274
@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("allow", ALLOWANCES)
def test_x_start_at_the_chamfer_start_runs_clean_in_linuxcnc(allow, strategy):
    _runs_clean(*_generate(allow, strategy, x_start=CHAMFER_X))


@pytest.mark.needs_rs274
@pytest.mark.parametrize("allow", ALLOWANCES)
def test_collinear_fallback_runs_clean_in_linuxcnc(allow):
    """R.031 at 60 deg (sliver .0028 >= .002): the collinear entry, any allowance."""
    _runs_clean(*_generate(allow, "offset_contour", angle=60, nose=0.031))


@pytest.mark.needs_rs274
@pytest.mark.parametrize("angle,nose", [(75, 0.031), (84, 0.031), (80, 0.016)])
@pytest.mark.parametrize("allow", ALLOWANCES)
def test_steep_boundary_runs_clean_in_linuxcnc(angle, nose, allow):
    _runs_clean(*_generate(allow, "staircase", angle=angle, nose=nose))
