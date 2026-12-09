"""Unit tests for GCodeWriter.write_drilling_block (spec: drilling-cycles, phase 1).

Drilling is emitted as explicit G0/G1/G4 — never a G8x canned cycle (a canned
cycle in G18 would drill along Y, not Z). Feed is per-rev under the inherited G95.
"""

import pytest

from models.program import DrillingParams
from models.stock import StockDef
from models.tool import ToolDef, ToolOrientation, ToolDirection, ToolType
from planners.drilling_planner import DrillingPlanner
from outputs.gcode_writer import GCodeWriter


def make_tool(dia=0.25, point=118.0):
    return ToolDef(
        tool_number=6, nose_radius=dia / 2.0, tip_angle=point, edge_length=0.0,
        orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
        tool_type=ToolType.DRILLING, description="0.25 drill",
    )


def make_stock():
    return StockDef(diameter=1.0, x_start=0.0, z_start=0.0, z_end=-5.0)


def make_params(**kw):
    base = dict(
        operation="drill", z_start=0.0, depth=0.5, depth_to_tip=True,
        through_hole=False, r_plane=0.1, peck_enabled=True, peck_increment=0.15,
        full_retract=True, dwell=0.5, feed=0.004, spindle_rpm=1200, tool_number=6,
    )
    base.update(kw)
    return DrillingParams(**base)


def emit(params=None, unit_mode="inch"):
    params = params or make_params()
    tool, stock = make_tool(), make_stock()
    moves = DrillingPlanner().plan(params, tool, stock)
    return GCodeWriter().write_drilling_block(params, moves, tool, unit_mode)


def test_no_canned_cycle_codes():
    text = "\n".join(emit())
    for code in ("G80", "G81", "G82", "G83", "G73", "G74", "G33"):
        assert code not in text, f"{code} must not appear in explicit-move drilling"


def test_does_not_touch_feed_mode():
    # The block inherits G95 from the program preamble and never re-asserts feed mode.
    text = "\n".join(emit())
    assert "G94" not in text
    assert "G95" not in text


def test_emits_core_motion_and_spindle():
    text = "\n".join(emit())
    assert "G7" in text                 # diameter mode re-asserted locally
    assert "M3" in text                 # spindle on
    assert "G00" in text                # rapids
    assert "G01" in text                # feeds


def test_on_center_every_motion_line():
    lines = emit()
    motion = [ln for ln in lines if ("G00" in ln or "G01" in ln)]
    assert motion
    for ln in motion:
        assert "X0.0000" in ln, f"motion not on center: {ln}"


def test_dwell_line_present():
    text = "\n".join(emit(make_params(dwell=0.5)))
    assert "G04 P0.500" in text


def test_no_dwell_line_when_zero():
    text = "\n".join(emit(make_params(dwell=0.0)))
    assert "G04" not in text


def test_single_feed_has_one_g01():
    lines = emit(make_params(peck_enabled=False, dwell=0.0))
    assert sum("G01" in ln for ln in lines) == 1


def test_metric_scaling():
    # depth 0.5" -> tip at Z-0.5" -> -12.700 mm; 3-decimal metric format
    text = "\n".join(emit(make_params(peck_enabled=False), unit_mode="metric"))
    assert "Z-12.700" in text


def test_invalid_unit_mode_raises():
    params = make_params()
    tool, stock = make_tool(), make_stock()
    moves = DrillingPlanner().plan(params, tool, stock)
    with pytest.raises(ValueError):
        GCodeWriter().write_drilling_block(params, moves, tool, unit_mode="imperial")


# --- multi-block framing on the debug-campaign base (F1, issue #13) ----------

import re  # noqa: E402

_MOVE = re.compile(r"^N(\d+)\s+G0?([0-4])\b\s*(?:X(-?[\d.]+)\s+Z(-?[\d.]+)|P([\d.]+))?")


def _moves(lines):
    """[(gcode, x, z)] for every G0/G1/G4 line (G4: x, z None)."""
    out = []
    for line in lines:
        m = _MOVE.match(line)
        if m and m.group(2) in "014":
            x = float(m.group(3)) if m.group(3) else None
            z = float(m.group(4)) if m.group(4) else None
            out.append((int(m.group(2)), x, z))
    return out


def _program(params, park=(3.0, 3.0)):
    """Drill-only program written by ONE writer, as the Program tab does."""
    tool = make_tool()
    moves = DrillingPlanner().plan(params, tool, make_stock())
    w = GCodeWriter()
    lines = w.write_program_start(tool, params.spindle_rpm, *park)
    lines += w.write_drilling_block(params, moves, tool, from_park=True)
    lines += w.write_program_end(park[0], park[1], 0.0)
    return lines


@pytest.mark.parametrize("full_retract", [True, False])
@pytest.mark.parametrize("dwell", [0.0, 0.5])
def test_from_park_approach_and_departure_are_on_center_along_z(full_retract, dwell):
    params = make_params(full_retract=full_retract, dwell=dwell)
    lines = _program(params)
    mv = _moves(lines)
    rapids = [(x, z) for g, x, z in mv if g == 0]
    # park, then X to the centreline AT PARK Z, then along Z to the clearance plane
    assert rapids[0] == (3.0, 3.0)
    assert rapids[1] == (0.0, 3.0)
    assert rapids[2] == (0.0, params.r_plane)
    # leave along the centreline to park Z, then X to park
    assert rapids[-2] == (0.0, 3.0) and rapids[-1] == (3.0, 3.0)
    # everything between is on center (every peck returns along Z)
    between = [m for m in mv if m[0] != 4][3:-2]
    assert between and all(x == 0.0 for _g, x, _z in between)
    # dwell present exactly when configured, at the bottom
    g4 = [i for i, m in enumerate(mv) if m[0] == 4]
    assert bool(g4) == (dwell > 0)
    if dwell:
        feeds = [i for i, m in enumerate(mv) if m[0] == 1]
        assert g4[0] == feeds[-1] + 1


def test_rapids_never_go_below_the_clearance_plane_except_into_the_cut_hole():
    lines = _program(make_params(peck_increment=0.07, full_retract=False, dwell=0.0))
    deepest = make_params().r_plane
    for g, x, z in _moves(lines):
        if g == 1:
            deepest = min(deepest, z)
        elif g == 0 and x == 0.0 and z < make_params().r_plane - 1e-9:
            assert z > deepest, f"rapid to Z{z} is below the hole cut so far (Z{deepest})"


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


def test_from_park_refuses_a_park_z_below_the_clearance_plane():
    params = make_params(r_plane=0.1)
    tool = make_tool()
    moves = DrillingPlanner().plan(params, tool, make_stock())
    w = GCodeWriter()
    w.write_program_start(tool, 1200, 3.0, 0.05)
    with pytest.raises(ValueError, match="below the drilling clearance plane"):
        w.write_drilling_block(params, moves, tool, from_park=True)
