"""Tool definition for Industry CAM Engine.

Defines tool geometry, orientation, and offsets.
Zero external dependencies.
"""

from dataclasses import dataclass
from enum import Enum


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
    DRILLING = "drilling"      # on-center axial hole-making (drill / spot / reamer)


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


def groove_corner(q: int) -> str:
    """Which corner of a grooving blade orientation Q names, i.e. the corner
    LinuxCNC drives and the operator touches off (F18, owner 2026-12-09):
    "tailstock-side" (+Z: Q1, Q4), "chuck-side" (-Z: Q2, Q3) or "centre"
    (Q6, Q8). From the Z sign of Q_TIP_DIRECTION; raises for Q5/Q7/Q9, which
    have no radial tip and are not grooving orientations."""
    dr, dz = Q_TIP_DIRECTION.get(int(q), (0, 0))
    if dr == 0:
        raise ValueError(f"Q{q} is not a grooving orientation")
    return "tailstock-side" if dz > 0 else "chuck-side" if dz < 0 else "centre"


def groove_point(q: int) -> str:
    """Operator wording for the point a grooving Q drives: "chuck-side corner",
    "tailstock-side corner" or "blade centreline" (Q6/Q8 control the centre of
    the cutting edge, not a corner - PR #28 review)."""
    corner = groove_corner(q)
    return "blade centreline" if corner == "centre" else f"{corner} corner"


def groove_touch_off(q: int) -> str:
    """How to touch off the point a grooving Q drives, for prompts."""
    if groove_corner(q) == "centre":
        return ("touch off one side edge of the blade, then shift Z by half the measured "
                "blade width to its centreline")
    return f"touch off the {groove_point(q)}"


def groove_corner_z(q: int, blade_width: float) -> float:
    """Programmed Z of the Q corner minus the blade's tailstock-side (+Z) edge,
    inches: 0 for a tailstock-side corner, -w for chuck-side, -w/2 for centre.
    Same placement as the tool graphic (geometry/tool_outline._groove)."""
    corner = groove_corner(q)
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the groove control point's Z offset from the blade's +Z edge: 0, -w or
    #     -w/2 by Q (an axis-aligned blade-width offset).
    #   Kernel equivalent: the Z extent of the kernel blade rectangle
    #     (geometry/tool_outline._groove) about its controlled point.
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline
    #   To remove: take it from that outline's Z bounds (models/ may not import the kernel:
    #     pass it in from geometry/).
    return {"tailstock-side": 0.0, "chuck-side": -blade_width,
            "centre": -blade_width / 2.0}[corner]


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
    # A reference tool (the QCTP master, T99 in this shop) is a setting datum
    # with no cutting edge: its Tools-tab type is REFERENCE_TYPE (below). Its
    # moves can't be swept, so the Generate checks leave them out and say so
    # (feature F9, 2026-12-09); every other tool in the same program is still
    # checked.
    is_reference: bool = False
    # Insert is REFERENCE_INSERT but the type is not Reference: checked as a real
    # tool, and Generate says how to make it a reference tool (PR #19 review).
    reference_insert_on_real_tool: bool = False
    # The Tools-tab type ("Twist Drill", "Grooving Internal", ...), set by
    # tools.tool_card_data.tool_card_to_tool_def; "" when the tool did not come
    # from a card. Read by BLOCK_REFUSED_CARD_TYPES (below).
    card_type: str = ""
    # The insert, stored once (audit 2026-12-10 item 1.1): its body shape
    # (INSERT_SHAPES), inscribed circle (inches) and grooving blade width as
    # the Tools tab knows them (tools.tool_card_data.insert_spec); "" / 0 when
    # unknown. The Q, nose radius and edge angles above complete it.
    # tool_insert() assembles the InsertSpec from these fields; there is no
    # second insert field. Read by the tool body of every feed / rapid check
    # (validation.tool_body, audit 1.2: true shape when the size is known,
    # else the edge-angle envelope), the ID-thread
    # pilot-depth reach (F6) and the groove planner (blade_width, F18: the
    # Q corner is placed on the matching groove edge with it; 0 = not a
    # grooving tool / not set).
    insert_shape: str = ""
    insert_ic: float = 0.0
    blade_width: float = 0.0


def insert_size_known(tool) -> bool:
    """Does the tool card give the tool's size, so the checks can use its true
    shape (validation/tool_body tier 1)? A body shape and an IC: the ISO code
    or IC field for an insert, the blade length for a grooving blade, and for
    a custom tool ("custom" shape: ground, brazed or form tools) its width
    across its edges, entered in the IC field (owner ruling 2026-12-11)."""
    return tool.insert_shape != "" and tool.insert_ic > 0.0


