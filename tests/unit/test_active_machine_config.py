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
                          errors=list(getattr(tab, "_program_errors", [])),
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


# ------------------------------------------- the gouge / rapid check (rs274)

needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None, reason="LinuxCNC rs274 not installed")


def _online(tmp_path, edit_table=None):
    """Online config on a copy of the repo INI and the fixture table;
    edit_table(text) -> text changes the live table."""
    ini = _live_config_dir(tmp_path)
    if edit_table is not None:
        tbl = os.path.join(os.path.dirname(ini), "live.tbl")
        text = open(tbl).read()
        open(tbl, "w").write(edit_table(text))
    return mc.resolve(stat=SimpleNamespace(ini_filename=ini), env={})


def _spy_checks(monkeypatch):
    """Record what the Program tab passes to the gouge and rapid checks."""
    from shapely.geometry import Polygon

    from validation import cut_regions, rapid_collision
    calls = []

    def sections(gcode, plan_result, outlines=(), ini_path=None, tool_table=None):
        calls.append(("sections", ini_path, tool_table))
        empty = Polygon()
        return SimpleNamespace(face=empty, rough=empty, cleanup=empty, finish=empty,
                               finished=empty, uncut=empty, gouge=empty, not_removed=empty,
                               notes=[])

    def rapids(gcode, tools, material, ini_path=None, tool_table=None):
        calls.append(("rapids", ini_path, tool_table))
        return []
    monkeypatch.setattr(cut_regions, "compute_sections", sections)
    monkeypatch.setattr(rapid_collision, "check_program_rapids", rapids)
    return calls


def test_gouge_check_gets_the_live_ini_and_table_online(tmp_path, monkeypatch):
    calls = _spy_checks(monkeypatch)
    cfg = _online(tmp_path)
    out = _generate(monkeypatch, [_profile_block()], cfg)
    assert out.code, out.errors
    assert calls == [("sections", cfg.ini_path, cfg.tool_table_path),
                     ("rapids", cfg.ini_path, cfg.tool_table_path)]


def test_gouge_check_offline_is_unchanged(monkeypatch):
    calls = _spy_checks(monkeypatch)
    out = _generate(monkeypatch, [_profile_block()], mc.resolve(stat=None, env={}))
    assert out.code, out.errors
    assert calls == [("sections", None, None), ("rapids", None, None)]   # repo INI, program's tools


def test_gouge_check_refuses_online_without_a_readable_config(tmp_path, monkeypatch):
    calls = _spy_checks(monkeypatch)
    broken = mc.resolve(stat=SimpleNamespace(ini_filename=_live_config_dir(tmp_path, table="gone.tbl")),
                        env={})
    out = _generate(monkeypatch, [_profile_block()], broken)
    assert out.code == "" and calls == []                       # never run on the repo files
    assert any("gouge / rapid check could not run" in e and "gone.tbl" in e for e in out.errors), \
        out.errors


def _fake_rs274(monkeypatch, canon="PROGRAM_END\n"):
    """rs274 stand-in: records -i and the -t table's text, writes `canon`."""
    import validation.cut_regions as cr
    seen = {}

    def run(args, **kw):
        seen["ini"] = args[args.index("-i") + 1]
        seen["table"] = open(args[args.index("-t") + 1]).read()
        open(args[-1], "w").write(canon)
        return SimpleNamespace(stdout="", stderr="", returncode=0)
    monkeypatch.setattr(cr.shutil, "which", lambda name: "rs274")
    monkeypatch.setattr(cr.subprocess, "run", run)
    return seen


def _t4():
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import load_tool_table
    return tool_card_to_tool_def(next(c for c in load_tool_table(TEST_TOOL_TABLE) if c.tool_number == 4))


def test_run_rs274_reads_the_machine_table_and_ini(tmp_path, monkeypatch):
    from validation.cut_regions import run_rs274
    cfg = _online(tmp_path, lambda t: t.replace("T4 P4 X+0.000000 Z+0.000000", "T4 P4 X+0.150000 Z+0.400000"))
    seen = _fake_rs274(monkeypatch)
    run_rs274("G0 X1 Z1\nM2\n", [_t4()], cfg.ini_path, cfg.tool_table_path)
    assert seen["ini"] == cfg.ini_path and seen["table"] == open(cfg.tool_table_path).read()
    assert "X+0.150000 Z+0.400000" in seen["table"]
    run_rs274("G0 X1 Z1\nM2\n", [_t4()])                                 # offline: as before
    assert seen["ini"] == mc.REPO_INI
    assert seen["table"] == "T4 P4 X0 Z0 D0.032000 I95.0 J175.0 Q2 ;\n"


