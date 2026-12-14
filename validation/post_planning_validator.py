"""Post-planning validation for Industry CAM Engine.

Validates every planned move against Shapely polygons.
This is the HARD SAFETY FLOOR — if Shapely says a move gouges, it's blocked.

Rules:
- NO move (rapid, feed, arc, retract, approach) may enter the Finished Part zone
- Cleanup moves must not enter the Finish Allowance zone
- Points ON the boundary (distance < TOLERANCE) are allowed (boundary tracing)
- Arc moves are densified and each sub-segment is checked individually
  (chord-only checking produces false positives when the arc curves away from the part
  but the chord cuts through it)

Imports from: models/, geometry/, validation/polygon_builder
"""

from typing import List

from shapely.geometry import Point, LineString

from models.moves import ToolMove, MoveType, PassType
from models.validation import ValidationResult, Severity
from models.profile import MachiningMode
from models.constants import TOLERANCE, SHAPELY_COS_LIMIT, MAX_DENSIFICATION_DEPTH
from geometry.adaptive_sampling import adaptive_densify_arc
from validation.polygon_builder import ValidationPolygons


def validate_all_moves(
    moves: List[ToolMove],
    polygons: ValidationPolygons,
    mode: MachiningMode,
    *,
    boundary_tol: float = 0.0002,
    reset_at_phase_change: bool = False,
    contour_overlap_check: bool = True,
    rough_tool=None,
    finish_tool=None,
) -> List[ValidationResult]:
    """Post-planning safety validation using Shapely polygons.

    Checks EVERY move with NO exceptions:
    - Every endpoint must not be inside finished_part_poly (boundary OK)
    - Every segment must not cross through finished_part_poly
    - Cleanup segments must not cross through finish_allowance_poly

    Args:
        moves: Complete ordered toolpath (all passes + transitions)
        polygons: Shapely validation polygons (cached from zone construction)
        mode: OD or ID
        boundary_tol: radius margin for boundary-tracing (finish / cleanup)
            moves. Was .001 (= .002 on diameter of undetected gouge, and the
            allowance check vanished for allowances <= .002); .0002 since
            2026-12-08 (campaign A4e): the zone polygons' chord error is
            < .000025, and no corpus program or test fixture moved.
        reset_at_phase_change: legacy - skip the path check of the first move
            of each pass type (so most roughing feeds and pull-offs were only
            end-point checked). Off since 2026-12-08 (campaign A4a).
        contour_overlap_check: finish / cleanup segments lying INSIDE the
            part (not just crossing it) are gouges too (A4e).
        rough_tool / finish_tool: when given, a gouge the point model flags on
            a comp-OFF roughing move (ROUGH, FACE, and transitions between
            them) is WAIVED when the real nose circle swept along that move is
            clear of the part (campaign 2026-12-08). The imaginary tip of an
            R.032 insert sits up to ~.013 inside a sloped surface while the
            nose clears it: Hemisphere + VNMG was blocked by those false
            gouges. Only removes flags - a nose-only collision is the rs274
            sweep check's job (validation/cut_regions, rapid_collision).
            CLEANUP / FINISH (G41/G42) are unchanged.

    Returns:
        List of ValidationResult (empty = all moves safe).
    """
    results = []
    finished_part = polygons.finished_part_poly
    finish_allowance = polygons.finish_allowance_poly

    if finished_part.is_empty:
        return results

    prev_x = None
    prev_z = None
    prev_pass_type = None
    # Comp-OFF motion: roughing and facing, and transitions leaving them.
    # Transitions between cleanup / finish passes keep the point check.
    plain = (PassType.ROUGH, PassType.FACE)
    real = [m.pass_type for m in moves]
    prev_real, next_real = [None] * len(moves), [None] * len(moves)
    last = None
    for k, pt in enumerate(real):
        prev_real[k] = last
        if pt != PassType.TRANSITION:
            last = pt
    last = None
    for k in range(len(moves) - 1, -1, -1):
        next_real[k] = last
        if real[k] != PassType.TRANSITION:
            last = real[k]
    has_nose = rough_tool is not None and getattr(rough_tool, "nose_radius", 0.0) > 1e-6

    for i, move in enumerate(moves):
        if move.pass_type == PassType.TRANSITION:
            # leaving a roughing / facing point: comp is still off (it engages
            # on the cleanup / finish ENTRY move, after this transition)
            comp_off = prev_real[i] in plain
        else:
            comp_off = move.pass_type in plain
        nose = has_nose and comp_off
        n_before = len(results)
        move_prev = (prev_x, prev_z)
        end_x_r = move.x / 2.0
        end_z = move.z
        end_point = Point(end_x_r, end_z)

        # Every move's path is checked from the previous move's end
        # (reset_at_phase_change=False). The legacy reset assumed the writer
        # inserts approaches not represented here; approaches and retracts are
        # planned since rough_links (2026-11-12).
        if move.pass_type != prev_pass_type:
            contour_exit = (prev_pass_type in (PassType.CLEANUP, PassType.FINISH)
                            and move.pass_type == PassType.TRANSITION)
            if reset_at_phase_change and not contour_exit:
                prev_x = None
                prev_z = None
            prev_pass_type = move.pass_type

        # --- ENDPOINT CHECK (all move types) ---
        # Point must not be INSIDE the finished part (boundary contact OK)
        # A point is "inside" if it's contained AND not on the boundary
        if finished_part.contains(end_point):
            # Check if it's actually on the boundary (within tolerance)
            dist_to_boundary = end_point.distance(finished_part.boundary)
            if dist_to_boundary > TOLERANCE:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="safety",
                    message=(
                        f"Move {i} ({move.pass_type.value.upper()}): endpoint "
                        f"({move.x:.4f} dia, {move.z:.4f}) is INSIDE the Finished "
                        f"Part zone (dist to boundary: {dist_to_boundary:.6f}). GOUGE DETECTED."
                    ),
                    recommendation="Check pass planning — this move enters the keep zone.",
                    location=(move.x, move.z),
                    move_index=i,
                ))

        # --- SEGMENT CHECK (all move types including arcs) ---
        if prev_x is not None and prev_z is not None:
            start_x_r = prev_x / 2.0
            start_z = prev_z

            # Skip zero-length moves
            if abs(start_x_r - end_x_r) > TOLERANCE or abs(start_z - end_z) > TOLERANCE:
                # Build list of sub-segments to check
                # For arcs: densify the actual arc path, then check each chord
                # For linear moves: single chord from start to end
                if move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
                    sub_segments = _densify_arc_move(
                        start_x_r, start_z, end_x_r, end_z, move
                    )
                else:
                    sub_segments = [LineString([(start_x_r, start_z), (end_x_r, end_z)])]

                # Check each sub-segment vs finished_part
                # Finish pass traces the profile boundary directly.
                # Cleanup pass traces the offset boundary (fin_allowance outside
                # the finished part). Both are derived from OCCT geometry.
                # A small buffer handles densification sampling differences.
                if move.pass_type in (PassType.FINISH, PassType.CLEANUP):
                    fp_check = finished_part.buffer(-boundary_tol)
                    if fp_check.is_empty:
                        fp_check = finished_part
                else:
                    fp_check = finished_part

                for seg in sub_segments:
                    # crosses() returns True when a line enters and exits
                    # the polygon interior. But it returns False when the line
                    # runs along the polygon BOUNDARY (coincident edge). To catch
                    # boundary-coincident gouges (e.g., a roughing pass running
                    # along a profile vertex where the polygon has a vertical edge),
                    # also check if the segment's intersection with the polygon
                    # interior has non-zero length.
                    gouge_detected = False
                    if seg.crosses(fp_check):
                        gouge_detected = True
                    elif move.pass_type == PassType.ROUGH or (
                            contour_overlap_check
                            and move.pass_type in (PassType.FINISH, PassType.CLEANUP)):
                        # Extra check for roughing: a line that overlaps the
                        # polygon boundary without crossing is still a gouge if
                        # it has significant interior overlap. This catches the
                        # case where a vertical roughing pass at a profile X
                        # vertex coincides with the polygon edge.
                        intersection = seg.intersection(fp_check)
                        if not intersection.is_empty and intersection.length > TOLERANCE:
                            gouge_detected = True

                    if gouge_detected:
                        move_type_str = move.move_type.value.upper()
                        results.append(ValidationResult(
                            severity=Severity.ERROR,
                            category="safety",
                            message=(
                                f"Move {i} ({move.pass_type.value.upper()} {move_type_str}): "
                                f"segment from ({prev_x:.4f}, {prev_z:.4f}) to "
                                f"({move.x:.4f}, {move.z:.4f}) CROSSES the Finished Part "
                                f"zone. GOUGE DETECTED."
                            ),
                            recommendation="This move path enters the finished part interior.",
                            location=(move.x, move.z),
                            move_index=i,
                        ))
                        break  # One crossing is enough to flag this move

                # Cleanup moves: also check vs finish_allowance
                # The cleanup pass traces the OUTER boundary of the finish allowance
                # zone. Due to floating point from Build123d offset operations, the
                # arc may slightly penetrate the polygon boundary. Use a small inward
                # buffer (shrink the polygon) to allow boundary-tracing tolerance.
                if move.pass_type == PassType.CLEANUP:
                    if not finish_allowance.is_empty:
                        # Buffer inward by 0.001" to allow boundary-tracing tolerance
                        fa_check = finish_allowance.buffer(-boundary_tol)
                        if not fa_check.is_empty:
                            for seg in sub_segments:
                                if seg.crosses(fa_check):
                                    move_type_str = move.move_type.value.upper()
                                    results.append(ValidationResult(
                                        severity=Severity.ERROR,
                                        category="safety",
                                        message=(
                                            f"Move {i} (CLEANUP {move_type_str}): segment from "
                                            f"({prev_x:.4f}, {prev_z:.4f}) to ({move.x:.4f}, {move.z:.4f}) "
                                            f"CROSSES the Finish Allowance zone. GOUGE DETECTED."
                                        ),
                                        recommendation=(
                                            "Cleanup pass arc/segment cuts through the "
                                            "finish allowance zone boundary."
                                        ),
                                        location=(move.x, move.z),
                                        move_index=i,
                                    ))
                                    break  # One crossing is enough

        if nose and len(results) > n_before and not _nose_check(
                i, move, move_prev[0], move_prev[1], rough_tool, finished_part, boundary_tol):
            # The imaginary TIP is inside the part but the real nose circle is
            # clear: comp is off here, the nose cuts, the tip is a virtual
            # corner. Waive (only ever removes a flag the point model raised).
            del results[n_before:]

        prev_x = move.x
        prev_z = move.z

    return results


