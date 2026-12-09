"""Debug campaign Phase 4 - runtime / operator interaction (2026-12-09).

B5  MDI from the GUI never waits for (or aborts) the move.
B6  A backend thread watches the red button and pauses on its own channel.
B7  Tools-tab Set X/Z: unit-aware, refused while a program has work.
B8  Refused touch-off / tool change / MDI are shown, not only logged.
B9  Every LinuxCNC error reaches the GUI, whichever poll() drained it.
B10/B11  HAL: watchdog in the E-stop chain; override knobs live in AUTO.
B12 Live pin provider reads LinuxCNC 2.9's dict pins; no halcmd subprocess.
B13 A failed HAL component is reported.
B14 AXIS_X MAX_VELOCITY <= JOINT_0 MAX_VELOCITY.
"""

import configparser
import importlib
import os
import re
import sys
import threading
import time
from types import SimpleNamespace
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QMessageBox   # noqa: E402

_app = QApplication.instance() or QApplication([])

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---------------------------------------------------------------------------
# Fake linuxcnc
# ---------------------------------------------------------------------------

FAKE = SimpleNamespace(
    MODE_MANUAL=1, MODE_AUTO=2, MODE_MDI=3,
    INTERP_IDLE=1, INTERP_READING=2, INTERP_PAUSED=3, INTERP_WAITING=4,
    EXEC_ERROR=1, EXEC_DONE=2, EXEC_WAITING_FOR_MOTION=3,
    EXEC_WAITING_FOR_MOTION_QUEUE=4, EXEC_WAITING_FOR_MOTION_AND_IO=7,
    RCS_DONE=1, RCS_EXEC=2, RCS_ERROR=3,
    STATE_ESTOP=1, STATE_ESTOP_RESET=2, STATE_OFF=3, STATE_ON=4,
    AUTO_RUN=0, AUTO_PAUSE=2, AUTO_RESUME=3, AUTO_STEP=4,
    error=RuntimeError,
)


class FakeStat:
    def __init__(self, **kw):
        self.task_state = FAKE.STATE_ON
        self.task_mode = FAKE.MODE_MANUAL
        self.interp_state = FAKE.INTERP_IDLE
        self.exec_state = FAKE.EXEC_DONE
        self.queue = 0
        self.paused = False
        self.state = FAKE.RCS_DONE
        self.__dict__.update(kw)

    def poll(self):
        pass


class FakeCmd:
    """Records commands. An MDI 'move' keeps the stat busy until finish()."""

    def __init__(self, stat, ack=FAKE.RCS_DONE, move=False):
        self.stat, self.ack, self.move = stat, ack, move
        self.calls = []
        self.waits = []

    def mode(self, m):
        self.calls.append(("mode", m))
        self.stat.task_mode = m

    def mdi(self, c):
        self.calls.append(("mdi", c))
        if self.move:
            self.stat.interp_state = FAKE.INTERP_WAITING
            self.stat.exec_state = FAKE.EXEC_WAITING_FOR_MOTION
            self.stat.queue = 1
            self.stat.state = FAKE.RCS_EXEC

    def wait_complete(self, timeout=5.0):
        self.waits.append(timeout)
        if self.move and self.calls and self.calls[-1][0] == "mdi":
            return -1                       # still moving after `timeout`
        return self.ack

    def abort(self):
        self.calls.append(("abort",))

    def auto(self, *a):
        self.calls.append(("auto",) + a)


@pytest.fixture
def lb(monkeypatch):
    monkeypatch.setitem(sys.modules, "linuxcnc", sys.modules.get("linuxcnc") or FAKE)
    monkeypatch.delitem(sys.modules, "hal.live_backend", raising=False)
    mod = importlib.import_module("hal.live_backend")
    monkeypatch.setattr(mod, "linuxcnc", FAKE)
    return mod


def _backend(lb, stat, cmd):
    b = lb.LiveBackend.__new__(lb.LiveBackend)
    b._stat, b._cmd = stat, cmd
    b._hal_comp = None
    return b


# ---------------------------------------------------------------------------
# B5 - MDI does not wait for the move, never aborts it
# ---------------------------------------------------------------------------

