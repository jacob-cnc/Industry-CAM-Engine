"""Multi-block program data structures for Industry CAM Engine.

Defines threading, grooving, and program block types for the
multi-operation conversational programming system.

Zero external dependencies.
"""

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ThreadingParams:
    """A threading operation - field driven (owner plan 2026-11-12,
    docs/handoffs/2026-11-12-threading-workflow-plan.md).

    Diameters in inches. X start / X end are the NOMINAL MAJOR at Z start / Z end
    (equal = straight, different = taper). The cut depth is never typed: the
    thread data (models/thread_data.py) gives ``root_offset`` = root - X for the
    chosen standard and class (Custom: the form's basic depth), so

        external   crest = X              root = X + root_offset   (root_offset < 0)
        internal   crest = pilot (tap drill)  root = X + root_offset (>= 0)

    Z end is where the tool pulls out (no pull-out chamfer). RH only.
    """
    designation: str            # "1/4-20 UNC", "M6x1", ... or "Custom"
    thread_type: str            # "UNC", ..., "NPT" or "Custom"
    thread_class: str           # "2A", "6H", "2G", ... ("" for NPT / Custom)
    form: str                   # thread_data.FORMS key: "60", "acme", "tr", "npt"
    is_internal: bool
    x_start: float              # nominal major at Z start (DIAMETER)
    x_end: float                # nominal major at Z end (DIAMETER)
    start_z: float
    end_z: float                # where the tool pulls out
    pitch: float                # inches per thread
    root_offset: float          # root - X (DIAMETER), from the standard / class
    pilot_dia: float            # internal: the crest (tap drill); 0 for external
    num_passes: int
    spring_passes: int
    num_starts: int
    entry_angle: float          # compound infeed angle (G76 Q), degrees
    spindle_rpm: float
    tool_number: int
    degression: float = 2.0     # G76 R: 2.0 = constant area per pass (LinuxCNC)

    @property
    def is_taper(self) -> bool:
        return abs(self.x_end - self.x_start) > 1e-9

    @property
    def lead(self) -> float:
        return self.pitch * max(1, int(self.num_starts))

    def root_at(self, x: float) -> float:
        return x + self.root_offset

    def crest_at(self, x: float, form_depth: float) -> float:
        """Crest diameter where the nominal major is x. Internal straight threads
        use the pilot; internal tapers follow the root line (form depth)."""
        if not self.is_internal:
            return x
        if not self.is_taper:
            return self.pilot_dia
        return self.root_at(x) - 2.0 * form_depth


@dataclass(frozen=True)
class GroovingParams:
    """Parameters for a grooving or parting operation.

    Grooving is purely radial plunging — no side-cutting.
    For grooves wider than blade width, multiple plunge positions
    are computed automatically.

    Coordinates:
        z_start: Left edge of groove (less negative Z, closer to chuck)
        z_end: Right edge of groove (more negative Z, toward tailstock)
        groove_depth: Radial depth on DIAMETER (inches)
        start_diameter: OD at groove location (DIAMETER, inches)
        peck_depth: Per-peck radial infeed (DIAMETER, inches)
        peck_retract: Retract between pecks (DIAMETER, inches)
        blade_width: Grooving insert width (inches, along Z axis)
    """
    # Groove type
    groove_type: str            # "single", "multiple", "parting"
    is_internal: bool           # True = ID grooving, False = OD grooving

    # Geometry
    z_start: float              # Left edge Z (less negative)
    z_end: float                # Right edge Z (more negative)
    groove_depth: float         # Radial depth (DIAMETER, inches)
    start_diameter: float       # OD at groove location (DIAMETER, inches)

    # Peck cycle
    peck_enabled: bool
    peck_depth: float           # Per-peck radial infeed (DIAMETER, inches)
    peck_retract: float         # Retract between pecks (DIAMETER, inches)

    # Cutting parameters
    feed: float                 # Radial plunge feed (inches/rev)
    spindle_rpm: float
    tool_number: int
    blade_width: float          # Insert width (inches, along Z)

    @property
    def groove_width(self) -> float:
        """Total groove width along Z axis (always positive)."""
        return abs(self.z_start - self.z_end)

    @property
    def bottom_diameter(self) -> float:
        """Diameter at groove bottom."""
        if self.is_internal:
            return self.start_diameter + self.groove_depth
        else:
            return self.start_diameter - self.groove_depth