def _densify_arc_move(
    start_x_r: float,
    start_z: float,
    end_x_r: float,
    end_z: float,
    move: ToolMove,
) -> List[LineString]:
    """Densify an arc move into sub-segments for accurate crossing checks.

    Converts the arc into a polyline using adaptive densification, then returns
    a list of LineString segments (one per consecutive point pair).

    Coordinates are in RADIUS (matching Shapely polygon convention).
    center_i is in DIAMETER (G-code convention), so we halve it.
    """
    import math

    # Arc center in radius coordinates
    center_i_r = move.center_i / 2.0  # Convert diameter offset to radius
    center_k = move.center_k

    center_x_r = start_x_r + center_i_r
    center_z = start_z + center_k

    # Compute radius from center to start (should match center to end)
    radius = math.sqrt(
        (start_x_r - center_x_r) ** 2 + (start_z - center_z) ** 2
    )

    # Guard: if radius is near zero or center_i/k are both zero, fall back to chord
    if radius < TOLERANCE:
        return [LineString([(start_x_r, start_z), (end_x_r, end_z)])]

    # Densify the arc path
    points = adaptive_densify_arc(
        start=(start_x_r, start_z),
        end=(end_x_r, end_z),
        center=(center_x_r, center_z),
        radius=radius,
        cos_limit=SHAPELY_COS_LIMIT,
        max_depth=MAX_DENSIFICATION_DEPTH,
        is_cw=(move.move_type == MoveType.ARC_CW),   # never the "shorter" guess
    )

    # Convert consecutive point pairs into LineString segments
    segments = []
    for j in range(len(points) - 1):
        p1 = points[j]
        p2 = points[j + 1]
        # Skip degenerate zero-length sub-segments
        if abs(p1[0] - p2[0]) > 1e-9 or abs(p1[1] - p2[1]) > 1e-9:
            segments.append(LineString([p1, p2]))

    # Fallback: if densification produced nothing, use the chord
    if not segments:
        segments = [LineString([(start_x_r, start_z), (end_x_r, end_z)])]

    return segments


