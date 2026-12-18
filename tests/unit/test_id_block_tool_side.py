"""F5 (#15): an OD-orientation tool on an ID block is refused at the block,
before planning, with a message that names the tool, its orientation and the
orientations the ID operation needs.

Before F5 an ID groove or ID thread with a Q1/Q2/Q6 tool was caught only by
the whole-program rapid check, after planning, with a message about a rapid.
"""
import copy

import pytest

from models.tool import (ID_ORIENTATIONS, OD_ORIENTATIONS, Q_TIP_DIRECTION, ToolDef,
                         ToolDirection, ToolOrientation, ToolType)
from models.tool_policy import validate_id_block_tool


def _tool(q, number=7):
    return ToolDef(tool_number=number, nose_radius=0.016, tip_angle=80.0, edge_length=0.375,
                   orientation=ToolOrientation(q), direction=ToolDirection.RIGHT,
                   tool_type=ToolType.TURNING, description="t",
                   front_angle=95.0, back_angle=175.0)


# --- the OD / ID split comes from the tip direction (LinuxCNC Fig 2.16) -------

def test_every_orientation_is_classified_by_its_radial_tip_direction():
    """Every LinuxCNC Q is OD (corner toward the centreline), ID (toward the
    bore wall) or neither (along Z / centre) - never both, none missing."""
    all_q = {o.value for o in ToolOrientation}
    assert set(Q_TIP_DIRECTION) == all_q
    assert not OD_ORIENTATIONS & ID_ORIENTATIONS
    for q in all_q:
        dr = Q_TIP_DIRECTION[q][0]
        assert (q in OD_ORIENTATIONS) == (dr < 0)
        assert (q in ID_ORIENTATIONS) == (dr > 0)
    assert OD_ORIENTATIONS == {1, 2, 6} and ID_ORIENTATIONS == {3, 4, 8}


@pytest.mark.parametrize("operation", ["ID profile", "ID groove", "ID thread"])
@pytest.mark.parametrize("q", [o.value for o in ToolOrientation])
def test_id_block_refuses_exactly_the_od_orientations(q, operation):
    found = validate_id_block_tool(_tool(q), "Bore groove", operation, "grooving")
    if q in OD_ORIENTATIONS:
        assert len(found) == 1 and found[0].severity.value == "error"
        msg = found[0].message
        for part in ("T7", f"Q{q}", "OD tool", "'Bore groove'", operation, "Q3, Q4 or Q8"):
            assert part in msg
        assert "Tools tab" in found[0].recommendation
    else:
        assert found == []


# --- through the Program tab's Generate: refused before planning ------------