def test_long_mdi_move_is_sent_and_not_aborted(lb):
    st = FakeStat()
    cmd = FakeCmd(st, move=True)
    b = _backend(lb, st, cmd)
    t0 = time.monotonic()
    assert b.mdi_command("G1 Z-5 F.5") is True
    assert time.monotonic() - t0 < 0.5
    assert ("mdi", "G1 Z-5 F.5") in cmd.calls
    assert ("abort",) not in cmd.calls
    assert cmd.calls[-1] == ("mdi", "G1 Z-5 F.5")     # no MANUAL switch behind it
    assert cmd.waits[-1] <= b.MDI_ACK_S              # only the ack wait follows the MDI


def test_mode_change_refused_not_aborted_while_mdi_moves(lb):
    st = FakeStat(task_mode=FAKE.MODE_MDI, interp_state=FAKE.INTERP_WAITING,
                  exec_state=FAKE.EXEC_WAITING_FOR_MOTION, queue=2)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    b._INTERP_SETTLE_S = 0.05
    assert b.set_mode_manual() is False
    assert ("abort",) not in cmd.calls
    assert st.task_mode == FAKE.MODE_MDI


def test_stuck_mdi_without_motion_is_still_recovered(lb):
    st = FakeStat(task_mode=FAKE.MODE_MDI, interp_state=FAKE.INTERP_WAITING)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    b._INTERP_SETTLE_S = 0.05
    assert b.set_mode_manual() is True
    assert ("abort",) in cmd.calls


def test_mdi_busy_flag(lb):
    assert lb.LiveBackend._mdi_busy(FakeStat(task_mode=FAKE.MODE_MDI, queue=1))
    assert not lb.LiveBackend._mdi_busy(FakeStat(task_mode=FAKE.MODE_MDI))
    assert not lb.LiveBackend._mdi_busy(FakeStat(task_mode=FAKE.MODE_AUTO, queue=1))


def test_tool_change_is_one_block_no_long_wait(lb):
    st = FakeStat()
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    assert b.tool_change(4) is True
    assert ("mdi", "T4 M6 G43") in cmd.calls
    assert cmd.waits[-1] <= 2.0


# ---------------------------------------------------------------------------
# B8 - refusals carry a reason
# ---------------------------------------------------------------------------

def test_rejected_touch_off_reports_why(lb):
    st = FakeStat()
    b = _backend(lb, st, FakeCmd(st, ack=FAKE.RCS_ERROR))
    assert b.touch_off(1, 0.0) is False
    assert "rejected" in b.take_command_error()
    assert b.take_command_error() == ""


def test_touch_off_refused_when_machine_off(lb):
    st = FakeStat(task_state=FAKE.STATE_OFF)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    assert b.touch_off(0, 1.0) is False
    assert "not on" in b.take_command_error()
    assert not any(c[0] == "mdi" for c in cmd.calls)


def test_touch_off_refused_while_program_runs(lb):
    st = FakeStat(task_mode=FAKE.MODE_AUTO, queue=5)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    assert b.touch_off(1, 0.0) is False
    assert "busy" in b.take_command_error()
    assert cmd.calls == []


def _manual_tab(backend):
    from gui.manual.manual_tab import ManualTab
    t = ManualTab()
    t._backend = backend
    return t


def _close(t):
    for name in dir(t):
        timer = getattr(t, name, None)
        if hasattr(timer, "stop") and hasattr(timer, "timeout"):
            timer.stop()
    t.close()
    t.deleteLater()
    _app.processEvents()


def test_manual_tab_shows_a_refused_touch_off():
    backend = mock.MagicMock()
    backend.touch_off.return_value = False
    backend.take_command_error.return_value = "Touch-off Z not sent: machine is not on"
    t = _manual_tab(backend)
    try:
        got = []
        t.command_failed.connect(got.append)
        t._on_touchoff()
        assert got and "NOT set" in got[0] and "machine is not on" in got[0]
    finally:
        _close(t)


def test_manual_tab_shows_a_refused_mdi_and_keeps_the_text():
    backend = mock.MagicMock()
    backend.mdi_command.return_value = False
    backend.take_command_error.return_value = ""
    t = _manual_tab(backend)
    try:
        got = []
        t.command_failed.connect(got.append)
        t._mdi["input"].setText("G0 X1")
        t._on_mdi_send()
        assert got == ["MDI 'G0 X1' not run"]
        assert t._mdi["input"].text() == "G0 X1"
    finally:
        _close(t)


