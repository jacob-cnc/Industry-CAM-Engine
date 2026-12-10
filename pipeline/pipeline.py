"""Pipeline orchestrator for Industry CAM Engine.

Wires all modules together in the correct execution order.
This is the single entry point for toolpath generation.

Imports from: all modules above in the dependency chain.
"""

import time
from dataclasses import dataclass, replace
from typing import List, Tuple

from models.profile import ClosedProfile, MachiningMode
from models.stock import StockDef, face_inner_x, on_face_side
from models.tool import ToolDef
from models.params import RoughingParams, FinishingParams, RoughingStrategy, FaceFeed
from models.moves import ToolMove, MoveType, PassType
from models.results import PlanResult, TurningPass
from models.validation import ValidationResult, PipelineResult, PipelineStatus, Severity
from models.constants import TOLERANCE

from geometry.kernel_offset import record_join_fallbacks
from geometry.zone_builder import build_zones
from geometry.zone_query import ZoneQueryAPI
from geometry.contour_intersect import ContourIntersect


from planners.face_planner import FacePlanner
from planners.staircase_planner import StaircasePlanner
from planners.cleanup_planner import CleanupPlanner
from planners.finish_planner import FinishPlanner

from transitions.transition_planner import TransitionPlanner

from validation.nose_clearance import NoseClearance
from validation.polygon_builder import ValidationPolygons
from validation.pre_planning_validator import validate_profile
from validation.post_planning_validator import validate_all_moves
from validation.pre_output_validator import validate_gcode_geometry


def execute(
    profile: ClosedProfile,
    stock: StockDef,
    tool: ToolDef,
    roughing_params: RoughingParams,
    finishing_params: FinishingParams,
    finish_tool: ToolDef | None = None,
    verify_roundtrip: bool = False,
) -> PipelineResult:
    """Execute the full CAM pipeline (see _execute for the steps).

    Any sharp-join offset the kernel could only build with rounded joins
    during the run is reported to the operator as one WARNING (F4,
    owner 2026-11-12) instead of only a log line.
    """
    with record_join_fallbacks() as fallbacks:
        result = _execute(profile, stock, tool, roughing_params, finishing_params,
                          finish_tool, verify_roundtrip)
    return _with_join_fallback_note(result, fallbacks)


def _with_join_fallback_note(result: PipelineResult, fallbacks: List[str]) -> PipelineResult:
    """The result with one WARNING naming the offsets that used rounded joins."""
    if not fallbacks:
        return result
    kinds = sorted({w.split(" by ")[0] for w in fallbacks})
    note = ValidationResult(
        severity=Severity.WARNING, category="geometry",
        message=(f"The geometry kernel could not keep sharp corners on {len(fallbacks)} "
                 f"offset(s) ({', '.join(kinds)}) and used rounded corners there."),
        recommendation="Nothing to change unless sharp corners on those paths matter; "
                       "check the preview at convex corners.",
        consequence="At those convex corners the path stays exactly the offset distance "
                    "from the part (an arc) instead of running out to a sharp point. "
                    "No gouge; the part shape itself is unchanged.",
    )
    validations = list(result.validations) + [note]
    plan_result = result.plan_result
    if plan_result is not None:
        plan_result = replace(plan_result, validations=validations)
    status = (PipelineStatus.SUCCESS_WITH_WARNINGS
              if result.status == PipelineStatus.SUCCESS else result.status)
    return replace(result, plan_result=plan_result, validations=validations, status=status)


