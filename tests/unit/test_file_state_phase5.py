"""Debug campaign Phase 5 - file and state integrity (2026-12-09).

C1  Program Save writes the .ngc only for a program generated from the saved
    fields; a stale companion is moved aside, never left next to a changed part.
C2  Edit-tab Save never writes a generated program over the file opened before,
    nor G-code over a conversational .json.
C3  Run tab: a program file changed on disk is reloaded (and LinuxCNC reopens
    it) before Cycle Start / Run From - nothing starts on the old text.
C4  Run-tab polling continues while hidden until the run ends.
C5  Run From needs a powered, stopped machine (fresh state).
C6  NumericField: Enter / focus-out with an unchanged value emits nothing and
    keeps the exact stored value (also in mm).
C7  Tools tab: a startup table mismatch is shown, not only a tooltip.
"""

import copy
import json
import os
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox   # noqa: E402

_app = QApplication.instance() or QApplication([])

from hal.interface import MachineState   # noqa: E402


# ---------------------------------------------------------------------------
# C1 - Program tab Save
# ---------------------------------------------------------------------------

@pytest.fixture
def program_tab():
    from gui.program_tab import ProgramTab, ProgramState
    from tests.integration.test_multiblock_program import OD_SEGS, _profile, _resolver
    tab = ProgramTab()
    tab.set_tool_resolver(_resolver())
    tab._load_program_data({"version": 2, "blocks": [copy.deepcopy(_profile(1, OD_SEGS))]})
    tab.set_state(ProgramState.READY)
    yield tab
    from gui.components.sim_viewer import wait_for_material_workers
    wait_for_material_workers()
    tab.close()
    tab.deleteLater()
    _app.processEvents()


def _generate(tab):
    with mock.patch.object(QMessageBox, "critical"):
        tab._on_generate_clicked()


@pytest.mark.needs_rs274
def test_save_after_generate_writes_that_program(program_tab, tmp_path):
    _generate(program_tab)
    assert program_tab._last_gcode_text
    path = str(tmp_path / "part.json")
    program_tab._write_program_file(path)
    assert open(tmp_path / "part.ngc").read() == program_tab._last_gcode_text
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.needs_rs274
def test_edit_after_generate_then_save_moves_old_ngc_aside(program_tab, tmp_path):
    _generate(program_tab)
    path = str(tmp_path / "part.json")
    program_tab._write_program_file(path)
    old_ngc = open(tmp_path / "part.ngc").read()
    program_tab._stock_back_z.set_value(program_tab._stock_back_z.value() - 0.5)  # an edit
    program_tab._on_field_changed()
    with mock.patch.object(QMessageBox, "warning") as warn:
        program_tab._write_program_file(path)
    assert not (tmp_path / "part.ngc").exists()
    assert open(tmp_path / "part.ngc.stale").read() == old_ngc
    warn.assert_called_once()
    assert "renamed" in warn.call_args[0][2]


@pytest.mark.needs_rs274
def test_blocked_generate_leaves_no_program_to_save(program_tab, tmp_path):
    _generate(program_tab)
    assert program_tab._last_gcode_text
    from gui.program_tab import ProgramState
    program_tab.set_state(ProgramState.READY)
    with mock.patch("validation.rapid_collision.check_program_rapids",
                    side_effect=RuntimeError("boom")):
        _generate(program_tab)
    assert program_tab._last_gcode_text == ""
    program_tab._write_program_file(str(tmp_path / "new.json"))
    assert not (tmp_path / "new.ngc").exists()


@pytest.mark.needs_rs274
def test_resave_unchanged_program_keeps_its_ngc(program_tab, tmp_path):
    _generate(program_tab)
    path = str(tmp_path / "part.json")
    program_tab._write_program_file(path)
    program_tab._on_field_changed()             # BUILDING, but nothing edited
    with mock.patch.object(QMessageBox, "warning") as warn:
        program_tab._write_program_file(path)
    assert (tmp_path / "part.ngc").exists()
    warn.assert_not_called()


# ---------------------------------------------------------------------------
# C2 - Edit tab Save
# ---------------------------------------------------------------------------