# ---------------------------------------------------------------------------
# B9 - errors are kept until the GUI takes them
# ---------------------------------------------------------------------------

def test_errors_survive_other_polls(lb):
    b = _backend(lb, FakeStat(), None)
    queue = [("e", "joint 0 following error"), None, ("e", "Unexpected realtime delay"), None, None]
    b._error = SimpleNamespace(poll=lambda: queue.pop(0))
    assert b._drain_errors() == "joint 0 following error"     # ManualTab's poll
    assert b._drain_errors() == "Unexpected realtime delay"   # another timer
    assert b._drain_errors() == ""
    assert b.take_errors() == ["joint 0 following error", "Unexpected realtime delay"]
    assert b.take_errors() == []


# ---------------------------------------------------------------------------
# B6 - red-button watcher thread
# ---------------------------------------------------------------------------

def test_pause_watcher_pauses_a_running_program_once_per_press(lb):
    st = FakeStat(task_mode=FAKE.MODE_AUTO, interp_state=FAKE.INTERP_READING, queue=3)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    pin = {"cycle-pause": False}
    b._hal_comp = pin
    b.PAUSE_WATCH_S = 0.002
    b._pause_stop = threading.Event()
    th = threading.Thread(target=b._pause_watch_loop, args=(st, cmd), daemon=True)
    th.start()
    try:
        time.sleep(0.02)
        pin["cycle-pause"] = True               # press and hold
        time.sleep(0.05)
        assert cmd.calls.count(("auto", FAKE.AUTO_PAUSE)) == 1
        pin["cycle-pause"] = False
        st.task_mode, st.queue, st.interp_state = FAKE.MODE_MANUAL, 0, FAKE.INTERP_IDLE
        time.sleep(0.02)
        pin["cycle-pause"] = True               # idle machine: nothing sent
        time.sleep(0.03)
        assert cmd.calls.count(("auto", FAKE.AUTO_PAUSE)) == 1
    finally:
        b._pause_stop.set()
        th.join(1.0)
    assert not th.is_alive()


def test_pause_watcher_never_resumes(lb):
    src = open(os.path.join(REPO, "hal", "live_backend.py")).read()
    body = src[src.index("def _pause_watch_loop"):src.index("def read_cycle_start")]
    assert "AUTO_RESUME" not in body and "AUTO_STEP" not in body


# ---------------------------------------------------------------------------
# B7 - Tools tab Set X / Set Z
# ---------------------------------------------------------------------------

def test_touch_off_bar_emits_inches_in_metric_mode():
    from gui.components.top_button_bar import TopButtonBar
    from gui.unit_state import unit_state
    bar = TopButtonBar()
    got = []
    bar.set_z_clicked.connect(got.append)
    try:
        if not unit_state.is_metric:
            unit_state.toggle()
        bar._z_spinbox.setValue(25.4)
        bar._on_set_z()
        assert got[-1] == pytest.approx(1.0)
        assert bar._z_spinbox.suffix().strip() == "mm"
        unit_state.toggle()                     # back to inch: value kept as 1.0 in
        assert bar._z_spinbox.value() == pytest.approx(1.0)
        bar._on_set_z()
        assert got[-1] == pytest.approx(1.0)
    finally:
        if unit_state.is_metric:
            unit_state.toggle()
        bar.deleteLater()


def _tools_tab_sender(monkeypatch, stat):
    import gui.tools_tab as tt
    monkeypatch.setattr(tt, "linuxcnc", FAKE, raising=False)
    cmd = FakeCmd(stat)
    obj = SimpleNamespace(_linuxcnc_command=cmd, _linuxcnc_stat=stat)
    return tt, obj, cmd


def test_tools_tab_set_refused_while_program_has_work(monkeypatch):
    st = FakeStat(task_mode=FAKE.MODE_AUTO, interp_state=FAKE.INTERP_IDLE, queue=12)
    tt, obj, cmd = _tools_tab_sender(monkeypatch, st)
    with mock.patch.object(QMessageBox, "warning") as warn:
        ok = tt.Tools_Tab._send_mdi_command(obj, "G10 L20 P1 Z0")
    assert ok is False
    assert cmd.calls == []                      # no mode switch, no MDI
    warn.assert_called_once()


