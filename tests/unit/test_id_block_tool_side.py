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
from validation.pre_planning_validator import validate_id_block_tool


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

def _generate_expecting_refusal(monkeypatch, blocks, planner_attr):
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
    assert stage.startswith("block_") and stage.endswith("_id"), stage
    return str(exc)


def test_generate_refuses_od_tool_on_id_groove(monkeypatch):
    from planners.grooving_planner import GroovingPlanner
    from tests.integration.test_multiblock_program import ID_SEGS, ID_STOCK, _groove, _profile
    msg = _generate_expecting_refusal(
        monkeypatch,
        [_profile(1, ID_SEGS, tool=1, stock=ID_STOCK, mode="id"),
         _groove(2, tool=4, internal=True, start_dia=0.4, z_start=-0.3, z_end=-0.35,
                 depth=0.04)],
        (GroovingPlanner, "compute_plunge_positions"))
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


# --- ID groove: a grooving tool must be on the corner the planner programs ---

@pytest.mark.parametrize("q", [o.value for o in ToolOrientation])
def test_id_groove_corner_check_accepts_only_q4_grooving_tools(q):
    """Q4 passes; any other non-OD Q on a grooving tool is refused (OD Qs are
    refused earlier by validate_id_block_tool). Other tool types are not judged."""
    from dataclasses import replace
    from validation.pre_planning_validator import validate_id_groove_corner
    groover = replace(_tool(q), tool_type=ToolType.GROOVING, direction=ToolDirection.NEUTRAL)
    found = validate_id_groove_corner(groover, "Bore groove")
    if q == 4 or q in OD_ORIENTATIONS:
        assert found == []
    else:
        assert len(found) == 1 and found[0].severity.value == "error"
        assert f"T7 (grooving) has orientation Q{q}" in found[0].message
        assert "'Bore groove'" in found[0].message and "Q4" in found[0].message
        assert "Set T7's orientation to Q4" in found[0].recommendation
    boring = replace(_tool(q), tool_type=ToolType.BORING)
    assert validate_id_groove_corner(boring, "Bore groove") == []