def _execute(
    profile: ClosedProfile,
    stock: StockDef,
    tool: ToolDef,
    roughing_params: RoughingParams,
    finishing_params: FinishingParams,
    finish_tool: ToolDef | None = None,
    verify_roundtrip: bool = False,
) -> PipelineResult:
    """Execute the full CAM pipeline.

    Steps:
    1. Pre-planning validation (profile geometry)
    2. Build zones (geometry/zone_builder)
    2b. Extract zone boundary coordinates for PlanResult
    3. Build validation polygons (validation/polygon_builder)
    4. Plan face passes
    5. Plan roughing passes (staircase or offset-contour)
    6. Plan cleanup pass (staircase only)
    7. Plan finish pass
    8. Plan transitions between all passes
    9. Assemble complete move list
    10. Post-planning validation (Shapely — every move checked)
    11. Pre-output validation (G-code geometry)
    12. Construct immutable PlanResult
    13. Optional: round-trip verification

    Returns PipelineResult with status indicating success/failure.
    """
    finishing_params = replace(finishing_params, doc_dia=FinishingParams.doc_from_allowance(
        roughing_params.fin_allowance, finishing_params.passes))
    # Finish allowance 0 (owner ruling 2026-12-09, issue #31): the finish planner
    # cuts the final contour with the ROUGHING tool at the roughing feed (the
    # writer's S is always the roughing RPM), in one pass. The finish panel's
    # tool, passes, spring pass, feed and speed are not used; _pass_schedule's
    # note says so. More than one cutting pass was refused just above.
    zero_allowance = roughing_params.fin_allowance == 0
    if zero_allowance:
        finish_tool = None
        finishing_params = FinishingParams(passes=1, doc_dia=0.0,
                                           feed=roughing_params.feed, spring_pass=False)
    start_time = time.time()
    all_validations: List[ValidationResult] = []

    facing = getattr(stock, "facing", None)
    if facing is not None and not facing.profile:
        return _execute_facing_only(profile, stock, tool, roughing_params, finishing_params,
                                    start_time)

    # Arcs that are two pieces (same-X arcs, arcs past their own X extreme) are
    # split here, so every later step sees <= one-quadrant entry arcs
    # (geometry/arc_entry.py). Idempotent: profile_from_fields already did it.
    from geometry.arc_entry import normalize_profile
    profile = normalize_profile(profile)

    # Step 1: Pre-planning validation
    pre_results = validate_profile(profile, stock)
    # Tool reach (geometry/tool_reach.py): what the insert can't reach is LEFT
    # UNCUT (owner decision 2026-11-11). The contour is replaced by the one the
    # tool can follow, each uncut region is reported as a warning with its X/Z
    # range and the inserts that would reach it, and planning runs unchanged on
    # that contour. Roughing and finishing tools both cut to it. Anything still
    # out of reach afterwards is an error (safety net).
    from geometry.tool_reach import make_reachable, reach_messages
    reach_tools = [tool] + ([finish_tool] if finish_tool is not None and finish_tool != tool else [])
    for rt in reach_tools:
        profile, uncut = make_reachable(profile, rt)
        for reg in uncut:
            pre_results.append(ValidationResult(
                severity=Severity.WARNING, category="tool_reach",
                message=reg.message,
                recommendation="Cut the uncut region in its own block with a tool that reaches it.",
                location=reg.line_from,
                outline=reg.outline,
            ))
        for msg in reach_messages(profile, rt):
            pre_results.append(ValidationResult(
                severity=Severity.ERROR, category="tool_reach", message=msg,
                recommendation="Cut this part of the contour in its own block with a tool "
                               "that reaches it, or change the contour.",
            ))
    all_validations.extend(pre_results)

    if _has_errors(pre_results):
        return PipelineResult(
            plan_result=None,
            validations=all_validations,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )

    # Step 2: Build zones
    zone_set = build_zones(profile, stock, tool, roughing_params)
    zone_query = ZoneQueryAPI(zone_set)
    contour_intersect = ContourIntersect(zone_set)

    # Step 2a: Which passes does this input actually call for? (owner 2026-11-19)
    # A one-pass program is a valid input: the operator may not want to rough
    # and then finish. The kernel's own zone areas say which stage has material,
    # so this is a schedule decision, never substitute geometry. See
    # _pass_schedule() for which stage survives and why.
    schedule = _pass_schedule(zone_query, roughing_params, profile, stock)
    if schedule.rough_only != zero_allowance and not schedule.nothing_to_cut:
        raise RuntimeError(
            f"Pass schedule disagrees with the finish allowance "
            f"({roughing_params.fin_allowance!r}): the kernel reports the finish "
            f"allowance zone {'empty' if schedule.rough_only else 'not empty'}. "
            "This is an engine fault - report it with this program's inputs.")
    all_validations.extend(schedule.notes)
    face_refusal = _finish_only_face_refusal(schedule, stock, roughing_params)
    if face_refusal is not None:
        all_validations.append(face_refusal)
        return PipelineResult(
            plan_result=None,
            validations=all_validations,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )
    if schedule.nothing_to_cut:
        return PipelineResult(
            plan_result=None,
            validations=all_validations,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )

    # Step 2b: Extract zone boundary coordinates for PlanResult (display)
    # Built directly from input coordinates — not from OCCT wire extraction
    # Extract zone boundaries from Build123d via wire extraction (NO hand math)
    finished_part_boundary = _extract_zone_boundary(zone_query, "finished_part")
    finish_allowance_boundary = _extract_zone_boundary_optional(zone_query, "finish_allowance")
    # An empty material-to-rough zone is a legitimate finish-only program, not a
    # kernel failure, so it is only required to extract when there IS roughing.
    material_to_rough_boundary = (
        _extract_zone_boundary_optional(zone_query, "material_to_rough")
        if schedule.finish_only else
        _extract_zone_boundary(zone_query, "material_to_rough"))
    profile_boundary = _extract_zone_boundary(zone_query, "finished_part")
    stock_boundary = _compute_stock_boundary(stock)
    # Step 3: Build validation polygons
    polygons = ValidationPolygons.from_zone_query(zone_query)

    # Step 4: Plan face passes
    # ID mode: TFZ collapses when X_start = first profile segment X (no face material)
    skip_face = False
    if profile.mode == MachiningMode.ID and len(profile.segments) >= 1:
        first_seg_x = profile.segments[0].x
        if abs(face_inner_x(stock) - first_seg_x) < TOLERANCE:
            skip_face = True
    all_validations.extend(_facing_notes(stock, roughing_params, profile))

    if skip_face:
        face_passes = []
    else:
        face_planner = FacePlanner()
        face_passes = face_planner.plan(stock, tool, roughing_params, profile.mode, zone_query)

    # Step 5: Plan roughing passes
    # Finish-only one-pass program: the allowance is the whole removal, so the
    # material-to-rough zone is empty and there is nothing for roughing to plan
    # against. The finish pass makes the surface by itself.
    if schedule.finish_only:
        roughing_passes = []
    elif roughing_params.strategy == RoughingStrategy.STAIRCASE:
        staircase = StaircasePlanner()
        roughing_passes = staircase.plan(
            zone_query, tool, roughing_params, stock, profile.mode,
            contour_intersect=contour_intersect,
            nose_clearance=NoseClearance.build(zone_query, tool),
        )
    else:
        # Offset-contour roughing
        from planners.contour_roughing_planner import ContourRoughingPlanner
        contour_planner = ContourRoughingPlanner()
        roughing_passes = contour_planner.plan(
            zone_query, zone_set, tool, roughing_params, stock, profile.mode, profile,
        )

    # Arcs whose ends coincide at output precision would be FULL circles in
    # LinuxCNC (2026-11-12): kernel offsets leave such slivers in roughing passes.
    face_passes = _no_degenerate_arcs(face_passes)
    roughing_passes = _no_degenerate_arcs(roughing_passes)

    # With no allowance, the finish pass runs ON the material-to-rough zone's
    # inner boundary, so a roughing level that lands on that same line is the
    # same cut twice (owner 2026-11-19). Whether a level lands there at all was
    # down to floating point - an OD 1.000->0.900 at DOC .020 did, the matching
    # ID did not - so the duplicate is dropped by asking the kernel, not by
    # trusting the arithmetic.
    if schedule.rough_only:
        roughing_passes = _without_contour_duplicates(roughing_passes, zone_query)

    # Step 5b: Roughing retracts / approaches (owner rule 2026-11-12,
    # planners/rough_links.py): what the writer emits and the validator checks.
    from planners.rough_links import plan_rough_links
    roughing_passes = plan_rough_links(
        roughing_passes, stock, profile.mode == MachiningMode.ID, roughing_params.feed,
        lambda pt: zone_query.contains("stock", pt[0], pt[1]))

    # Step 6: Plan cleanup pass
    # Both strategies need a cleanup pass. For staircase, the cleanup removes
    # the stair-step material left between DOC levels. For offset-contour,
    # the innermost roughing pass is at fin_allowance + DOC from the profile,
    # so the cleanup removes that last DOC of material, leaving only
    # fin_allowance for the finish pass.
    #
    # The cleanup only ever runs ahead of a finish pass (issue #31): with no
    # finish allowance there is no band for it, and the finish pass cuts the
    # final contour itself (step 7). A finish-only program has no cleanup
    # either: there is no roughing for it to clean up after.
    if schedule.finish_only or schedule.rough_only:
        cleanup_passes = []
    else:
        cleanup_planner = CleanupPlanner()
        cleanup_passes = cleanup_planner.plan(zone_query, tool, roughing_params, stock, profile.mode, profile)

    # Step 7: Plan finish pass. With allowance 0 (rough-only) it is the single
    # surface pass, with the roughing tool and feed (finish_tool / finishing_params
    # were set for that at the top). When one pass removes everything there are
    # no roughing passes and this pass is the whole cut.
    finish_planner = FinishPlanner()
    finish_passes = finish_planner.plan(zone_query, finish_tool or tool, finishing_params, stock, profile.mode, profile, roughing_params.fin_allowance)

    # With no allowance the finish pass IS the finished surface; it must run
    # through the contour's start (PR #21's check, now on the finish pass: a
    # safety net, the finish planner always leads to the first point). Refused,
    # not posted.
    if schedule.rough_only:
        refusal = _contour_start_missed(finish_passes, profile, stock)
        if refusal is not None:
            all_validations.append(refusal)
            return PipelineResult(
                plan_result=None,
                validations=all_validations,
                warnings_overridden=False,
                status=PipelineStatus.BLOCKED_BY_ERROR,
            )
    cleanup_passes = _no_degenerate_arcs(cleanup_passes)
    finish_passes = _no_degenerate_arcs(finish_passes)

    # Step 8: Plan transitions
    all_passes = face_passes + roughing_passes + cleanup_passes + finish_passes
    transition_planner = TransitionPlanner()
    transitions = transition_planner.plan_all(
        all_passes, profile.mode, stock, zone_query, roughing_params.strategy
    )
    transitions = _with_rough_links(all_passes, transitions)
    transitions = _with_face_columns(all_passes, transitions, stock)

    # Persist contour exits and incoming finish links so output uses validated
    # motion, including the final contour's exit before travel to park.
    for index, pass_obj in enumerate(all_passes):
        if pass_obj.pass_type in (PassType.CLEANUP, PassType.FINISH):
            pass_obj = replace(pass_obj, retract_moves=tuple(
                transition_planner.contour_retract(pass_obj, profile.mode, stock)))
            if pass_obj.pass_type == PassType.FINISH and index > 0:
                pass_obj = replace(pass_obj, approach_moves=tuple(transitions[index - 1].moves))
            all_passes[index] = pass_obj
    all_passes = _plan_comp_contours(all_passes, profile, stock, tool, finish_tool or tool,
                                     zone_query)
    cleanup_passes = [p for p in all_passes if p.pass_type == PassType.CLEANUP]
    finish_passes = [p for p in all_passes if p.pass_type == PassType.FINISH]

    # Step 9: Assemble complete move list
    tool_moves = _assemble_moves(all_passes, transitions)
    if all_passes and all_passes[-1].pass_type in (PassType.CLEANUP, PassType.FINISH):
        tool_moves.extend(all_passes[-1].retract_moves)

    # Step 10: Post-planning validation (Shapely)
    post_results = validate_all_moves(tool_moves, polygons, profile.mode,
                                      rough_tool=tool, finish_tool=finish_tool)
    all_validations.extend(post_results)

    if _has_errors(post_results):
        return PipelineResult(
            plan_result=None,
            validations=all_validations,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )

    # Step 11: Pre-output validation
    output_results = validate_gcode_geometry(tool_moves)
    all_validations.extend(output_results)

    if _has_errors(output_results):
        return PipelineResult(
            plan_result=None,
            validations=all_validations,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )

    # Step 12: Construct immutable PlanResult
    elapsed_ms = (time.time() - start_time) * 1000

    plan_result = PlanResult(
        profile=profile,
        stock=stock,
        tool=tool,
        roughing_params=roughing_params,
        finishing_params=finishing_params,
        mode=profile.mode,
        finish_tool=finish_tool,
        face_passes=face_passes,
        roughing_passes=roughing_passes,
        cleanup_passes=cleanup_passes,
        finish_passes=finish_passes,
        tool_moves=tool_moves,
        finished_part_boundary=finished_part_boundary,
        finish_allowance_boundary=finish_allowance_boundary,
        material_to_rough_boundary=material_to_rough_boundary,
        stock_boundary=stock_boundary,
        profile_boundary=profile_boundary,
        validations=all_validations,
        warnings_overridden=False,
        generation_time_ms=elapsed_ms,
        pass_count=len(all_passes),
        move_count=len(tool_moves),
    )

    # Determine status
    has_warnings = any(v.severity == Severity.WARNING for v in all_validations)
    status = PipelineStatus.SUCCESS_WITH_WARNINGS if has_warnings else PipelineStatus.SUCCESS

    return PipelineResult(
        plan_result=plan_result,
        validations=all_validations,
        warnings_overridden=False,
        status=status,
    )


