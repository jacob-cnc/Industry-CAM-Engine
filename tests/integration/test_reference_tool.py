"""Reference tools (the QCTP master, T99) and the Generate checks (feature F9).

The gouge / rapid check fails closed (campaign A4c) and needs a tool geometry;
T99 has none (D0 I0 J0), so Test Run Program was refused. A reference tool is
now an explicit property - its Tools-tab TYPE is models.tool.REFERENCE_TYPE
(owner ruling on PR #19), never its number or insert - and its moves are left
out of the checks with a note. Today's T99 ("type=custom|insert=QCTP Master
Tool") loads as that type with no table edit, and saves back byte-identical.
These tests hold the limits: every real tool is still checked, a real tool
without geometry is still refused, the reference mark can't take a tool with a
cutting geometry out of the checks, and nothing LinuxCNC reads changes.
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
# The reference mark is the TYPE, not the tool number or the insert
# --------------------------------------------------------------------------

LIVE_TOOL_TABLE = os.path.join(REPO, "tool.tbl")     # read only, never written


def _t99_lines():
    """T99's row in the frozen fixture and in the live machine table (if any)."""
    out = []
    for path in (TEST_TOOL_TABLE, LIVE_TOOL_TABLE):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                out += [pytest.param(ln.rstrip("\n"), id=os.path.relpath(path, REPO))
                        for ln in fh if ln.startswith("T99 ")]
    return out


def _words(line):
    """What LinuxCNC reads from a row: its T P X Z D I J Q words, as numbers."""
    numeric = line.split(";", 1)[0].split()
    return {w[0].upper(): float(w[1:]) for w in numeric}


def test_reference_is_marked_by_the_type_not_the_number_or_insert():
    from models.tool import REFERENCE_INSERT, REFERENCE_TYPE
    from tools.tool_card_data import tool_card_to_tool_def
    cards = _cards()
    defs = {n: tool_card_to_tool_def(c) for n, c in cards.items()}
    assert [n for n, t in defs.items() if t.is_reference] == [99]
    assert cards[99].tool_type == REFERENCE_TYPE          # migrated on load
    renumbered = dataclasses.replace(cards[99], tool_number=7)
    assert tool_card_to_tool_def(renumbered).is_reference
    # the insert string alone no longer marks anything; the type does
    as_custom = dataclasses.replace(cards[99], tool_type="Custom")
    assert as_custom.insert_code == REFERENCE_INSERT
    assert not tool_card_to_tool_def(as_custom).is_reference
    new_ref = dataclasses.replace(cards[3], tool_type=REFERENCE_TYPE, nose_radius=0.0)
    assert tool_card_to_tool_def(new_ref).is_reference


def test_reference_type_offers_no_cutting_choices():
    from models.tool import REFERENCE_INSERT, REFERENCE_TYPE
    from tools.insert_geometry_lookup import get_angles
    from tools.tool_card_data import TOOL_TYPES, TYPE_INSERTS, TYPE_ORIENTATIONS
    assert REFERENCE_TYPE in TOOL_TYPES
    assert TYPE_INSERTS[REFERENCE_TYPE] == [REFERENCE_INSERT]
    assert all(REFERENCE_INSERT not in v for k, v in TYPE_INSERTS.items() if k != REFERENCE_TYPE)
    assert TYPE_ORIENTATIONS[REFERENCE_TYPE] == [9]
    assert get_angles(REFERENCE_INSERT) == (0.0, 0.0)


@pytest.mark.parametrize("line", _t99_lines())
def test_t99_row_round_trips_byte_identical(line):
    """Migration with no table edit: T99's row (fixture AND live table) loads as
    a Reference tool and, saved unchanged - directly or through its Tools-tab
    card - is byte for byte the same line. The Tools tab saves every row on any
    card edit, so this is what keeps T99's row stable."""
    from gui.components.tool_geometry_row import ToolGeometryRow
    from models.tool import REFERENCE_TYPE
    from tools.tool_table_io import deserialize_tool, serialize_tool
    card = deserialize_tool(line)
    assert card.tool_type == REFERENCE_TYPE
    assert serialize_tool(card) == line
    row = ToolGeometryRow(card)
    try:
        assert row._type_combo.currentText() == REFERENCE_TYPE
        shown = row.get_data()
        assert serialize_tool(shown) == line
        assert (shown.x_offset, shown.z_offset, shown.x_wear, shown.z_wear) == \
            (card.x_offset, card.z_offset, card.x_wear, card.z_wear)
    finally:
        row.deleteLater()


