"""Pre-planning validation for Industry CAM Engine.

Validates profile geometry before zone construction.
Catches invalid arcs, unclosed profiles, and constraint violations.

Imports from: models/
"""

import math
from typing import List, Tuple

from models.profile import ClosedProfile, SegmentType, MachiningMode
from models.stock import StockDef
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


def profile_face_diameter(profile: ClosedProfile) -> float:
    """The profile's DIAMETER at the face end: where the finished part's face
    (at the profile's start Z, which validate_profile requires to be Z0)
    meets the contour. The contour with its corner breaks applied
    (geometry.zone_builder.profile_to_radius_coords, densified on the
    kernel's edges by geometry.tool_reach.densify_coords) is walked from its
    first point while it stays at the start Z (float noise only, 1e-6): OD
    the largest X of that run, ID the smallest. A profile that leaves the
    face at once (a wall, a chamfer, a dome from X0) gives its first point; a
    face segment along Z0 gives its far end; a chamfer or fillet broken on
    the face edge gives where the break leaves the face."""
    lo, hi = profile_face_span(profile)
    return lo if profile.mode == MachiningMode.ID else hi


def profile_face_span(profile: ClosedProfile) -> Tuple[float, float]:
    """(smallest, largest) DIAMETER of the profile's run along the face from
    its first point (profile_face_diameter's walk): OD the first point and the
    face end, ID the face end and the first point; both the first point when
    the profile leaves the face at once."""
    from geometry.tool_reach import densify_coords
    from geometry.zone_builder import profile_to_radius_coords
    pts, _ = densify_coords(profile_to_radius_coords(profile))
    z0 = pts[0][1]
    run = [r for r, _z in _takewhile_at_z(pts, z0)]
    return 2.0 * min(run), 2.0 * max(run)


def _takewhile_at_z(pts, z0):
    for p in pts:
        if abs(p[1] - z0) > 1e-6:
            return
        yield p


def validate_face_band_reaches_profile(profile: ClosedProfile, stock: StockDef, tool,
                                       roughing_params, tool_moves) -> List[ValidationResult]:
    """Settings check (owner rulings 2026-12-14): the face band must reach the
    profile at the face end far enough that roughing never has to cut the
    unfaced face deeper than the leftover-feed rule allows.

    The face band (models.stock.face_band: what the block faces in front of
    Z0) runs from Face limit X out to the stock OD (OD) / from the pilot out
    to Face limit X (ID); a block built from the old X Start / Z Start fields
    (models.stock.legacy_facing) has Face limit X = X Start. When raw face
    material stands in front of Z0 and Face limit X is outside the profile's
    diameter at the face (OD: larger, ID: smaller; profile_face_diameter),
    the ring between them is neither faced nor finished face. Whether that
    ring is a problem depends on what the tools really do there (PR #41
    re-review): the face passes' nose already clears one nose radius past
    the band edge, roughing stops at the finish allowance off the profile,
    and a roughing cut no thicker than the DOC is allowed. So the planned
    face and roughing moves (pipeline Step 9; comp off, so the tip path the
    writer emits) are replayed against the bar with THE leftover-feed rule
    (validation/rapid_collision.roughing_leftover_refusal ->
    leftover_feed_refused), and the block is refused only when a roughing
    feed would cut the ring beyond it - the same answer the G-code check
    gives later, here with the settings advice. A tool the checks can't
    sweep (no nose radius or edge angles) fails closed: any ring is refused.

    The value named: Face limit X at the profile's face diameter plus the
    finish allowance (OD; minus it, ID). Roughing then stays outside the
    ring (it stops at the allowance), so the check passes there.

    Not applied when nothing stands in front of Z0 (both face operations
    off, or Stock face Z at or below the allowance: face_band is None), when
    Face limit X reaches the profile, or to a facing-only block (Profile
    Off): it has no profile, and pipeline.execute plans it on its own path.
    Cleanup / finish cuts into leftover over the profile's own face are
    validate_profile_face_is_faced's (issue #49); any other is judged by the
    G-code check (rapid_collision.check_rapids), with its own advice."""
    import math
    from models.stock import face_band
    from models.tool_policy import sweep_geometry_known
    from validation.rapid_collision import roughing_leftover_refusal
    is_id = profile.mode == MachiningMode.ID
    band = face_band(stock, is_id)
    if band is None or not profile.segments:
        return []
    fd = profile_face_diameter(profile)
    edge = 2.0 * (band[1] if is_id else band[0])
    if (fd - edge if is_id else edge - fd) <= TOLERANCE:
        return []
    why = ""
    if sweep_geometry_known(tool):
        hit = roughing_leftover_refusal(tool_moves, stock, is_id, tool, roughing_params.doc_dia)
        if hit is None:
            return []
        why = (f": the rough feed X{hit.start[0]:.4f} Z{hit.start[1]:.4f} to "
               f"X{hit.end[0]:.4f} Z{hit.end[1]:.4f} would take {hit.hit_depth:.4f} of it, "
               f"deeper than the depth of cut {hit.doc_dia / 2:.4f} on the radius (DOC "
               f"{hit.doc_dia:.4f} dia)")
    allow = roughing_params.fin_allowance
    need = fd - allow if is_id else fd + allow
    # rounded toward the profile, so the printed value is safe as stated
    need = math.ceil(need * 1e4 - 1e-6) / 1e4 if is_id else math.floor(need * 1e4 + 1e-6) / 1e4
    lo, hi = sorted((fd, edge))
    word, more = ("smaller", "or more") if is_id else ("larger", "or less")
    plus = (f" (the profile's \u00d8{_show(fd, 3)} {'minus' if is_id else 'plus'} the "
            f"{_show(allow, 3)} finish allowance)" if allow > 0 else "")
    fix = f"Set Face limit X to {_show(need, 3)} {more}{plus}."
    return [ValidationResult(
        severity=Severity.ERROR, category="settings",
        message=(f"Face limit X (\u00d8{_show(edge, 3)}) is {word} than the profile's diameter "
                 f"at the face (\u00d8{_show(fd, 3)}). Roughing would have to cut the unfaced "
                 f"face between \u00d8{_show(lo, 3)} and \u00d8{_show(hi, 3)} in one pass{why}. "
                 + fix),
        recommendation=fix,
        location=(fd, 0.0),
    )]


