"""The gouge / rapid-collision check fails CLOSED (debug campaign A4c).

Before 2026-12-08 any exception in it - including LinuxCNC's interpreter not
reaching the program end - became a hover note ("Shaded sections not shown")
and the unchecked program was handed to Edit/Run anyway.
"""

import copy
from unittest import mock

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from tests.integration.test_multiblock_program import OD_SEGS, _profile, _resolver

_app = QApplication.instance() or QApplication([])


def _generate(blocks):
    from gui.program_tab import ProgramTab, ProgramState
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(_resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        tab.set_state(ProgramState.READY)
        with mock.patch.object(QMessageBox, "critical") as crit:
            tab._on_generate_clicked()
        return (getattr(tab, "_last_gcode_text", "") or "",
                list(getattr(tab, "_program_errors", [])), crit.call_count)
    finally:
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        _app.processEvents()


def test_baseline_program_is_handed_on():
    code, errors, crit = _generate([_profile(1, OD_SEGS)])
    assert code and not errors and crit == 0


@pytest.mark.parametrize("exc_factory", [
    lambda: __import__("validation.cut_regions", fromlist=["x"]).CutRegionsUnavailable(
        "LinuxCNC's interpreter did not run the program to the end"),
    lambda: RuntimeError("boom"),
])
def test_check_failure_blocks_the_program(exc_factory):
    with mock.patch("validation.cut_regions.compute_sections", side_effect=exc_factory()):
        code, errors, crit = _generate([_profile(1, OD_SEGS)])
    assert code == "", "an unchecked program was handed to Edit/Run"
    assert crit == 1
    assert any("not checked" in e for e in errors), errors


def test_rapid_check_failure_blocks_the_program():
    with mock.patch("validation.rapid_collision.check_rapids", side_effect=RuntimeError("boom")):
        code, errors, _ = _generate([_profile(1, OD_SEGS)])
    assert code == ""
    assert any("not checked" in e for e in errors), errors
