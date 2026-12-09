"""Machine constants.

Limits, velocities, acceleration, step/encoder scales, PID and FERROR are READ
FROM THE INI (hal/ini_values.py) - industry-cam.ini is the source of truth;
the fallbacks below are only used when no INI is found (debug campaign E5:
the hand-copied values had drifted, e.g. X travel 4.25 vs 5.95 r).
X joint values are X-AXIS (Joint 0, machine units = radius) unless stated.

All X limit values here are in DIAMETER (inches). Z values in inches.
"""

from hal.ini_values import ini_num as _ini

# =============================================================================
# Axis Travel Limits (machine coordinates)
# =============================================================================

# [JOINT_0] is in machine units = RADIUS; these are DIAMETER.
X_MIN_LIMIT = 2 * _ini("JOINT_0", "MIN_LIMIT", -0.05)    # inches (diameter)
X_MAX_LIMIT = 2 * _ini("JOINT_0", "MAX_LIMIT", 5.95)     # inches (diameter)
X_HOME = 2 * _ini("JOINT_0", "HOME", 4.25)               # inches (diameter)

Z_MIN_LIMIT = _ini("JOINT_1", "MIN_LIMIT", -5.0)         # inches
Z_MAX_LIMIT = _ini("JOINT_1", "MAX_LIMIT", 5.0)          # inches
Z_HOME = _ini("JOINT_1", "HOME", 0.0)                    # inches

# =============================================================================
# Axis Velocities & Acceleration
# =============================================================================

X_MAX_VELOCITY = _ini("AXIS_X", "MAX_VELOCITY", 1.7)        # inches/sec
Z_MAX_VELOCITY = _ini("AXIS_Z", "MAX_VELOCITY", 0.75)       # inches/sec
MAX_ACCELERATION = _ini("AXIS_X", "MAX_ACCELERATION", 3.0)  # inches/sec² (X axis)

# Jog defaults
DEFAULT_JOG_VELOCITY = 1.0    # inches/sec
MAX_JOG_VELOCITY = 2.0        # inches/sec

# MPG jog modes: (label, is_velocity_mode)
# Index must map directly to mux8 select encoding:
#   0 = sel2:0 sel1:0 sel0:0
#   1 = sel2:0 sel1:0 sel0:1
#   2 = sel2:0 sel1:1 sel0:0
#   3 = sel2:0 sel1:1 sel0:1
#   4 = sel2:1 sel1:0 sel0:0
#   5 = sel2:1 sel1:0 sel0:1
JOG_MODES = [
    (".0002",      False),   # Position: 0.0002" per MPG click
    (".001",       False),   # Position: 0.001" per MPG click
    ("Extra Slow", True),    # Velocity: ~0.1 in/s at moderate spin
    ("Slow",       True),    # Velocity: ~0.3 in/s at moderate spin
    ("Medium",     True),    # Velocity: ~0.45 in/s (geometric midpoint of Slow and Fast)
    ("Fast",       True),    # Velocity: ~0.6 in/s (capped by MAX_VEL)
]
DEFAULT_JOG_MODE_INDEX = 4  # "Medium" velocity mode (owner request 2026-11-22)
# NOTE: this default is a VELOCITY mode. From GUI startup the handwheels jog
# at a speed proportional to spin rate, not a fixed step per detent. Index 4
# must stay in step with JOG_MODES above if that list is ever reordered.

# MPG mode the compound slide runs in. Activating compound mode switches the
# MPG Mode combo to this entry. OWNER DECISION 2026-12-08: "Medium" (a
# VELOCITY mode) is accepted for compound jogging. Trade-off: in a velocity
# mode LinuxCNC may drop counts per joint when the handwheel outruns the joint,
# which can bend a taper/arc path slightly. To go back to exact per-detent
# compound moves, set this to 0 (.0002) or 1 (.001) - a position mode. While
# compound is active the operator may still pick any mode from the combo.
COMPOUND_JOG_MODE_INDEX = 4  # "Medium"

# Legacy alias for code that still references JOG_INCREMENTS
JOG_INCREMENTS = [0.0002, 0.001, 0.01, 0.1]
DEFAULT_JOG_INCREMENT_INDEX = 1  # 0.001"

# =============================================================================
# Spindle
# =============================================================================

SPINDLE_MAX_RPM = 3000
SPINDLE_MIN_RPM = 50
SPINDLE_DEFAULT_RPM = 500
SPINDLE_ENCODER_PPR = 1000     # Pulses per revolution
SPINDLE_ENCODER_SCALE = 4000   # PPR × 4 quadrature

# =============================================================================
# Steppers (UIRobot UIM8696PM)
# =============================================================================