def test_whole_fixture_table_round_trips_byte_identical(tmp_path):
    from tools.tool_table_io import load_tool_table, save_tool_table
    out = tmp_path / "tool.tbl"
    save_tool_table(load_tool_table(TEST_TOOL_TABLE), str(out))
    # text mode: the platform's line ending (\n on the lathe), same characters
    with open(TEST_TOOL_TABLE, encoding="utf-8") as fh:
        assert out.read_text(encoding="utf-8") == fh.read()


@pytest.mark.parametrize("x,z,xw,zw", [(0.0, 0.0, 0.0, 0.0), (0.123456, -1.5, 0.0005, -0.002),
                                       (-2.25, 3.000001, -0.0001, 0.0)])
@pytest.mark.parametrize("form", ["legacy", "reference", "linuxcnc_rewrite"])
def test_reference_type_never_changes_what_linuxcnc_reads(x, z, xw, zw, form):
    """For any offsets and wear, in the old form, the new form, and the order
    LinuxCNC 2.9.6 rewrites rows in (G10 L1: T P D X Z I J Q, comment kept): the
    words LinuxCNC reads come back the same after load + save, and the offsets
    the card holds are the file's totals minus the wear."""
    from tools.tool_table_io import deserialize_tool, serialize_tool
    meta = (f"ice=2|xwear={xw:.9f}|zwear={zw:.9f}|type="
            + ("reference" if form == "reference" else "custom")
            + "|insert=QCTP Master Tool|blade=0.000|desc=QCTP Master Tool")
    if form == "linuxcnc_rewrite":
        line = (f"T99  P99  D+0.000000 X{x + xw:+f} Z{z + zw:+f} I+0.000000 J+0.000000 "
                f"Q9 ;{meta}")
    else:
        line = (f"T99 P99 X{x + xw:+.6f} Z{z + zw:+.6f} D0.000000 I0.0 J0.0 Q9 ;{meta}")
    card = deserialize_tool(line)
    assert card.tool_type == "Reference"
    assert card.x_offset == pytest.approx(x, abs=1e-9) and card.z_offset == pytest.approx(z, abs=1e-9)
    saved = serialize_tool(card)
    assert _words(saved) == pytest.approx(_words(line), abs=1e-9)
    if form != "linuxcnc_rewrite":
        assert saved == line
    assert len((saved + "\n").encode()) < 256


def test_choosing_reference_on_a_card_hides_and_clears_the_cutting_fields():
    """A new Reference tool: the card asks only for number, offsets, wear and
    description, clears its nose radius / angles, and saves type=reference
    without touching its offsets."""
    from gui.components.tool_geometry_row import ToolGeometryRow
    from models.tool import REFERENCE_TYPE
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import serialize_tool
    t4 = _cards()[4]
    row = ToolGeometryRow(dataclasses.replace(t4, x_offset=0.25, z_offset=-1.125))
    try:
        assert not row._nose_radius_field.isHidden()
        row._type_combo.setCurrentText(REFERENCE_TYPE)
        for w in (row._insert_combo, row._orient_combo, row._params_container,
                  row._orientation_graphic, row._custom_insert_edit):
            assert w.isHidden()
        for w in (row._x_offset_field, row._z_offset_field, row._wear_x_field,
                  row._wear_z_field, row._desc_edit, row._tool_number_spin):
            assert not w.isHidden()
        data = row.get_data()
        assert (data.nose_radius, data.front_angle, data.back_angle) == (0.0, 0.0, 0.0)
        assert (data.x_offset, data.z_offset) == (0.25, -1.125)
        assert data.orientation == 9 and not data.legacy_reference
        assert tool_card_to_tool_def(data).is_reference
        line = serialize_tool(data)
        assert "type=reference" in line and " D0.000000 I0.0 J0.0 Q9 " in line
        assert _words(line)["X"] == pytest.approx(0.25 + t4.x_wear)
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
    assert "T99 is a Reference tool" in errors[0]
    no_ref = {n: t for n, t in tools.items() if n != 99}
    assert reference_tool_findings(no_ref) == ([], [])


# --------------------------------------------------------------------------
# Through the Program tab's Generate
# --------------------------------------------------------------------------

def test_real_tool_without_geometry_is_still_refused():
    """T99's exact table entry with the Custom type is a real tool with
    no edge angles: refused before planning (campaign D8), as before F9."""
    code, _errors, _notes, raised = _generate([_profile(1, OD_SEGS, tool=99)],
                                              _resolver(**{"99": {"tool_type": "Custom"}}))
    assert code == ""
    assert any("no edge angles" in r for r in raised), raised