def _has_errors(results: List[ValidationResult]) -> bool:
    """Check if any result is an ERROR."""
    return any(r.severity == Severity.ERROR for r in results)


def _without_contour_duplicates(roughing_passes, zone_query: ZoneQueryAPI):
    """Roughing passes minus any that run along the material-to-rough boundary.

    Only meaningful with a zero finish allowance, where that boundary is the
    finished profile and the contour (cleanup) pass already traces it. A
    roughing level sitting exactly on it is the identical cut a second time.

    "On it" is the kernel's own strict classification: contains_any_region is
    IN only, so a tip path strictly inside the zone (every ordinary roughing
    level) is kept, and one the kernel places on the boundary is dropped. No
    coordinate comparison against the profile. It has to be the any-region
    form: this zone comes out of a boolean op, so it is a compound that plain
    contains() cannot classify, and it can hold disjoint regions either side of
    a shoulder.
    """
    kept = []
    for turning_pass in roughing_passes:
        if not turning_pass.moves:
            kept.append(turning_pass)
            continue
        # The tip path starts at the pass's own (x_level, z_start) - the moves
        # list holds only where it feeds TO - so the first leg is included here.
        # Sample leg midpoints, not endpoints: an ordinary pass legitimately
        # ends on the zone boundary (it stops where the material stops), while a
        # pass that merely runs along the boundary has no midpoint inside.
        path = [(turning_pass.x_level, turning_pass.z_start)]
        path += [(move.x, move.z) for move in turning_pass.moves]
        if any(zone_query.contains_any_region("material_to_rough",
                                              (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
               for a, b in zip(path, path[1:])):
            kept.append(turning_pass)
    return kept


def _as_printed(x_dia: float, z: float):
    """(X diameter, Z) exactly as outputs/gcode_writer.py prints them, in both of
    its unit modes: inch ``z.4f``, metric ``z.3f`` after x 25.4.

    Rounded the writer's way, not compared within a tolerance: a tolerance
    (TOLERANCE = .0005 here until review of PR #21) let X0.9010 count as
    X0.9000 and post a taper, and any tolerance can still straddle a rounding
    boundary. Equal in both modes means no program the writer can emit shows
    the difference. The writer picks the unit after planning, so both must agree.
    """
    return (format(x_dia, "z.4f"), format(z, "z.4f"),
            format(x_dia * 25.4, "z.3f"), format(z * 25.4, "z.3f"))


def _contour_start_missed(contour_passes, profile: ClosedProfile, stock: StockDef):
    """None if the allowance-0 final contour pass (the finish pass since issue
    #31) runs through the contour's start point, else the ERROR that refuses
    the program.

    The start is the contour as cut (corner breaks applied), the same point the
    cut-region check judges from. No geometry is made here: a planned point
    counts as the start only if it PRINTS as the start (_as_printed).
    """
    from geometry.tool_reach import densify_coords
    from geometry.zone_builder import profile_to_radius_coords
    start_r, start_z = densify_coords(profile_to_radius_coords(profile))[0][0]
    start = _as_printed(2.0 * start_r, start_z)
    for contour_pass in contour_passes:
        path = [(contour_pass.x_level, contour_pass.z_start)]
        path += [(move.x, move.z) for move in contour_pass.moves]
        if any(_as_printed(x, z) == start for x, z in path):
            return None
    return ValidationResult(
        severity=Severity.ERROR, category="planning",
        message=(
            f"With a finish allowance of 0 the finish pass cuts the finished surface, "
            f"but it does not run through the profile's first point "
            f"(X{2.0 * start_r:.4f} Z{start_z:.4f}; X start Ø{stock.x_start:.4f}): "
            f"it would cut a taper instead of the profile."),
        recommendation=(
            "This is an engine fault - report it with this program's inputs. To cut "
            "the part meanwhile, set X start to the profile's first point, or set "
            "the finish allowance to the whole amount being removed."),
        consequence="No program is generated.",
    )


@dataclass(frozen=True)
class _PassSchedule:
    """Which cutting stages this input calls for (owner 2026-11-19).

    The engine's normal program is rough -> cleanup -> finish, with the finish
    allowance as the band between them. Either end of the allowance range
    leaves a single surface-making pass, and it is always the finish planner's:

    ``rough_only``  the finish allowance is zero (owner ruling 2026-12-09,
                    issue #31). Roughing runs where it is needed, then ONE
                    finish-planner pass cuts the final contour with the
                    roughing tool at the roughing feed and speed. No cleanup
                    pass and no tool change; the finish panel's tool, passes,
                    spring pass, feed and speed are not used. When one pass
                    removes everything, there are no roughing passes and this
                    finish pass is the whole cut.

    ``finish_only`` the allowance is as large as the whole removal, so the
                    material-to-rough zone is empty. The finish pass makes the
                    surface by itself, at finish feed and speed. No roughing,
                    no cleanup.

    Both are read from the kernel's own zone areas rather than compared by
    hand, so the schedule and the planned geometry can never disagree.
    """
    rough_only: bool
    finish_only: bool
    nothing_to_cut: bool
    notes: Tuple[ValidationResult, ...]

    @property
    def one_pass(self) -> bool:
        return self.rough_only or self.finish_only


def _pass_schedule(zone_query: ZoneQueryAPI, roughing_params: RoughingParams,
                   profile: ClosedProfile, stock: StockDef) -> _PassSchedule:
    """The cutting stages this input calls for, from the kernel's zone areas.

    ``material_to_rough`` empty  -> nothing to rough  -> finish-only.
    ``finish_allowance`` empty   -> nothing to finish -> rough-only.
    Both empty                   -> nothing to cut at all; that is an error,
    because a program that removes no material is never what the operator
    meant and would otherwise post as an empty file.
    """
    nothing_to_rough = zone_query.zone_is_empty("material_to_rough")
    nothing_to_finish = zone_query.zone_is_empty("finish_allowance")

    if nothing_to_rough and nothing_to_finish:
        return _PassSchedule(False, False, True, (ValidationResult(
            severity=Severity.ERROR, category="geometry",
            message=(
                f"This operation removes no material: there is nothing to rough "
                f"and no finish allowance to cut. Stock Ø{stock.diameter:.4f} "
                f"(pilot Ø{stock.pilot_hole_dia:.4f}, X start "
                f"Ø{stock.x_start:.4f}) is already at the profile, and the "
                f"finish allowance is {roughing_params.fin_allowance:.4f}."),
            recommendation=(
                "Check the profile against the stock and X start. If the cut is "
                "meant to be a single small pass, set the finish allowance to the "
                "amount to remove (for a finish-feed pass) or leave it at 0 and "
                "set the roughing DOC (for a roughing-feed pass)."),
            consequence="No program is generated.",
        ),))

    if nothing_to_rough:
        return _PassSchedule(False, True, False, (ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(
                f"One-pass program: the finish allowance "
                f"({roughing_params.fin_allowance:.4f} on the diameter) covers the "
                f"whole removal, so there is nothing to rough. The finish pass "
                f"alone cuts the profile, at the finish feed and speed."),
            recommendation=(
                "Nothing to change if a single finish-feed pass is what you want. "
                "To rough first, reduce the finish allowance below the total "
                "amount being removed."),
            consequence=(
                "The program contains no roughing or cleanup passes. The finish "
                "tool takes the full depth in one cut."),
        ),))

    if nothing_to_finish:
        return _PassSchedule(True, False, False, (ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(
                "Finish allowance 0: the finish pass cuts the final contour with "
                "the roughing tool at the roughing feed and speed, in one pass. "
                "The finish panel's tool, passes, spring pass, feed and speed "
                "are not used."),
            recommendation=(
                "Nothing to change if a roughing-feed final pass is what you "
                "want. For a finish-feed pass with the finish tool, set a finish "
                "allowance (the whole amount being removed gives a single "
                "finish-tool pass)."),
            consequence=(
                "The program has no cleanup pass and no tool change: roughing "
                "(if any is needed) and one finish pass, all with the roughing "
                "tool. Size comes straight off that pass."),
        ),))

    return _PassSchedule(False, False, False, ())