X_STEP_SCALE = _ini("JOINT_0", "STEP_SCALE", -54186.667)   # steps per machine unit (signed!)
Z_STEP_SCALE = _ini("JOINT_1", "STEP_SCALE", -27093.333)   # steps/inch (signed!)

# Step timing (nanoseconds)
DIRSETUP = 20000
DIRHOLD = 20000
STEPLEN = 5000
STEPSPACE = 5000

# =============================================================================
# Linear Encoders (Sino KA300/KA500)
# =============================================================================

# Magnitude only. The SIGNS differ per joint (X -5080, Z +5080) - never flip one
# alone (CLAUDE.md "triple flip"); read the signed value from the INI.
ENCODER_SCALE = abs(_ini("JOINT_1", "ENCODER_SCALE", 5080))   # counts/inch (5µm)
ENCODER_RESOLUTION = 0.000197  # inches (5µm)

# =============================================================================
# PID Tuning (closed-loop stepper correction)
# =============================================================================

# X (Joint 0) values; Z has its own in [JOINT_1]. Display/reference only -
# the Tuning tab fields load from the INI itself.
PID_P = _ini("JOINT_0", "P", 125.0)
PID_I = _ini("JOINT_0", "I", 0.0)
PID_D = _ini("JOINT_0", "D", 0.002)
PID_FF0 = _ini("JOINT_0", "FF0", 0.0)
PID_FF1 = _ini("JOINT_0", "FF1", 1.0)
PID_FF2 = _ini("JOINT_0", "FF2", 0.0)
PID_DEADBAND = _ini("JOINT_0", "DEADBAND", 0.00025)       # inches
PID_MAX_OUTPUT = _ini("JOINT_0", "MAX_OUTPUT", 0.0)       # 0 = unlimited
PID_MAX_ERROR = _ini("JOINT_0", "MAX_ERROR", 0.0)

# Following error limits (X)
FERROR = _ini("JOINT_0", "FERROR", 0.100)                 # inches - at speed
MIN_FERROR = _ini("JOINT_0", "MIN_FERROR", 0.050)         # inches - at rest

# =============================================================================
# Homing
# =============================================================================

# Homing strategy: manual jog to switch, then trigger homing
# HOME_SEARCH_VEL = 0 means no automatic search
X_HOME_SEQUENCE = 0            # X homes first
Z_HOME_SEQUENCE = 1            # Z homes second

# =============================================================================
# Mesa Hardware
# =============================================================================

MESA_IP = "192.168.1.121"
MESA_FIRMWARE = "7i96s_7i85sd.bin"

# Encoder channel assignments (CLAUDE.md wiring table)
ENCODER_Z_LINEAR = 0           # 7i85S TB3 enc 0
ENCODER_X_LINEAR = 1           # 7i85S TB3 enc 1
ENCODER_MPG_Z = 2              # 7i85S TB3 enc 2
ENCODER_MPG_X = 3              # 7i85S TB2 enc 3
ENCODER_SPINDLE = 4            # 7i96S TB2 (onboard)

# Stepgen channel assignments (NOTE: swapped from joint numbering!)
STEPGEN_Z = 0                  # TB1 Step/Dir 0 = Z axis (Joint 1)
STEPGEN_X = 1                  # TB1 Step/Dir 1 = X axis (Joint 0)

# GPIO assignments (7i96S TB3)
GPIO_HOME_Z = 0                # TB3 P1
GPIO_FREE_1 = 1                # TB3 P2 (formerly Limit Z+, now free)
GPIO_FREE_2 = 2                # TB3 P3 (formerly Limit X-, now free)
GPIO_HOME_X = 3                # TB3 P4
GPIO_ESTOP = 4                 # TB3 P5
GPIO_JOG_Z_MINUS = 5          # TB3 P6
GPIO_JOG_Z_PLUS = 6           # TB3 P7
GPIO_JOG_X_MINUS = 7          # TB3 P8
GPIO_JOG_X_PLUS = 8           # TB3 P9
GPIO_CYCLE_START = 9           # TB3 P10 - green cycle button (wired, industry-cam.hal)
GPIO_CYCLE_STOP = 10           # TB3 P11 - red cycle-pause button (wired)

# 7i85S GPIO (accent pins)
GPIO_CYCLE_PAUSE = 11          # unused placeholder - the red button is gpio.010
GPIO_JOG_SCALE_SEL0 = 12      # Rotary switch bit 0
GPIO_JOG_SCALE_SEL1 = 13      # Rotary switch bit 1

# =============================================================================
# Tool
# =============================================================================

MAX_TOOLS = 6                  # Quick change tool post positions