def validate_profile_face_is_faced(profile: ClosedProfile, stock: StockDef, tool, finish_tool,
                                   roughing_params, tool_moves,
                                   contour_passes) -> List[ValidationResult]:
    """Settings check (issue #49, owner ruling 2026-12-16, option A): the
    profile's own face must not lie in the unfaced part of the face where the
    cleanup / finish would have to cut the raw face deeper than the
    leftover-feed rule allows.

    The mirror of validate_face_band_reaches_profile on the other side of
    Face limit X. Raw face material stands in front of Z0 outside the face
    band (models.stock.face_band): OD from the centre out to Face limit X,
    ID from Face limit X out to the stock OD. When the profile has a face
    segment there (profile_face_span; OD also a profile starting at X0, a
    dome or a cone point), the operator asks to leave that face raw while the
    profile asks to finish it: the cleanup / finish comes down through the
    raw face onto it. Refused only when that really breaks the rule: the
    planned face, roughing and cleanup / finish moves (pipeline Step 9) are
    replayed against the bar (validation/rapid_collision.
    contour_leftover_refusal -> leftover_feed_refused), the same answer the
    G-code check gives later, here with the settings advice. A tool the
    checks can't sweep fails closed, as in the face-band check.

    The value named: Face limit X at the profile face's start (OD: its
    smallest diameter, ID: its largest), so the face passes face all of the
    profile's face. Not applied when nothing stands in front of Z0, or to a
    profile without a face segment there (a wall or a chamfer at the face:
    the face-band check's ring)."""
    import math
    from models.stock import face_band, stock_front_z
    from models.tool_policy import sweep_geometry_known
    from validation.rapid_collision import contour_leftover_refusal
    is_id = profile.mode == MachiningMode.ID
    band = face_band(stock, is_id)
    if band is None or not profile.segments:
        return []
    lo, hi = profile_face_span(profile)
    edge = 2.0 * (band[1] if is_id else band[0])
    face = hi - lo > TOLERANCE
    if is_id:
        if not face or hi - edge <= TOLERANCE:
            return []
        span = (max(lo, edge), hi)
    else:
        if not (face or lo <= TOLERANCE) or edge - lo <= TOLERANCE:
            return []
        span = (lo, min(hi, edge))
    why, who = "", "The cleanup / finish"
    if sweep_geometry_known(tool) and sweep_geometry_known(finish_tool):
        hit = contour_leftover_refusal(tool_moves, contour_passes, stock, is_id, tool,
                                       finish_tool, roughing_params.doc_dia)
        if hit is None:
            return []
        who = f"The {hit.section} pass"
        why = (f": its feed X{hit.start[0]:.4f} Z{hit.start[1]:.4f} to "
               f"X{hit.end[0]:.4f} Z{hit.end[1]:.4f} would take {hit.hit_depth:.4f} of it, "
               f"deeper than the depth of cut {hit.doc_dia / 2:.4f} on the radius (DOC "
               f"{hit.doc_dia:.4f} dia)")
    # rounded toward the profile face's start, so the printed value is safe as stated
    need = math.ceil(hi * 1e4 - 1e-6) / 1e4 if is_id else math.floor(lo * 1e4 + 1e-6) / 1e4
    if not face:
        what = "The profile starts at the centre, inside the unfaced centre of the face"
    elif is_id:
        what = (f"The profile's face from \u00d8{_show(span[0], 3)} to \u00d8{_show(span[1], 3)} "
                "lies outside Face limit X, in the unfaced ring of the face")
    else:
        what = (f"The profile's face from \u00d8{_show(span[0], 3)} to \u00d8{_show(span[1], 3)} "
                "lies inside the unfaced centre of the face")
    more = " or more" if is_id else (" or less" if need > 0 else "")
    fix = f"Set Face limit X to {_show(need, 3)}{more}, so the face passes take that raw face."
    return [ValidationResult(
        severity=Severity.ERROR, category="settings",
        message=(f"{what} (Face limit X \u00d8{_show(edge, 3)}, Stock face Z "
                 f"{_show(stock_front_z(stock), 3)}). {who} would have to cut that raw face "
                 f"in one pass{why}. " + fix),
        recommendation=fix,
        location=(need, 0.0),
    )]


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


