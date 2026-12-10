"""Audit 1.4: threading limits, preview simulation and cycle time read the INI /
tool table LinuxCNC runs (hal/machine_config.py), not the checkout's, online;
offline the repo files, said once in the Generate note.

The suite never talks to a machine (tests/conftest.py blocks the linuxcnc
bindings): "online" here is a fake polled stat or INI_FILE_NAME, as LinuxCNC
sets it for the GUI it launches.
"""
import copy
import os
import re
import shutil
from types import SimpleNamespace

import pytest
from PyQt5.QtWidgets import QApplication

import hal.machine_config as mc
from tests.fixture_paths import TEST_TOOL_TABLE

_app = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_ini_env(monkeypatch):
    monkeypatch.delenv("INI_FILE_NAME", raising=False)


def _live_config_dir(tmp_path, z_max_velocity=None, table="live.tbl", emcio=True):
    """A config folder that is NOT the checkout: the repo INI, its tool table
    renamed (and optionally [AXIS_Z] MAX_VELOCITY changed)."""
    text = open(mc.REPO_INI).read()
    text = re.sub(r"(?m)^TOOL_TABLE\s*=.*$", f"TOOL_TABLE = {table}", text)
    if z_max_velocity is not None:
        head, z = text.split("[AXIS_Z]", 1)
        z = re.sub(r"(?m)^MAX_VELOCITY\s*=.*$", f"MAX_VELOCITY = {z_max_velocity}", z, count=1)
        text = head + "[AXIS_Z]" + z
    if not emcio:
        text = text.replace("[EMCIO]", "[EMCIO_GONE]")
    d = tmp_path / "live-config"
    d.mkdir()
    (d / "lathe.ini").write_text(text)
    shutil.copy(TEST_TOOL_TABLE, d / "live.tbl")
    return str(d / "lathe.ini")


# ------------------------------------------------------------- the provider

def test_offline_is_the_repo_files_and_says_so():
    cfg = mc.resolve(stat=None, env={})
    assert not cfg.online and cfg.usable
    assert (cfg.ini_path, cfg.tool_table_path) == (mc.REPO_INI, mc.REPO_TOOL_TABLE)
    assert cfg.note() == "Offline: using the repo industry-cam.ini / tool.tbl"
    # the test suite blocks the bindings: the real probe is offline too
    assert mc.active_machine_config() == cfg


def test_online_uses_the_ini_linuxcnc_reports(tmp_path):
    ini = _live_config_dir(tmp_path)
    cfg = mc.resolve(stat=SimpleNamespace(ini_filename=ini), env={})
    assert cfg.online and cfg.usable
    assert cfg.ini_path == os.path.abspath(ini)
    assert cfg.tool_table_path == os.path.realpath(os.path.join(os.path.dirname(ini), "live.tbl"))
    assert cfg.source == "linuxcnc.stat().ini_filename"
    assert ini in cfg.note() and mc.REPO_INI not in cfg.note()


def test_ini_file_name_wins_like_the_tools_tab(tmp_path):
    ini = _live_config_dir(tmp_path)
    cfg = mc.resolve(stat=SimpleNamespace(ini_filename=mc.REPO_INI), env={"INI_FILE_NAME": ini})
    assert cfg.online and cfg.ini_path == os.path.abspath(ini) and cfg.source == "INI_FILE_NAME"
    # INI_FILE_NAME alone (LinuxCNC launched this GUI) is online as well
    assert mc.resolve(stat=None, env={"INI_FILE_NAME": ini}).online


@pytest.mark.parametrize("case", ["no ini reported", "missing ini", "no EMCIO", "missing table"])
def test_online_unreadable_config_is_a_problem_never_the_repo(tmp_path, case):
    if case == "no ini reported":
        stat = SimpleNamespace(ini_filename="")
    elif case == "missing ini":
        stat = SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini"))
    elif case == "no EMCIO":
        stat = SimpleNamespace(ini_filename=_live_config_dir(tmp_path, emcio=False))
    else:
        stat = SimpleNamespace(ini_filename=_live_config_dir(tmp_path, table="gone.tbl"))
    cfg = mc.resolve(stat=stat, env={})
    assert cfg.online and not cfg.usable and cfg.problem
    assert cfg.tool_table_path != mc.REPO_TOOL_TABLE
    assert "can't be read" in cfg.note()


# ------------------------------------------------------------- the consumers

def _thread_block():
    return {"block_id": 0, "block_type": "threading_od", "tool_number": 2, "label": "Thread",
            "enabled": True, "visible": True,
            "params": {"thread_standard": "UN", "designation": "custom", "major_diameter": 0.9,
                       "pitch": 0.05, "thread_depth": 0.02706, "start_z": 0.05, "end_z": -0.5,
                       "infeed_method": "modified_flank", "num_passes": 6, "spring_passes": 1,
                       "chamfer_threads": 1.0, "num_starts": 1, "spindle_rpm": 400.0,
                       "tool_number": 2, "is_internal": False, "fit": "mid", "thread_class": "2A"}}