def _extract_boundary_coords(zone_query: ZoneQueryAPI, zone_name: str) -> List[Tuple[float, float]]:
    """Extract boundary coordinates from a zone for PlanResult.

    NOTE: This uses OCCT wire extraction which may have edge ordering issues.
    For display purposes, use _build_display_polygons() instead.
    This is kept for Shapely validation (which is tolerant of ordering).
    """
    edges = zone_query.boundary_wire_extraction(zone_name)
    if not edges:
        return []
    coords = []
    for edge in edges:
        coords.append(edge.start)
    if edges:
        coords.append(edges[-1].end)
    return coords


def _extract_zone_boundary_optional(zone_query, zone_name):
    """Zone boundary polyline, or [] if the zone has no extractable wire.

    For display-only zones (finish_allowance) that may be too thin to extract
    in some configurations (e.g. ID with a very small fin_allowance). This is
    NOT a fallback - the zone genuinely may not have a usable wire.
    Arcs are sampled on the kernel's arc (geometry.zone_query.boundary_polyline).
    """
    from geometry.zone_query import boundary_polyline
    return boundary_polyline(zone_query.boundary_wire_extraction(zone_name))


def _extract_zone_boundary(zone_query, zone_name):
    """Zone boundary as (x_dia, z) points from the kernel's wire (closed polygon).

    The ONLY path to zone polygon coordinates: no hand math, no fallback - if
    the kernel gives no edges, the pipeline raises. Arcs are sampled ON the
    kernel's arc (geometry.zone_query.boundary_polyline; until 2026-11-12 this
    function densified arcs itself and put points up to .118 in off an R.25 arc).
    """
    from geometry.zone_query import boundary_polyline
    edges = zone_query.boundary_wire_extraction(zone_name)
    if not edges:
        raise RuntimeError(
            f"boundary_wire_extraction('{zone_name}') returned no edges. "
            f"Zone construction may have failed. Do NOT create a hand-math fallback."
        )
    return boundary_polyline(edges)


