"""Abstract interface for LinuxCNC backend communication.

Defines the contract between the GUI and the machine control layer.
All GUI code programs against this interface — never against linuxcnc directly.

The interface is designed around polling (call update() each cycle) rather
than callbacks, matching LinuxCNC's stat.poll() pattern.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# =============================================================================
# State Enums
# =============================================================================

class InterpState(Enum):
    """LinuxCNC interpreter state."""
    IDLE = "idle"
    READING = "reading"
    PAUSED = "paused"
    WAITING = "waiting"


class TaskMode(Enum):
    """LinuxCNC task mode."""
    MANUAL = "manual"
    AUTO = "auto"
    MDI = "mdi"


class TaskState(Enum):
    """LinuxCNC task state."""
    ESTOP = "estop"
    ESTOP_RESET = "estop_reset"
    OFF = "off"
    ON = "on"


class HomingState(Enum):
    """Per-axis homing state."""
    NOT_HOMED = "not_homed"
    HOMING = "homing"
    HOMED = "homed"


class SpindleDirection(Enum):
    """Spindle rotation direction."""
    STOPPED = "stopped"
    FORWARD = "forward"
    REVERSE = "reverse"


# =============================================================================
# State Dataclasses
# =============================================================================

@dataclass(frozen=True)
class AxisState:
    """Current state of a single axis.

    Coordinates:
        position: Current WORK position (G54 etc. applied). X = DIAMETER,
            Z = inches. LiveBackend converts from radius machine units.
        machine_position: Current MACHINE (G53) position, no work, G92 or
            tool offsets. X = DIAMETER (2 x radius machine units), Z = inches.
        velocity: Current joint velocity (machine units/sec; X is radius)
        commanded: Commanded JOINT position, machine units (X is radius,
            no work offsets) — not comparable to ``position``
        following_error: Joint following error (machine units; X is radius)
        homed: Whether this axis has been homed
        at_limit: Whether a soft limit is active
        enabled: Whether the axis amplifier is enabled
    """
    position: float = 0.0
    machine_position: float = 0.0
    velocity: float = 0.0
    commanded: float = 0.0
    following_error: float = 0.0
    homed: HomingState = HomingState.NOT_HOMED
    at_limit: bool = False
    enabled: bool = False
    min_limit: float = 0.0
    max_limit: float = 0.0


@dataclass(frozen=True)
class SpindleState:
    """Current spindle state."""
    speed: float = 0.0              # Actual RPM from encoder
    commanded_speed: float = 0.0    # Commanded RPM (S word)
    direction: SpindleDirection = SpindleDirection.STOPPED
    at_speed: bool = False
    override: float = 1.0           # 0.0–2.0 multiplier


@dataclass(frozen=True)
class MachineState:
    """Complete snapshot of machine state — updated each poll cycle.

    This is the single object the GUI reads to update all displays.
    Immutable (frozen) so it can be safely passed between threads.
    """
    # Task state
    task_state: TaskState = TaskState.OFF
    task_mode: TaskMode = TaskMode.MANUAL
    interp_state: InterpState = InterpState.IDLE
    # True while an AUTO program has anything left to do. NOT the same as
    # interp_state != IDLE: on the lathe (2026-11-08) the interpreter reported
    # IDLE after reading the whole program while 82 motions were still queued
    # and the tool was cutting. Use this for "is a program running".
    program_busy: bool = False
    # An MDI command is still executing (move, dwell, tool change).
    mdi_busy: bool = False
    # LinuxCNC program pause (feed hold, M0/M1, red button): stat.paused
    paused: bool = False

    # Axes
    x: AxisState = field(default_factory=AxisState)
    z: AxisState = field(default_factory=AxisState)

    # Spindle
    spindle: SpindleState = field(default_factory=SpindleState)

    # Overrides
    feed_override: float = 1.0      # 0.0–2.0 multiplier
    rapid_override: float = 1.0     # 0.0–1.0 multiplier

    # Program
    program_file: str = ""
    current_line: int = 0
    motion_line: int = 0
    # LinuxCNC stat.motion_type of the move executing: 0 none, 1 rapid,
    # 2 feed, 3 arc, 4 tool change, 5 probe, 6 rotary index
    motion_type: int = 0

    # Active G-codes (modal state)
    active_gcodes: str = ""         # e.g., "G20 G90 G95 G54"
    active_mcodes: str = ""         # e.g., "M3 M8"

    # Tool
    tool_in_spindle: int = 0
    tool_offset_x: float = 0.0     # RADIUS (LinuxCNC tool_offset[0], machine units)
    tool_offset_z: float = 0.0

    # Flags
    estop_active: bool = False
    machine_on: bool = False
    all_homed: bool = False
    optional_stop: bool = False
    block_delete: bool = False
    flood_on: bool = False
    mist_on: bool = False

    # Error/message
    error_message: str = ""


# =============================================================================
# Abstract Backend Interface
# =============================================================================

class HALBackend(ABC):
    """Abstract interface for machine control communication.

    Implementations:
        LiveBackend — real LinuxCNC connection via linuxcnc module
        MockBackend — offline simulation for Windows development

    Usage pattern (in GUI timer callback):
        backend.poll()
        state = backend.state
        # Update DRO, status indicators, etc. from state
    """

    @property
    @abstractmethod
    def state(self) -> MachineState:
        """Current machine state snapshot (read after poll())."""
        ...

    @property
    @abstractmethod
    def connected(self) -> bool:
        """Whether the backend is connected to LinuxCNC."""
        ...

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------

    def take_errors(self) -> list:
        """Pop the LinuxCNC errors collected since the last call."""
        return []

    def take_command_error(self) -> str:
        """Why the last MDI / touch-off / tool change was refused ('' if none)."""
        return ""

    @abstractmethod
    def poll(self) -> None:
        """Poll LinuxCNC for updated state.

        Call this once per GUI timer cycle (typically 100ms).
        After calling, read self.state for the latest snapshot.
        """
        ...

    def work_position(self):
        """(x_diameter, z) work position (tool offset applied) for a fast
        graphics refresh, or None when not connected. Unlike poll() it has no
        side effects: no error-channel drain, no state rebuild (tool-graphic
        plan 2026-11-13, 30 Hz tool graphic). Backends without a cheap read
        return the last poll()'s snapshot.
        """
        s = self.state
        return (s.x.position, s.z.position)

    def motion_sample(self):
        """(x_diameter, z, motion_type) read together, for the live material
        sweep (tool-graphic plan T5): the type belongs to the same instant as
        the position. Same rules as work_position()."""
        s = self.state
        return (s.x.position, s.z.position, s.motion_type)

    # ------------------------------------------------------------------
    # Mode Control
    # ------------------------------------------------------------------

    @abstractmethod
    def set_mode_manual(self) -> bool:
        """Switch to manual mode. Returns True on success."""
        ...

    @abstractmethod
    def set_mode_mdi(self) -> bool:
        """Switch to MDI mode. Returns True on success."""
        ...

    @abstractmethod
    def set_mode_auto(self) -> bool:
        """Switch to auto mode. Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # E-Stop & Power
    # ------------------------------------------------------------------

    def estop(self) -> bool:
        """Command E-STOP (LinuxCNC task state ESTOP). Returns True on success.

        Backends override this. The fallback only turns the machine off, which
        stops motion but is NOT an E-stop, so it reports failure."""
        self.machine_off()
        return False

    @abstractmethod
    def estop_reset(self) -> bool:
        """Reset E-stop. Returns True on success."""
        ...

    @abstractmethod
    def machine_on(self) -> bool:
        """Turn machine on (after E-stop reset). Returns True on success."""
        ...

    @abstractmethod
    def machine_off(self) -> bool:
        """Turn machine off. Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # Homing
    # ------------------------------------------------------------------

    @abstractmethod
    def home_axis(self, axis: int) -> bool:
        """Home a single axis (0=X, 1=Z). Returns True on success."""
        ...

    @abstractmethod
    def home_all(self) -> bool:
        """Home all axes in sequence. Returns True on success."""
        ...

    @abstractmethod
    def unhome_axis(self, axis: int) -> bool:
        """Unhome a single axis. Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # Jogging
    # ------------------------------------------------------------------

    @abstractmethod
    def jog_continuous(self, axis: int, direction: float, velocity: float) -> bool:
        """Start continuous jog on an axis.

        Args:
            axis: 0=X, 1=Z
            direction: +1.0 or -1.0
            velocity: Jog speed in inches/sec

        Returns True on success.
        """
        ...

    @abstractmethod
    def jog_increment(self, axis: int, direction: float, velocity: float, distance: float) -> bool:
        """Jog an axis by a fixed increment.

        Args:
            axis: 0=X, 1=Z
            direction: +1.0 or -1.0
            velocity: Jog speed in inches/sec
            distance: Increment in inches (always positive, direction sets sign)

        Returns True on success.
        """
        ...

    @abstractmethod
    def jog_stop(self, axis: int) -> bool:
        """Stop jogging on an axis. Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # MDI
    # ------------------------------------------------------------------

    @abstractmethod
    def mdi_command(self, command: str) -> bool:
        """Execute an MDI command (e.g., "G0 X1.0 Z0.5").

        Switches to MDI mode if needed. Returns True on success.
        """
        ...

    # ------------------------------------------------------------------
    # Spindle (informational — manual spindle, no VFD)
    # ------------------------------------------------------------------

    @abstractmethod
    def spindle_forward(self, rpm: float) -> bool:
        """Command spindle forward (M3). For encoder sync, not motor control."""
        ...

    @abstractmethod
    def spindle_reverse(self, rpm: float) -> bool:
        """Command spindle reverse (M4). For encoder sync, not motor control."""
        ...

    @abstractmethod
    def spindle_stop(self) -> bool:
        """Command spindle stop (M5)."""
        ...

    # ------------------------------------------------------------------
    # Overrides
    # ------------------------------------------------------------------

    @abstractmethod
    def set_feed_override(self, value: float) -> bool:
        """Set feed override (0.0–2.0). Returns True on success."""
        ...

    @abstractmethod
    def set_rapid_override(self, value: float) -> bool:
        """Set rapid override (0.0–1.0). Returns True on success."""
        ...

    @abstractmethod
    def set_spindle_override(self, value: float) -> bool:
        """Set spindle override (0.25–1.5). Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # Program Control
    # ------------------------------------------------------------------

    @abstractmethod
    def program_open(self, path: str) -> bool:
        """Open a G-code program file. Returns True on success."""
        ...

    @abstractmethod
    def program_run(self, start_line: int = 0) -> bool:
        """Run the loaded program from a line. Returns True on success."""
        ...

    @abstractmethod
    def program_pause(self) -> bool:
        """Pause program execution. Returns True on success."""
        ...

    @abstractmethod
    def program_resume(self) -> bool:
        """Resume paused program. Returns True on success."""
        ...

    def program_step(self) -> bool:
        """Single block: from idle start the program and stop after its first
        block; when paused run the next block; while running stop after the
        current block (LinuxCNC AUTO_STEP)."""
        return False

    def set_optional_stop(self, enabled: bool) -> bool:
        """Stop at M1 (optional stop) or not."""
        return False

    def set_single_block(self, enabled: bool) -> bool:
        """Tell HAL that single block is on, so the green button steps instead
        of resuming (industry-cam.hal section 10)."""
        return False

    @abstractmethod
    def program_stop(self) -> bool:
        """Stop program execution. Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # Tool
    # ------------------------------------------------------------------

    @abstractmethod
    def tool_change(self, tool_number: int) -> bool:
        """Request tool change (Tn M6). Returns True on success."""
        ...

    # ------------------------------------------------------------------
    # Touch-off / WCS
    # ------------------------------------------------------------------

    @abstractmethod
    def touch_off(self, axis: int, value: float, system: int = 1) -> bool:
        """Touch off an axis (set WCS offset).

        Args:
            axis: 0=X, 1=Z
            value: The value to set at current position (X in diameter)
            system: G54=1, G55=2, etc.

        Returns True on success.
        """
        ...
