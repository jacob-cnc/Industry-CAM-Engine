"""Pre-planning validation for Industry CAM Engine.

Validates profile geometry before zone construction.
Catches invalid arcs, unclosed profiles, and constraint violations.

Imports from: models/
"""

import math
from typing import List

from models.profile import ClosedProfile, SegmentType, MachiningMode
from models.stock import StockDef
from models.tool import BLOCK_REFUSED_CARD_TYPES, OD_ORIENTATIONS, ToolType
from models.validation import ValidationResult, Severity
from models.constants import TOLERANCE
from models.gcode_format import coord_format, printed
from geometry.arc_helpers import compute_arc_x_extremum, is_arc_within_x_bounds


def _compute_arc_center(
    x1_r: float, z1: float, x2_r: float, z2: float,
    radius: float, is_cw: bool
) -> tuple:
    """Centre of a profile arc in radius space - delegates to geometry.arc_math.radius_arc_centre
    (the single arc-centre implementation, kernel-checked; 2026-11-12).

    Args: start (x1_r, z1), end (x2_r, z2) in radius space; radius = |R|;
    is_cw True for +R (clockwise in (r, z)). Returns (centre_r, centre_z) or None.
    """
    from geometry.arc_math import radius_arc_centre
    return radius_arc_centre((x1_r, z1), (x2_r, z2), radius if is_cw else -radius)