# An arc whose end is within this of its start (X diameter / Z, inches) prints
# as the same point at 4 decimals - LinuxCNC would cut a full circle.
DEGENERATE_ARC = 0.00015


def _no_degenerate_arcs(passes):
    """Every pass with its near-zero arcs (kernel slivers) replaced by a straight
    feed to the same end point. A pass's moves start at (x_level, z_start)."""
    out = []
    for p in passes:
        pos = (p.x_level, p.z_start)
        moves, changed = [], False
        for m in p.moves:
            if (m.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW)
                    and abs(m.x - pos[0]) < DEGENERATE_ARC and abs(m.z - pos[1]) < DEGENERATE_ARC):
                m = replace(m, move_type=MoveType.FEED, center_i=0.0, center_k=0.0, radius=0.0)
                changed = True
            moves.append(m)
            pos = (m.x, m.z)
        out.append(replace(p, moves=moves) if changed else p)
    return out


def _with_rough_links(all_passes, transitions):
    """Transitions touching roughing passes made of the passes' own planned
    retract / approach (planners/rough_links.py), so the moves validated are
    the moves the writer emits."""
    out = list(transitions)
    for k, t in enumerate(out):
        a, b = all_passes[k], all_passes[k + 1]
        a_rough, b_rough = a.pass_type == PassType.ROUGH, b.pass_type == PassType.ROUGH
        if not (a_rough or b_rough):
            continue
        moves = list(a.retract_moves or ()) if a_rough else []
        moves += list(b.approach_moves) if b_rough else list(t.moves)
        out[k] = replace(t, moves=moves)
    return out