def test_reference_tool_with_a_cutting_geometry_is_refused():
    code, errors, _notes, _raised = _generate(
        [_profile(1, OD_SEGS, tool=99)],
        _resolver(**{"99": {"nose_radius": 0.016, "front_angle": 95.0, "back_angle": 175.0}}))
    assert code == ""
    assert any("T99 is a Reference tool" in e for e in errors), errors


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


def _reference_blocks(kind):
    """One groove or thread block (OD or ID) cut with T99, the fixture's Reference tool."""
    from tests.integration.test_multiblock_program import _thread
    if kind == "groove_od":
        return [_groove(1, tool=99)]
    if kind == "groove_id":
        return [_groove(1, tool=99, internal=True, start_dia=0.4, z_start=-0.3,
                        z_end=-0.35, depth=0.04)]
    block = _thread(1, tool=99, major=0.5 if kind == "thread_id" else 0.9, end_z=-0.4)
    if kind == "thread_id":
        block["block_type"] = "threading_id"
        block["params"]["is_internal"] = True
    return [block]


@pytest.mark.parametrize("kind", ["groove_od", "groove_id", "thread_od", "thread_id"])
def test_reference_tool_is_refused_on_groove_and_thread_blocks(kind, monkeypatch):
    """Gate 2026-12-09: a Reference tool's moves are not gouge/rapid-checked, so
    only a profile block may use one. A groove or thread with T99 is refused
    before planning (the planners must never run)."""
    from planners.grooving_planner import GroovingPlanner
    from planners.threading_planner import ThreadingPlanner

    def _no_planning(*a, **k):
        raise AssertionError("planned before the reference tool was refused")
    # Generate plans a groove through corner_plunge_positions (F18); the
    # groove panel's plunge count preview calls compute_plunge_positions.
    monkeypatch.setattr(GroovingPlanner, "corner_plunge_positions", _no_planning)
    monkeypatch.setattr(ThreadingPlanner, "plan_thread", _no_planning)
    assert _resolver()(99).is_reference
    code, _errors, _notes, exceptions = _generate(_reference_blocks(kind), _resolver())
    assert not code
    role = "grooving" if kind.startswith("groove") else "threading"
    assert exceptions == [
        "T99 is a reference tool; reference tools are only allowed in profile blocks, "
        f"whose moves are not gouge-checked. Pick a real {role} tool."], exceptions


def test_test_run_program_passes_the_block_tool_checks():
    """Test Run Program (T99 profile blocks) is not refused by any block tool
    check. Its hand-off to Edit/Run needs rs274 and is checked in
    test_test_run_program_reaches_edit_run_with_the_reference_note."""
    import json
    from gui.components.error_dialog import GenerationErrorDialog
    from gui.program_tab import ProgramState, ProgramTab
    with open(os.path.join(REPO, "reference", "CAD Reference", "Engine Output",
                           "Test Run Program.json")) as fh:
        data = json.load(fh)
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(_resolver())
        tab._load_program_data(data)
        tab.set_state(ProgramState.READY)
        with mock.patch.object(QMessageBox, "critical"), \
                mock.patch.object(GenerationErrorDialog, "show_exception") as exc_dlg:
            tab._on_generate_clicked()
        errors = list(getattr(tab, "_program_errors", []))
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    assert exc_dlg.call_count == 0, [str(c.args[0]) for c in exc_dlg.call_args_list]
    assert not any("reference tool" in e for e in errors), errors


@needs_rs274
def test_real_tool_rapid_into_material_is_refused_next_to_a_reference_tool():
    """T99 profile, then a T5 groove whose rapid runs .1 into the part: the
    groove's rapid is still checked and refuses the program. (T5 is the
    fixture's Grooving/Parting tool: since F18 a groove needs a grooving tool.)"""
    code, errors, notes, _raised = _generate(
        [_profile(1, OD_SEGS, tool=99),
         _groove(2, tool=5, start_dia=0.7, z_start=-0.3, z_end=-0.35, depth=0.05)],
        _resolver())
    assert code == ""
    assert any("grooving_od" in e and "into material" in e for e in errors), errors
    assert any(n.startswith("T99 is a reference tool") for n in notes), notes


# --------------------------------------------------------------------------
# Review of PR #19: the legacy migration is ONLY the known T99 row
# --------------------------------------------------------------------------

_LEGACY_META = ("ice=2|xwear=0|zwear=0|type=custom|insert=QCTP Master Tool|blade=0|"
                "desc=Real custom tool")
# The reviewer's probe: a real tool T4 given the QCTP master's insert.
REVIEW_T4 = f"T4 P4 X+0 Z+0 D0 I0 J0 Q9 ;{_LEGACY_META}"