def validate_profile(profile: ClosedProfile, stock: StockDef) -> List[ValidationResult]:
    """Pre-planning geometry validation.

    Checks:
    - Arc radius >= chord_length / 2 for every ARC segment
    - All X values positive (diameter convention)
    - Profile starts at Z=0 (within TOLERANCE)
    - Profile ends at Z_end (within TOLERANCE)
    - OD: profile X <= stock_dia
    - ID: profile X >= pilot_hole_dia (if applicable)

    Returns list of ValidationResult (empty = all valid).
    """
    results = []
    segments = profile.segments

    if not segments:
        results.append(ValidationResult(
            severity=Severity.ERROR,
            category="geometry",
            message="Profile has no segments.",
            recommendation="Add at least one profile segment.",
        ))
        return results

    # Check first segment Z = 0
    first_z = segments[0].z
    if abs(first_z) > TOLERANCE:
        results.append(ValidationResult(
            severity=Severity.ERROR,
            category="geometry",
            message=f"Profile must start at Z=0.000. Current first segment Z={first_z:.5f}.",
            recommendation=f"Set first segment Z to 0.000.",
            location=(segments[0].x, first_z),
        ))

    # Check each segment
    prev_x = segments[0].x
    prev_z = segments[0].z

    for i, seg in enumerate(segments[1:], start=1):
        # All X must be positive (diameter convention)
        if seg.x < -TOLERANCE:
            results.append(ValidationResult(
                severity=Severity.ERROR,
                category="geometry",
                message=f"Segment {i+1}: X must be positive (diameter convention). Got X={seg.x:.5f}.",
                recommendation=f"Did you mean X={abs(seg.x):.5f}?",
                location=(seg.x, seg.z),
            ))

        # Quadrant arc: a true circular quarter (geometry/arc_entry.py)
        if seg.segment_type == SegmentType.ARC and seg.quadrant:
            from geometry.arc_entry import quadrant_problem
            problem = quadrant_problem(prev_x, prev_z, seg.x, seg.z)
            if problem is None and abs(seg.x - prev_x) < 2e-5:
                problem = "A same-X quadrant arc here would cross the centreline; check the end points."
            if problem:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="geometry",
                    message=f"Segment {i+1} (Q arc): {problem}",
                    recommendation="Use end points with equal X (radius) and Z changes, or a radius.",
                    location=(seg.x, seg.z),
                ))

        # Arc validation
        if seg.segment_type == SegmentType.ARC and seg.radius != 0.0:
            # Compute chord length between previous endpoint and this endpoint
            dx = (seg.x - prev_x) / 2.0  # Convert to radius for distance calc
            dz = seg.z - prev_z
            chord_length = math.sqrt(dx * dx + dz * dz)

            # Arc radius must be >= chord_length / 2
            abs_radius = abs(seg.radius)
            min_radius = chord_length / 2.0

            if abs_radius < min_radius - TOLERANCE:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="geometry",
                    message=(
                        f"Segment {i+1} (Arc): Radius {abs_radius:.5f}\" is smaller than "
                        f"minimum valid radius {min_radius:.5f}\" (chord/2)."
                    ),
                    recommendation=f"Increase radius to at least {min_radius + TOLERANCE:.5f}\" or adjust endpoints.",
                    location=(seg.x, seg.z),
                ))
            elif abs_radius >= min_radius - TOLERANCE:
                # Radius is valid — check if the arc exceeds X bounds
                # Compute arc center using cross-product selection (same as planners)
                x1_r = prev_x / 2.0  # Convert diameter to radius
                x2_r = seg.x / 2.0
                is_cw = seg.radius > 0

                center = _compute_arc_center(x1_r, prev_z, x2_r, seg.z, abs_radius, is_cw)
                if center is not None:
                    cx, cz = center
                    if not is_arc_within_x_bounds(cx, cz, abs_radius, x1_r, prev_z, x2_r, seg.z, is_cw, TOLERANCE):
                        # Compute the actual extremum for the error message
                        x_min_arc, x_max_arc = compute_arc_x_extremum(
                            cx, cz, abs_radius, x1_r, prev_z, x2_r, seg.z, is_cw
                        )
                        x_min_bound = min(x1_r, x2_r)
                        x_max_bound = max(x1_r, x2_r)

                        # Determine which bound is violated
                        if x_max_arc > x_max_bound + TOLERANCE:
                            extremum = x_max_arc
                        else:
                            extremum = x_min_arc

                        results.append(ValidationResult(
                            severity=Severity.ERROR,
                            category="geometry",
                            message=(
                                f"Segment {i+1} (Arc): Arc from X={prev_x:.4f}\" to X={seg.x:.4f}\" "
                                f"with radius={abs_radius:.5f}\" exceeds X bounds. "
                                f"The arc path reaches X={extremum * 2:.4f}\" (dia) which is outside "
                                f"[{x_min_bound * 2:.4f}\", {x_max_bound * 2:.4f}\"] (dia). "
                                f"Consider using a larger radius or splitting into two segments."
                            ),
                            recommendation=(
                                f"Increase radius to reduce arc bulge, adjust endpoints, "
                                f"or split into two segments."
                            ),
                            location=(seg.x, seg.z),
                        ))

        # OD mode: profile X should not exceed stock diameter
        if profile.mode == MachiningMode.OD:
            if seg.x > stock.diameter + TOLERANCE:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="geometry",
                    message=f"Segment {i+1}: X={seg.x:.4f}\" exceeds stock diameter {stock.diameter:.4f}\".",
                    recommendation="Reduce X or increase stock diameter.",
                    location=(seg.x, seg.z),
                ))

        prev_x = seg.x
        prev_z = seg.z

    if not any(r.severity == Severity.ERROR for r in results):
        from geometry.zone_builder import contour_z_end
        actual_depth = contour_z_end(profile)
        if abs(actual_depth - profile.z_end) > TOLERANCE:
            results.append(ValidationResult(
                severity=Severity.ERROR, category="geometry",
                message=f"Operation Z End {profile.z_end:.5f} does not match contour depth {actual_depth:.5f}.",
                recommendation="Rebuild the operation from its contour.",
            ))

    return results