@dataclass(frozen=True)
class GroovePlunges:
    """The ONE groove result (audit 2026-12-10 item 1.1), made by
    planners.grooving_planner.groove_plunges and consumed by the writer
    (outputs/gcode_writer.write_grooving_block), the Generate note and the
    pilot-depth check (validation.pre_planning_validator.
    validate_id_groove_pilot_depth). Nobody recomputes any of it.

    blade_width: the tool table's blade width, inches (F18).
    orientation: the tool's Q; it names the programmed point (LinuxCNC).
    corner: models.tool.groove_corner(orientation): "tailstock-side",
        "chuck-side" or "centre".
    positions: the programmed Z of each plunge (that point), inches.
    chuck_reach: how far the blade extends toward the chuck (-Z) past the
        programmed point, inches: the blade width for a tailstock-side
        corner, 0 for a chuck-side corner, half of it for the centreline.
    """
    blade_width: float
    orientation: int
    corner: str
    positions: tuple
    chuck_reach: float

    def blade_at(self, z: float) -> tuple:
        """(z_min, z_max) of the blade when its programmed point is at z."""
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the blade's physical Z interval from the programmed point, chuck reach
        #     and blade width (axis-aligned); drives the pilot / collision checks.
        #   Kernel equivalent: the Z bounds of the kernel blade rectangle
        #     (geometry/tool_outline._groove) translated to the programmed point.
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline
        #   To remove: take the interval from that outline (pass it in from geometry/).
        return (z - self.chuck_reach, z - self.chuck_reach + self.blade_width)

    @property
    def blade_intervals(self) -> tuple:
        """The blade's physical Z interval at each plunge, in plunge order."""
        return tuple(self.blade_at(z) for z in self.positions)


@dataclass(frozen=True)
class DrillingParams:
    """A single on-center axial drilling operation (owner rulings 2026-12-09, PR #20).

    A hole on the spindle centreline (X0) fed along Z by a drill held in the
    QCTP. The motion is a canned cycle's (G81 / G82 / G83 / G73), emitted as
    explicit G0 / G1 / G4 because LinuxCNC's canned cycles in G18 drill along Y.

    Inches; Z positive away from the chuck (feeds go to more-negative Z):
        z_start:        the R plane - where feed begins and where pecks and the
                        end of the cycle return to
        z_end:          depth of the drill TIP (canned-cycle Z), below z_start
        peck_style:     "none" (G81: feed to z_end, rapid out), "full_retract"
                        (G83: peck, rapid to z_start, rapid back to just above
                        the last depth) or "chip_break" (G73: peck, back off
                        retract_amount)
        peck_amount:    Q, per-peck depth (peck styles)
        retract_amount: chip-break back-off (chip_break)
        dwell:          seconds at the bottom (G82); 0 = none
        feed:           inch/rev
        spindle_rpm:    S; the spindle is manual (no VFD) - S sets the at-speed
                        window, it does not command the spindle
    """
    tool_number: int
    spindle_rpm: float
    feed: float
    z_start: float
    z_end: float
    peck_style: str = "none"
    peck_amount: float = 0.0
    retract_amount: float = 0.0
    dwell: float = 0.0

    PECK_STYLES = ("none", "full_retract", "chip_break")

    @classmethod
    def from_saved(cls, data: dict, tool_number: int) -> "DrillingParams":
        """From a drilling block's saved fields. Programs saved before the
        2026-12-09 rework (they have ``r_plane``) are converted: their R plane
        is the new Z start, the tip goes to (face Z - depth), and the peck
        flags become a peck style. Fields the path doesn't use (operation,
        stock, depth reference, through hole) are ignored."""
        d = migrate_legacy_drilling(data) if "r_plane" in data else dict(data)
        return cls(
            tool_number=int(tool_number),
            spindle_rpm=float(d.get("spindle_rpm", 1200)),
            feed=float(d.get("feed", 0.004)),
            z_start=float(d.get("z_start", 0.1)),
            z_end=float(d.get("z_end", -0.5)),
            peck_style=str(d.get("peck_style", "none")),
            peck_amount=float(d.get("peck_amount", 0.1)),
            retract_amount=float(d.get("retract_amount", 0.010)),
            dwell=float(d.get("dwell", 0.0)),
        )


def legacy_tip_length(drill_diameter: float, point_angle: float) -> float:
    """Axial length of a drill's conical point, (D/2) / tan(point/2), exactly as
    the pre-rework planner computed it; 0 for a flat point (>= 180 deg)."""
    if point_angle >= 180.0:
        return 0.0
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: a drill point's axial length, (D/2) / tan(point/2), to turn a legacy
    #     saved program's depth into its Z end (migrate_legacy_drilling).
    #   Kernel equivalent: the point edge at half the point angle to the axis
    #     (gp_Dir2d.Angle), cut at the drill radius (models/ may not import the kernel).
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_drill_point_lengths_vs_kernel_angle
    #   To remove: compute it in geometry/ with that kernel edge and pass it in.
    return (drill_diameter / 2.0) / math.tan(math.radians(point_angle / 2.0))