def nose_gouges(moves: List[ToolMove], tool, finished_part, *,
                boundary_tol: float = 0.0002) -> List[ValidationResult]:
    """Gate 2's nose model (_nose_check) on EVERY move, for motion that runs
    with cutter comp off from start to end, so the nose path is the planned
    one: a facing-only block (G40 throughout, programmed as the imaginary
    tip; audit 1.5). validate_all_moves judges the tip and only WAIVES on the
    nose; on a block with no comp-on contour this flags a nose that enters the
    part however the tip lies (a tip on the far side of the nose from the
    part). Same tolerance as validate_all_moves."""
    out: List[ValidationResult] = []
    prev_x = prev_z = None
    for i, move in enumerate(moves):
        out.extend(_nose_check(i, move, prev_x, prev_z, tool, finished_part, boundary_tol))
        prev_x, prev_z = move.x, move.z
    return out


def _nose_check(i, move, prev_x, prev_z, tool, finished_part, tol):
    """Gouge check for a comp-OFF move: the nose circle (centre = imaginary tip
    + nose_centre_offset) swept from the previous point to this one must stay
    out of the finished part (penetration <= tol)."""
    from models.tool import nose_centre_offset
    R = tool.nose_radius
    off = nose_centre_offset(tool)
    end = (move.x / 2.0, move.z)
    if prev_x is None or prev_z is None:
        tips = [end]
    elif move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
        segs = _densify_arc_move(prev_x / 2.0, prev_z, end[0], end[1], move)
        tips = [segs[0].coords[0]] + [sg.coords[-1] for sg in segs] if segs else [end]
    else:
        tips = [(prev_x / 2.0, prev_z), end]
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: nose centres as tip + nose_centre_offset, and the gouge depth as R minus
    #     the centre path's Shapely distance to the part (R plus the depth inside it).
    #   Kernel equivalent: Shapely's swept nose: the translated centre path buffered by R,
    #     intersected with the part.
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_nose_check_vs_shapely_swept_disk
    #   To remove: judge the move with that buffered path (keep the tolerance shrink).
    centres = [(r + off[0], z + off[1]) for r, z in tips]
    path = LineString(centres) if len(centres) > 1 and LineString(centres).length > 0 \
        else Point(centres[-1])
    dist = path.distance(finished_part)
    if dist <= 0.0:                         # the centre path itself enters the part
        depth = R + max((Point(c).distance(finished_part.exterior) for c in centres
                         if finished_part.contains(Point(c))), default=0.0)
    else:
        depth = R - dist
    if depth <= tol:
        return []
    return [ValidationResult(
        severity=Severity.ERROR,
        category="safety",
        message=(
            f"Move {i} ({move.pass_type.value.upper()} {move.move_type.value.upper()}): the "
            f"T{tool.tool_number} nose (R{R:.4f}) runs {depth:.4f} into the Finished Part "
            f"zone on its way to ({move.x:.4f} dia, {move.z:.4f}). GOUGE DETECTED."),
        recommendation="This move's nose path enters the finished part.",
        location=(move.x, move.z),
        move_index=i,
    )]
