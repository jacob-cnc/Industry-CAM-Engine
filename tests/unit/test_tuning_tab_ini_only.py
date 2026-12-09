"""Tuning tab takes its values from the INI only (debug campaign A6c).

Before 2026-12-08 the fields started at stale built-in defaults (step scale
8000, encoder +5080 on both joints, P 1000) and nothing loaded the INI at
construction, so "Save to INI" / "Apply Live" could write values that flip
X's encoder sign against its step sign.
"""

import os
import shutil
from unittest import mock

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from gui.commissioning.ini_io import load_ini_section

_app = QApplication.instance() or QApplication([])

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIVE_INI = os.path.join(REPO, "industry-cam.ini")


def _make(ini_path):
    from gui.commissioning.tuning_tab import TuningTab
    from hal import get_backend
    return TuningTab(get_backend(), ini_path=ini_path)


def _close(tab):
    tab._graph_timer.stop()
    tab._status_timer.stop()
    tab.close()
    tab.deleteLater()
    _app.processEvents()


@pytest.fixture
def ini_copy(tmp_path):
    p = tmp_path / "industry-cam.ini"
    shutil.copy(LIVE_INI, p)
    return str(p)


def test_fields_come_from_the_ini_at_construction(ini_copy):
    tab = _make(ini_copy)
    try:
        j0 = load_ini_section(ini_copy, "JOINT_0")
        j1 = load_ini_section(ini_copy, "JOINT_1")
        x, z = tab._x_panel.get_values(), tab._z_panel.get_values()
        assert tab._ini_loaded
        assert float(x["step_scale"]) == float(j0["STEP_SCALE"])
        assert float(x["enc_scale"]) == float(j0["ENCODER_SCALE"])
        assert float(z["step_scale"]) == float(j1["STEP_SCALE"])
        assert float(z["enc_scale"]) == float(j1["ENCODER_SCALE"])
        assert float(x["p_gain"]) == float(j0["P"])
        assert tab._btn_save.isEnabled()
    finally:
        _close(tab)


def test_save_round_trip_leaves_ini_values_unchanged(ini_copy):
    before = {s: load_ini_section(ini_copy, s)
              for s in ("JOINT_0", "JOINT_1", "AXIS_X", "AXIS_Z")}
    tab = _make(ini_copy)
    try:
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                mock.patch.object(QMessageBox, "information"), \
                mock.patch.object(QMessageBox, "warning") as warn:
            tab._save_to_ini()
        warn.assert_not_called()
    finally:
        _close(tab)
    for s, vals in before.items():
        after = load_ini_section(ini_copy, s)
        for k, v in vals.items():
            try:
                assert float(after[k]) == float(v), (s, k)
            except ValueError:
                assert after[k] == v, (s, k)


def test_no_ini_means_empty_fields_and_writes_refused(tmp_path):
    missing = str(tmp_path / "nope.ini")
    tab = _make(missing)
    try:
        assert not tab._ini_loaded
        assert all(v == "" for v in tab._x_panel.get_values().values())
        assert all(v == "" for v in tab._z_panel.get_values().values())
        assert not tab._btn_save.isEnabled()
        assert not tab._btn_apply.isEnabled()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as q, \
                mock.patch.object(QMessageBox, "warning") as warn, \
                mock.patch("gui.commissioning.tuning_tab.save_ini_value") as save:
            tab._save_to_ini()
        save.assert_not_called()
        q.assert_not_called()
        warn.assert_called_once()
    finally:
        _close(tab)


def test_apply_live_refused_before_load(tmp_path):
    tab = _make(str(tmp_path / "nope.ini"))
    try:
        tab._is_offline = False          # pretend a live HAL is attached
        with mock.patch.object(tab._pin_provider, "set_pin_value") as setp, \
                mock.patch.object(QMessageBox, "warning") as warn:
            tab._apply_live()
        setp.assert_not_called()
        warn.assert_called_once()
    finally:
        _close(tab)