def validate_id_block_tool(tool, block_label: str, operation: str,
                           role: str) -> List[ValidationResult]:
    """Gate 1 for an inside (ID) block: refuse an outside (OD) tool.

    An OD orientation (Q1/Q2/Q6, models.tool.OD_ORIENTATIONS) points the
    cutting corner at the centreline, so inside a bore the insert faces away
    from the wall it has to cut and its body sits where that wall is. Owner
    slip 2026-11-09 (a boring bar on an OD profile) added this for profiles;
    F5 (2026-12-09) applies it to ID grooves and ID threads, which before were
    caught only by the whole-program rapid check, late and with a message
    about a rapid. Q5/Q7/Q9 (along Z, centre) are not refused.

    operation: what the block is, for the message ("ID profile", "ID groove",
    "ID thread"); role: what the tool does in it ("roughing", "grooving", ...).
    """
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    if q not in OD_ORIENTATIONS:
        return []
    name = f"T{tool.tool_number}"
    return [ValidationResult(
        severity=Severity.ERROR,
        category="safety",
        message=(f"{name} ({role}) is an OD tool: its orientation Q{q} points the cutting "
                 f"corner toward the centreline. Block '{block_label}' is an {operation}, "
                 f"which needs an inside tool with the corner pointing at the bore wall "
                 f"(orientation Q3, Q4 or Q8)."),
        recommendation=(f"Choose an inside tool for block '{block_label}', or, if {name} "
                        f"really is an inside tool, correct its orientation in the Tools tab."),
    )]


def validate_block_tool_type(tool, block_kind: str) -> List[ValidationResult]:
    """Gate 1 for a groove or thread block: refuse a Tools-tab type that clearly
    cannot do it (a drill, or the other side's grooving blade), per
    models.tool.BLOCK_REFUSED_CARD_TYPES. block_kind: "OD thread", "ID thread",
    "OD groove" or "ID groove". Any other type passes (no new blockers for
    Custom / turning tools; gate 2026-12-09 review)."""
    refused, needs = BLOCK_REFUSED_CARD_TYPES[block_kind]
    card_type = getattr(tool, "card_type", "")
    if card_type not in refused:
        return []
    return [ValidationResult(
        severity=Severity.ERROR,
        category="safety",
        message=(f"T{tool.tool_number} is a {card_type} tool; an {block_kind} block needs "
                 f"{needs} tool."),
    )]


def validate_grooving_tool(tool, block_label: str, internal: bool,
                           groove_width: float) -> List[ValidationResult]:
    """Gate 1 for a groove block: the tool, its blade and the groove width.

    The planner programs the point the tool's Q names (a corner, or the blade
    centreline) on the matching groove edge, using the tool table's blade
    width (F18). So the block needs:
    - a grooving tool (Tools-tab type Grooving/Parting or Grooving Internal):
      no other tool type says which point of a blade it drives or how wide
      the blade is (PR #28 review);
    - a Q on the side being grooved: OD Q1/Q2/Q6, ID Q3/Q4/Q8 (an OD Q on an
      ID groove is refused first, by validate_id_block_tool);
    - a blade width, no wider than the groove: a narrower groove would be cut
      past both of its edges.
    groove_width: |Z start - Z end| of the block, inches.
    """
    from models.tool import ID_ORIENTATIONS
    name = f"T{tool.tool_number}"
    side, needed = ("ID", ID_ORIENTATIONS) if internal else ("OD", OD_ORIENTATIONS)
    groover = "Grooving Internal" if internal else "Grooving/Parting"
    if getattr(tool, "tool_type", None) != ToolType.GROOVING:
        kind = getattr(getattr(tool, "tool_type", None), "value", "unknown")
        return [ValidationResult(
            severity=Severity.ERROR, category="safety",
            message=(f"{name} is a {kind} tool (its Tools-tab type), not a grooving tool. "
                     f"Block '{block_label}' is an {side} groove, which needs a "
                     f"{groover} tool with a measured blade width, so the engine knows which "
                     f"point of the blade it drives and how wide the blade is."),
            recommendation=(f"Choose a {groover} tool for block '{block_label}', or set up "
                            f"{name} as one in the Tools tab (type {groover}, Blade W, and "
                            f"the corner you touch off)."),
        )]
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    if q not in needed:
        qs = ", ".join(f"Q{n}" for n in sorted(needed))
        return [ValidationResult(
            severity=Severity.ERROR, category="safety",
            message=(f"{name} (grooving) has orientation Q{q}, which does not name a corner "
                     f"or the centreline of a blade cutting an {side} groove. Block "
                     f"'{block_label}' needs {qs}."),
            recommendation=(f"Set {name}'s orientation in the Tools tab to the point you "
                            f"touch off ({qs}), or choose a {groover} tool."),
        )]
    w = tool.blade_width
    if not w > 0:
        return [ValidationResult(
            severity=Severity.ERROR, category="safety",
            message=(f"{name} (grooving) has no blade width in the tool table, so the engine "
                     f"can't place its Q{q} point on the edges of groove '{block_label}'."),
            recommendation=(f"Measure the blade and enter its width as Blade W on {name}'s "
                            f"card in the Tools tab."),
        )]
    from models.constants import TOLERANCE
    if groove_width < w - TOLERANCE:
        return [ValidationResult(
            severity=Severity.ERROR, category="safety",
            message=(f"Groove '{block_label}' is {groove_width:.4f} wide (Z start to Z end), "
                     f"narrower than {name}'s {w:.4f} blade, so the blade would cut past both "
                     f"edges of the groove."),
            recommendation=(f"Widen the groove to at least {w:.4f}, or choose a grooving "
                            f"tool with a blade no wider than {groove_width:.4f}."),
        )]
    return []


