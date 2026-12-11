"""Pre-output validation for Industry CAM Engine.

Validates G-code geometry before emitting — catches zero-length moves,
invalid arcs, and missing feed rates.

Imports from: models/
"""

import math
from typing import List

from models.moves import ToolMove, MoveType, PassType
from models.validation import ValidationResult, Severity
from models.constants import (TOLERANCE, CENTER_ARC_RADIUS_TOLERANCE_INCH,
                              CENTER_ARC_RADIUS_TOLERANCE_MM, RADIUS_TOLERANCE,
                              SPIRAL_RELATIVE_TOLERANCE)
from models.gcode_format import printed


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
                    else:
                        # LinuxCNC's own rule too (its zero-radius refusal; the
                        # metric program's tighter tolerance), PR #46 review.
                        why = arc_refusal_any_unit((prev_x, prev_z), move)
                        if why is not None:
                            results.append(ValidationResult(
                                severity=Severity.ERROR,
                                category="system",
                                message=f"Move {i} (arc): LinuxCNC would refuse it - {why}.",
                                move_index=i,
                            ))

        prev_x = move.x
        prev_z = move.z

    return results


def arc_radii(start, move: ToolMove):
    """(r1, r2) of an arc ``move`` run from ``start`` (X dia, Z), unrounded:
    centre = start + (I, K), r1 = |centre - start|, r2 = |centre - end|, on
    the radius."""
    cx, cz = (start[0] + move.center_i) / 2.0, start[1] + move.center_k
    return (math.hypot(start[0] / 2.0 - cx, start[1] - cz),
            math.hypot(move.x / 2.0 - cx, move.z - cz))


# Per printed unit: (spiral_abs_tolerance, radius_tolerance) as LinuxCNC 2.9.6
# picks them for an I/K arc (interp_convert.cc:585-590 convert_arc2, :670-671
# convert_arc_comp1, :826-827 convert_arc_comp2; values interp_internal.hh:74-85).
_ARC_TOLERANCES = {
    "inch": (CENTER_ARC_RADIUS_TOLERANCE_INCH, RADIUS_TOLERANCE),
    "metric": (CENTER_ARC_RADIUS_TOLERANCE_MM, RADIUS_TOLERANCE * 25.4),
}


def linuxcnc_arc_refusal(start, move: ToolMove, unit_mode: str = "inch"):
    """Why LinuxCNC 2.9.6 would refuse the I/K arc ``move`` run from ``start``
    (X dia, Z, inches) in a program written in ``unit_mode``, or None.

    Mirrors ``Interp::arc_data_ijk`` (src/emc/rs274ngc/interp_arc.cc:256-311),
    which every G2/G3 I/K block goes through - ``convert_arc2`` without comp,
    ``convert_arc_comp2`` with comp on (from the programmed, uncompensated
    start, interp_convert.cc:830-844); ``arc_data_comp_ijk`` (interp_arc.cc:78-
    138, the first move after comp on, which our comp entry G01 always is) runs
    the same two checks. In order:

    1. zero radius: r1 or r2 < radius_tolerance (interp_arc.cc:285-290);
    2. spiral: abs_err = |r1 - r2| > 100 * spiral_abs_tolerance, or
       rel_err = abs_err / max(r1, r2) > SPIRAL_RELATIVE_TOLERANCE and
       abs_err > spiral_abs_tolerance (interp_arc.cc:291-301).

    The arc is measured on the words the writer prints (outputs/gcode_writer
    ._arc: X, Z, I = center_i / 2, K rounded by models/gcode_format.printed),
    in the printed unit, with X halved as G7 does on reading it and I left
    alone (interp_read.cc read_x / read_i), so rounding is judged as LinuxCNC
    sees it. ``start`` is printed the same way: LinuxCNC's current point is
    the end of the block before. Not mirrored: comp's own refusals (the tool
    not fitting inside an arc, interp_convert.cc:861-864, concave corners),
    which planners/comp_contour.py plans around."""
    tol, radius_tol = _ARC_TOLERANCES["metric" if unit_mode == "metric" else "inch"]
    x0, z0 = printed(start[0], unit_mode) / 2.0, printed(start[1], unit_mode)
    x1, z1 = printed(move.x, unit_mode) / 2.0, printed(move.z, unit_mode)
    cx = x0 + printed(move.center_i / 2.0, unit_mode)
    cz = z0 + printed(move.center_k, unit_mode)
    r1, r2 = math.hypot(cx - x0, cz - z0), math.hypot(cx - x1, cz - z1)
    unit = "mm" if unit_mode == "metric" else "in"
    if r1 < radius_tol or r2 < radius_tol:
        return f"zero-radius arc (r1 {r1:.6f}, r2 {r2:.6f} {unit})"
    abs_err = abs(r1 - r2)
    rel_err = abs_err / max(r1, r2)
    if abs_err > tol * 100.0 or (rel_err > SPIRAL_RELATIVE_TOLERANCE and abs_err > tol):
        return (f"radius to end of arc differs from radius to start (r1 {r1:.6f}, "
                f"r2 {r2:.6f} {unit}, {abs_err:.6f} apart)")
    return None


def arc_refusal_any_unit(start, move: ToolMove):
    """linuxcnc_arc_refusal in an inch program, else in a metric one: Generate
    does not know which unit the program will be written in, so the check
    holds for both (a G21 program's tolerance is tighter, .0011 in)."""
    for unit_mode in ("inch", "metric"):
        why = linuxcnc_arc_refusal(start, move, unit_mode)
        if why is not None:
            return why if unit_mode == "inch" else f"{why} in a metric program"
    return None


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
                why = arc_refusal_any_unit(pos, move)
                if why is not None:
                    results.append(ValidationResult(
                        severity=Severity.ERROR,
                        category="system",
                        message=(
                            f"{p.pass_type.name.title()} pass {p.pass_index + 1}, contour move "
                            f"{j + 1} (arc from X{pos[0]:.4f} Z{pos[1]:.4f} to X{move.x:.4f} "
                            f"Z{move.z:.4f}): LinuxCNC would refuse it - {why}. This is a "
                            "planning bug."),
                        recommendation="Report it with the program; nothing was posted.",
                    ))
            pos = (move.x, move.z)
    return results
