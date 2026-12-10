"""An OD face chamfer approached from an X start outside it is entered straight
down onto its start (owner 2026-12-10, issues #24 / #31).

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
import shutil

import pytest

from models.moves import MoveType, ToolMove
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute
from planners.comp_contour import COMP_ENTRY_MARGIN, plan_comp_contour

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
        spindle_rpm=800, finish_passes=1, finish_doc_dia=max(allow, 0.002),
        finish_feed=0.003, tool_def=tool)
    res = execute(profile, stock, tool, roughing, finishing)
    assert res.status in OK, [v.message for v in res.validations]
    return res, tool


_WORD = re.compile(r"([XZ])(-?\d+\.\d+)")


def _xz(line):
    w = dict(_WORD.findall(line.split(";")[0]))
    return float(w["X"]), float(w["Z"])


def _entries(code):
    """(line before comp on, the entry move, the move after it) for every comp
    entry in the program, as emitted."""
    lines = [ln for ln in code.splitlines() if ln.strip() and not ln.startswith(";")]
    out = []
    for i, ln in enumerate(lines):
        if re.search(r"\bG4[12]\b", ln.split(";")[0]):
            out.append((_xz(lines[i - 1]), _xz(lines[i + 1]), _xz(lines[i + 2])))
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
    chamfer is cut as one line from its start."""
    res, tool = _generate(0.010, "staircase", angle=angle, nose=nose)
    for p in _contour_passes(res.plan_result):
        cc = p.comp_contour
        assert not cc.collinear
        assert cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)
        turn = math.radians(angle)
        need = tool.nose_radius * math.tan(turn / 2.0)
        assert cc.z_clear - cc.start[1] > need
        first = cc.contour[0]
        length = math.hypot((first.x - cc.start[0]) / 2.0, first.z - cc.start[1])
        assert length > need, "first chamfer move shorter than comp's corner clip"


def test_x_start_between_the_chamfer_and_the_stock():
    res, _tool_ = _generate(0.010, "offset_contour", x_start=1.3)
    for p in _contour_passes(res.plan_result):
        cc = p.comp_contour
        assert not cc.collinear and cc.entry[0] == pytest.approx(cc.start[0], abs=1e-9)


def test_x_start_at_the_chamfer_start_keeps_the_collinear_entry():
    """No lead in from outside the chamfer (allowance 0, X start AT it): the
    final contour keeps its collinear entry, unchanged."""
    res, _tool_ = _generate(0.0, "staircase", x_start=CHAMFER_X)
    (final,) = _contour_passes(res.plan_result)
    assert final.comp_contour.collinear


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


needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None,
                                 reason="LinuxCNC rs274 not installed")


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


@needs_rs274
@pytest.mark.parametrize("allow,strategy,z_start", list(_cases()))
def test_chamfer_drop_entry_runs_clean_in_linuxcnc(allow, strategy, z_start):
    _runs_clean(*_generate(allow, strategy, z_start))


@needs_rs274
@pytest.mark.parametrize("angle", (30, 45, 60))
@pytest.mark.parametrize("nose", (0.004, 0.016, 0.031))
def test_chamfer_angles_run_clean_in_linuxcnc(angle, nose):
    _runs_clean(*_generate(0.010, "staircase", angle=angle, nose=nose))
