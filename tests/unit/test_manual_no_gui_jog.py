"""Manual tab jog policy (owner decisions 2026-12-08).

- No GUI jogging at all: the arrow keys must never start a jog. The hardware
  MPG handwheels are the jog interface.
- The compound slide runs in the explicitly named COMPOUND_JOG_MODE_INDEX
  ("Medium", a velocity mode), and choosing a velocity mode while compound is
  active must not kick the operator out of compound mode.
"""

from unittest import mock

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QApplication

from hal.constants import (
    COMPOUND_JOG_MODE_INDEX, DEFAULT_JOG_MODE_INDEX, JOG_MODES,
)

_app = QApplication.instance() or QApplication([])


@pytest.fixture
def tab():
    from gui.manual.manual_tab import ManualTab
    t = ManualTab()
    yield t
    for name in dir(t):
        timer = getattr(t, name, None)
        if hasattr(timer, "stop") and hasattr(timer, "timeout"):
            timer.stop()
    t.close()
    t.deleteLater()
    _app.processEvents()


def test_compound_mode_constant_is_medium_velocity():
    label, is_velocity = JOG_MODES[COMPOUND_JOG_MODE_INDEX]
    assert label == "Medium"
    assert is_velocity is True


@pytest.mark.parametrize("key", [Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right])
def test_arrow_keys_do_not_jog(tab, key):
    be = tab._backend
    with mock.patch.object(be, "jog_continuous") as jc, \
            mock.patch.object(be, "jog_increment") as ji, \
            mock.patch.object(be, "jog_stop") as js:
        tab.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
        tab.keyReleaseEvent(QKeyEvent(QEvent.KeyRelease, key, Qt.NoModifier))
    jc.assert_not_called()
    ji.assert_not_called()
    js.assert_not_called()


def test_manual_tab_has_no_jog_speed_control(tab):
    assert "jog_vel_spin" not in tab._jog
    assert not hasattr(tab, "_jog_start")
    assert not hasattr(tab, "_jog_end")


def _activate_compound(tab):
    # The mock backend is shared across the suite; earlier tests can leave it
    # machine-off or out of MANUAL. This test is about the jog-mode choice,
    # not the interlocks, so clear the interlock explicitly.
    be = tab._backend
    with mock.patch.object(type(be), "compound_routing_available", True, create=True), \
            mock.patch.object(be, "set_compound_routing", return_value=True, create=True), \
            mock.patch.object(tab, "_compound_interlock_reason", return_value=None):
        tab._compound_activate()


@pytest.mark.parametrize("start_idx", range(len(JOG_MODES)))
def test_compound_activation_selects_named_mode(tab, start_idx):
    tab._jog["jog_inc_combo"].setCurrentIndex(start_idx)
    _activate_compound(tab)
    assert tab._compound_active
    assert tab._jog["jog_inc_combo"].currentIndex() == COMPOUND_JOG_MODE_INDEX
    assert tab._jog_increment_idx == COMPOUND_JOG_MODE_INDEX


def test_velocity_mode_change_keeps_compound_active(tab):
    _activate_compound(tab)
    assert tab._compound_active
    fast = next(i for i, (lbl, _) in enumerate(JOG_MODES) if lbl == "Fast")
    tab._jog["jog_inc_combo"].setCurrentIndex(fast)
    assert tab._compound_active
    assert tab._jog_increment_idx == fast


def test_startup_default_mode_unchanged():
    assert JOG_MODES[DEFAULT_JOG_MODE_INDEX][0] == "Medium"