def _execute_facing_only(profile: ClosedProfile, stock: StockDef, tool: ToolDef,
                         roughing_params: RoughingParams, finishing_params: FinishingParams,
                         start_time: float) -> PipelineResult:
    """A facing-only block (Profile Off; owner ruling 2026-12-10, issue #26):
    the rectangle X start..X end by Z start..Z end (model_builder.
    _facing_only_fields), no zones. One tool.

    - Clearance: Approach Z, raised to Z start + .050 when it is not at least
      .010 in front of Z start. The tool comes in and leaves at it.
    - Face roughing (FacePlanner.plan_rect): from X start toward X end, down
      to Z end + the allowance, the last level / column exactly on its limit.
    - Finish face pass(es) at Z end (+ the remaining allowance), at the finish
      feed, in the burr-free direction used by Finish with Facing: from X end
      to X start (OD X- to X+, ID X+ to X-), then straight out to the
      clearance. Uncompensated (a flat face is exact with tip programming and
      the nose never crosses X end). At allowance 0 the last Feed in X level is
      Z end and there is no finish pass (issue #31); with Feed in Z (its
      columns leave nose scallops) or Face roughing off, one pass at Z end at
      the roughing feed.

    Every cutting move is checked to lie in the rectangle and every rapid to be
    in front of Z start or in the rectangle (fail closed); rs274 runs the
    program in CI like any other block.
    """
    from dataclasses import replace as _replace
    from models.stock import facing_rect
    from planners.comp_contour import plan_comp_contour
    facing = stock.facing
    xs, xe, zs, ze = facing_rect(stock)
    is_id = profile.mode == MachiningMode.ID
    validations: List[ValidationResult] = []
    z_clear = facing.approach_z if facing.approach_z >= zs + 0.010 else zs + 0.050
    edge = stock.pilot_hole_dia if is_id else stock.diameter
    if (xs < edge - TOLERANCE) if is_id else (xs > edge + TOLERANCE):
        validations.append(ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(f"X start \u00d8{xs:.4f} is {'inside the pilot hole' if is_id else 'outside the stock OD'} "
                     f"\u00d8{edge:.4f}: the passes start in air and cut from \u00d8{edge:.4f}."),
            recommendation=(f"Nothing to change if that clearance is wanted; set X start to "
                            f"\u00d8{edge:.4f} to start at the {'pilot hole' if is_id else 'stock OD'}."),
            consequence="Some feed time is spent in air.",
        ))
    bar_lo = stock.pilot_hole_dia if is_id else 0.0
    face_passes = (FacePlanner().plan_rect(roughing_params, profile.mode, facing.feed_direction,
                                           xs, xe, zs, ze, z_clear, bar_lo, stock.diameter)
                   if facing.face_roughing else [])

    fin_r = roughing_params.fin_allowance / 2.0
    finish_passes: List[TurningPass] = []
    if (roughing_params.fin_allowance > 0 or not facing.face_roughing
            or facing.feed_direction == FaceFeed.Z):
        n = finishing_params.passes
        for k in range(n):
            level = ze + fin_r * (n - 1 - k) / n           # the last one exactly at Z end
            finish_passes.append(TurningPass(
                x_level=xe, z_start=level, z_end=level, pass_index=k, pass_type=PassType.FINISH,
                moves=[ToolMove(move_type=MoveType.FEED, x=xs, z=level,
                                feed=finishing_params.feed, pass_type=PassType.FINISH,
                                pass_index=k)]))
        if finishing_params.spring_pass:
            last = finish_passes[-1]
            finish_passes.append(_replace(
                last, pass_index=n, is_spring_pass=True,
                moves=[_replace(m, pass_index=n) for m in last.moves]))
    exit_move = ToolMove(move_type=MoveType.RAPID, x=xs, z=z_clear, pass_type=PassType.TRANSITION)
    planned = []
    for k, p in enumerate(finish_passes):
        label = ("Spring pass (repeat final contour)" if p.is_spring_pass
                 else f"Finish face pass {k + 1}")
        plan = plan_comp_contour(p.moves, (xe, p.z_start), tool, is_id, z_clear, False,
                                 f"{label}: move", id_face_leg=is_id, uncompensated=True)
        p = _replace(p, comp_contour=plan)
        if planned:
            p = _replace(p, approach_moves=(exit_move,))
        planned.append(p)
    if planned:
        planned[-1] = _replace(planned[-1], retract_moves=(exit_move,))
    finish_passes = planned

    tool_moves: List[ToolMove] = []
    for p in face_passes:
        tool_moves.extend(p.moves)
    for p in finish_passes:
        tool_moves.extend(p.approach_moves)
        tool_moves.append(ToolMove(move_type=MoveType.RAPID, x=xe, z=p.comp_contour.z_clear,
                                   pass_type=PassType.TRANSITION))
        tool_moves.append(ToolMove(move_type=MoveType.FEED, x=xe, z=p.z_start,
                                   feed=finishing_params.feed, pass_type=PassType.FINISH))
        tool_moves.extend(p.moves)
    if finish_passes:
        tool_moves.extend(finish_passes[-1].retract_moves)

    # Every cut inside the rectangle; every rapid in front of Z start or inside
    # the rectangle's X range (the 45 deg pull-off included). Fail closed.
    lo, hi = min(xs, xe), max(xs, xe)
    slack = 0.021                                     # the pull-off (diameter)
    for m in tool_moves:
        cut = m.move_type == MoveType.FEED
        ok = (lo - 1e-9 <= m.x <= hi + 1e-9 and ze - 1e-9 <= m.z <= zs + 1e-9) if cut else (
            m.z >= zs - 1e-9 or (lo - slack <= m.x <= hi + slack and m.z >= ze - 1e-9))
        if not ok:
            validations.append(ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: a {'cut' if cut else 'rapid'} to X{m.x:.4f} "
                         f"Z{m.z:.4f} leaves the rectangle X{lo:.4f}-X{hi:.4f}, "
                         f"Z{ze:+.4f} to Z{zs:+.4f}. This is an engine fault - report it with "
                         "this program's inputs."),
                recommendation="Nothing to change in the settings; report it.",
                consequence="No program is generated.",
            ))
            break
    validations.extend(validate_gcode_geometry(tool_moves))
    if _has_errors(validations):
        return PipelineResult(plan_result=None, validations=validations,
                              warnings_overridden=False, status=PipelineStatus.BLOCKED_BY_ERROR)
    plan_result = PlanResult(
        profile=profile, stock=stock, tool=tool, roughing_params=roughing_params,
        finishing_params=finishing_params, mode=profile.mode, finish_tool=None,
        face_passes=face_passes, roughing_passes=[], cleanup_passes=[],
        finish_passes=finish_passes, tool_moves=tool_moves,
        finished_part_boundary=[(m.x, m.z) for m in profile.segments],
        finish_allowance_boundary=[], material_to_rough_boundary=[],
        stock_boundary=_compute_stock_boundary(stock),
        profile_boundary=[(xe, ze), (xs, ze)],
        validations=validations, warnings_overridden=False,
        generation_time_ms=(time.time() - start_time) * 1000,
        pass_count=len(face_passes) + len(finish_passes), move_count=len(tool_moves),
    )
    has_warnings = any(v.severity == Severity.WARNING for v in validations)
    return PipelineResult(
        plan_result=plan_result, validations=validations, warnings_overridden=False,
        status=PipelineStatus.SUCCESS_WITH_WARNINGS if has_warnings else PipelineStatus.SUCCESS)