@pytest.mark.parametrize("line", [
    REVIEW_T4,
    f"T7 P7 X+0 Z+0 D0 I0 J0 Q9 ;{_LEGACY_META}",                 # another number
    f"T99 P99 X+0 Z+0 D0.032 I0 J0 Q9 ;{_LEGACY_META}",           # has a nose radius
    f"T99 P99 X+0 Z+0 D0 I95 J175 Q2 ;{_LEGACY_META}",            # has edge angles
])
def test_legacy_looking_rows_other_than_t99_load_as_real_tools(line):
    from models.tool import REFERENCE_TYPE
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool, serialize_tool
    card = deserialize_tool(line)
    assert card.tool_type == "Custom" and card.tool_type != REFERENCE_TYPE
    assert not card.legacy_reference
    tdef = tool_card_to_tool_def(card)
    assert not tdef.is_reference and tdef.reference_insert_on_real_tool
    assert "type=custom|insert=QCTP Master Tool" in serialize_tool(card)   # unchanged form


def test_review_t4_probe_rapid_through_stock_fails_closed():
    """The reviewer's replay: loaded from its row, T4 is a real tool. With D0 I0
    J0 it sweeps a hairline that can never 'collide', so the replay refuses to
    pass it (it gave zero reports, i.e. a pass, before the fix)."""
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    from validation.cut_regions import CanonMove, CutRegionsUnavailable
    from validation.rapid_collision import _replay
    t4 = tool_card_to_tool_def(deserialize_tool(REVIEW_T4))
    with pytest.raises(CutRegionsUnavailable, match="T4 has no nose radius or edge angles"):
        _replay([CanonMove("rough", 4, True, [(0.6, -0.5), (0.0, -0.5)])],
                {4: t4}, box(0.0, -1.0, 0.5, 0.0), lambda mv: False)


def test_review_t4_with_geometry_rapid_through_stock_collides():
    """Same row with the fixture T4's real geometry (and still the QCTP insert
    name): checked as a real tool, its rapid through the bar collides."""
    import dataclasses as dc
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    from validation.cut_regions import CanonMove
    from validation.rapid_collision import HIT_ERROR, _replay
    real = _cards()[4]
    card = dc.replace(deserialize_tool(REVIEW_T4), nose_radius=real.nose_radius,
                      front_angle=real.front_angle, back_angle=real.back_angle,
                      orientation=real.orientation)
    t4 = tool_card_to_tool_def(card)
    assert not t4.is_reference
    reports = _replay([CanonMove("rough", 4, True, [(0.6, -0.5), (0.0, -0.5)])],
                      {4: t4}, box(0.0, -1.0, 0.5, 0.0), lambda mv: False)
    assert len(reports) == 1 and reports[0].collides and reports[0].hit_depth > HIT_ERROR


def test_review_t4_probe_is_refused_by_generate_with_the_hint():
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    t4 = tool_card_to_tool_def(deserialize_tool(REVIEW_T4))
    base = _resolver()
    code, _errors, _notes, raised = _generate([_profile(1, OD_SEGS, tool=4)],
                                              lambda n: t4 if n == 4 else base(n))
    assert code == ""
    assert any("no edge angles" in r and "checked as a real cutting tool" in r
               for r in raised), raised


def test_reference_insert_on_a_real_tool_is_a_generate_note():
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    from validation.rapid_collision import reference_tool_findings
    t4 = tool_card_to_tool_def(deserialize_tool(REVIEW_T4))
    errors, notes = reference_tool_findings({4: t4})
    assert errors == [] and len(notes) == 1
    assert "checked as a real cutting tool" in notes[0] and "set its type to Reference" in notes[0]


def test_reference_insert_on_a_real_tool_warns_on_its_card():
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_table_io import deserialize_tool, serialize_tool
    row = ToolGeometryRow(deserialize_tool(REVIEW_T4))
    try:
        assert row._type_combo.currentText() == "Custom"
        assert "checked as a real cutting tool" in row._insert_note.text()
        assert serialize_tool(row.get_data()) == serialize_tool(deserialize_tool(REVIEW_T4))
    finally:
        row.deleteLater()


@pytest.mark.parametrize("type_key", ["referenc", "Reference", "REFERENCE", "reference ",
                                      "", "bogus"])
def test_unknown_type_value_is_never_a_reference_tool(type_key):
    """Only the exact key 'reference' (written by this build) or the known T99
    row makes a reference tool; anything else is a checked, cutting type."""
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    line = (f"T99 P99 X+0 Z+0 D0 I0 J0 Q9 ;ice=2|xwear=0|zwear=0|type={type_key}|"
            f"insert=QCTP Master Tool|blade=0|desc=x")
    card = deserialize_tool(line)
    assert card.tool_type == "Turning RH"
    assert not tool_card_to_tool_def(card).is_reference