def _generate_expecting_refusal(monkeypatch, blocks, planner_attr, stage_suffix="_id"):
    """Generate; the planner must never run and the refusal must reach the
    operator as the Generate error dialog (like other block refusals)."""
    from gui.components import error_dialog
    from gui.program_tab import ProgramState, ProgramTab
    from tests.integration.test_multiblock_program import _app, _resolver

    shown = []
    monkeypatch.setattr(error_dialog.GenerationErrorDialog, "show_exception",
                        lambda self, exc, tb, stage=None: shown.append((exc, stage)))
    owner, name = planner_attr

    def _no_planning(*a, **k):
        raise AssertionError("planned before the tool was checked")
    monkeypatch.setattr(owner, name, _no_planning)
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(_resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        tab.set_state(ProgramState.READY)
        tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", "")
    finally:
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    assert not code
    assert len(shown) == 1, shown
    exc, stage = shown[0]
    assert isinstance(exc, ValueError)
    assert stage.startswith("block_") and stage.endswith(stage_suffix), stage
    return str(exc)


def test_generate_refuses_od_tool_on_id_groove(monkeypatch):
    from planners.grooving_planner import GroovingPlanner
    from tests.integration.test_multiblock_program import ID_SEGS, ID_STOCK, _groove, _profile
    msg = _generate_expecting_refusal(
        monkeypatch,
        [_profile(1, ID_SEGS, tool=1, stock=ID_STOCK, mode="id"),
         _groove(2, tool=4, internal=True, start_dia=0.4, z_start=-0.3, z_end=-0.35,
                 depth=0.04)],
        (GroovingPlanner, "corner_plunge_positions"))
    assert "T4 (grooving) is an OD tool" in msg and "Q2" in msg
    assert "ID groove" in msg and "Q3, Q4 or Q8" in msg


def test_generate_refuses_od_tool_on_id_thread(monkeypatch):
    from planners.threading_planner import ThreadingPlanner
    from tests.integration.test_multiblock_program import _thread
    block = _thread(1, tool=2, major=0.5, end_z=-0.4)
    block["block_type"] = "threading_id"
    block["params"]["is_internal"] = True
    msg = _generate_expecting_refusal(monkeypatch, [block], (ThreadingPlanner, "plan_thread"))
    assert "T2 (threading) is an OD tool" in msg and "Q2" in msg
    assert "ID thread" in msg and "Q3, Q4 or Q8" in msg


# --- groove block: a grooving tool, a Q on that side, a blade no wider than the groove ---

@pytest.mark.parametrize("internal", [False, True])
@pytest.mark.parametrize("q", [o.value for o in ToolOrientation])
def test_grooving_tool_check_accepts_exactly_the_side_corners_with_a_blade(q, internal):
    from dataclasses import replace
    from models.tool_policy import validate_grooving_tool
    side = ID_ORIENTATIONS if internal else OD_ORIENTATIONS
    groover = replace(_tool(q), tool_type=ToolType.GROOVING,
                      direction=ToolDirection.NEUTRAL, blade_width=0.05)
    found = validate_grooving_tool(groover, "Groove", internal, 0.10)
    if q in side:
        assert found == []
        no_blade = validate_grooving_tool(replace(groover, blade_width=0.0), "Groove",
                                          internal, 0.10)
        assert len(no_blade) == 1 and "has no blade width" in no_blade[0].message
    else:
        assert len(found) == 1 and f"T7 (grooving) has orientation Q{q}" in found[0].message


@pytest.mark.parametrize("tool_type", [t for t in ToolType if t != ToolType.GROOVING])
@pytest.mark.parametrize("internal", [False, True])
def test_every_non_grooving_tool_type_is_refused_on_a_groove(tool_type, internal):
    from dataclasses import replace
    from models.tool_policy import validate_grooving_tool
    tool = replace(_tool(4 if internal else 2), tool_type=tool_type, blade_width=0.05)
    found = validate_grooving_tool(tool, "Groove", internal, 0.10)
    assert len(found) == 1
    assert f"T7 is a {tool_type.value} tool (its Tools-tab type), not a grooving tool" \
        in found[0].message
    assert ("Grooving Internal" if internal else "Grooving/Parting") in found[0].recommendation


@pytest.mark.parametrize("q", [1, 2, 3, 4, 6, 8])
@pytest.mark.parametrize("w", [0.031, 0.05, 0.125])
@pytest.mark.parametrize("groove", [0.0, 0.005, 0.03, 0.0499, 0.05, 0.0505, 0.125, 0.3137])
def test_groove_width_vs_blade_width_boundary(q, w, groove):
    """Narrower than the blade (beyond TOLERANCE) is refused with both numbers;
    equal or wider passes. Replaces the narrow-groove skips (PR #28 review)."""
    from dataclasses import replace
    from models.constants import TOLERANCE
    from models.tool_policy import validate_grooving_tool
    tool = replace(_tool(q), tool_type=ToolType.GROOVING, direction=ToolDirection.NEUTRAL,
                   blade_width=w)
    found = validate_grooving_tool(tool, "Groove", q in ID_ORIENTATIONS, groove)
    if groove < w - TOLERANCE:
        assert len(found) == 1
        assert f"is {groove:.4f} wide" in found[0].message
        assert f"narrower than T7's {w:.4f} blade" in found[0].message
        assert f"Widen the groove to at least {w:.4f}" in found[0].recommendation
        assert f"blade no wider than {groove:.4f}" in found[0].recommendation
    else:
        assert found == []


@pytest.mark.parametrize("q,corner,point,shift", [
    (1, "tailstock-side", "tailstock-side corner", 0.0),
    (4, "tailstock-side", "tailstock-side corner", 0.0),
    (2, "chuck-side", "chuck-side corner", -0.05), (3, "chuck-side", "chuck-side corner", -0.05),
    (6, "centre", "blade centreline", -0.025), (8, "centre", "blade centreline", -0.025)])
def test_groove_corner_comes_from_the_q_tip_direction(q, corner, point, shift):
    from models.tool import groove_corner, groove_corner_z, groove_point, groove_touch_off
    assert groove_corner(q) == corner
    assert groove_point(q) == point
    assert groove_corner_z(q, 0.05) == pytest.approx(shift)
    how = groove_touch_off(q)
    assert ("half the measured blade width" in how) == (corner == "centre")
    assert "centre corner" not in how
    for bad in (5, 7, 9):
        with pytest.raises(ValueError):
            groove_corner(bad)


# build123d 0.11 (OCCT 7.9) leaves 2D fillet arc ends up to ~1.7e-8" off the
# lines they meet (0.10 met them exactly), so the drawn blade is that much
# wider. Compare at the 1e-7" coincidence tolerance geometry/ uses for kernel
# output (corner_breaks_od._COINCIDENT, zone_builder._ZERO_LENGTH): 1/2000 of a
# 5 micron scale count. Observed on 0.11: the outline reaches up to 1.7e-8"
# past the nominal blade (e.g. Q4 min Z -0.118000007059). The tolerance is
# symmetric and would accept a deviation of either sign; it is a bound on
# kernel noise, not a claim about which way the noise goes. Planner positions
# do not read the outline and are checked at 1e-9 against the nominal Q
# offsets separately (test_corner_plunges_match_the_nominal_q_offsets).
KERNEL_COINCIDENT = 1e-7


# Only grooves the check accepts (at least one blade wide); narrower ones are
# refused before planning (test_groove_width_vs_blade_width_boundary).
_PLANNED = [(w, zs, ze) for w in (0.031, 0.05, 0.125)
            for zs, ze in ((-0.2, -0.2 - 0.125), (-0.5, -0.8137), (0.0, -0.05),
                           (-0.1, -0.1 - 0.031))
            if zs - ze >= w - 1e-9]


@pytest.mark.parametrize("q", [1, 2, 3, 4, 6, 8])
@pytest.mark.parametrize("w,z_start,z_end", _PLANNED)
def test_corner_plunges_put_the_blade_exactly_on_the_groove(q, w, z_start, z_end):
    """Planner property: with the blade placed by the tool graphic for this Q,
    the plunges span exactly z_end..z_start with no gap."""
    from geometry.tool_outline import tool_outline
    from models.tool import InsertSpec
    from planners.grooving_planner import GroovingPlanner
    o = tool_outline(InsertSpec(q, 0.004, 0.0, 0.0, "groove", 0.3, blade_width=w))
    lo, hi = min(p[1] for p in o.outline), max(p[1] for p in o.outline)
    spans = sorted((z + lo, z + hi) for z in
                   GroovingPlanner().corner_plunge_positions(z_start, z_end, w, q))
    assert spans[0][0] == pytest.approx(z_end, abs=KERNEL_COINCIDENT)
    assert spans[-1][1] == pytest.approx(z_start, abs=KERNEL_COINCIDENT)
    assert all(a1 <= b0 + KERNEL_COINCIDENT for (_a0, b0), (a1, _b1) in zip(spans, spans[1:]))


def _nominal_blade_z(q, w):
    """The blade's Z extent about its controlled point for orientation q,
    from the Q tip direction alone (no kernel): the same rule tool_outline's
    _groove draws, at exact precision."""
    from models.tool import Q_TIP_DIRECTION
    dz = Q_TIP_DIRECTION[q][1]
    return (0.0, w) if dz < 0 else (-w, 0.0) if dz > 0 else (-w / 2.0, w / 2.0)


@pytest.mark.parametrize("q", [1, 2, 3, 4, 6, 8])
@pytest.mark.parametrize("w,z_start,z_end", _PLANNED)
def test_corner_plunges_match_the_nominal_q_offsets(q, w, z_start, z_end):
    """Codex review of PR #73: the planner's own arithmetic, held at the
    original 1e-9 with no kernel output in the comparison. The plunges, each
    spanning the nominal blade for this Q, cover exactly z_end..z_start with no
    gap and nothing outside."""
    from planners.grooving_planner import GroovingPlanner
    lo, hi = _nominal_blade_z(q, w)
    spans = sorted((z + lo, z + hi) for z in
                   GroovingPlanner().corner_plunge_positions(z_start, z_end, w, q))
    assert spans[0][0] == pytest.approx(z_end, abs=1e-9)
    assert spans[-1][1] == pytest.approx(z_start, abs=1e-9)
    assert all(a1 <= b0 + 1e-9 for (_a0, b0), (a1, _b1) in zip(spans, spans[1:]))
    assert all(z_end - 1e-9 <= a and b <= z_start + 1e-9 for a, b in spans)