def _envelope_reach_toward_chuck(tool, bore_dia: float) -> float:
    """How far a tool of unknown size reaches toward the chuck past its
    controlled point (audit 1.2 tier 2, validation/tool_body): the edge-angle
    envelope with the tip on the bore wall (radius bore_dia / 2), cut off at
    the far wall across the axis - the bore is all the room the tool has."""
    from shapely.geometry import box
    from validation.tool_body import edge_envelope
    R = bore_dia / 2.0
    env = edge_envelope(tool, 4.0 * R + 1.0)
    across = env.intersection(box(-2.0 * R, -1e3, 1e3, 1e3))     # tip at r = R, far wall at -R
    return max(0.0, -across.bounds[1]) if not across.is_empty else 0.0


def validate_id_thread_pilot_depth(tool, block_label: str, end_z: float, pilot_depth_z,
                                   unit_mode: str = "inch",
                                   bore_dia: float | None = None) -> List[ValidationResult]:
    """Gate 1 for an ID thread with a Pilot Depth: the whole insert, not
    only its controlled tip, must stay at or above the pilot's bottom (PR #29
    review). G76 runs each pass to Z end with no axial pull-out (E0 L0), so
    the deepest reach is the printed Z end minus how far the insert body
    extends toward the chuck past its controlled point, from the insert the
    tool table describes (geometry/tool_outline.insert_reach_toward_chuck: the
    kernel shape at the table's IC, nose radius and I/J angles). The shape is a
    laydown triangular insert; an on-edge insert is a different body and is
    not modelled (R-017).

    With Pilot Depth blank (through) nothing is checked. The insert's body
    comes in the tiers of every other check (audit 1.2, owner ruling
    2026-12-11, validation/tool_body): with its size on the card, the true
    shape; with no size but its edge angles, the edge-angle envelope across
    the thread's bore (bore_dia, its largest diameter; never a guessed IC);
    with neither, or no bore_dia, the block is refused as before.
    """
    if pilot_depth_z is None:
        return []
    from geometry.tool_outline import insert_reach_toward_chuck
    from models.tool import insert_size_known, tool_insert
    from models.tool_policy import edge_angles_known
    name = f"T{tool.tool_number}"
    reason = "its insert size (IC) is not in the tool table"
    reach = None
    assumed = ""
    try:
        reach = insert_reach_toward_chuck(tool_insert(tool))
    except ValueError as exc:
        reason = f"its insert can't be built from the tool table ({exc})"
    if reach is None and not insert_size_known(tool) and edge_angles_known(tool) \
            and bore_dia is not None and bore_dia > 0:
        reach = _envelope_reach_toward_chuck(tool, bore_dia)
        assumed = (f" {name}'s size is not on its tool card, so the check took the insert as "
                   f"filling its edge angles (I{tool.front_angle:g} J{tool.back_angle:g}) all "
                   f"the way back, across the \u00d8{bore_dia:.4f} bore. Enter its size on "
                   f"{name}'s Tools-tab card (the ISO code or IC for an insert; for a custom "
                   "tool, its width across its edges in the IC field) and the check uses its "
                   "real shape.")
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
              f"{LAYDOWN_THREAD_NOTE}{assumed}")
    return validate_id_pilot_depth(block_label, "ID thread", end_z, pilot_depth_z,
                                   unit_mode, detail, reach=reach)