def migrate_legacy_drilling(data: dict, tool=None) -> dict:
    """New-format fields for a drilling block saved before the 2026-12-09
    rework (it has ``r_plane``). Its R plane becomes Z start, its peck flags a
    peck style. Its depth was measured from the face (``z_start``):
      to the tip (``depth_to_tip`` and not a through hole): Z end = face - depth;
      to the full diameter (shoulder) or a through hole: the old planner put the
        tip one point length deeper, Z end = face - depth - (D/2)/tan(point/2),
        with D = 2 x tool nose radius and the point = tool tip angle.
    The shoulder / through form needs ``tool`` (a ToolDef). Without it, or when
    its diameter or point angle is unknown (<= 0), Z end stays face - depth and
    ``load_note`` asks the operator to check Z end; a converted depth also gets
    a ``load_note``, shown once in the drilling panel."""
    face, depth = float(data.get("z_start", 0.0)), float(data.get("depth", 0.5))
    style = ("none" if not data.get("peck_enabled", True)
             else "full_retract" if data.get("full_retract", True) else "chip_break")
    out = {"tool_number": data.get("tool_number"),
           "spindle_rpm": data.get("spindle_rpm", 1200), "feed": data.get("feed", 0.004),
           "z_start": data["r_plane"], "z_end": face - depth,
           "peck_style": style, "peck_amount": data.get("peck_increment", 0.1),
           "retract_amount": 0.010, "dwell": data.get("dwell", 0.0)}
    if out["tool_number"] is None:
        del out["tool_number"]
    to_shoulder = data.get("through_hole", False) or not data.get("depth_to_tip", True)
    if not to_shoulder:
        return out
    what = "through hole" if data.get("through_hole", False) else "depth to full diameter"
    dia = 2.0 * tool.nose_radius if tool is not None else 0.0
    point = tool.tip_angle if tool is not None else 0.0
    if dia <= 0.0 or point <= 0.0:
        out["load_note"] = (
            f"Check Z end: this block was saved as {depth:.4f} deep ({what}). The old "
            f"program put the drill tip deeper by the point length, but the tool's "
            f"diameter or point angle is unknown, so Z end was left at Z{face - depth:.4f}.")
        return out
    out["z_end"] = face - depth - legacy_tip_length(dia, point)
    out["load_note"] = (
        f"Z end converted from the old {what} form: {depth:.4f} deep from Z{face:.4f} "
        f"with a D{dia:.4f} {point:g} deg drill puts the tip at Z{out['z_end']:.4f}.")
    return out


@dataclass
class ProgramBlock:
    """One operation in the multi-block program.

    Each block is self-contained with its own type, tool, and parameters.
    The block list defines the execution order.
    """
    block_id: int               # Unique ID for UI tracking (auto-assigned)
    block_type: str             # "od_profile", "id_profile", "threading_od",
                                # "threading_id", "grooving_od", "grooving_id",
                                # "parting", "drilling"
    tool_number: int = 1        # Tool for this block
    enabled: bool = True        # Toggle on/off without deleting
    label: str = ""             # User-editable display name (auto-generated if empty)
    visible: bool = True        # Graph visibility toggle
    params_data: dict = field(default_factory=dict)  # Block-specific field state (segments, stock, etc.)

    @property
    def display_label(self) -> str:
        """Label shown in the block list UI."""
        if self.label:
            return self.label
        # Auto-generate from type
        type_labels = {
            "od_profile": "OD Profile",
            "id_profile": "ID Profile",
            "threading_od": "Threading OD",
            "threading_id": "Threading ID",
            "grooving_od": "Grooving OD",
            "grooving_id": "Grooving ID",
            "parting": "Parting",
            "drilling": "Drilling",
        }
        return type_labels.get(self.block_type, self.block_type)

    @property
    def is_profile(self) -> bool:
        """True if this is a profile (turning) block."""
        return self.block_type in ("od_profile", "id_profile")

    @property
    def is_threading(self) -> bool:
        """True if this is a threading block."""
        return self.block_type in ("threading_od", "threading_id")

    @property
    def is_grooving(self) -> bool:
        """True if this is a grooving or parting block."""
        return self.block_type in ("grooving_od", "grooving_id", "parting")

    @property
    def is_drilling(self) -> bool:
        """True if this is an on-center axial drilling block."""
        return self.block_type == "drilling"
