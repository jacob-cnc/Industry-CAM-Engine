"""Reference tools (the QCTP master, T99) and the Generate checks (feature F9).

The gouge / rapid check fails closed (campaign A4c) and needs a tool geometry;
T99 has none (D0 I0 J0), so Test Run Program was refused. A reference tool is
now an explicit property - its insert is tools.tool_card_data.REFERENCE_INSERT,
never its number - and its moves are left out of the checks with a note.
These tests hold the limits of that: every real tool is still checked, a real
tool without geometry is still refused, and the reference mark can't take a
tool with a cutting geometry out of the checks.
"""

import copy
import dataclasses
import os
import shutil
from unittest import mock

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox
from shapely.geometry import box

from tests.fixture_paths import TEST_TOOL_TABLE
from tests.integration.test_multiblock_program import OD_SEGS, _groove, _profile

_app = QApplication.instance() or QApplication([])
RS274 = shutil.which("rs274")
needs_rs274 = pytest.mark.skipif(RS274 is None, reason="LinuxCNC's rs274 is not installed")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _cards():
    from tools.tool_table_io import load_tool_table
    return {c.tool_number: c for c in load_tool_table(TEST_TOOL_TABLE)}


def _resolver(**changed):
    """Fixture tool table; changed={99: {"insert_code": ...}} edits a card."""
    from tools.tool_card_data import tool_card_to_tool_def
    cards = _cards()
    for n, fields in changed.items():
        cards[int(n)] = dataclasses.replace(cards[int(n)], **fields)
    return lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None


def _generate(blocks, resolver):
    """(program handed on, program errors, notes, generation exceptions)."""
    from gui.components.error_dialog import GenerationErrorDialog
    from gui.program_tab import ProgramState, ProgramTab
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(resolver)
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        tab.set_state(ProgramState.READY)
        with mock.patch.object(QMessageBox, "critical"), \
                mock.patch.object(GenerationErrorDialog, "show_exception") as exc_dlg:
            tab._on_generate_clicked()
        return (getattr(tab, "_last_gcode_text", "") or "",
                list(getattr(tab, "_program_errors", [])),
                list(getattr(tab, "_generate_notes", [])),
                [str(c.args[0]) for c in exc_dlg.call_args_list])
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        _app.processEvents()


# --------------------------------------------------------------------------
# The reference mark is the insert, not the tool number
# --------------------------------------------------------------------------

def test_reference_is_marked_by_the_insert_not_the_number():
    from tools.tool_card_data import REFERENCE_INSERT, tool_card_to_tool_def
    cards = _cards()
    defs = {n: tool_card_to_tool_def(c) for n, c in cards.items()}
    assert [n for n, t in defs.items() if t.is_reference] == [99]
    assert cards[99].insert_code == REFERENCE_INSERT
    renumbered = dataclasses.replace(cards[99], tool_number=7)
    assert tool_card_to_tool_def(renumbered).is_reference
    unmarked = dataclasses.replace(cards[99], insert_code="Custom")
    assert not tool_card_to_tool_def(unmarked).is_reference


def test_reference_insert_is_a_choice_with_no_edge_angles():
    from tools.insert_geometry_lookup import get_angles
    from tools.tool_card_data import REFERENCE_INSERT, TYPE_INSERTS
    assert REFERENCE_INSERT in TYPE_INSERTS["Custom"]
    assert get_angles(REFERENCE_INSERT) == (0.0, 0.0)


def test_t99_card_saves_its_tool_table_line_unchanged():
    """The live table's T99 entry needs no edit: shown on a Tools-tab card (the
    insert now a list choice) and saved, its line is byte for byte the same."""
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_table_io import serialize_tool
    with open(TEST_TOOL_TABLE) as fh:
        line = next(ln.rstrip("\n") for ln in fh if ln.startswith("T99 "))
    row = ToolGeometryRow(_cards()[99])
    try:
        assert row._insert_combo.currentText() == "QCTP Master Tool"
        assert serialize_tool(row.get_data()) == line
    finally:
        row.deleteLater()


# --------------------------------------------------------------------------
# The whole-program rapid replay (no rs274 needed)
# --------------------------------------------------------------------------

def _defs():
    from tools.tool_card_data import tool_card_to_tool_def
    return {n: tool_card_to_tool_def(c) for n, c in _cards().items()}


