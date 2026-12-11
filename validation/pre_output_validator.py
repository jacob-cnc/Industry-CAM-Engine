"""Pre-output validation for Industry CAM Engine.

Validates G-code geometry before emitting — catches zero-length moves,
invalid arcs, and missing feed rates.

Imports from: models/
"""

import math
from typing import List

from models.moves import ToolMove, MoveType, PassType
from models.validation import ValidationResult, Severity
from models.constants import TOLERANCE, CENTER_ARC_RADIUS_TOLERANCE_INCH


def validate_gcode_geometry(moves: List[ToolMove]) -> List[ValidationResult]:
    """Pre-output G-code geometry validation.

    Checks:
    - No zero-length moves (start == end within TOLERANCE)
    - Arc endpoint distance from center matches radius (roughing arcs only)
    - Feed rate is set before first feed move
    - All coordinates are finite (no NaN, no Inf)

    Note: Cleanup/finish pass arcs are excluded here; validate_contour_arcs
    checks them from the start the writer emits them at (issue #45).
    """
    results = []
    prev_x = None
    prev_z = None
    feed_set = False

    for i, move in enumerate(moves):
        # Check for NaN/Inf
        if not (math.isfinite(move.x) and math.isfinite(move.z)):
            results.append(ValidationResult(
                severity=Severity.ERROR,
                category="system",
                message=f"Move {i}: non-finite coordinate (X={move.x}, Z={move.z}).",
                move_index=i,
            ))
            prev_x = move.x
            prev_z = move.z
            continue

        # Check feed rate set before first feed move
        if move.move_type in (MoveType.FEED, MoveType.ARC_CW, MoveType.ARC_CCW):
            if move.feed > 0:
                feed_set = True
            elif not feed_set:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="system",
                    message=f"Move {i}: feed move with no feed rate set (feed=0).",
                    recommendation="Ensure feed rate is specified on the first feed move.",
                    move_index=i,
                ))

        # Check zero-length moves (skip DWELL — they're intentionally stationary)
        if prev_x is not None and prev_z is not None:
            if move.move_type != MoveType.DWELL and abs(move.x - prev_x) < TOLERANCE and abs(move.z - prev_z) < TOLERANCE:
                results.append(ValidationResult(
                    severity=Severity.ERROR,
                    category="system",
                    message=(
                        f"Move {i}: zero-length move at ({move.x:.5f}, {move.z:.5f}). "
                        f"This indicates a planning bug."
                    ),
                    move_index=i,
                ))

        # Arc validation (roughing arcs only). Cleanup / finish arcs are checked
        # from their planned comp start by validate_contour_arcs (issue #45): in
        # this flat list a dome's finish arc was measured from a non-adjacent
        # planner point (campaign A4f, 2026-12-08). The EMITTED arcs are also
        # checked by LinuxCNC's own interpreter (validation/cut_regions.run_rs274),
        # which fails closed since Phase 2a.
        if move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
            if move.pass_type not in (PassType.CLEANUP, PassType.FINISH):
                if prev_x is not None and prev_z is not None:
                    center_x = prev_x + move.center_i
                    center_z = prev_z + move.center_k

                    dx_start = (prev_x - center_x) / 2.0
                    dz_start = prev_z - center_z
                    r_start = math.sqrt(dx_start**2 + dz_start**2)

                    dx_end = (move.x - center_x) / 2.0
                    dz_end = move.z - center_z
                    r_end = math.sqrt(dx_end**2 + dz_end**2)

                    if abs(r_start - r_end) > CENTER_ARC_RADIUS_TOLERANCE_INCH:
                        results.append(ValidationResult(
                            severity=Severity.ERROR,
                            category="system",
                            message=(
                                f"Move {i} (arc): radius mismatch. "
                                f"Start-to-center: {r_start:.5f}\", End-to-center: {r_end:.5f}\". "
                                f"Difference: {abs(r_start - r_end):.5f}\"."
                            ),
                            move_index=i,
                        ))

        prev_x = move.x
        prev_z = move.z

    return results


# LinuxCNC 2.9.6 rs274ngc interp_arc.cc arc_data_ijk: an I/K arc is refused when
# |r1 - r2| > 100 * tol, or when it is > tol AND > 0.1 % of the larger radius
# (SPIRAL_RELATIVE_TOLERANCE, interp_internal.hh). tol is
# CENTER_ARC_RADIUS_TOLERANCE_INCH (industry-cam.ini leaves the default).
_SPIRAL_RELATIVE_TOLERANCE = 0.001


def linuxcnc_arc_error(start, move: ToolMove):
    """(r1, r2, refused) for an arc ``move`` run from ``start`` (X dia, Z), as
    LinuxCNC checks it: centre = start + (I, K), r1 = |centre - start|,
    r2 = |centre - end|, all on the radius."""
    cx, cz = (start[0] + move.center_i) / 2.0, start[1] + move.center_k
    r1 = math.hypot(start[0] / 2.0 - cx, start[1] - cz)
    r2 = math.hypot(move.x / 2.0 - cx, move.z - cz)
    err = abs(r1 - r2)
    tol = CENTER_ARC_RADIUS_TOLERANCE_INCH
    refused = err > 100.0 * tol or (
        err > tol and err > _SPIRAL_RELATIVE_TOLERANCE * max(r1, r2, 1e-12))
    return r1, r2, refused


def validate_contour_arcs(passes) -> List[ValidationResult]:
    """LinuxCNC's arc check on every cleanup / finish arc as the writer emits
    it (issue #45): each contour runs from its planned comp start
    (``comp_contour.start``, planners/comp_contour.py), each move from the end
    of the one before. The flat move list can't be used for these passes: their
    approach artefacts are not emitted, and comp's start is where the arc must
    begin. A dome's cleanup arc written from X start with I/K measured from X0
    was refused here as LinuxCNC refuses it."""
    results = []
    for p in passes:
        plan = getattr(p, "comp_contour", None)
        if p.pass_type not in (PassType.CLEANUP, PassType.FINISH) or plan is None:
            continue
        pos = plan.start
        for j, move in enumerate(plan.contour):
            if move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
                r1, r2, refused = linuxcnc_arc_error(pos, move)
                if refused:
                    results.append(ValidationResult(
                        severity=Severity.ERROR,
                        category="system",
                        message=(
                            f"{p.pass_type.name.title()} pass {p.pass_index + 1}, contour move "
                            f"{j + 1} (arc to X{move.x:.4f} Z{move.z:.4f}): LinuxCNC would refuse "
                            f"it - radius from the start X{pos[0]:.4f} Z{pos[1]:.4f} is "
                            f"{r1:.5f}, to the end {r2:.5f}. This is a planning bug."),
                        recommendation="Report it with the program; nothing was posted.",
                    ))
            pos = (move.x, move.z)
    return results
