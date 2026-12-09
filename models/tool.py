"""Tool definition for Industry CAM Engine.

Defines tool geometry, orientation, and offsets.
Zero external dependencies.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class ToolOrientation(Enum):
    """LinuxCNC tool orientation codes 1-9 (Q word).

    The member NAMES are legacy and do NOT describe LinuxCNC's meaning. Per the
    LinuxCNC 2.9.6 manual Fig 2.16 (front-tool lathe), the cutting corner
    relative to the nose centre is: 1 -X+Z, 2 -X-Z (RH OD turning),
    3 +X-Z (conventional boring bar), 4 +X+Z, 5 +Z, 6 -X, 7 -Z, 8 +X, 9 centre.
    Only the integer value is sent to LinuxCNC.
    """
    OD_FRONT_RIGHT = 1
    OD_FRONT_LEFT = 2
    OD_BACK_RIGHT = 3
    OD_BACK_LEFT = 4
    ID_FRONT_RIGHT = 5
    ID_FRONT_LEFT = 6
    ID_BACK_RIGHT = 7
    ID_BACK_LEFT = 8
    CENTER = 9


class ToolDirection(Enum):
    """Cutting direction — determines G41 vs G42."""
    RIGHT = "R"
    LEFT = "L"
    NEUTRAL = "N"


class ToolType(Enum):
    """Tool category — influences available insert shapes and orientations."""
    TURNING = "turning"
    BORING = "boring"
    THREADING = "threading"
    GROOVING = "grooving"


# LinuxCNC orientation Q -> direction from the nose centre to the imaginary tip,
# (radius, Z). Fig 2.16 of the 2.9 manual (front-tool lathe). The programmed
# point of an uncompensated move is that tip; the nose centre is
# tip - nose_radius * direction (rs274 reports the tip under G41/G42 too).
Q_TIP_DIRECTION = {1: (-1, 1), 2: (-1, -1), 3: (1, -1), 4: (1, 1), 5: (0, 1), 6: (-1, 0),
                   7: (0, -1), 8: (1, 0), 9: (0, 0)}

# Which side of the part a Q cuts, from the radial sign of its tip direction:
# corner toward the centreline (-X) = an outside (OD) tool, Q1/Q2/Q6; toward
# the bore wall (+X) = an inside (ID) tool, Q3/Q4/Q8. Q5/Q7 (along Z) and Q9
# (centre) are in neither set and are not refused on either side.
OD_ORIENTATIONS = frozenset(q for q, (dr, _dz) in Q_TIP_DIRECTION.items() if dr < 0)
ID_ORIENTATIONS = frozenset(q for q, (dr, _dz) in Q_TIP_DIRECTION.items() if dr > 0)


def nose_centre_offset(tool) -> tuple:
    """Nose centre minus imaginary tip, (radius, Z), for this tool."""
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    dr, dz = Q_TIP_DIRECTION.get(q, (0, 0))
    return (-dr * tool.nose_radius, -dz * tool.nose_radius)


@dataclass(frozen=True)
class ToolDef:
    """Complete tool geometry definition — single source of truth.

    This dataclass flows from the tool table through the pipeline.
    TNR compensation is handled by LinuxCNC G41/G42 at runtime,
    not by the engine's coordinate computation.

    Coordinates:
        nose_radius: TNR in inches (radius)
        x_offset: CAM boundary X geometry offset in DIAMETER (inches)
        z_offset: Z offset in inches
        x_wear: CAM boundary X wear in DIAMETER (inches)
        ToolCardData stores X geometry/wear as radius and converts at this boundary.
        LinuxCNC tool.tbl stores their combined X total as RADIUS, not these values.
        z_wear: Z wear compensation in inches
    """
    tool_number: int
    nose_radius: float
    tip_angle: float             # Included angle (degrees)
    edge_length: float           # Cutting edge length (inches)
    orientation: ToolOrientation
    direction: ToolDirection
    tool_type: ToolType = ToolType.TURNING
    rotation: float = 0.0        # Tool rotation about tip (degrees, 0-360)
    description: str = ""
    x_offset: float = 0.0
    z_offset: float = 0.0
    x_wear: float = 0.0
    z_wear: float = 0.0
    # Cutting-edge angles from the tool table (I / J words, insert defaults from
    # tools/insert_geometry_lookup.py), degrees, in the tool's own frame:
    # measured from its feed direction (toward the chuck for a right-hand tool)
    # round toward the air side. CNMG in a 95 deg holder = 95 / 175. 0 / 0 =
    # unknown or round: the reach check (geometry/tool_reach.py) is skipped.
    front_angle: float = 0.0
    back_angle: float = 0.0
    # The insert as the tool table describes it (shape, IC size, ...), for
    # checks that need the insert's body, not only its tip (F6: how far an
    # internal threading insert reaches past Z end). None = not known.
    insert: Optional["InsertSpec"] = None


# Insert body shapes the screen graphic can draw (geometry/tool_outline.py).
# ISO 1832 / ANSI B212.4 shape letters plus the non-ISO kinds this shop uses.
INSERT_SHAPES = ("C", "D", "V", "T", "S", "W", "R", "thread", "groove", "custom")


@dataclass(frozen=True)
class InsertSpec:
    """What the true-scale tool graphic needs (tool-graphic plan 2026-11-13).

    orientation: LinuxCNC Q (1-9); nose_radius: inches; front/back angle: the
    tool table I / J (degrees, tool frame as in geometry/tool_reach.py);
    shape: one of INSERT_SHAPES; ic: inscribed-circle diameter in inches
    (round: the insert diameter; groove: the visible blade length), 0 = unknown;
    blade_width: grooving blade width, inches.
    """
    orientation: int
    nose_radius: float
    front_angle: float
    back_angle: float
    shape: str
    ic: float = 0.0
    blade_width: float = 0.0
