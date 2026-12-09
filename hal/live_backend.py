"""Live backend connecting to LinuxCNC via the Python API.

This module is only importable on Linux with LinuxCNC installed.
The factory (hal/factory.py) handles the import guard.

Wraps linuxcnc.stat, linuxcnc.command, and linuxcnc.error_channel
into the HALBackend interface.

Also creates a userspace HAL component for compound slide muxing.
"""

import logging
import importlib.util as _ilu
import os
import subprocess
import time
from typing import Tuple
import linuxcnc

# Load system hal.so explicitly so the project's hal/ package in PYTHONPATH
# doesn't shadow it. Only available inside the LinuxCNC RT environment.
try:
    _spec = _ilu.spec_from_file_location(
        "hal_sys", "/usr/lib/python3/dist-packages/hal.py"
    )
    hal_module = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(hal_module)
except Exception:
    hal_module = None
del _ilu, _spec

logger = logging.getLogger(__name__)

from hal.interface import (
    HALBackend, MachineState, AxisState, SpindleState,
    InterpState, TaskMode, TaskState, HomingState, SpindleDirection,
)
from hal.constants import (
    X_MIN_LIMIT, X_MAX_LIMIT,
    Z_MIN_LIMIT, Z_MAX_LIMIT,
)


# LinuxCNC constant mappings
_TASK_STATE_MAP = {
    linuxcnc.STATE_ESTOP: TaskState.ESTOP,
    linuxcnc.STATE_ESTOP_RESET: TaskState.ESTOP_RESET,
    linuxcnc.STATE_OFF: TaskState.OFF,
    linuxcnc.STATE_ON: TaskState.ON,
}

_TASK_MODE_MAP = {
    linuxcnc.MODE_MANUAL: TaskMode.MANUAL,
    linuxcnc.MODE_AUTO: TaskMode.AUTO,
    linuxcnc.MODE_MDI: TaskMode.MDI,
}

_INTERP_MAP = {
    linuxcnc.INTERP_IDLE: InterpState.IDLE,
    linuxcnc.INTERP_READING: InterpState.READING,
    linuxcnc.INTERP_PAUSED: InterpState.PAUSED,
    linuxcnc.INTERP_WAITING: InterpState.WAITING,
}