@pytest.fixture
def edit_tab():
    from gui.edit_tab import EditTab
    t = EditTab()
    yield t
    t.close()
    t.deleteLater()
    _app.processEvents()


def test_generated_program_is_not_saved_over_the_opened_file(edit_tab, tmp_path):
    a = tmp_path / "A.ngc"
    a.write_text("G0 X1\nM2\n")
    edit_tab._load_file(str(a))
    edit_tab.receive_gcode("G0 X2 ; part B\nM2\n")
    with mock.patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as dlg:
        edit_tab._save_file()
    dlg.assert_called_once()                    # Save asks for a name
    assert a.read_text() == "G0 X1\nM2\n"


def test_gcode_never_written_over_a_json(edit_tab, tmp_path):
    j = tmp_path / "part.json"
    j.write_text('{"version": 2}')
    edit_tab.receive_gcode("G0 X1\nM2\n")
    with mock.patch.object(QMessageBox, "warning") as warn:
        assert edit_tab._write_file(str(j)) is False
    assert j.read_text() == '{"version": 2}'
    warn.assert_called_once()


def test_save_as_writes_the_file(edit_tab, tmp_path):
    out = tmp_path / "B.ngc"
    edit_tab.receive_gcode("G0 X2\nM2\n")
    with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(out), "")):
        edit_tab._save_file()
    assert out.read_text() == "G0 X2\nM2\n"
    assert edit_tab._current_file_path == str(out)


# ---------------------------------------------------------------------------
# C3 / C4 / C5 - Run tab
# ---------------------------------------------------------------------------

class _Backend:
    def __init__(self, **state):
        self._state = MachineState(machine_on=True, **state)
        self.opened = []
        self.runs = []

    state = property(lambda self: self._state)

    def set(self, **kw):
        self._state = replace(self._state, **kw)

    def poll(self):
        pass

    def program_open(self, path):
        self.opened.append(path)
        return True

    def program_run(self, start_line=0):
        self.runs.append(start_line)
        return True

    def program_step(self):
        self.runs.append("step")
        return True

    def __getattr__(self, name):            # everything else: harmless no-op
        return lambda *a, **k: None


@pytest.fixture
def run_tab():
    from gui.run_tab import RunTab
    t = RunTab()
    t._backend = _Backend()
    yield t
    t._poll_timer.stop()
    t._graphic_timer.stop()
    t.close()
    t.deleteLater()
    _app.processEvents()


PROG_A = "G20 G7 G18\nG0 X1.0 Z0.1\nG1 Z-0.5 F5\nM2\n"
PROG_B = "G20 G7 G18\nG0 X0.8 Z0.1\nG1 Z-0.9 F5\nM2\n"


def test_cycle_start_reloads_a_changed_file_and_does_not_start(run_tab, tmp_path):
    p = tmp_path / "p.ngc"
    p.write_text(PROG_A)
    run_tab._load_gcode_file(str(p))
    run_tab._backend.opened.clear()
    p.write_text(PROG_B)                         # Program/Edit tab saved over it
    assert run_tab.cycle_start("screen") == "reloaded"
    assert run_tab._backend.runs == []
    assert run_tab._gcode_text == PROG_B
    assert run_tab._backend.opened == [str(p)]   # LinuxCNC reopened the new file
    assert run_tab.cycle_start("screen") == "started"   # second press runs it


def test_unchanged_file_starts_at_once(run_tab, tmp_path):
    p = tmp_path / "p.ngc"
    p.write_text(PROG_A)
    run_tab._load_gcode_file(str(p))
    assert run_tab.cycle_start("screen") == "started"


def test_run_from_uses_the_file_on_disk(run_tab, tmp_path):
    p = tmp_path / "p.ngc"
    p.write_text(PROG_A)
    run_tab._load_gcode_file(str(p))
    p.write_text(PROG_B)
    run_tab._line_spin.setValue(3)
    with mock.patch.object(run_tab, "_confirm_resume") as confirm:
        run_tab._on_run_from_line()
    confirm.assert_not_called()
    assert run_tab._gcode_text == PROG_B and run_tab._backend.runs == []