def test_tools_tab_set_returns_to_manual_and_reports_rejection(monkeypatch):
    st = FakeStat()
    tt, obj, cmd = _tools_tab_sender(monkeypatch, st)
    cmd.ack = FAKE.RCS_ERROR
    with mock.patch.object(QMessageBox, "warning") as warn:
        ok = tt.Tools_Tab._send_mdi_command(obj, "G10 L20 P1 Z0")
    assert ok is False
    warn.assert_called_once()
    assert st.task_mode == FAKE.MODE_MANUAL


def test_tools_tab_set_ok(monkeypatch):
    st = FakeStat()
    tt, obj, cmd = _tools_tab_sender(monkeypatch, st)
    with mock.patch.object(QMessageBox, "warning") as warn:
        assert tt.Tools_Tab._send_mdi_command(obj, "G10 L20 P1 Z0") is True
    warn.assert_not_called()
    assert ("mdi", "G10 L20 P1 Z0") in cmd.calls and st.task_mode == FAKE.MODE_MANUAL


# ---------------------------------------------------------------------------
# B12 - LinuxCNC 2.9 dict pins, no subprocess storm
# ---------------------------------------------------------------------------

def _provider(pins):
    from gui.commissioning.pin_providers import LivePinProvider
    p = LivePinProvider.__new__(LivePinProvider)
    p._hal = SimpleNamespace(get_info_pins=lambda: pins)
    return p


def test_dict_pins_are_read_without_halcmd():
    pins = [{"NAME": "pid.x.error", "VALUE": 0.0012, "DIRECTION": 32},
            {"NAME": "halui.machine.is-on", "VALUE": True, "DIRECTION": 32}]
    p = _provider(pins)
    with mock.patch("subprocess.run") as run:
        assert p.get_pin_value("pid.x.error") == 0.0012
        assert p.get_pin_value("halui.machine.is-on") is True
        with pytest.raises(KeyError):
            p.get_pin_value("no.such.pin")
        info = p.get_pin_info("pid.x.error")
        all_pins = p.get_all_pins()
    run.assert_not_called()
    assert info.pin_type == "float" and info.direction == "OUT"
    assert {x.name for x in all_pins} == {"pid.x.error", "halui.machine.is-on"}


def test_tuple_pins_still_work():
    p = _provider([("pid.z.error", 16, 2, -0.5)])
    assert p.get_pin_value("pid.z.error") == -0.5
    assert p.get_pin_info("pid.z.error").direction == "IN"


# ---------------------------------------------------------------------------
# B13 - HAL component failure is reported
# ---------------------------------------------------------------------------

def test_failed_hal_component_is_reported(lb, monkeypatch):
    def boom(name):
        raise RuntimeError("hal_create_component: duplicate name")
    monkeypatch.setattr(lb, "hal_module", SimpleNamespace(component=boom), raising=False)
    monkeypatch.setattr(FAKE, "stat", lambda: FakeStat(), raising=False)
    monkeypatch.setattr(FAKE, "command", lambda: FakeCmd(FakeStat()), raising=False)
    monkeypatch.setattr(FAKE, "error_channel", lambda: SimpleNamespace(poll=lambda: None),
                        raising=False)
    b = lb.LiveBackend()
    assert b._hal_comp is None
    w = b.take_state_warning()
    assert "compound-slide" in w and "restart LinuxCNC" in w


# ---------------------------------------------------------------------------
# B10 / B11 / B14 - machine config
# ---------------------------------------------------------------------------

def _hal_lines():
    text = open(os.path.join(REPO, "industry-cam.hal")).read()
    return [l.split("#", 1)[0].strip() for l in text.splitlines() if l.split("#", 1)[0].strip()]


def _net(lines, name):
    for l in lines:
        parts = l.split()
        if parts[:2] == ["net", name]:
            return parts[2:]
    raise AssertionError(f"net {name} missing")


def test_watchdog_bite_latches_estop():
    lines = _hal_lines()
    assert "hm2_7i96s.0.watchdog.has_bit" in _net(lines, "estop-watchdog")
    assert "or2.estop-fault.in1" in _net(lines, "estop-watchdog")
    assert "or2.estop-fault.in0" in _net(lines, "estop-button-fault")
    assert _net(lines, "estop-fault") == ["or2.estop-fault.out", "=>", "estop-latch.0.fault-in"]
    addf = [l.split()[1] for l in lines if l.startswith("addf ")]
    assert addf.index("hm2_7i96s.0.read") < addf.index("or2.estop-fault") < addf.index("estop-latch.0")