def test_replay_skips_reference_moves_but_checks_every_real_tool():
    """Same rapid straight through the bar: unchecked for T99, refused for T4.
    T99's feed through the bar removes nothing, so T4's later rapid along the
    same path is still a collision (the other tools see more material, not less)."""
    from validation.cut_regions import CanonMove
    from validation.rapid_collision import HIT_ERROR, _replay
    tools = _defs()
    bar = box(0.0, -1.0, 0.5, 0.0)                         # 1.0 dia bar, (r, z)
    through = [(0.6, -0.5), (0.0, -0.5)]
    moves = [CanonMove("rough", 99, True, through),         # reference rapid
             CanonMove("rough", 99, False, through),        # reference "cut"
             CanonMove("rough", 4, True, through)]          # real rapid
    reports = _replay(moves, tools, bar, lambda mv: False)
    assert len(reports) == 1, "the reference tool's rapid was checked, or T4's was not"
    assert reports[0].collides and reports[0].hit_depth > HIT_ERROR


def test_reference_findings_note_a_clean_reference_and_refuse_one_that_cuts():
    from validation.rapid_collision import reference_tool_findings
    tools = _defs()
    errors, notes = reference_tool_findings(tools)
    assert errors == []
    assert len(notes) == 1 and notes[0].startswith("T99 is a reference tool")
    assert "NOT checked" in notes[0]
    cutting = {**tools, 99: dataclasses.replace(tools[99], nose_radius=0.016)}
    errors, notes = reference_tool_findings(cutting)
    assert notes == [] and len(errors) == 1
    assert "T99 is marked as a reference tool" in errors[0]
    no_ref = {n: t for n, t in tools.items() if n != 99}
    assert reference_tool_findings(no_ref) == ([], [])


# --------------------------------------------------------------------------
# Through the Program tab's Generate
# --------------------------------------------------------------------------

def test_real_tool_without_geometry_is_still_refused():
    """T99's exact table entry without the reference insert is a real tool with
    no edge angles: refused before planning (campaign D8), as before F9."""
    code, _errors, _notes, raised = _generate([_profile(1, OD_SEGS, tool=99)],
                                              _resolver(**{"99": {"insert_code": "Custom"}}))
    assert code == ""
    assert any("no edge angles" in r for r in raised), raised


def test_reference_tool_with_a_cutting_geometry_is_refused():
    code, errors, _notes, _raised = _generate(
        [_profile(1, OD_SEGS, tool=99)],
        _resolver(**{"99": {"nose_radius": 0.016, "front_angle": 95.0, "back_angle": 175.0}}))
    assert code == ""
    assert any("T99 is marked as a reference tool" in e for e in errors), errors


@needs_rs274
def test_test_run_program_reaches_edit_run_with_the_reference_note():
    """The saved reference program (T99 roughing and finishing) is handed on;
    Generate and the program say T99's moves were not checked."""
    import json
    with open(os.path.join(REPO, "reference", "CAD Reference", "Engine Output",
                           "Test Run Program.json")) as fh:
        data = json.load(fh)
    from gui.program_tab import ProgramState, ProgramTab
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(_resolver())
        tab._load_program_data(data)
        tab.set_state(ProgramState.READY)
        with mock.patch.object(QMessageBox, "critical") as crit:
            tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", "") or ""
        errors = list(getattr(tab, "_program_errors", []))
        notes = list(getattr(tab, "_generate_notes", []))
        status = tab._status_label.text()
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    assert code and not errors and crit.call_count == 0, (status, errors)
    assert any(n.startswith("T99 is a reference tool") for n in notes), notes
    assert "NOT sent" not in status
    assert code.splitlines()[:2] == [
        "%", "; NOTE: T99 is a reference tool - its moves were NOT gouge/rapid-checked"]


@needs_rs274
def test_real_tool_rapid_into_material_is_refused_next_to_a_reference_tool():
    """T99 profile, then a T3 groove whose rapid runs .1 into the part: the
    groove's rapid is still checked and refuses the program."""
    code, errors, notes, _raised = _generate(
        [_profile(1, OD_SEGS, tool=99),
         _groove(2, tool=3, start_dia=0.7, z_start=-0.3, z_end=-0.35, depth=0.05)],
        _resolver())
    assert code == ""
    assert any("grooving_od" in e and "into material" in e for e in errors), errors
    assert any(n.startswith("T99 is a reference tool") for n in notes), notes