def _show(value: float, d: int) -> str:
    """A printed-unit value for a message: at the G-code's precision when it
    lies on that grid, else one digit more (a reach past a printed Z)."""
    return f"{value:.{d}f}" if abs(value - round(value, d)) < 1e-9 else f"{value:.{d + 1}f}"


# Float noise only, far below the printed digit (1e-4 in, 1e-3 mm), so an
# insert or blade whose edge lands exactly on the printed Pilot Depth passes.
_EQUAL = 1e-9

LAYDOWN_THREAD_NOTE = ("The insert reach assumes a laydown triangular threading insert; "
                       "on-edge inserts are not modelled.")


def validate_id_pilot_depth(block_label: str, operation: str, controlled_z: float,
                            pilot_depth_z, unit_mode: str = "inch",
                            detail: str = "", reach: float = 0.0) -> List[ValidationResult]:
    """Gate 1 for an ID groove or ID thread: refuse a block whose tool reaches
    below the bottom of the pilot hole it is cut in (F6, issue #16; owner
    ruling 2026-12-09: option A, a Pilot Depth set per ID block).

    pilot_depth_z: the Z of the pilot's bottom, as the block's Pilot Depth
    field holds it (inches, <= 0). None (blank, and every program saved before
    F6) means the pilot runs through the stock to its back face, so there is
    no pilot bottom to reach and no depth is refused here.

    controlled_z: the deepest Z the block PROGRAMS for the tool's controlled
    point (groove: the deepest plunge Z; thread: Z end), inches. reach: how far
    the tool body extends toward the chuck past that point, inches (groove:
    the planner's blade width; thread: the insert's reach). detail: a sentence
    saying where the reach comes from.

    Comparison (PR #29 re-review): the machine receives controlled_z as the
    G-code prints it, and the tool body hangs off that printed coordinate. So
    deepest = printed(controlled_z) - reach, in the printed unit
    (models.gcode_format.printed, the writer's own rule: 4 places in inch, 3 in
    mm). The block is refused when deepest < printed(Pilot Depth); equal
    passes (to float noise, _EQUAL). No tolerance lets a deeper tool through.
    """
    if pilot_depth_z is None:
        return []
    conv, _fmt = coord_format(unit_mode)
    deepest = printed(controlled_z, unit_mode) - reach * conv
    pilot = printed(pilot_depth_z, unit_mode)
    if deepest >= pilot - _EQUAL:
        return []
    unit, d = ("mm", 3) if unit_mode == "metric" else ("in", 4)
    return [ValidationResult(
        severity=Severity.ERROR,
        category="safety",
        message=(f"Block '{block_label}' is an {operation} that reaches Z{_show(deepest, d)} "
                 f"{unit}, {_show(pilot - deepest, d)} {unit} below the bottom of its pilot "
                 f"hole at Z{pilot:.{d}f} {unit} (the block's Pilot Depth)."
                 f"{' ' + detail if detail else ''} Below the pilot there is no hole for the "
                 f"tool: it would plunge into solid stock."),
        recommendation=(f"Keep the tool in block '{block_label}' at or above Z{pilot:.{d}f}, "
                        f"or, if the pilot is deeper, correct the block's Pilot Depth (leave "
                        f"it blank for a pilot drilled through the stock)."),
    )]


