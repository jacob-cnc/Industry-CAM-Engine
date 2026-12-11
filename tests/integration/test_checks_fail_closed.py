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


@pytest.mark.needs_rs274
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


@pytest.mark.needs_rs274
def test_rapid_check_failure_blocks_the_program():
    with mock.patch("validation.rapid_collision.check_program_rapids", side_effect=RuntimeError("boom")):
        code, errors, _ = _generate([_profile(1, OD_SEGS)])
    assert code == ""
    assert any("not checked" in e for e in errors), errors


# --------------------------------------------------------------------------
# Whole-program rapid check (campaign A4b/A4d): thread / groove blocks and the
# moves between blocks are checked against the material still there.
# --------------------------------------------------------------------------

from tests.integration.test_multiblock_program import _groove, _thread  # noqa: E402


@pytest.mark.needs_rs274
def test_groove_rapid_into_the_part_is_refused():
    """The groove says it starts at .7 but the part is .9 there: its rapid to
    'surface + clearance' (X.71) runs .1 into the part. Never checked before."""
    code, errors, crit = _generate([_profile(1, OD_SEGS),
                                    _groove(2, tool=5, start_dia=0.7, z_start=-0.3,
                                            z_end=-0.35, depth=0.05)])
    assert code == ""
    assert crit == 1
    assert any("grooving_od" in e and "into material" in e for e in errors), errors


@pytest.mark.needs_rs274
def test_thread_on_unturned_stock_is_refused():
    """A .9 thread cut first, into 1.0 stock that hasn't been turned yet."""
    code, errors, _ = _generate([_thread(1, tool=2, major=0.9), _profile(2, OD_SEGS)])
    assert code == ""
    assert any("threading_od" in e and "into material" in e for e in errors), errors


@pytest.mark.needs_rs274
def test_sensible_groove_and_thread_pass():
    code, errors, crit = _generate([_profile(1, OD_SEGS), _groove(2, tool=5, start_dia=0.9),
                                    _thread(3, tool=2)])
    assert code and not errors and crit == 0, errors


def test_profile_with_a_handless_tool_is_refused(tmp_path):
    """Campaign D9: a Custom-type card (no hand) with a nose radius used for a
    profile got a G40 contour - nose never compensated."""
    from tests.integration.test_multiblock_program import _resolver
    code, errors, _ = _generate([_profile(1, OD_SEGS, tool=3)])   # fixture T3: Custom, R.016
    assert code == ""