def _profile_block():
    return {"block_id": 0, "block_type": "od_profile", "tool_number": 4, "label": "OD profile",
            "enabled": True, "visible": True,
            "params": {"stock": {"diameter": 1.0, "x_start": 0.0, "z_start": 0.05, "z_end": -1.0,
                                 "x_park": 3.0, "z_park": 3.0, "pilot_hole_dia": 0.0, "mode": "od"},
                       "roughing": {"tool_number": 4, "doc_dia": 0.04, "feed": 0.006,
                                    "strategy": "staircase", "fin_allowance": 0.004,
                                    "peck_enabled": False, "peck_length": None, "spindle_rpm": 1200.0},
                       "finishing": {"tool_number": 4, "passes": 1, "doc_dia": 0.002, "feed": 0.003,
                                     "spindle_rpm": 1200.0, "spring_pass": False},
                       "segments": [{"type": "line", "x": 0.9, "z": 0.0, "radius": 0},
                                    {"type": "line", "x": 0.9, "z": -0.6, "radius": 0},
                                    {"type": "line", "x": 1.0, "z": -0.6, "radius": 0},
                                    {"type": "line", "x": 1.0, "z": -1.0, "radius": 0}]}}


def _generate(monkeypatch, blocks, cfg, skip_cut_check=False):
    """Generate through the real Program tab with `cfg` as the active config."""
    from gui.program_tab import ProgramState, ProgramTab
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import load_tool_table
    monkeypatch.setattr(mc, "active_machine_config", lambda: cfg)
    if skip_cut_check:      # Windows has no rs274; the gouge check is not what is tested here
        monkeypatch.setattr(ProgramTab, "_show_cut_sections",
                            lambda self: setattr(self, "_program_errors", list(self._thread_errors)))
    cards = {c.tool_number: c for c in load_tool_table(TEST_TOOL_TABLE)}
    tab = ProgramTab()
    tab.set_tool_resolver(lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None)
    tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
    tab.set_state(ProgramState.READY)
    monkeypatch.setattr("gui.program_tab.QMessageBox.critical", lambda *a, **k: None)
    tab._on_generate_clicked()
    out = SimpleNamespace(thread_errors=list(tab._thread_errors),
                          status=tab._status_label.text(), tip=tab._status_label.toolTip(),
                          sim_note=tab._sim_viewer._sim_note,
                          code=getattr(tab, "_last_gcode_text", None) or "")
    from gui.components.sim_viewer import wait_for_material_workers
    wait_for_material_workers()
    tab.close()
    tab.deleteLater()
    _app.processEvents()
    return out


def test_threading_uses_the_active_ini_values(tmp_path, monkeypatch):
    from planners.threading_planner import SYNC_SPEED_MARGIN
    same = mc.resolve(stat=SimpleNamespace(ini_filename=_live_config_dir(tmp_path)), env={})
    assert _generate(monkeypatch, [_thread_block()], same).thread_errors == []

    slow_dir = tmp_path / "slow"
    slow_dir.mkdir()
    slow = mc.resolve(stat=SimpleNamespace(ini_filename=_live_config_dir(slow_dir, z_max_velocity=0.01)),
                      env={})
    errs = _generate(monkeypatch, [_thread_block()], slow).thread_errors
    # the live INI's .01 in/s Z limit (repo: .75) refuses the 400 RPM x .05 thread
    assert any("needs Z at" in e and f"{SYNC_SPEED_MARGIN * 0.01:.3f} in/s" in e for e in errs), errs


def test_online_unreadable_ini_refuses_threading_and_labels_the_preview(tmp_path, monkeypatch):
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")), env={})
    out = _generate(monkeypatch, [_thread_block()], broken)
    assert out.code == ""                                            # not handed to Edit / Run
    assert any("threading speed can't be checked" in e and "can't be read" in e
               for e in out.thread_errors), out.thread_errors
    assert out.sim_note.startswith("Simulation unavailable")


def test_online_unreadable_ini_labels_the_cycle_time(tmp_path, monkeypatch):
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")), env={})
    out = _generate(monkeypatch, [_profile_block()], broken, skip_cut_check=True)
    assert out.code and "cycle time unavailable" in out.status
    assert broken.note() in out.tip and "Simulation unavailable" in out.sim_note


def test_offline_generate_says_repo_files_once(monkeypatch):
    out = _generate(monkeypatch, [_profile_block()], mc.resolve(stat=None, env={}),
                    skip_cut_check=True)
    assert out.code and out.tip.count(mc.OFFLINE_NOTE) == 1
    assert "unavailable" not in out.status


def test_preview_unavailable_online_without_config(tmp_path):
    from gui.components.sim_viewer import build_sim_moves
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")), env={})
    moves, note = build_sim_moves("G18 G20 G7 G90\nG0 X1.0 Z0.1\nG1 Z-0.5 F.004\nM2\n",
                                  config=broken)
    assert moves and note.startswith("Simulation unavailable") and "nowhere.ini" in note


def test_run_tab_estimate_unavailable_online_without_config(tmp_path, monkeypatch):
    from gui.run_tab import RunTab
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")), env={})
    monkeypatch.setattr(mc, "active_machine_config", lambda: broken)
    t = RunTab()
    try:
        t._gcode_text = "%\nG18 G20 G7 G90\nG0 X1.0 Z0.1\nM2\n%\n"
        t._update_estimate()
        assert t._status_time.text() == "Est. unavailable" and t._estimate is None
        assert "can't be read" in t._status_time.toolTip()
    finally:
        t.close()
        t.deleteLater()
        _app.processEvents()