@pytest.mark.parametrize("state, why", [
    (dict(machine_on=False), "Machine is off"),
    (dict(program_busy=True), "running or paused"),
    (dict(paused=True), "running or paused"),
])
def test_run_from_needs_a_stopped_powered_machine(run_tab, tmp_path, state, why):
    p = tmp_path / "p.ngc"
    p.write_text(PROG_A)
    run_tab._load_gcode_file(str(p))
    run_tab._backend.set(**state)
    run_tab._backend.opened.clear()
    shown = []
    run_tab.show_error = shown.append
    run_tab._line_spin.setValue(3)
    run_tab._on_run_from_line()
    assert shown and why in shown[-1]
    assert run_tab._backend.opened == [] and run_tab._backend.runs == []


def test_polling_continues_while_hidden_during_a_run(run_tab, tmp_path):
    p = tmp_path / "p.ngc"
    p.write_text(PROG_A)
    run_tab._load_gcode_file(str(p))
    run_tab.set_active(True)
    run_tab.cycle_start("screen")
    run_tab._backend.set(program_busy=True)
    run_tab._poll()
    run_tab.set_active(False)                     # operator goes to Manual
    assert run_tab._poll_timer.isActive()
    run_tab._backend.set(program_busy=False)      # program ends while hidden
    run_tab._poll()
    assert not run_tab._is_running
    assert not run_tab._poll_timer.isActive()


def test_idle_hidden_tab_stops_polling(run_tab):
    run_tab.set_active(True)
    run_tab.set_active(False)
    assert not run_tab._poll_timer.isActive()


# ---------------------------------------------------------------------------
# C6 - NumericField commits only real edits
# ---------------------------------------------------------------------------

def _field(value, unit_aware=True, decimals=4):
    from gui.components.numeric_field import NumericField, NumericFieldConfig
    f = NumericField(NumericFieldConfig(decimals=decimals, unit_aware=unit_aware,
                                        min_value=-10, max_value=10))
    f.set_value(value)
    got = []
    f.value_changed.connect(got.append)
    return f, got


def test_enter_and_focus_out_without_change_emit_nothing():
    f, got = _field(0.03125)
    f._on_editing_finished()
    f._on_editing_finished()
    assert got == [] and f.value() == 0.03125


def test_real_edit_emits_once():
    f, got = _field(0.03125)
    f.setText("0.0400")
    f._on_editing_finished()
    f._on_editing_finished()                      # focus-out after Enter
    assert got == [pytest.approx(0.04)]


def test_metric_display_does_not_drift_the_stored_inches():
    from gui.unit_state import unit_state
    f, got = _field(0.03125)
    try:
        if not unit_state.is_metric:
            unit_state.toggle()
        f._on_unit_changed("metric") if hasattr(f, "_on_unit_changed") else None
        f._set_display(f.value())                # shows 0.7938 mm (rounded)
        f._on_editing_finished()
        assert got == [] and f.value() == 0.03125
    finally:
        if unit_state.is_metric:
            unit_state.toggle()


# ---------------------------------------------------------------------------
# C7 - Tools tab startup mismatch is visible
# ---------------------------------------------------------------------------

def test_startup_table_mismatch_is_shown(tmp_path):
    from gui.tools_tab import Tools_Tab
    from tests.fixture_paths import TEST_TOOL_TABLE
    t = Tools_Tab()
    try:
        t._linuxcnc_command = mock.MagicMock()
        with mock.patch.object(t, "_live_table_path", return_value=TEST_TOOL_TABLE), \
                mock.patch.object(t, "_verify_controller_table",
                                  side_effect=RuntimeError("LinuxCNC tool IDs do not match the saved table.")):
            t._load_settings_and_auto_load()
        assert "NOT loaded" in t.startup_problem and "Press Load" in t.startup_problem
        assert "NOT LOADED" in t._button_bar._table_name_label.text()
    finally:
        t._linuxcnc_command = None
        t.close()
        t.deleteLater()
        _app.processEvents()