def test_override_knobs_stay_live_in_auto():
    lines = _hal_lines()
    assert "halui.mode.is-auto" in _net(lines, "mode-is-auto")
    active = _net(lines, "program-active")
    assert active[0] == "or2.program-or-auto.out"
    assert "halui.feed-override.count-enable" in active
    addf = [l.split()[1] for l in lines if l.startswith("addf ")]
    assert addf.index("or2.program-active") < addf.index("or2.program-or-auto") < addf.index("not.program-active")
    loaded = [l for l in lines if l.startswith("loadrt or2")][0]
    for n in ("or2.program-or-auto", "or2.estop-fault"):
        assert n in loaded


def test_axis_x_velocity_within_joint():
    ini = configparser.ConfigParser(strict=False, inline_comment_prefixes=("#",))
    ini.read(os.path.join(REPO, "industry-cam.ini"))
    assert float(ini["AXIS_X"]["MAX_VELOCITY"]) <= float(ini["JOINT_0"]["MAX_VELOCITY"])
    assert float(ini["AXIS_Z"]["MAX_VELOCITY"]) <= float(ini["JOINT_1"]["MAX_VELOCITY"])


# ---------------------------------------------------------------------------
# MainWindow status poll: shows every collected error (B9), returns an idle
# MDI to MANUAL (B5), wires Manual-tab failures to the error area (B8)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def window():
    from gui.main_window import MainWindow
    w = MainWindow()
    yield w
    w.close()
    w.deleteLater()
    _app.processEvents()


def _with_state(w, monkeypatch, **kw):
    from dataclasses import replace
    base = w._backend.state
    monkeypatch.setattr(type(w._backend), "state", property(lambda self: replace(base, **kw)))
    monkeypatch.setattr(w._backend, "poll", lambda: None)


def test_status_poll_shows_errors_drained_elsewhere(window, monkeypatch):
    _with_state(window, monkeypatch)
    monkeypatch.setattr(window._backend, "take_errors",
                        lambda: ["joint 0 following error", "Unexpected realtime delay"], raising=False)
    window._poll_status_bar_inner()
    text = window._status_bar.error_label.text()
    assert "Unexpected realtime delay" in text and "+1 earlier" in text


def test_idle_mdi_returns_to_manual_busy_mdi_does_not(window, monkeypatch):
    from hal.interface import TaskMode
    calls = []
    monkeypatch.setattr(window._backend, "set_mode_manual", lambda: calls.append(1) or True)
    monkeypatch.setattr(window._backend, "take_errors", lambda: [], raising=False)
    window._mdi_idle_polls = 0
    _with_state(window, monkeypatch, task_mode=TaskMode.MDI, mdi_busy=True)
    for _ in range(4):
        window._poll_status_bar_inner()
    assert calls == []
    _with_state(window, monkeypatch, task_mode=TaskMode.MDI, mdi_busy=False)
    for _ in range(4):
        window._poll_status_bar_inner()
    assert calls == [1]


def test_manual_tab_failures_reach_the_error_area(window):
    window._manual_tab.command_failed.emit("Touch-off NOT set - work offset unchanged")
    assert "Touch-off NOT set" in window._status_bar.error_label.text()


def test_touch_off_refused_behind_a_running_mdi(lb):
    st = FakeStat(task_mode=FAKE.MODE_MDI, interp_state=FAKE.INTERP_WAITING, queue=1)
    cmd = FakeCmd(st)
    b = _backend(lb, st, cmd)
    assert b.touch_off(1, 0.0) is False
    assert "still running" in b.take_command_error()
    assert cmd.calls == []


def test_touch_off_not_finished_is_not_success(lb):
    st = FakeStat()
    b = _backend(lb, st, FakeCmd(st, ack=-1))           # wait_complete timed out
    assert b.touch_off(1, 0.0) is False
    assert "not finished" in b.take_command_error()
    st2 = FakeStat()
    b2 = _backend(lb, st2, FakeCmd(st2, ack=-1))
    assert b2.mdi_command("G1 Z-1 F1") is True         # a plain MDI may keep running