def test_explicit_reference_type_works_at_any_number():
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    card = deserialize_tool("T12 P12 X+0.1 Z-0.2 D0 I0 J0 Q9 ;ice=2|xwear=0|zwear=0|"
                            "type=reference|insert=QCTP Master Tool|blade=0|desc=x")
    assert card.tool_type == "Reference" and not card.legacy_reference
    assert tool_card_to_tool_def(card).is_reference


# --------------------------------------------------------------------------
# Review of PR #19 (SHOULDs): a changed migrated T99 stays Reference; the
# no-geometry refusal says what a cutting tool needs
# --------------------------------------------------------------------------

@pytest.mark.parametrize("line", _t99_lines())
@pytest.mark.parametrize("change", [
    {"tool_number": 98}, {"x_offset": 0.0125}, {"z_offset": -0.5},
    {"description": "QCTP master, re-set"}])
def test_changed_migrated_t99_stays_reference_after_save_and_reload(line, change):
    """Renumbered (T99 -> T98), re-offset or re-described: saved as
    type=reference, so it reloads as Reference (the legacy rule needs T99)."""
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool, serialize_tool
    card = deserialize_tool(line)
    assert card.legacy_reference
    saved = serialize_tool(dataclasses.replace(card, **change))
    assert "type=reference" in saved and "type=custom" not in saved
    back = deserialize_tool(saved)
    assert back.tool_type == "Reference" and not back.legacy_reference
    assert tool_card_to_tool_def(back).is_reference
    for k, v in change.items():
        assert getattr(back, k) == pytest.approx(v) if isinstance(v, float) else getattr(back, k) == v
    if "tool_number" in change:
        assert saved.startswith("T98 P98 ")


def test_renumbered_t99_on_its_card_stays_reference(tmp_path):
    """Through the Tools-tab card and the table file: T99 renumbered to T98,
    saved, reloaded -> still Reference, offsets unchanged."""
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_table_io import load_tool_table, save_tool_table
    cards = _cards()
    row = ToolGeometryRow(cards[99])
    try:
        row._tool_number_spin.setValue(98)
        edited = row.get_data()
    finally:
        row.deleteLater()
    assert edited.tool_number == 98
    out = tmp_path / "tool.tbl"
    save_tool_table([c for n, c in cards.items() if n != 99] + [edited], str(out))
    back = {c.tool_number: c for c in load_tool_table(str(out))}
    assert 99 not in back and back[98].tool_type == "Reference"
    assert (back[98].x_offset, back[98].z_offset) == (cards[99].x_offset, cards[99].z_offset)


def test_no_geometry_refusal_says_blade_width_is_not_enough():
    """A parting blade stored as D0 I0 J0 with a blade width (as in the old
    reference/Hardware Integration Resources/tool.tbl) is refused, and the
    message says a nose radius or edge angles is what the rapid check needs."""
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import deserialize_tool
    from validation.cut_regions import CanonMove, CutRegionsUnavailable
    from validation.rapid_collision import _replay
    blade = tool_card_to_tool_def(deserialize_tool(
        "T5 P5 X+0 Z+0 D0 I0 J0 Q6 ;ice=2|xwear=0|zwear=0|type=grooving_parting|"
        "insert=Grooving|blade=0.125|desc=Parting"))
    with pytest.raises(CutRegionsUnavailable) as exc:
        _replay([CanonMove("rough", 5, True, [(0.6, -0.5), (0.0, -0.5)])],
                {5: blade}, box(0.0, -1.0, 0.5, 0.0), lambda mv: False)
    msg = str(exc.value)
    assert "nose radius (D) or edge angles (I/J)" in msg
    assert "blade width alone is not enough" in msg


def test_no_geometry_real_tool_card_shows_the_refusal():
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_table_io import deserialize_tool
    row = ToolGeometryRow(deserialize_tool(
        "T5 P5 X+0 Z+0 D0 I0 J0 Q6 ;ice=2|xwear=0|zwear=0|type=grooving_parting|"
        "insert=Custom|blade=0.125|desc=Parting"))
    try:
        assert "blade width alone is not enough" in row._insert_note.text()
    finally:
        row.deleteLater()
    ref = ToolGeometryRow(_cards()[99])
    try:
        assert "blade width alone" not in ref._insert_note.text()
    finally:
        ref.deleteLater()
