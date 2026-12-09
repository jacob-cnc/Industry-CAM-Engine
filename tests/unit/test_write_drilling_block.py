"""Unit tests for GCodeWriter.write_drilling_block (owner rulings 2026-12-09).

Drilling is emitted as explicit G0/G1/G4 with a canned cycle's motion - never a
G8x code (a canned cycle in G18 drills along Y, not Z). Feed per revolution
(G95): the live HAL feeds the spindle encoder to spindle.0.speed-in.
"""

import re

import pytest

from models.program import DrillingParams
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from outputs.gcode_writer import GCodeWriter
from planners.drilling_planner import DrillingPlanner


def make_tool():
    return ToolDef(tool_number=6, nose_radius=0.125, tip_angle=118.0, edge_length=0.0,
                   orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
                   tool_type=ToolType.DRILLING, description="0.25 drill")


def make_params(**kw):
    base = dict(tool_number=6, spindle_rpm=1200, feed=0.004, z_start=0.1, z_end=-0.5,
                peck_style="full_retract", peck_amount=0.15, retract_amount=0.01, dwell=0.5)
    base.update(kw)
    return DrillingParams(**base)


def emit(params=None, unit_mode="inch", writer=None):
    params = params or make_params()
    tool = make_tool()
    moves = DrillingPlanner().plan(params, tool)
    return (writer or GCodeWriter()).write_drilling_block(params, moves, tool, unit_mode)


def code_of(lines):
    return [ln.split(";")[0].strip() for ln in lines if ln.split(";")[0].strip()]


_MOVE = re.compile(r"^N\d+\s+G0?([014])\b\s*(?:X(-?[\d.]+)\s+Z(-?[\d.]+)|P([\d.]+))?")


def moves_of(lines):
    """[(g, x, z)] of every G0/G1/G4 line (G4: x, z None)."""
    out = []
    for ln in lines:
        m = _MOVE.match(ln)
        if m:
            out.append((int(m.group(1)), float(m.group(2)) if m.group(2) else None,
                        float(m.group(3)) if m.group(3) else None))
    return out


@pytest.mark.parametrize("style", DrillingParams.PECK_STYLES)
def test_no_canned_cycle_codes(style):
    code = " ".join(code_of(emit(make_params(peck_style=style))))
    for word in ("G80", "G81", "G82", "G83", "G73", "G74", "G33", "G94"):
        assert not re.search(rf"\b{word}\b", code), f"{word} in explicit-move drilling"


def test_feed_per_rev_and_rpm():
    code = code_of(emit(make_params(feed=0.003, spindle_rpm=800)))
    assert any(re.search(r"\bG95\b", c) for c in code)
    assert "S800 M3" in " ".join(code)
    assert any("G01" in c and "F0.0030" in c for c in code)


def test_dwell_only_when_configured():
    assert "G04 P0.500" in "\n".join(emit(make_params(dwell=0.5)))
    assert "G04" not in "\n".join(emit(make_params(dwell=0.0)))


def test_metric_scaling():
    text = "\n".join(emit(make_params(peck_style="none"), unit_mode="metric"))
    assert "Z-12.700" in text and "Z2.540" in text


def test_invalid_unit_mode_raises():
    with pytest.raises(ValueError):
        emit(unit_mode="imperial")


def _program(params, park=(3.0, 3.0)):
    """Drill-only program written by ONE writer, as the Program tab does."""
    tool = make_tool()
    w = GCodeWriter()
    lines = w.write_program_start(tool, params.spindle_rpm, *park)
    lines += emit(params, writer=w)
    lines += w.write_program_end(park[0], park[1], 0.0)
    return lines


@pytest.mark.parametrize("style", DrillingParams.PECK_STYLES)
@pytest.mark.parametrize("dwell", [0.0, 0.5])
def test_program_motion_is_the_canned_cycle_with_no_extra_moves(style, dwell):
    p = make_params(peck_style=style, dwell=dwell)
    mv = moves_of(_program(p))
    planned = DrillingPlanner().plan(p, make_tool())
    expected = ([(0, 3.0, 3.0), (0, 0.0, 3.0)]                 # park, X0 at park Z
                + [(4, None, None) if m.move_type.name == "DWELL"
                   else (0 if m.move_type.name == "RAPID" else 1, 0.0, round(m.z, 4))
                   for m in planned]
                + [(0, 0.0, 3.0), (0, 3.0, 3.0)])             # along X0 to park Z, X to park
    # the writer drops a zero-length planned rapid (full retract with the
    # rapid-back point at Z start); nothing else may differ
    assert mv == [m for i, m in enumerate(expected)
                               if i == 0 or m != expected[i - 1]]


def test_one_writer_program_frames_once_with_unique_numbers():
    lines = _program(make_params())
    body = [ln.strip() for ln in lines if ln.strip()]
    assert body[0] == "%" and body[-1] == "%" and body.count("%") == 2
    assert sum(1 for ln in body if re.search(r"\bM2\b", ln.split(";")[0])) == 1
    ns = re.findall(r"^N(\d+)\b", "\n".join(lines), flags=re.M)
    assert len(ns) == len(set(ns))
    text = "\n".join(lines)
    assert "Industry CAM Engine" in text and "T6 M6" in text and "G43" in text
    assert "M1" in text                    # optional stop before the block


def test_first_feed_restates_f_after_the_blocks_g95():
    # CI (rs274) on the rework: a profile block finishing at F.003 left the
    # writer's feed at .003, so the drill's first G01 had no F - and the
    # block's G95 had zeroed LinuxCNC's feed rate: the program stopped there.
    w = GCodeWriter()
    w._feed = 0.003
    lines = emit(make_params(feed=0.003), writer=w)
    first_g1 = next(ln for ln in lines if " G01 " in ln)
    assert "F0.0030" in first_g1