def _finish_only_face_refusal(schedule, stock: StockDef, roughing_params: RoughingParams):
    """The finish only ever takes the finish allowance on the face (PR #33
    review). In a finish-only schedule (the allowance covers the whole
    removal) there is no cleanup to take the face stock above Z0 + the
    allowance: with Face roughing on the face passes do it (roughing tool,
    roughing feed and speed, step 4 runs them in every schedule); with it off
    there is nothing to, so the program is refused here, before planning."""
    facing = getattr(stock, "facing", None)
    if (not schedule.finish_only or facing is None or facing.face_roughing
            or not facing.finish_with_facing or stock.face_at_z0):
        return None
    fin_r = roughing_params.fin_allowance / 2.0
    return ValidationResult(
        severity=Severity.ERROR, category="planning",
        message=(f"The face has {facing.stock_face_z:.4f} of stock in front of Z0 (Stock face Z "
                 f"{facing.stock_face_z:+.4f}), but the finish takes only the finish allowance "
                 f"on the face ({fin_r:.4f}). This finish allowance covers the whole removal, "
                 f"so there is no roughing or cleanup pass to take the rest, and Face roughing "
                 f"is off."),
        recommendation=("Turn on Face roughing (the face passes take the face down to Z0 + the "
                        "allowance with the roughing tool), or set Stock face Z to the actual "
                        "bar end."),
        consequence="No program is generated.",
    )


def _face_columns(stock: StockDef) -> bool:
    """Is face roughing planned as Feed in Z columns (issue #26)?"""
    facing = getattr(stock, "facing", None)
    return facing is not None and facing.feed_direction == FaceFeed.Z


def _with_face_columns(all_passes, transitions, stock: StockDef):
    """No transition between two Feed in Z face columns: each column's moves
    already run from in front of the face, down, and back out
    (planners/face_planner.FacePlanner._columns), and the writer emits them as
    they are, so the moves validated are the moves emitted."""
    if not _face_columns(stock):
        return transitions
    out = list(transitions)
    for k, t in enumerate(out):
        if all_passes[k].pass_type == PassType.FACE and all_passes[k + 1].pass_type == PassType.FACE:
            out[k] = replace(t, moves=[])
    return out


def _facing_notes(stock: StockDef, roughing_params: RoughingParams,
                  profile: ClosedProfile) -> List[ValidationResult]:
    """Generate notes for facing settings that cut less than they might suggest
    (issue #26): Face roughing with nothing in front of Z0, and a face left
    with its allowance because Finish with Facing is off."""
    facing = getattr(stock, "facing", None)
    if facing is None:
        return []
    notes = []
    if facing.face_roughing and stock.face_at_z0:
        notes.append(ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(f"Face roughing is on, but Stock face Z ({facing.stock_face_z:+.4f}) is "
                     f"at Z0 or behind it (within the allowance), so there is nothing in "
                     f"front of the face to rough. No face passes are planned."),
            recommendation="Set Stock face Z to where the bar end is, or turn Face roughing off.",
            consequence="The program has no face passes.",
        ))
    if (facing.face_roughing and facing.feed_direction == FaceFeed.Z
            and not facing.finish_with_facing and not stock.face_at_z0):
        notes.append(ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=("Feed in Z face roughing leaves the nose radius's scallops on the face "
                     "between columns, and with Finish with Facing off nothing cuts the face "
                     "after it."),
            recommendation=("Turn Finish with Facing on, or use Feed in X (its last level is "
                            "a flat pass)."),
            consequence="The face is left scalloped, above Z0 + the allowance between columns.",
        ))
    first_x = profile.segments[0].x if profile.segments else None
    ring_only = (facing.face_roughing and not stock.face_at_z0 and first_x is not None
                 and not on_face_side(profile.mode, facing.face_limit_x, first_x))
    if ring_only:
        inner = "inside" if profile.mode == MachiningMode.OD else "outside"
        notes.append(ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(f"Face roughing stops at Face limit X \u00d8{facing.face_limit_x:.4f}, "
                     f"{'at or outside' if inner == 'inside' else 'at or inside'} the profile's "
                     f"first point \u00d8{first_x:.4f}: only the ring beyond it is faced. The "
                     f"face {inner} Face limit X is taken as already at Z0."),
            recommendation=("Nothing to change if that face was faced before. To face it here, "
                            f"set Face limit X {inner} \u00d8{first_x:.4f}."),
            consequence=f"The face {inner} Face limit X is not cut by this block.",
        ))
    elif (facing.face_roughing and not facing.finish_with_facing
            and roughing_params.fin_allowance > 0 and not stock.face_at_z0):
        notes.append(ValidationResult(
            severity=Severity.WARNING, category="planning",
            message=(f"Finish with Facing is off: face roughing leaves the face at Z0 + the "
                     f"allowance ({roughing_params.fin_allowance / 2.0:.4f}), and the cleanup "
                     f"and finish do not cut the face."),
            recommendation=("Turn Finish with Facing on to finish the face and the profile "
                            "in one contour, or face it in another block."),
            consequence="The allowance stays on the face.",
        ))
    return notes


