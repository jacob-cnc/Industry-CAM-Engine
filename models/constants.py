"""System constants for Industry CAM Engine.

All tolerance values, densification parameters, and arc acceptance windows.
These are the single source of truth for numeric thresholds used throughout the engine.
"""

# System operating tolerance — closure gaps, interval merging, point comparisons
TOLERANCE: float = 0.0005  # inches

# Area threshold for oracle coverage/gouge checks
TOLERANCE_SQ: float = TOLERANCE ** 2  # 0.00000025 sq in

import math

# LinuxCNC 2.9.6's I/K arc acceptance window, as its source computes it
# (src/emc/rs274ngc/interp_internal.hh:74 / :82, the defaults when the INI's
# [RS274NGC] CENTER_ARC_RADIUS_TOLERANCE_INCH / _MM are unset - an INI value
# can only tighten them): 2 * .001 * sqrt(2) = .0028284271... in, and
# 2 * .01 * sqrt(2) mm (= .0011136 in) for a G21 program. Not the rounded
# .00283, which accepted arcs LinuxCNC refuses (PR #46 review).
CENTER_ARC_RADIUS_TOLERANCE_INCH: float = 2 * 0.001 * math.sqrt(2)
CENTER_ARC_RADIUS_TOLERANCE_MM: float = 2 * 0.01 * math.sqrt(2)

# LinuxCNC's R-format arc tolerance, and its zero-radius limit for I/K arcs
# (RADIUS_TOLERANCE_INCH, interp_internal.hh:78; _MM = it * 25.4, :85)
RADIUS_TOLERANCE: float = 0.00005

# LinuxCNC's relative spiral tolerance for I/K arcs (SPIRAL_RELATIVE_TOLERANCE,
# interp_internal.hh:88)
SPIRAL_RELATIVE_TOLERANCE: float = 0.001

# Zone shading tessellation maximum chord error
DISPLAY_TOLERANCE: float = 0.001  # inches

# Shapely polygon maximum chord error (cos_limit=0.9999)
DENSIFICATION_ERROR: float = 0.000025  # inches

# Adaptive densification cosine limit for Shapely polygons
SHAPELY_COS_LIMIT: float = 0.9999

# Adaptive densification cosine limit for display
DISPLAY_COS_LIMIT: float = 0.999

# Maximum recursion depth for adaptive densification (Shapely)
MAX_DENSIFICATION_DEPTH: int = 12

# Display densification max depth
MAX_DISPLAY_DEPTH: int = 10

# Quadrant arc edge decomposition chord error tolerance (inches)
# Used by finish planner when decomposing elliptical/spline edges into G2/G3 arcs
QUADRANT_CHORD_ERROR: float = 0.0001  # 0.1 thou

# Final X approach to a cleanup/finish contour (owner 2026-11-11): rapid to this
# DIAMETER distance short of the entry X on the approach side (outside for OD,
# inside for ID), then FEED the rest at the pass feed - the same way every time.
# X has .0156 dia backlash and ~.0005 dia start-of-move windup (bench 2026-11-11);
# a fixed-length feed in one direction loads the nut on the same side and arrives
# without a rapid's hard stop. Must stay longer than the X backlash.
CONTOUR_FEED_IN_DIA: float = 0.020

# Safe retract X between passes (DIAMETER): this far outside the stock OD (OD) or
# inside the pilot hole (ID), .005 per side. Shared by the transition planner
# and the G-code writer, which used to repeat the literal (audit 3.5).
SAFE_X_CLEARANCE_DIA: float = 0.010