def validate_id_groove_pilot_depth(block_label: str, plunges, pilot_depth_z,
                                   unit_mode: str = "inch") -> List[ValidationResult]:
    """An ID groove, measured on the groove result the writer emits
    (models.program.GroovePlunges from planners.grooving_planner.
    groove_plunges, audit 1.1): at each programmed plunge Z the blade spans
    GroovePlunges.blade_at(z), which reaches chuck_reach toward the chuck past
    that point (the blade width for a Q4 tailstock-side corner, 0 for a Q3
    chuck-side corner, half of it for the Q8 centreline). So the deepest is
    the lowest PRINTED plunge Z minus chuck_reach."""
    if pilot_depth_z is None:
        return []
    from models.tool import groove_point
    w = plunges.blade_width
    return validate_id_pilot_depth(
        block_label, "ID groove", min(plunges.positions), pilot_depth_z, unit_mode,
        reach=plunges.chuck_reach,
        detail=(f"The blade is {w:.4f} in wide and the program drives its "
                f"{groove_point(plunges.orientation)} (Q{plunges.orientation})."))


def validate_id_thread_pilot_depth(tool, block_label: str, end_z: float, pilot_depth_z,
                                   unit_mode: str = "inch") -> List[ValidationResult]:
    """Gate 1 for an ID thread with a Pilot Depth: the whole insert, not
    only its controlled tip, must stay at or above the pilot's bottom (PR #29
    review). G76 runs each pass to Z end with no axial pull-out (E0 L0), so
    the deepest reach is the printed Z end minus how far the insert body
    extends toward the chuck past its controlled point, from the insert the
    tool table describes (geometry/tool_outline.insert_reach_toward_chuck: the
    kernel shape at the table's IC, nose radius and I/J angles). The shape is a
    laydown triangular insert; an on-edge insert is a different body and is
    not modelled (R-017).

    With Pilot Depth blank (through) nothing is checked. With no insert size
    in the tool table the reach is unknown, so the block is refused (never a
    guessed size).
    """
    if pilot_depth_z is None:
        return []
    from geometry.tool_outline import insert_reach_toward_chuck
    from models.tool import tool_insert
    name = f"T{tool.tool_number}"
    reason = "its insert size (IC) is not in the tool table"
    reach = None
    try:
        reach = insert_reach_toward_chuck(tool_insert(tool))
    except ValueError as exc:
        reason = f"its insert can't be built from the tool table ({exc})"
    if reach is None:
        return [ValidationResult(
            severity=Severity.ERROR,
            category="safety",
            message=(f"Block '{block_label}' is an ID thread with a Pilot Depth, but {name} "
                     f"(threading) can't be checked against it: {reason}, so the engine "
                     f"can't tell how far the insert reaches toward the chuck past the "
                     f"thread's Z end. {LAYDOWN_THREAD_NOTE}"),
            recommendation=(f"Enter {name}'s insert size (IC, or a full ISO code) on its tool "
                            f"card in the Tools tab, or leave the block's Pilot Depth blank "
                            f"for a pilot drilled through the stock."),
        )]
    conv, _fmt = coord_format(unit_mode)
    unit, d = ("mm", 3) if unit_mode == "metric" else ("in", 4)
    detail = (f"{name}'s insert reaches {reach * conv:.{d}f} {unit} toward the chuck past the "
              f"thread's Z end Z{printed(end_z, unit_mode):.{d}f} {unit}. "
              f"{LAYDOWN_THREAD_NOTE}")
    return validate_id_pilot_depth(block_label, "ID thread", end_z, pilot_depth_z,
                                   unit_mode, detail, reach=reach)