def tool_insert(tool) -> "InsertSpec":
    """The ToolDef's insert as an InsertSpec (geometry/tool_outline input):
    its Q, nose radius, edge angles, and the card's shape, IC and blade
    width, as stored (an unknown size stays IC 0 - the caller decides; F6's
    thread reach refuses it, validation/tool_body uses the edge-angle
    envelope). The one place an InsertSpec is built from a ToolDef."""
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    return InsertSpec(orientation=q, nose_radius=tool.nose_radius,
                      front_angle=tool.front_angle, back_angle=tool.back_angle,
                      shape=tool.insert_shape, ic=tool.insert_ic,
                      blade_width=tool.blade_width)


# Tools-tab types of the on-center axial hole-making tools (F1, drilling).
DRILL_CARD_TYPES = ("Center Drill", "Spot Drill", "Twist Drill", "Reamer", "Tap")

# Gate 2026-12-09: Tools-tab types that clearly cannot do a block, refused
# before planning (models.tool_policy.validate_block_tool_type),
# and what the block needs instead. Only these are refused: Custom, turning,
# boring and the other types keep whatever checks they had before. Reference
# is refused on these blocks separately (models.tool_policy._not_reference).
# block kind -> (refused Tools-tab types, the tool the block needs)
BLOCK_REFUSED_CARD_TYPES = {
    "OD thread": (DRILL_CARD_TYPES + ("Grooving/Parting", "Grooving Internal"), "a threading"),
    "ID thread": (DRILL_CARD_TYPES + ("Grooving/Parting", "Grooving Internal"), "a threading"),
    "OD groove": (DRILL_CARD_TYPES + ("Grooving Internal",), "an OD grooving"),
    "ID groove": (DRILL_CARD_TYPES + ("Grooving/Parting",), "an ID grooving"),
}


# The Tools-tab type of a REFERENCE tool (owner ruling on PR #19, 2026-12-09).
# It is the only thing that makes a tool a reference tool
# (tools.tool_card_data.tool_card_to_tool_def); number and insert play no part.
# Stored in the tool table's comment metadata (type=reference), which LinuxCNC
# carries but never reads.
REFERENCE_TYPE = "Reference"
# The insert a reference tool carries, and the pre-type marker: a row saved as
# "type=custom|insert=QCTP Master Tool" (today's T99) loads as REFERENCE_TYPE
# (tools.tool_table_io.deserialize_tool), with no table edit.
REFERENCE_INSERT = "QCTP Master Tool"


def no_cutting_geometry_hint(tool_number: int) -> str:
    """Why a real tool with D0 I0 J0 is refused, and the fix (card and Generate)."""
    return (f"A cutting tool needs a nose radius (D) or edge angles (I/J) in the tool table "
            f"for the rapid check; blade width alone is not enough. Enter T{tool_number}'s "
            f"nose radius or edge angles in the Tools tab (for a parting blade or drill, its "
            f"corner radius or point angles), or set its type to {REFERENCE_TYPE} if it does "
            f"not cut.")


def reference_insert_warning(tool_number: int) -> str:
    """Operator text for a tool whose insert is REFERENCE_INSERT but whose type is
    not REFERENCE_TYPE (ToolDef.reference_insert_on_real_tool): card and Generate."""
    return (f"T{tool_number}'s insert is '{REFERENCE_INSERT}', which suggests a reference "
            f"tool, but its type is not {REFERENCE_TYPE}, so it is checked as a real cutting "
            f"tool. If it is a reference tool, set its type to {REFERENCE_TYPE} in the Tools tab.")


# Insert body shapes the screen graphic can draw (geometry/tool_outline.py).
# ISO 1832 / ANSI B212.4 shape letters plus the non-ISO kinds this shop uses.
INSERT_SHAPES = ("C", "D", "V", "T", "S", "W", "R", "thread", "groove", "drill", "custom")


@dataclass(frozen=True)
class InsertSpec:
    """What the true-scale tool graphic needs (tool-graphic plan 2026-11-13).

    orientation: LinuxCNC Q (1-9); nose_radius: inches; front/back angle: the
    tool table I / J (degrees, tool frame as in geometry/tool_reach.py);
    shape: one of INSERT_SHAPES; ic: inscribed-circle diameter in inches
    (round: the insert diameter; groove: the visible blade length; drill: the
    drill diameter), 0 = unknown; blade_width: grooving blade width, inches;
    point_angle: drill point included angle, degrees (drill only).
    """
    orientation: int
    nose_radius: float
    front_angle: float
    back_angle: float
    shape: str
    ic: float = 0.0
    blade_width: float = 0.0
    point_angle: float = 0.0