def test_run_rs274_refuses_a_table_the_tool_check_rejects(tmp_path, monkeypatch):
    from validation.cut_regions import CutRegionsUnavailable, run_rs274
    cfg = _online(tmp_path)
    _fake_rs274(monkeypatch, 'MESSAGE("TOOL MISMATCH: program expects T4 D0.0320 Q2 - LinuxCNC has '
                             'T4 D0.0640 Q2. Fix tool table")\nPROGRAM_STOP()\n')
    with pytest.raises(CutRegionsUnavailable, match="does not match the tools this program"):
        run_rs274("M2\n", [_t4()], cfg.ini_path, cfg.tool_table_path)
    with pytest.raises(CutRegionsUnavailable, match="can't read the tool table"):
        run_rs274("M2\n", [_t4()], cfg.ini_path, str(tmp_path / "gone.tbl"))


@needs_rs274
def test_online_live_table_passes_and_rs274_reads_its_offsets(tmp_path, monkeypatch):
    """Offsets differing from the repo copy: the check runs on the live table
    (rs274 reports its offsets) and the program still passes."""
    from validation.cut_regions import run_rs274
    cfg = _online(tmp_path, lambda t: t.replace("T4 P4 X+0.000000 Z+0.000000", "T4 P4 X+0.150000 Z+0.400000"))
    out = _generate(monkeypatch, [_profile_block()], cfg)
    assert out.code, out.errors
    canon = run_rs274(out.code, [_t4()], cfg.ini_path, cfg.tool_table_path)
    offsets = [ln for ln in canon.splitlines() if "USE_TOOL_LENGTH_OFFSET" in ln]
    assert offsets and any(re.search(r"\b0\.4(000)?\b", ln) for ln in offsets), offsets


@needs_rs274
def test_online_live_table_without_the_tool_refuses(tmp_path, monkeypatch):
    cfg = _online(tmp_path, lambda t: "\n".join(ln for ln in t.splitlines() if not ln.startswith("T4 ")) + "\n")
    out = _generate(monkeypatch, [_profile_block()], cfg)
    assert out.code == ""
    assert any("gouge / rapid check could not run" in e for e in out.errors), out.errors


@needs_rs274
def test_online_live_table_with_another_nose_refuses(tmp_path, monkeypatch):
    cfg = _online(tmp_path, lambda t: t.replace("T4 P4 X+0.000000 Z+0.000000 D0.032000",
                                                "T4 P4 X+0.000000 Z+0.000000 D0.064000"))
    out = _generate(monkeypatch, [_profile_block()], cfg)
    assert out.code == ""
    assert any("does not match the tools this program" in e for e in out.errors), out.errors


# --------------------------------------------- the Tools tab: the same lookup

@pytest.fixture
def tools_tab(monkeypatch):
    from unittest.mock import Mock

    import gui.tools_tab as tt
    monkeypatch.setattr(tt, "HAS_LINUXCNC", False)
    monkeypatch.setattr(tt.Tools_Tab, "_load_settings_and_auto_load", lambda self: None)
    monkeypatch.setattr(tt.QMessageBox, "warning", Mock())
    tab = tt.Tools_Tab()
    yield tab
    tab.close()
    tab.deleteLater()
    _app.processEvents()


def test_tools_tab_live_table_is_the_machine_config_one(tools_tab, tmp_path, monkeypatch):
    ini = _live_config_dir(tmp_path)
    tools_tab._linuxcnc_stat = SimpleNamespace(ini_filename=ini)
    want = mc.resolve(stat=tools_tab._linuxcnc_stat).tool_table_path
    assert tools_tab._live_table_path() == want
    assert want == os.path.realpath(os.path.join(os.path.dirname(ini), "live.tbl"))
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    monkeypatch.setenv("INI_FILE_NAME", _live_config_dir(other_dir))       # wins, as before
    assert tools_tab._live_table_path() == mc.resolve(stat=tools_tab._linuxcnc_stat).tool_table_path
    assert os.path.dirname(tools_tab._live_table_path()) == os.path.realpath(str(other_dir / "live-config"))


@pytest.mark.parametrize("stat", [None, "missing"])
def test_tools_tab_refuses_without_the_active_config(tools_tab, tmp_path, stat):
    tools_tab._linuxcnc_stat = (None if stat is None
                                else SimpleNamespace(ini_filename=str(tmp_path / "nowhere.ini")))
    with pytest.raises(RuntimeError, match="no settings-path fallback|No settings-path fallback") as e:
        tools_tab._live_table_path()
    if stat:
        assert "nowhere.ini" in str(e.value)


def test_linuxcnc_ini_reader_is_used_where_installed(tmp_path, monkeypatch):
    """On the lathe [EMCIO] TOOL_TABLE is read with LinuxCNC's own reader."""
    import sys
    ini = _live_config_dir(tmp_path)                    # its file says live.tbl
    shutil.copy(TEST_TOOL_TABLE, os.path.join(os.path.dirname(ini), "reader.tbl"))
    fake = SimpleNamespace(ini=lambda path: SimpleNamespace(
        find=lambda sec, key: "reader.tbl" if (sec, key) == ("EMCIO", "TOOL_TABLE") else None))
    monkeypatch.setitem(sys.modules, "linuxcnc", fake)
    cfg = mc.resolve(stat=SimpleNamespace(ini_filename=ini), env={})
    assert cfg.usable and os.path.basename(cfg.tool_table_path) == "reader.tbl"