class LiveBackend(HALBackend):
    """Real LinuxCNC backend using the Python API.

    Connects to the running LinuxCNC instance via NML shared memory.
    Requires LinuxCNC to be running (launched via INI file).

    Also creates a userspace HAL component 'compound-slide' with pins
    for MPG count reading and compound jog output.
    """

    def __init__(self):
        self._stat = linuxcnc.stat()
        self._cmd = linuxcnc.command()
        self._error = linuxcnc.error_channel()
        self._state = MachineState()
        self._connected = False

        # MPG encoder counts (read from HAL pins each poll cycle)
        self._mpg_x_counts = 0
        self._mpg_z_counts = 0

        # Create compound-slide HAL component
        self._hal_comp = None
        try:
            self._hal_comp = hal_module.component("compound-slide")
            # Input pins — MPG encoder counts
            self._hal_comp.newpin("mpg-x-in", hal_module.HAL_S32, hal_module.HAL_IN)
            self._hal_comp.newpin("mpg-z-in", hal_module.HAL_S32, hal_module.HAL_IN)
            # Per-joint jog scales (from mux8) — compound converts path motion
            # to each joint's counts with that joint's own scale.
            self._hal_comp.newpin("x-jog-scale", hal_module.HAL_FLOAT, hal_module.HAL_IN)
            self._hal_comp.newpin("z-jog-scale", hal_module.HAL_FLOAT, hal_module.HAL_IN)
            # Gates joint/axis jog-enable FALSE while the jog-counts mux switches
            self._hal_comp.newpin("jog-inhibit", hal_module.HAL_BIT, hal_module.HAL_OUT)
            # Spindle feedback for display (netted to spindle-vel / spindle-at-speed)
            self._hal_comp.newpin("spindle-rps", hal_module.HAL_FLOAT, hal_module.HAL_IN)
            self._hal_comp.newpin("spindle-at-speed", hal_module.HAL_BIT, hal_module.HAL_IN)
            # Green cycle button (debounced) — GUI starts programs from it
            self._hal_comp.newpin("cycle-start", hal_module.HAL_BIT, hal_module.HAL_IN)
            # Red cycle-pause button (debounced). The GUI pauses from it so the
            # button does not depend on halui being alive and responsive — see
            # read_cycle_pause() for why halui alone is not enough.
            self._hal_comp.newpin("cycle-pause", hal_module.HAL_BIT, hal_module.HAL_IN)
            # Single block (Run tab): read by HAL so the green button steps
            # instead of resuming (industry-cam.hal section 10).
            self._hal_comp.newpin("single-block", hal_module.HAL_BIT, hal_module.HAL_OUT)
            # Control pins — written by GUI
            self._hal_comp.newpin("compound-enable", hal_module.HAL_BIT, hal_module.HAL_OUT)
            self._hal_comp.newpin("compound-angle", hal_module.HAL_FLOAT, hal_module.HAL_OUT)
            # Output pins — decomposed jog counts written by GUI
            self._hal_comp.newpin("x-jog-counts", hal_module.HAL_S32, hal_module.HAL_OUT)
            self._hal_comp.newpin("z-jog-counts", hal_module.HAL_S32, hal_module.HAL_OUT)
            # MPG scale select pins — wired to mux8.jogscale-*.sel0/sel1/sel2 via _connect_scale_select_pins
            self._hal_comp.newpin("mpg-scale-sel0", hal_module.HAL_BIT, hal_module.HAL_OUT)
            self._hal_comp.newpin("mpg-scale-sel1", hal_module.HAL_BIT, hal_module.HAL_OUT)
            self._hal_comp.newpin("mpg-scale-sel2", hal_module.HAL_BIT, hal_module.HAL_OUT)
            self._hal_comp.ready()
            # Start inhibited: if a previous GUI instance died with compound
            # enabled, attaching our compound-enable=FALSE writer flips the mux
            # back to direct MPG — that count jump must be absorbed.
            self._hal_comp["jog-inhibit"] = True
            self._hal_comp["compound-enable"] = False
            # Default to index 1 = 0.001" per MPG click (sel0=1, sel1=0, sel2=0)
            self._hal_comp["mpg-scale-sel0"] = True
            self._hal_comp["mpg-scale-sel1"] = False
            self._hal_comp["mpg-scale-sel2"] = False
        except Exception as e:
            # Component name taken (a previous GUI still attached) or HAL not
            # ready. Continue without it - but say so (campaign B13: this was
            # silent, and the GUI looked live with no green start, no GUI
            # pause, no single block and no compound slide).
            logger.error("HAL component 'compound-slide' not created: %s: %s",
                         type(e).__name__, e)
            self._state_warning = (
                "HAL component 'compound-slide' could not be created - green button, "
                "GUI pause, single block, MPG scale and compound slide are NOT connected. "
                "Close every Industry-CAM window and restart LinuxCNC.")
            self._hal_comp = None

        self._compound_routing_ok = False
        if self._hal_comp is not None:
            self._connect_scale_select_pins()
            self._compound_routing_ok = self._connect_compound_routing()
            # Spindle feedback for the ribbon. Non-critical: on failure the
            # pins read 0 and the GUI shows 0 RPM.
            self._halcmd_net(["spindle-vel", "compound-slide.spindle-rps"])
            self._halcmd_net(["spindle-at-speed", "compound-slide.spindle-at-speed"])
            self._halcmd_net(["cycle-go-btn", "compound-slide.cycle-start"])
            # cycle-pause-btn already exists in industry-cam.hal (debounce.0.9.out
            # => halui.program.pause). We only ADD a reader; halui stays wired, so
            # the two paths are redundant rather than exclusive.
            self._halcmd_net(["cycle-pause-btn", "compound-slide.cycle-pause"])
            self._halcmd_net(["single-block-mode", "compound-slide.single-block"])
            time.sleep(self._SWITCH_SETTLE_S)
            self._hal_comp["jog-inhibit"] = False
            self.start_pause_watcher()

        try:
            self._stat.poll()
            self._connected = True
        except linuxcnc.error:
            self._connected = False

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def state(self) -> MachineState:
        return self._state

    @property
    def connected(self) -> bool:
        return self._connected

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------

    def work_position(self):
        """Fresh feedback position in work coordinates, X diameter (see
        HALBackend.work_position). Same formula as poll()."""
        try:
            self._stat.poll()
        except linuxcnc.error:
            return None
        s = self._stat
        x = 2.0 * (s.actual_position[0] - s.g5x_offset[0] - s.g92_offset[0] - s.tool_offset[0])
        z = s.actual_position[2] - s.g5x_offset[2] - s.g92_offset[2] - s.tool_offset[2]
        return (x, z)

    def motion_sample(self):
        """(x diameter, z, motion_type) from one stat poll (no side effects)."""
        pos = self.work_position()
        return None if pos is None else (pos[0], pos[1], int(self._stat.motion_type))

    def poll(self) -> None:
        """Poll LinuxCNC stat channel and rebuild state snapshot.

        Also reads MPG encoder counts from the compound-slide HAL component
        pins for use by the compound slide feature.
        """
        try:
            self._stat.poll()
            self._connected = True
        except linuxcnc.error:
            self._connected = False
            return

        # Read MPG counts from HAL component pins
        if self._hal_comp is not None:
            try:
                self._mpg_x_counts = self._hal_comp["mpg-x-in"]
                self._mpg_z_counts = self._hal_comp["mpg-z-in"]
            except Exception:
                pass

        # Check error channel — drain all queued messages per cycle
        error_msg = self._drain_errors()

        # Log state transitions to help diagnose unexpected E-STOP
        current_raw_state = self._stat.task_state
        if not hasattr(self, '_last_raw_state'):
            self._last_raw_state = current_raw_state
            logger.info("Initial machine state: %s", current_raw_state)
        elif current_raw_state != self._last_raw_state:
            state_names = {
                linuxcnc.STATE_ESTOP: "ESTOP",
                linuxcnc.STATE_ESTOP_RESET: "ESTOP_RESET",
                linuxcnc.STATE_OFF: "OFF",
                linuxcnc.STATE_ON: "ON",
            }
            logger.info("State transition: %s → %s",
                        state_names.get(self._last_raw_state, self._last_raw_state),
                        state_names.get(current_raw_state, current_raw_state))
            self._last_raw_state = current_raw_state

        s = self._stat

        # Task state
        task_state = _TASK_STATE_MAP.get(s.task_state, TaskState.OFF)
        task_mode = _TASK_MODE_MAP.get(s.task_mode, TaskMode.MANUAL)
        interp_state = _INTERP_MAP.get(s.interp_state, InterpState.IDLE)

        # Axis positions in active work coordinate system (G54 etc.)
        # actual_position is G53 machine coords; subtract offsets to get work coords.
        # Project convention: X is RADIUS in machine/HAL units and DIAMETER in the
        # GUI and G-code (G7). AxisState.position is documented as diameter and
        # every GUI consumer treats it that way, so convert here. (Before
        # 2026-11-08 this passed radius through, so the DRO showed radius.)
        x_pos = 2.0 * (s.actual_position[0] - s.g5x_offset[0]
                       - s.g92_offset[0] - s.tool_offset[0])
        z_pos = s.actual_position[2] - s.g5x_offset[2] - s.g92_offset[2] - s.tool_offset[2]
        # G53 machine position, same display convention (X diameter).
        x_mach = 2.0 * s.actual_position[0]
        z_mach = s.actual_position[2]

        x_cmd = s.joint[0]["output"] if len(s.joint) > 0 else 0.0
        z_cmd = s.joint[1]["output"] if len(s.joint) > 1 else 0.0

        x_ferr = s.joint[0]["ferror_current"] if len(s.joint) > 0 else 0.0
        z_ferr = s.joint[1]["ferror_current"] if len(s.joint) > 1 else 0.0

        x_homed = HomingState.HOMED if s.homed[0] else HomingState.NOT_HOMED
        z_homed = HomingState.HOMED if s.homed[1] else HomingState.NOT_HOMED

        x_enabled = s.joint[0]["enabled"] if len(s.joint) > 0 else False
        z_enabled = s.joint[1]["enabled"] if len(s.joint) > 1 else False

        x_axis = AxisState(
            position=x_pos,
            machine_position=x_mach,
            velocity=s.joint[0]["velocity"] if len(s.joint) > 0 else 0.0,
            commanded=x_cmd,
            following_error=x_ferr,
            homed=x_homed,
            at_limit=bool(s.limit[0]) if hasattr(s, "limit") else False,
            enabled=x_enabled,
            min_limit=X_MIN_LIMIT,
            max_limit=X_MAX_LIMIT,
        )

        z_axis = AxisState(
            position=z_pos,
            machine_position=z_mach,
            velocity=s.joint[1]["velocity"] if len(s.joint) > 1 else 0.0,
            commanded=z_cmd,
            following_error=z_ferr,
            homed=z_homed,
            at_limit=bool(s.limit[1]) if hasattr(s, "limit") else False,
            enabled=z_enabled,
            min_limit=Z_MIN_LIMIT,
            max_limit=Z_MAX_LIMIT,
        )

        # Spindle
        sp = s.spindle[0] if len(s.spindle) > 0 else {}
        spindle_speed = sp.get("speed", 0.0)
        spindle_dir_val = sp.get("direction", 0)
        if spindle_dir_val > 0:
            spindle_dir = SpindleDirection.FORWARD
        elif spindle_dir_val < 0:
            spindle_dir = SpindleDirection.REVERSE
        else:
            spindle_dir = SpindleDirection.STOPPED

        # MEASURED speed from the spindle encoder (rev/s -> RPM) via HAL. The
        # stat "speed" is the COMMANDED speed (S word, 0 when LinuxCNC thinks
        # the spindle is off) — on this manual-spindle lathe the two differ,
        # e.g. after M6 stopped the commanded spindle (2026-11-08).
        measured_rpm, at_speed = 0.0, False
        if self._hal_comp is not None:
            try:
                measured_rpm = self._hal_comp["spindle-rps"] * 60.0
                at_speed = bool(self._hal_comp["spindle-at-speed"])
            except Exception:
                pass
        if abs(measured_rpm) >= 1.0:
            spindle_dir = (SpindleDirection.FORWARD if measured_rpm > 0
                           else SpindleDirection.REVERSE)

        spindle = SpindleState(
            speed=abs(measured_rpm),
            commanded_speed=abs(spindle_speed),
            direction=spindle_dir,
            at_speed=at_speed,
            override=sp.get("override", 1.0),
        )

        # Active G-codes
        # stat.gcodes: element 0 is the interpreter line number; the rest are
        # modal codes x10 (171 = G17.1, 0 = G0) or -1 when the group is unset.
        gcodes = " ".join(
            f"G{g // 10}" if g % 10 == 0 else f"G{g // 10}.{g % 10}"
            for g in s.gcodes[1:] if g >= 0
        )
        mcodes = " ".join(f"M{m}" for m in s.mcodes if m > 0)

        all_homed = all(s.homed[i] for i in range(2))

        self._state = MachineState(
            task_state=task_state,
            task_mode=task_mode,
            interp_state=interp_state,
            program_busy=self._program_busy(s),
            mdi_busy=self._mdi_busy(s),
            paused=bool(s.paused),
            x=x_axis,
            z=z_axis,
            spindle=spindle,
            feed_override=s.feedrate,
            rapid_override=s.rapidrate,
            program_file=s.file or "",
            current_line=s.current_line,
            motion_line=s.motion_line,
            motion_type=int(s.motion_type),
            active_gcodes=gcodes,
            active_mcodes=mcodes,
            tool_in_spindle=s.tool_in_spindle,
            tool_offset_x=s.tool_offset[0],
            tool_offset_z=s.tool_offset[2],
            estop_active=(task_state == TaskState.ESTOP),
            machine_on=(task_state == TaskState.ON),
            all_homed=all_homed,
            optional_stop=bool(s.optional_stop),
            block_delete=bool(s.block_delete),
            flood_on=bool(s.flood),
            mist_on=bool(s.mist),
            error_message=error_msg,
        )

    @staticmethod
    def _program_busy(s) -> bool:
        """AUTO program still has work: interpreter, task execution, motion
        queue, pause, or an executing NML command. Interp IDLE alone is not
        enough (it goes IDLE once the whole file is read, before motion ends)."""
        if s.task_mode != linuxcnc.MODE_AUTO:
            return False
        return (s.interp_state != linuxcnc.INTERP_IDLE
                or s.exec_state != linuxcnc.EXEC_DONE
                or s.queue > 0
                or bool(s.paused)
                or s.state == linuxcnc.RCS_EXEC)

    @staticmethod
    def _mdi_busy(s) -> bool:
        """An MDI command is still executing (a move, a dwell, a tool change)."""
        if s.task_mode != linuxcnc.MODE_MDI:
            return False
        return (s.interp_state != linuxcnc.INTERP_IDLE
                or s.exec_state != linuxcnc.EXEC_DONE
                or s.queue > 0
                or s.state == linuxcnc.RCS_EXEC)

    @staticmethod
    def _motion_executing(s) -> bool:
        """Motion queued or moving - never abort that to change mode."""
        waiting = {getattr(linuxcnc, n) for n in (
            "EXEC_WAITING_FOR_MOTION", "EXEC_WAITING_FOR_MOTION_QUEUE",
            "EXEC_WAITING_FOR_MOTION_AND_IO") if hasattr(linuxcnc, n)}
        return s.queue > 0 or s.exec_state in waiting

    def _drain_errors(self) -> str:
        """Read every queued LinuxCNC error; keep them for take_errors().
        Returns the last one ('' if none) for the snapshot's error_message."""
        error_msg = ""
        try:
            while True:
                err = self._error.poll()
                if not err:
                    break
                kind, text = err
                error_msg = text
                logger.error("LinuxCNC error [%s]: %s", kind, text)
                # Kept until the GUI takes it (campaign B9): poll() runs from
                # several timers, and the snapshot's error_message is replaced
                # on the next poll - most errors only ever reached the log.
                self.__dict__.setdefault("_pending_errors", []).append(str(text).strip())
        except Exception as e:
            logger.warning("Error channel poll failed: %s", e)
        return error_msg

    def take_errors(self) -> list:
        """Pop every LinuxCNC error collected since the last call (campaign B9)."""
        errs, self._pending_errors = self.__dict__.get("_pending_errors", []), []
        return errs

    def take_command_error(self) -> str:
        """Why the last MDI / touch-off / tool change was refused ('' if none)."""
        e, self._command_error = getattr(self, "_command_error", ""), ""
        return e

    # ------------------------------------------------------------------
    # Mode Control
    # ------------------------------------------------------------------

    # A just-issued program_open leaves the interpreter READING for a few
    # milliseconds while task reads the file. Aborting in that window throws
    # the open away (lathe 2026-11-18: Run From ran the SOURCE program from
    # line 1 because this abort killed the resume file's open, and LinuxCNC
    # then rejected one of its moves on X's negative limit). Wait for the
    # interpreter to settle instead, and only abort a stuck MDI command -
    # which is the only case the abort was ever added for.
    _INTERP_SETTLE_S = 1.0

    def _wait_interp_idle(self, timeout: float) -> bool:
        """Bounded wait for an idle interpreter. True if it went idle."""
        deadline = time.monotonic() + timeout
        while True:
            self._stat.poll()
            if self._stat.interp_state == linuxcnc.INTERP_IDLE:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def _ensure_mode(self, mode) -> bool:
        """Switch to mode if not already there. Returns True on success."""
        self._stat.poll()
        if self._stat.task_mode == mode:
            return True
        if self._program_busy(self._stat):
            # Never interfere with an AUTO program that still has work queued
            return False
        if (self._stat.interp_state != linuxcnc.INTERP_IDLE
                and not self._wait_interp_idle(self._INTERP_SETTLE_S)):
            if self._stat.task_mode != linuxcnc.MODE_MDI:
                logger.warning(
                    "_ensure_mode(%s): interpreter still busy (interp_state=%s) in "
                    "task_mode=%s - not switching, not aborting",
                    mode, self._stat.interp_state, self._stat.task_mode)
                return False
            if self._motion_executing(self._stat):
                # An MDI move is still running (campaign B5: a G1 longer than
                # ~6 s used to be aborted here, mid-cut). Refuse instead.
                logger.warning("_ensure_mode(%s): MDI move still running - not switching, "
                               "not aborting", mode)
                return False
            # MDI stuck non-idle with no motion (e.g. after tool change) — safe to abort
            self._cmd.abort()
            self._cmd.wait_complete()
        self._cmd.mode(mode)
        self._cmd.wait_complete()   # as AXIS ensure_mode does
        return True

    def restore_lathe_modes(self) -> bool:
        """Re-assert G7 G18 after a program ends, if LinuxCNC dropped them.

        M2 (and an error stop) reset the plane to G17 (LinuxCNC 2.9.6 manual,
        M2/M30; confirmed in the headless sim 2026-11-08: comp is G40 in every
        case, G7 is kept, plane becomes G17). The startup code only re-runs on
        abort. MDI G2/G3 would otherwise run in the XY plane.
        """
        try:
            self._stat.poll()
            active = set(self._stat.gcodes)
            if 180 in active and 70 in active:
                return True
            if self._program_busy(self._stat):
                return False
            if not self._ensure_mode(linuxcnc.MODE_MDI):
                return False
            self._cmd.mdi("G7 G18")
            self._cmd.wait_complete()
            logger.info("Restored lathe modes G7 G18 after program end")
            return True
        except linuxcnc.error as e:
            logger.warning("restore_lathe_modes failed: %s", e)
            return False

    def set_mode_manual(self) -> bool:
        return self._ensure_mode(linuxcnc.MODE_MANUAL)

    def set_mode_mdi(self) -> bool:
        return self._ensure_mode(linuxcnc.MODE_MDI)

    def set_mode_auto(self) -> bool:
        return self._ensure_mode(linuxcnc.MODE_AUTO)

    # ------------------------------------------------------------------
    # E-Stop & Power
    # ------------------------------------------------------------------

    def estop(self) -> bool:
        """Software E-STOP: LinuxCNC task state ESTOP (aborts motion, disables
        the machine, needs Reset before On). If the command cannot be sent,
        fall back to machine off so motion still stops."""
        logger.warning("estop: sending STATE_ESTOP")
        try:
            self._cmd.state(linuxcnc.STATE_ESTOP)
            logger.info("estop: command accepted")
            return True
        except linuxcnc.error as e:
            logger.error("estop: FAILED (%s) - falling back to machine off", e)
            self.machine_off()
            return False

    # ------------------------------------------------------------------
    # Reset / On / Off without blocking the GUI (2026-11-10)
    # ------------------------------------------------------------------
    # linuxcnc.command.state() waits up to 5 s for task to acknowledge. When
    # the E-stop chain cannot clear (lathe 2026-11-10 17:53: the I/O
    # controller stopped answering after an E-stop), every Reset/On click
    # froze the GUI for 5 s and the clicks queued. These commands now run on
    # a worker thread with their OWN command channel, one at a time; extra
    # clicks are ignored, and a slow acknowledgement is reported through
    # take_state_warning() (shown in the error area by the GUI poll).
    # Software E-STOP (estop()) stays synchronous on the GUI thread.
    STATE_ACK_WARN_S = 2.0

    def _state_async(self, state, name: str) -> bool:
        import threading, time
        lock = self.__dict__.setdefault("_state_lock", threading.Lock())
        if not lock.acquire(blocking=False):
            logger.warning("%s: ignored - previous Reset/On/Off still waiting for LinuxCNC", name)
            self._state_warning = (f"{name}: still waiting for LinuxCNC to answer the previous "
                                   "command - click ignored")
            return False

        def run():
            t0 = time.monotonic()
            try:
                logger.info("%s: sending %s", name, state)
                linuxcnc.command().state(state)
                dt = time.monotonic() - t0
                logger.info("%s: command accepted (%.2f s)", name, dt)
                if dt >= self.STATE_ACK_WARN_S:
                    self._state_warning = (
                        f"{name}: LinuxCNC took {dt:.1f} s to answer - the E-stop chain may "
                        "still be latched. If Reset keeps failing, restart LinuxCNC.")
            except Exception as e:                      # linuxcnc.error and friends
                logger.error("%s: FAILED - %s", name, e)
                self._state_warning = f"{name} failed: {e}"
            finally:
                lock.release()

        threading.Thread(target=run, name=f"lcnc-{name}", daemon=True).start()
        return True

    def take_state_warning(self) -> str:
        """Pop the last Reset/On/Off warning ('' if none). Called by the GUI poll."""
        w, self._state_warning = getattr(self, "_state_warning", ""), ""
        return w

    def estop_reset(self) -> bool:
        return self._state_async(linuxcnc.STATE_ESTOP_RESET, "estop_reset")

    def machine_on(self) -> bool:
        return self._state_async(linuxcnc.STATE_ON, "machine_on")

    def machine_off(self) -> bool:
        return self._state_async(linuxcnc.STATE_OFF, "machine_off")

    # ------------------------------------------------------------------
    # Homing
    # ------------------------------------------------------------------

    def home_axis(self, axis: int) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MANUAL):
                return False
            self._cmd.home(axis)
            return True
        except linuxcnc.error:
            return False

    def home_all(self) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MANUAL):
                return False
            self._cmd.home(-1)  # -1 = home all
            return True
        except linuxcnc.error:
            return False

    def unhome_axis(self, axis: int) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MANUAL):
                return False
            self._cmd.unhome(axis)
            return True
        except linuxcnc.error:
            return False

    # ------------------------------------------------------------------
    # Jogging
    # ------------------------------------------------------------------

    def _machine_is_on(self) -> bool:
        """Return True only if machine is in STATE_ON (safe to jog)."""
        return self._stat.task_state == linuxcnc.STATE_ON

    def jog_continuous(self, axis: int, direction: float, velocity: float) -> bool:
        try:
            if not self._machine_is_on():
                return False
            if not self._ensure_mode(linuxcnc.MODE_MANUAL):
                return False
            vel = abs(velocity) * (1.0 if direction > 0 else -1.0)
            self._cmd.jog(linuxcnc.JOG_CONTINUOUS, False, axis, vel)
            return True
        except linuxcnc.error:
            return False

    def jog_increment(self, axis: int, direction: float, velocity: float, distance: float) -> bool:
        try:
            if not self._machine_is_on():
                return False
            if not self._ensure_mode(linuxcnc.MODE_MANUAL):
                return False
            vel = abs(velocity)
            dist = abs(distance) * (1.0 if direction > 0 else -1.0)
            self._cmd.jog(linuxcnc.JOG_INCREMENT, False, axis, vel, dist)
            return True
        except linuxcnc.error:
            return False

    def jog_stop(self, axis: int) -> bool:
        try:
            if not self._machine_is_on():
                return False
            self._cmd.jog(linuxcnc.JOG_STOP, False, axis)
            return True
        except linuxcnc.error:
            return False

    # ------------------------------------------------------------------
    # MDI
    # ------------------------------------------------------------------

    # MDI from the GUI never waits for the move (campaign B5). It used to call
    # wait_complete() (5 s) on the GUI thread and then force MANUAL, which
    # aborted any move longer than ~6 s and froze the GUI (and the red-button
    # poll) meanwhile. Now: send, wait only long enough to catch an immediate
    # refusal, and let the 5 Hz status poll return to MANUAL once the MDI is
    # idle (main_window._poll_status_bar_inner).
    MDI_ACK_S = 0.25

    def _send_mdi(self, command: str, what: str, wait_s: float = None,
                  must_finish: bool = False) -> bool:
        """Send one MDI line. False (and take_command_error() says why) when
        it could not be sent or LinuxCNC rejected it within wait_s.

        must_finish (touch-off, tool change): refused while another MDI is
        still executing (it would queue behind it), and False unless LinuxCNC
        reports it DONE within wait_s - never 'success' for a command that is
        still waiting (sim 2026-12-09: a touch-off queued behind a waiting
        M6 returned True and never applied)."""
        self._command_error = ""
        try:
            self._stat.poll()
            if self._stat.task_state != linuxcnc.STATE_ON:
                self._command_error = f"{what} not sent: machine is not on"
                return False
            if must_finish and self._mdi_busy(self._stat):
                self._command_error = f"{what} not sent: an MDI command is still running"
                return False
            if not self._ensure_mode(linuxcnc.MODE_MDI):
                self._command_error = (f"{what} not sent: LinuxCNC is busy "
                                       "(a program or an MDI move is still running)")
                return False
            self._cmd.mdi(command)
            r = self._cmd.wait_complete(self.MDI_ACK_S if wait_s is None else wait_s)
            if r == linuxcnc.RCS_ERROR:
                self._command_error = f"{what} failed: LinuxCNC rejected '{command}'"
                logger.error("%s: LinuxCNC rejected %r", what, command)
                return False
            if must_finish and r != linuxcnc.RCS_DONE:
                self._command_error = (f"{what}: LinuxCNC has not finished '{command}' - "
                                       "check the DRO / tool before cutting")
                logger.error("%s: %r not finished within %.1f s", what, command, wait_s)
                return False
            logger.info("%s: sent %r (%s)", what, command,
                        "done" if r == linuxcnc.RCS_DONE else "still running")
            return True
        except linuxcnc.error as e:
            self._command_error = f"{what} failed: {e}"
            logger.error("%s: %s", what, e)
            return False

    def mdi_command(self, command: str) -> bool:
        return self._send_mdi(command, "MDI")

    # ------------------------------------------------------------------
    # Spindle
    # ------------------------------------------------------------------

    def spindle_forward(self, rpm: float) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MDI):
                return False
            self._cmd.mdi(f"M3 S{rpm:.0f}")
            self._cmd.wait_complete()
            return True
        except linuxcnc.error:
            return False

    def spindle_reverse(self, rpm: float) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MDI):
                return False
            self._cmd.mdi(f"M4 S{rpm:.0f}")
            self._cmd.wait_complete()
            return True
        except linuxcnc.error:
            return False

    def spindle_stop(self) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_MDI):
                return False
            self._cmd.mdi("M5")
            self._cmd.wait_complete()
            return True
        except linuxcnc.error:
            return False

    # ------------------------------------------------------------------
    # Overrides
    # ------------------------------------------------------------------

    def set_feed_override(self, value: float) -> bool:
        try:
            self._cmd.feedrate(value)
            return True
        except linuxcnc.error:
            return False

    def set_rapid_override(self, value: float) -> bool:
        try:
            self._cmd.rapidrate(value)
            return True
        except linuxcnc.error:
            return False

    def set_spindle_override(self, value: float) -> bool:
        try:
            self._cmd.spindleoverride(value, 0)
            return True
        except linuxcnc.error:
            return False

    # ------------------------------------------------------------------
    # Program Control
    # ------------------------------------------------------------------

    def program_open(self, path: str) -> bool:
        """Open a program WITHOUT changing task mode.

        Matches stock AXIS (open_file_guts): the file is opened in the current
        mode and AUTO is entered only at cycle start (program_run). Switching
        to AUTO on load left the controller in AUTO, where LinuxCNC ignores MPG
        jog counts (bench 2026-11-08).
        """
        try:
            self._stat.poll()
            if (self._stat.interp_state != linuxcnc.INTERP_IDLE
                    or self._program_busy(self._stat)):
                return False   # never reload under a running/paused program
            # task_plan_synch is refused in AUTO with the interpreter idle
            # ("can't do that (EMC_TASK_PLAN_SYNCH) in auto mode ...", lathe
            # 2026-11-10: the run tab reloads the source program right after a
            # Run-From resume file ends, before the GUI returns to MANUAL).
            # It is only needed to sync the interpreter after MDI/MANUAL.
            if self._stat.task_mode != linuxcnc.MODE_AUTO:
                self._cmd.task_plan_synch()
                self._cmd.wait_complete()
            self._cmd.program_open(path)
            # Wait for task to finish the open before anything else is sent.
            # Without this the interpreter is still READING when program_run
            # follows one statement later (lathe 2026-11-18, Run From).
            self._cmd.wait_complete()
            if not self._opened_file_is(path):
                logger.error("program_open: LinuxCNC has %r open, not %r",
                             self._stat.file, path)
                return False
            return True
        except linuxcnc.error:
            return False

    _OPEN_CONFIRM_S = 1.0

    def _opened_file_is(self, path: str) -> bool:
        """True once stat.file is the file just opened (bounded wait).

        Confirming the open is what stops a Run-From resume program from
        silently running some other file: the caller treats False as "the
        open failed" and never reaches program_run.
        """
        want = os.path.realpath(path)
        deadline = time.monotonic() + self._OPEN_CONFIRM_S
        while True:
            self._stat.poll()
            have = self._stat.file or ""
            if have and os.path.realpath(have) == want:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def _log_run_state(self, what: str, start_line: int) -> None:
        """One log line of what LinuxCNC is about to run.

        A wrong open file or a stale work offset is otherwise invisible in the
        GUI log (lathe 2026-11-18: a Run From that actually ran the source
        program could only be spotted from LinuxCNC's own line numbers).
        """
        try:
            self._stat.poll()
            g5x, tool = self._stat.g5x_offset, self._stat.tool_offset
            codes = set(self._stat.gcodes)
            logger.info("%s: start_line=%d file=%s tool=%s g5x=(X%.4f Z%.4f) "
                        "tool_offset=(X%.4f Z%.4f) G7=%s G18=%s",
                        what, start_line, self._stat.file or "<none>",
                        self._stat.tool_in_spindle, g5x[0], g5x[2],
                        tool[0], tool[2], 70 in codes, 180 in codes)
        except Exception as e:          # never let logging block a cycle start
            logger.warning("%s: could not log state: %s", what, e)

    def program_run(self, start_line: int = 0) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_AUTO):
                return False
            self._log_run_state("program_run", start_line)
            self._cmd.auto(linuxcnc.AUTO_RUN, start_line)
            return True
        except linuxcnc.error:
            return False

    def program_pause(self) -> bool:
        try:
            self._cmd.auto(linuxcnc.AUTO_PAUSE)
            return True
        except linuxcnc.error:
            return False

    def program_resume(self) -> bool:
        try:
            self._cmd.auto(linuxcnc.AUTO_RESUME)
            return True
        except linuxcnc.error:
            return False

    def program_step(self) -> bool:
        try:
            if not self._ensure_mode(linuxcnc.MODE_AUTO):
                return False
            self._log_run_state("program_step", 0)
            self._cmd.auto(linuxcnc.AUTO_STEP)
            return True
        except linuxcnc.error:
            return False

    def set_optional_stop(self, enabled: bool) -> bool:
        try:
            self._cmd.set_optional_stop(bool(enabled))
            return True
        except linuxcnc.error:
            return False

    def set_single_block(self, enabled: bool) -> bool:
        if self._hal_comp is None:
            return False
        try:
            self._hal_comp["single-block"] = bool(enabled)
            return True
        except Exception:
            return False

    def program_stop(self) -> bool:
        try:
            self._cmd.abort()
            return True
        except linuxcnc.error:
            return False

    # ------------------------------------------------------------------
    # Tool
    # ------------------------------------------------------------------

    def tool_change(self, tool_number: int) -> bool:
        # One block: M6 executes before G43 in LinuxCNC's order of execution.
        # tool-change is looped back in HAL, so this finishes at once; the
        # status poll returns to MANUAL (campaign B5: no 60 s GUI-thread wait).
        return self._send_mdi(f"T{tool_number} M6 G43", f"Tool change T{tool_number}",
                              wait_s=2.0, must_finish=True)

    # ------------------------------------------------------------------
    # Touch-off
    # ------------------------------------------------------------------

    def touch_off(self, axis: int, value: float, system: int = 1) -> bool:
        """Touch off using G10 L20.

        Args:
            axis: 0=X, 1=Z
            value: Value at current position (X in diameter)
            system: 1=G54, 2=G55, etc.
        """
        axis_letter = "X" if axis == 0 else "Z"
        # X value is DIAMETER: force G7 in the same block (see tools_tab)
        prefix = "G7 " if axis == 0 else ""
        return self._send_mdi(f"{prefix}G10 L20 P{system} {axis_letter}{value:.6f}",
                              f"Touch-off {axis_letter}", wait_s=2.0, must_finish=True)

    # ------------------------------------------------------------------
    # Compound Slide HAL Pins
    # ------------------------------------------------------------------

    # Time to hold jog-inhibit before/after a mux switch. Servo period is 2 ms;
    # 20 ms gives ~10 servo cycles for motion to latch the new count value.
    _SWITCH_SETTLE_S = 0.02

    @property
    def compound_routing_available(self) -> bool:
        """True when every compound-slide net was attached at startup."""
        return self._hal_comp is not None and self._compound_routing_ok

    def set_compound_routing(self, enabled: bool) -> bool:
        """Switch joint jog-counts between direct MPG and compound output.

        Jump-free sequence: inhibit jog-enable, zero the compound outputs, flip
        the mux, wait, release. Motion keeps updating its previous-count copy
        while jog-enable is FALSE, so the discontinuity causes no motion.

        Blocks the caller for ~40 ms.

        Returns:
            True if the switch was performed.
        """
        if not self.compound_routing_available:
            return False
        comp = self._hal_comp
        try:
            comp["jog-inhibit"] = True
            time.sleep(self._SWITCH_SETTLE_S)
            comp["x-jog-counts"] = 0
            comp["z-jog-counts"] = 0
            comp["compound-enable"] = bool(enabled)
            time.sleep(self._SWITCH_SETTLE_S)
            return True
        except Exception as e:
            logger.error("compound routing switch failed: %s", e)
            return False
        finally:
            try:
                comp["jog-inhibit"] = False
            except Exception:
                pass

    def read_compound_inputs(self) -> Tuple[int, int, float, float]:
        """Fresh read of (mpg_x_counts, mpg_z_counts, x_jog_scale, z_jog_scale)."""
        if self._hal_comp is None:
            return (0, 0, 0.0, 0.0)
        c = self._hal_comp
        return (c["mpg-x-in"], c["mpg-z-in"], c["x-jog-scale"], c["z-jog-scale"])

    def read_cycle_pause(self) -> bool:
        """Debounced red cycle-pause button (TB3 P11).

        Read directly by the GUI rather than relying only on halui. halui is
        wired to the same signal, but it is not a dependable sole path:

          * halui.cc's emcCommandSend() BLOCKS until task echoes the command,
            polling every EMC_COMMAND_DELAY (0.1 s) for up to receiveTimeout
            (10.0 s). While blocked it takes no HAL snapshot.
          * check_hal_changes() snapshots the pins once per loop pass
            (copy_hal_data), and check_bit_changed() only fires if the pin
            reads TRUE *in a snapshot*.

        So a press that begins and ends while halui is stalled is silently
        dropped. The MPG feed/rapid override wiring drives halui commands
        continuously during a run, which makes such stalls likely exactly when
        an operator is most apt to reach for pause. halui also exits on
        SIGTERM/SIGINT, after which its pins freeze and it reads nothing.
        """
        try:
            return bool(self._hal_comp["cycle-pause"]) if self._hal_comp is not None else False
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Red button watcher thread (campaign B6, 2026-12-09)
    # ------------------------------------------------------------------
    # The GUI's 20 ms red-button poll runs on the GUI thread, so it stalls
    # whenever the GUI is busy (Generate runs the CAM engine there, a modal
    # dialog blocks the shared timer). This thread watches the same pin and
    # pauses through its OWN command channel, independent of both halui and
    # the GUI thread. Pausing twice is harmless, so all paths stay.
    # Deliberately pause-only: a redundant RESUME could resume past the next
    # M0 (tool change) if both copies arrived.
    PAUSE_WATCH_S = 0.01

    def start_pause_watcher(self) -> bool:
        import threading
        if self._hal_comp is None or getattr(self, "_pause_thread", None) is not None:
            return False
        self._pause_stop = threading.Event()
        self._pause_thread = threading.Thread(target=self._pause_watch_loop,
                                              name="lcnc-red-button", daemon=True)
        self._pause_thread.start()
        return True

    def stop_pause_watcher(self) -> None:
        ev = getattr(self, "_pause_stop", None)
        if ev is not None:
            ev.set()

    def _pause_watch_loop(self, stat=None, cmd=None) -> None:
        stat = stat or linuxcnc.stat()
        cmd = cmd or linuxcnc.command()
        prev = False
        while not self._pause_stop.is_set():
            pressed = self.read_cycle_pause()
            if pressed and not prev:
                try:
                    stat.poll()
                    if (self._program_busy(stat) or self._mdi_busy(stat)) and not stat.paused:
                        cmd.auto(linuxcnc.AUTO_PAUSE)
                        logger.info("Red button (watcher thread): pause sent")
                except Exception as e:                 # never let the thread die
                    logger.error("Red button watcher: %s", e)
            prev = pressed
            self._pause_stop.wait(self.PAUSE_WATCH_S)

    def read_cycle_start(self) -> bool:
        """Debounced green cycle-start button (TB3 P10)."""
        try:
            return bool(self._hal_comp["cycle-start"]) if self._hal_comp is not None else False
        except Exception:
            return False

    def get_tool_entry(self, tool_number: int):
        """(diameter, orientation) from LinuxCNC's LOADED tool table, or None
        if the tool is not in it. Machine units (inch)."""
        try:
            self._stat.poll()
            for t in self._stat.tool_table:
                if t.id == tool_number:
                    return (float(t.diameter), int(t.orientation))
        except Exception as e:
            logger.warning("tool table read failed: %s", e)
        return None

    def get_machine_position(self) -> Tuple[float, float]:
        """(x_radius, z) commanded joint positions, machine units (fresh poll)."""
        self._stat.poll()
        return (self._stat.joint[0]["output"], self._stat.joint[1]["output"])

    def get_joint_limits(self) -> Tuple[float, float, float, float]:
        """(x_min, x_max, z_min, z_max) wheel-jog limits, machine units.

        Mirrors LinuxCNC: position limits when homed, otherwise a window of
        +/- full travel around the current position (see compound_router.jog_window).
        """
        from hal.compound_router import jog_window
        self._stat.poll()
        s = self._stat
        x = jog_window(bool(s.homed[0]), s.joint[0]["output"],
                       s.joint[0]["min_position_limit"], s.joint[0]["max_position_limit"])
        z = jog_window(bool(s.homed[1]), s.joint[1]["output"],
                       s.joint[1]["min_position_limit"], s.joint[1]["max_position_limit"])
        return (x[0], x[1], z[0], z[1])

    def set_compound_angle(self, angle: float):
        """Set the compound-angle HAL pin (informational, for HAL scope).

        Args:
            angle: Current compound angle in degrees.
        """
        if self._hal_comp is not None:
            try:
                self._hal_comp["compound-angle"] = angle
            except Exception:
                pass

    def set_compound_jog_counts(self, x_counts: int, z_counts: int):
        """Write cumulative compound jog counts to the HAL output pins.

        industry-cam.hal muxes these onto joint.N.jog-counts while
        compound-enable is TRUE.
        """
        if self._hal_comp is not None:
            try:
                self._hal_comp["x-jog-counts"] = x_counts
                self._hal_comp["z-jog-counts"] = z_counts
            except Exception:
                pass

    def _halcmd_net(self, net_args) -> bool:
        try:
            result = subprocess.run(["halcmd", "net"] + net_args,
                                    capture_output=True, text=True, timeout=5)
        except (subprocess.TimeoutExpired, OSError) as e:
            logger.warning("halcmd net %s failed: %s", " ".join(net_args), e)
            return False
        if result.returncode != 0:
            logger.warning("halcmd net %s failed: %s",
                           " ".join(net_args), result.stderr.strip())
            return False
        logger.info("HAL net established: %s", " ".join(net_args))
        return True

    def _connect_compound_routing(self) -> bool:
        """Attach compound-slide pins to the routing signals in industry-cam.hal.

        The signals already exist (declared with readers only); this adds the
        GUI as writer/reader. All nets must succeed or compound mode stays
        disabled — a partial chain could route counts without the inhibit gate.
        """
        # `halcmd net` silently CREATES a missing signal, so first prove the
        # routing exists in the loaded HAL (an older industry-cam.hal would
        # otherwise leave compound outputs connected to nothing while the raw
        # MPG still jogs its own axis).
        required = {
            "compound-jog-inhibit": "not.compound-jog-inhibit.in",
            "compound-enable": "mux-gen.00.sel-bit-00",
            "compound-x-jog": "mux-gen.00.in-s32-01",
            "compound-z-jog": "mux-gen.01.in-s32-01",
        }
        for sig, reader in required.items():
            out = subprocess.run(["halcmd", "show", "sig", sig],
                                 capture_output=True, text=True).stdout
            if reader not in out:
                logger.error("Compound-slide routing unavailable: HAL signal %s "
                             "is not connected to %s (old industry-cam.hal?)",
                             sig, reader)
                return False

        nets = [
            ["compound-jog-inhibit", "compound-slide.jog-inhibit"],
            ["compound-enable", "compound-slide.compound-enable"],
            ["compound-x-jog", "compound-slide.x-jog-counts"],
            ["compound-z-jog", "compound-slide.z-jog-counts"],
            ["mpg-x-counts", "compound-slide.mpg-x-in"],
            ["mpg-z-counts", "compound-slide.mpg-z-in"],
            ["mpg-x-scale", "compound-slide.x-jog-scale"],
            ["mpg-z-scale", "compound-slide.z-jog-scale"],
        ]
        ok = all([self._halcmd_net(n) for n in nets])
        if not ok:
            logger.error("Compound-slide routing unavailable (HAL nets failed); "
                         "normal MPG jogging is unaffected")
        return ok

    def _connect_scale_select_pins(self):
        """Wire compound-slide scale-select OUT pins to mux8 sel inputs and or2.

        Run here because the compound-slide component only exists once the GUI
        starts, and display_gui.sh is a plain DISPLAY program (no POSTGUI_HALFILE).
        Called once at startup after the component is ready.
        """
        nets = [
            ["mpg-scale-sel0",
             "compound-slide.mpg-scale-sel0",
             "mux8.jogscale-x.sel0", "mux8.jogscale-z.sel0"],
            ["mpg-scale-sel1",
             "compound-slide.mpg-scale-sel1",
             "mux8.jogscale-x.sel1", "mux8.jogscale-z.sel1",
             "or2.jog-vel-mode.in0"],
            ["mpg-scale-sel2",
             "compound-slide.mpg-scale-sel2",
             "mux8.jogscale-x.sel2", "mux8.jogscale-z.sel2",
             "or2.jog-vel-mode.in1"],
        ]
        for net_args in nets:
            result = subprocess.run(
                ["halcmd", "net"] + net_args,
                capture_output=True, text=True,
            )
            if result.returncode != 0:
                logger.warning("halcmd net %s failed: %s",
                               " ".join(net_args), result.stderr.strip())
            else:
                logger.info("HAL net established: %s", " ".join(net_args))

        # Wire or2 output to jog-vel-mode pins
        vel_mode_net = [
            "jog-vel-mode-sig",
            "or2.jog-vel-mode.out",
            "joint.0.jog-vel-mode", "axis.x.jog-vel-mode",
            "joint.1.jog-vel-mode", "axis.z.jog-vel-mode",
        ]
        result = subprocess.run(
            ["halcmd", "net"] + vel_mode_net,
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            logger.warning("halcmd net %s failed: %s",
                           " ".join(vel_mode_net), result.stderr.strip())
        else:
            logger.info("HAL net established: %s", " ".join(vel_mode_net))

    def set_mpg_scale_index(self, index: int):
        """Set the MPG jog mode via mux8 select pins.

        Index maps to JOG_MODES:
            0 = 0.0002" position mode
            1 = 0.001"  position mode
            2 = Vel Extra Slow
            3 = Vel Slow
            4 = Vel Medium
            5 = Vel Fast

        Drives compound-slide.mpg-scale-sel0/sel1/sel2, which are netted
        at startup to mux8.jogscale-x/z.sel0/sel1/sel2 and or2.jog-vel-mode.

        Args:
            index: 0–5 selecting the jog mode.
        """
        if self._hal_comp is not None:
            try:
                self._hal_comp["mpg-scale-sel0"] = bool(index & 1)
                self._hal_comp["mpg-scale-sel1"] = bool((index >> 1) & 1)
                self._hal_comp["mpg-scale-sel2"] = bool((index >> 2) & 1)
            except Exception:
                pass
