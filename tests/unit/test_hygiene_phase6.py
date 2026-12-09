"""Debug campaign Phase 6 - hygiene (2026-12-09).

E5  hal/constants.py and the Help tab read the INI (no drifted hand copies).
E7  Z FERROR graph limits from [JOINT_1]; atomic INI writes; SUBROUTINE_PATH
    not pointing at a missing directory; engine commit in the G-code header;
    metric G21 detected without an N number; one producer for the state chip.
(E3 backup rotation: tests/unit/test_tool_table_io.py.)
"""

import configparser
import os
import re
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication   # noqa: E402

_app = QApplication.instance() or QApplication([])

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ini():
    cp = configparser.ConfigParser(strict=False, interpolation=None,
                                   inline_comment_prefixes=("#", ";"))
    cp.optionxform = str
    cp.read(os.path.join(REPO, "industry-cam.ini"))
    return cp


def test_constants_match_the_ini(monkeypatch):
    monkeypatch.delenv("INI_FILE_NAME", raising=False)
    import hal.constants as c
    ini = _ini()
    f = lambda s, k: float(ini[s][k])
    assert c.X_MIN_LIMIT == 2 * f("JOINT_0", "MIN_LIMIT")
    assert c.X_MAX_LIMIT == 2 * f("JOINT_0", "MAX_LIMIT")
    assert (c.Z_MIN_LIMIT, c.Z_MAX_LIMIT) == (f("JOINT_1", "MIN_LIMIT"), f("JOINT_1", "MAX_LIMIT"))
    assert c.X_MAX_VELOCITY == f("AXIS_X", "MAX_VELOCITY")
    assert c.PID_P == f("JOINT_0", "P") and c.FERROR == f("JOINT_0", "FERROR")
    assert c.X_STEP_SCALE == f("JOINT_0", "STEP_SCALE") < 0
    assert c.ENCODER_SPINDLE == 4 and c.ENCODER_X_LINEAR == 1 and c.ENCODER_Z_LINEAR == 0


def test_ini_reader_falls_back(tmp_path):
    from hal.ini_values import ini_num
    p = tmp_path / "x.ini"
    p.write_text("[JOINT_0]\nP = 77  # note\n")
    assert ini_num("JOINT_0", "P", 1.0, path=str(p)) == 77.0
    assert ini_num("JOINT_0", "D", 0.5, path=str(p)) == 0.5
    assert ini_num("NOPE", "P", 2.0, path=str(tmp_path / "missing.ini")) == 2.0


def test_help_tables_come_from_the_ini():
    from gui.help_tab import HELP_CONTENT
    pages = dict(HELP_CONTENT["Machine Info"])
    pid = re.sub("<[^>]+>", " ", pages["PID Tuning"])
    axis = re.sub("<[^>]+>", " ", pages["Axis Limits"])
    ini = _ini()
    assert ini["JOINT_0"]["P"].split()[0] in pid and ini["JOINT_1"]["P"].split()[0] in pid
    assert "-54186.667" in pid
    assert "11.9" in axis and "@@" not in pages["Axis Limits"] + pages["PID Tuning"]
    trouble = " ".join(h for _t, h in HELP_CONTENT["Troubleshooting"])
    assert "Quick fix: negate ENCODER_SCALE" not in trouble
    assert "Do NOT just negate ENCODER_SCALE" in trouble


def test_z_trace_uses_z_limits():
    from gui.commissioning.tuning_graph import FollowingErrorGraph
    g = FollowingErrorGraph()
    g.set_ferror_limits(0.1, 0.05, 0.2, 0.1)
    lim = g._limits()
    assert [(a, b) for a, b, _c in lim] == [(0.1, 0.05), (0.2, 0.1)]
    g.set_ferror_limits(0.1, 0.05, 0.1, 0.05)
    assert len(g._limits()) == 1


def test_ini_write_is_atomic(tmp_path):
    from gui.commissioning.ini_io import save_ini_value
    p = tmp_path / "m.ini"
    p.write_text("[JOINT_0]\nP = 125\nD = .002\n")
    with mock.patch("os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            save_ini_value(str(p), "JOINT_0", "P", "130")
    assert p.read_text() == "[JOINT_0]\nP = 125\nD = .002\n"       # untouched
    save_ini_value(str(p), "JOINT_0", "P", "130")
    assert "P = 130" in p.read_text() and "D = .002" in p.read_text()
    assert not list(tmp_path.glob(".*tmp"))


def test_subroutine_path_exists_or_is_off():
    sec = _ini()["RS274NGC"]
    path = sec.get("SUBROUTINE_PATH")
    assert path is None or os.path.isdir(path)


def test_header_names_the_engine():
    from outputs.engine_version import header_line, engine_version
    line = header_line()
    assert line.startswith("; Engine: ") and len(line) < 255
    v = engine_version()
    assert v == "unknown" or re.match(r"^\S+@[0-9a-f]{4,}", v)


def test_metric_detected_without_n_numbers():
    from gui.run_tab import RunTab
    t = RunTab()
    try:
        t._backend = mock.MagicMock()
        t._backend.get_tool_entry.return_value = None
        seen = []
        orig = re.search

        def spy(pattern, text, *a, **k):
            m = orig(pattern, text, *a, **k)
            if "G21" in pattern:
                seen.append(bool(m))
            return m
        t._gcode_text = "%\nG21 G7 G18\n; --- tool check: program generated for T1 D0.800000 Q3 ---\nM2\n"
        with mock.patch("gui.run_tab.re.search", side_effect=spy):
            t.tool_table_problems()
        assert seen == [True]
        seen.clear()
        t._gcode_text = "%\n; G21 would be metric\nG20 G7\n; --- tool check: program generated for T1 D0.031 Q3 ---\n"
        with mock.patch("gui.run_tab.re.search", side_effect=spy):
            t.tool_table_problems()
        assert seen == [False]
    finally:
        t.close()
        t.deleteLater()
        _app.processEvents()


def test_state_chip_has_one_producer():
    src = open(os.path.join(REPO, "gui", "main_window.py")).read()
    assert "state_changed.connect(\n            self._status_bar.update_state" not in src
    assert not re.search(r"state_changed\.connect\(\s*self\._status_bar\.update_state", src)