def _plan_comp_contours(all_passes, profile, stock, tool, finish_tool, zone_query):
    """Every cleanup / finish pass with its cutter-comp plan
    (planners/comp_contour.py): entry, contour, lead-out, as the writer will
    emit them. Each pass starts where the writer is when it reaches it: the
    first cleanup / finish pass at its planned approach point (x_level,
    z_start), a later cleanup pass where the previous one ended (its lead-out
    end, if any), a later finish pass at the end of its planned link."""
    from planners.comp_contour import plan_comp_contour
    is_id = profile.mode == MachiningMode.ID
    face_at_z0 = bool(getattr(stock, "face_at_z0", False))
    facing = getattr(stock, "facing", None)
    # ID Finish with Facing (issue #26): the lead in from Face limit X is the
    # face cut, so comp keeps it (planners/comp_contour.py).
    id_face_leg = is_id and facing is not None and facing.finish_with_facing

    def part_contains(p):
        return zone_query.contains("finished_part", p[0], p[1])

    def stock_contains(p):
        return zone_query.contains("stock", p[0], p[1])

    out = list(all_passes)
    cleanups = [i for i, p in enumerate(out) if p.pass_type == PassType.CLEANUP]
    finishes = [i for i, p in enumerate(out) if p.pass_type == PassType.FINISH]
    end = None
    for n, i in enumerate(cleanups):
        p = out[i]
        start = (out[cleanups[0]].x_level, out[cleanups[0]].z_start) if n == 0 else end
        plan = plan_comp_contour(p.moves, start, tool, is_id, stock.z_start, face_at_z0,
                                 "Cleanup move", part_contains, stock_contains,
                                 id_face_leg=id_face_leg)
        out[i] = replace(p, comp_contour=plan)
        end = _comp_contour_end(plan)
    for n, i in enumerate(finishes):
        p = out[i]
        # A finish pass that starts on the face (Finish with Facing, issue #26)
        # is planned from its face start; its link ends above it at the
        # approach clearance (transitions/transition_planner.py).
        face_start = bool(p.moves) and abs(p.x_level - p.moves[0].x) > TOLERANCE
        if n == 0 or (face_start and p.approach_moves):
            start = (p.x_level, p.z_start)
        elif p.approach_moves:
            start = (p.approach_moves[-1].x, p.approach_moves[-1].z)
        else:
            continue                  # the writer refuses a finish pass without its link
        label = ("Spring pass (repeat final contour)" if p.is_spring_pass
                 else f"Finish cutting pass {n + 1}")
        plan = plan_comp_contour(p.moves, start, finish_tool, is_id, stock.z_start, face_at_z0,
                                 f"{label}: move", part_contains, stock_contains,
                                 id_face_leg=id_face_leg)
        out[i] = replace(p, comp_contour=plan)
    return out


def _comp_contour_end(plan):
    """Where the tool is after a planned comp contour (lead-out end if any)."""
    if plan.lead_out is not None:
        return plan.lead_out
    if plan.contour:
        return (plan.contour[-1].x, plan.contour[-1].z)
    return plan.start


def _compute_stock_boundary(stock: StockDef) -> List[Tuple[float, float]]:
    """Compute stock boundary rectangle coordinates (diameter, Z)."""
    if stock.mode == MachiningMode.OD:
        return [
            (0.0, stock.z_start),
            (stock.diameter, stock.z_start),
            (stock.diameter, stock.physical_z_end),
            (0.0, stock.physical_z_end),
        ]
    else:
        return [
            (stock.pilot_hole_dia, stock.z_start),
            (stock.diameter, stock.z_start),
            (stock.diameter, stock.physical_z_end),
            (stock.pilot_hole_dia, stock.physical_z_end),
        ]


def _assemble_moves(passes: List[TurningPass], transitions: list) -> List[ToolMove]:
    """Interleave pass moves and transition moves into a single ordered list.

    Filters out zero-length moves that can occur at transition/pass boundaries
    when the approach position matches the first pass move target.
    """
    all_moves = []

    for i, pass_obj in enumerate(passes):
        # The first pass's own planned approach (a roughing pass when there is no
        # facing), then the transition before every later pass.
        if i == 0:
            all_moves.extend(pass_obj.approach_moves)
        if i > 0 and i - 1 < len(transitions):
            transition = transitions[i - 1]
            all_moves.extend(transition.moves)

        # Add pass moves
        all_moves.extend(pass_obj.moves)

    # Filter out zero-length moves (consecutive moves to same position)
    if not all_moves:
        return all_moves

    filtered = [all_moves[0]]
    for move in all_moves[1:]:
        prev = filtered[-1]
        if abs(move.x - prev.x) < TOLERANCE and abs(move.z - prev.z) < TOLERANCE:
            # Zero-length — skip unless it's a dwell (intentionally stationary).
            # Arcs below tolerance are dropped too: a turned profile never
            # contains a full circle, and sub-tolerance arcs are kernel noise
            # (e.g. the rounded join a fallback offset puts at a corner-break
            # kink), which would otherwise fail pre-output validation.
            if move.move_type != MoveType.DWELL:
                continue
        filtered.append(move)

    return filtered
