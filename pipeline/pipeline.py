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
from validation.pre_planning_validator import (validate_face_band_reaches_profile,
                                               validate_profile, validate_profile_face_is_faced)
from validation.post_planning_validator import nose_gouges, validate_all_moves
from validation.pre_output_validator import validate_gcode_geometry, validate_contour_arcs
from validation.facing_only_body import facing_only_body_check
from validation.cut_regions import part_polygon
from models.tool_policy import check_facing_only_tool, check_profile_tool


def execute(
    profile: ClosedProfile,
    stock: StockDef,
    tool: ToolDef,
    roughing_params: RoughingParams,
    finishing_params: FinishingParams,
    finish_tool: ToolDef | None = None,
    verify_roundtrip: bool = False,
    block_label: str = "profile",
    machine=None,
) -> PipelineResult:
    """Execute the full CAM pipeline (see _execute for the steps).

    block_label names the block in the tool-policy refusals (audit 1.3).

    Any sharp-join offset the kernel could only build with rounded joins
    during the run is reported to the operator as one WARNING (F4,
    owner 2026-11-12) instead of only a log line.
    """
    with record_join_fallbacks() as fallbacks:
        result = _execute(profile, stock, tool, roughing_params, finishing_params,
                          finish_tool, verify_roundtrip, block_label, machine)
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
    block_label: str = "profile",
    machine=None,
) -> PipelineResult:
    """Execute the full CAM pipeline.

    Steps:
    0. Tool policy (models/tool_policy): each tool suits this block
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
    10. Post-planning validation (Shapely â€” every move checked)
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

    # Step 0: is each tool right for this block? Refused before anything is
    # planned, for every caller (audit 2026-12-10 item 1.3).
    tool_refusal = _tool_refusal(profile, stock, tool, finish_tool, block_label)
    if tool_refusal is not None:
        return PipelineResult(plan_result=None, validations=[tool_refusal],
                              warnings_overridden=False, status=PipelineStatus.BLOCKED_BY_ERROR)

    facing = getattr(stock, "facing", None)
    if facing is not None and not facing.profile:
        return _execute_facing_only(profile, stock, tool, roughing_params, finishing_params,
                                    start_time, machine)

    # Arcs that are two pieces (same-X arcs, arcs past their own X extreme) are
    # split here, so every later step sees <= one-quadrant entry arcs
    # (geometry/arc_entry.py). Idempotent: profile_from_fields already did it.
    from geometry.arc_entry import normalize_profile
    profile = normalize_profile(profile)

    # Step 1: Pre-planning validation. An invalid profile is refused here,
    # before tool reach reads its geometry (an invalid quadrant arc would
    # raise there): every invalid input returns a PipelineResult (PR #38).
    pre_results = validate_profile(profile, stock)
    if _has_errors(pre_results):
        return PipelineResult(plan_result=None, validations=all_validations + pre_results,
                              warnings_overridden=False,
                              status=PipelineStatus.BLOCKED_BY_ERROR)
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
    # Built directly from input coordinates â€” not from OCCT wire extraction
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

    # Step 9b: the face band must reach the profile far enough that roughing
    # never cuts the unfaced face deeper than the leftover-feed rule allows
    # (owner rulings 2026-12-14; it needs the planned face and rough moves).
    # Its mirror on the centre side of Face limit X (issue #49, owner ruling
    # 2026-12-16): the profile's own face left unfaced, which the cleanup /
    # finish would have to cut deeper than the rule allows.
    band_results = (validate_face_band_reaches_profile(profile, stock, tool, roughing_params,
                                                       tool_moves)
                    or validate_profile_face_is_faced(profile, stock, tool, finish_tool or tool,
                                                      roughing_params, tool_moves,
                                                      cleanup_passes + finish_passes))
    if band_results:
        return PipelineResult(
            plan_result=None,
            validations=all_validations + band_results,
            warnings_overridden=False,
            status=PipelineStatus.BLOCKED_BY_ERROR,
        )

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
    output_results = (validate_gcode_geometry(tool_moves)
                      + validate_contour_arcs(cleanup_passes + finish_passes))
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
    its unit modes, by the writer's own rule (models.gcode_format.coord_text;
    audit 2026-12-10 item 3.2).

    Rounded the writer's way, not compared within a tolerance: a tolerance
    (TOLERANCE = .0005 here until review of PR #21) let X0.9010 count as
    X0.9000 and post a taper, and any tolerance can still straddle a rounding
    boundary. Equal in both modes means no program the writer can emit shows
    the difference. The writer picks the unit after planning, so both must agree.
    """
    from models.gcode_format import coord_text
    return tuple(coord_text(v, unit) for unit in ("inch", "metric") for v in (x_dia, z))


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
            f"(X{2.0 * start_r:.4f} Z{start_z:.4f}; X start Ã˜{stock.x_start:.4f}): "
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
                f"and no finish allowance to cut. Stock Ã˜{stock.diameter:.4f} "
                f"(pilot Ã˜{stock.pilot_hole_dia:.4f}, X start "
                f"Ã˜{stock.x_start:.4f}) is already at the profile, and the "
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


def _tool_refusal(profile: ClosedProfile, stock: StockDef, tool: ToolDef,
                  finish_tool, block_label: str):
    """The first tool-policy refusal for this block, or None. A facing-only
    block (one tool) checks its facing tool, then that tool as a profile
    tool; a profile block checks its roughing and finishing tools."""
    facing = getattr(stock, "facing", None)
    checks = []
    if facing is not None and not facing.profile:
        checks.append(check_facing_only_tool(tool, profile.mode))
        finish_tool = None
    for role, t in (("roughing", tool), ("finishing", finish_tool)):
        if t is not None:
            checks.append(check_profile_tool(t, profile.mode, block_label, role))
    return next((c.refusal for c in checks if not c.ok), None)


def _execute_facing_only(profile: ClosedProfile, stock: StockDef, tool: ToolDef,
                         roughing_params: RoughingParams, finishing_params: FinishingParams,
                         start_time: float, machine=None) -> PipelineResult:
    """A facing-only block (Profile Off; owner ruling 2026-12-10, issue #26):
    the rectangle X start..X end by Z start..Z end (model_builder.
    _facing_only_fields), no zones. One tool, uncompensated (G40).

    Everything is planned on the PHYSICAL NOSE (PR #33 re-review) and
    programmed as the tool's imaginary tip for its orientation
    (planners/face_planner.rect_tip): the nose circle never crosses X start,
    X end or Z end, and below the clearance stays inside the rectangle.

    - Clearance (the nose's lowest Z): Approach Z, raised to Z start + .050
      when it is not at least .010 in front of Z start. Every pass comes in and
      leaves at it.
    - Face roughing (FacePlanner.plan_rect): from X start toward X end, down
      to Z end + the allowance, the last level / column exactly on its limit.
    - Finish face pass(es): the nose comes down at X end (tangent to it, which
      also sweeps the roughing's nose scallops off the X end wall) to Z end +
      the remaining allowance, the last exactly at Z end, and runs to X start
      (OD X- to X+, ID X+ to X-), then straight out to the clearance. At the
      finish F/S; at allowance 0 the roughing F/S (owner ruling 2026-12-10).

    Every move then goes through the checks every block's moves go through
    (audit 1.5), fail closed: Gate 2 (validate_all_moves, with Gate 2's nose
    model on every move since the block is all G40), the insert body and the
    program rapid gate's replay (validation/facing_only_body), and Gate 3;
    rs274 runs the program in CI.
    """
    from models.stock import facing_rect
    from planners.face_planner import (FACE_PULL, FACE_Z_CLEAR, RECT_ENTRY, rect_nose_limits,
                                       rect_tip)
    facing = stock.facing
    xs, xe, zs, ze = facing_rect(stock)
    is_id = profile.mode == MachiningMode.ID
    R = tool.nose_radius
    validations: List[ValidationResult] = []
    z_clear = (facing.approach_z if facing.approach_z >= zs + RECT_ENTRY
               else zs + FACE_Z_CLEAR)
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
    face_passes = (FacePlanner().plan_rect(tool, roughing_params, profile.mode,
                                           facing.feed_direction, xs, xe, zs, ze, z_clear,
                                           bar_lo, stock.diameter)
                   if facing.face_roughing else [])

    c_xs, c_xe = rect_nose_limits(tool, profile.mode, xs, xe, edge)
    fin_r = roughing_params.fin_allowance / 2.0
    feed = finishing_params.feed

    def mv(kind, r, z, k):
        x, zt = rect_tip(tool, r, z)
        return ToolMove(move_type=kind, x=x, z=zt, pass_type=PassType.FINISH, pass_index=k,
                        feed=feed if kind == MoveType.FEED else 0.0)

    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the finish face passes' nose centres (level + R, the clearance + R; the
    #     levels step uniformly from Z end + the allowance to Z end, the allowed
    #     pass-level pattern) and the 45 deg pull-off (c_xs +/- pull, level + R + pull).
    #     The moves are then checked by Gate 2 and the body check below (Shapely), not here
    #     (audit 1.5).
    #   Kernel equivalent: kernel nose disks at each centre: lowest Z on the level / the
    #     clearance, and no overlap with the part below Z end or the bar outside the
    #     rectangle (kernel booleans).
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_facing_only_finish_vs_kernel
    #   To remove: place the centres by kernel offsets of the level lines.
    finish_passes: List[TurningPass] = []
    n = finishing_params.passes
    for k in range(n + int(finishing_params.spring_pass)):
        level = ze + fin_r * max(n - 1 - k, 0) / n     # the last cut (and spring) at Z end
        # Out at X start by a 45 deg pull-off back over the face just cut: straight
        # up, the nose would rub up the X start wall through the cusp left between
        # this pass and the roughing's last level there.
        pull = min(FACE_PULL, abs(c_xs - c_xe))
        back = c_xs + (pull if c_xe > c_xs else -pull)
        moves = [mv(MoveType.RAPID, c_xe, z_clear + R, k), mv(MoveType.FEED, c_xe, level + R, k),
                 mv(MoveType.FEED, c_xs, level + R, k),
                 mv(MoveType.RAPID, back, level + R + pull, k),
                 mv(MoveType.RAPID, back, z_clear + R, k)]
        finish_passes.append(TurningPass(
            x_level=moves[1].x, z_start=moves[1].z, z_end=moves[1].z, pass_index=k,
            pass_type=PassType.FINISH, moves=moves, is_spring_pass=k >= n,
            retract_moves=(), approach_moves=()))

    tool_moves: List[ToolMove] = []
    for p in face_passes + finish_passes:
        tool_moves.extend(p.moves)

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
    # The same move checks as every other block (audit 1.5), fail closed:
    # Gate 2 (Shapely, every move) against the block's finished part - the
    # bar behind Z end and the ring beyond an X start inside the bar, the part
    # the cut-region check judges (cut_regions.part_polygon). The block runs
    # G40 throughout, so Gate 2's nose model judges every move as well
    # (nose_gouges). Then the insert body and the program rapid gate's own
    # replay (facing_only_body_check), and Gate 3.
    part = part_polygon(profile, stock, is_id)
    validations.extend(validate_all_moves(tool_moves, ValidationPolygons.from_finished_part(part),
                                          profile.mode, rough_tool=tool))
    validations.extend(nose_gouges(tool_moves, tool, part))
    if not _has_errors(validations):
        # The body / rapid-gate check judges the block's motion as the writer
        # writes it - the park move and return to park included (PR #50
        # review) - so it sees what the program gate sees. A writer refusal
        # (ValueError: an engine fault) propagates as for any block.
        from outputs.gcode_writer import GCodeWriter
        writer = GCodeWriter()
        writer.write(plan_result)
        offsets, refusal = _machine_tool_offsets(machine, tool)
        validations.extend([refusal] if refusal is not None else
                           facing_only_body_check(plan_result, writer.emitted, offsets))
    validations.extend(validate_gcode_geometry(tool_moves))
    if _has_errors(validations):
        return PipelineResult(plan_result=None, validations=validations,
                              warnings_overridden=False, status=PipelineStatus.BLOCKED_BY_ERROR)
    has_warnings = any(v.severity == Severity.WARNING for v in validations)
    return PipelineResult(
        plan_result=plan_result, validations=validations, warnings_overridden=False,
        status=PipelineStatus.SUCCESS_WITH_WARNINGS if has_warnings else PipelineStatus.SUCCESS)


def _machine_tool_offsets(machine, tool: ToolDef):
    """({tool: (X radius, Z)}, refusal or None): the tool-length offsets the
    program gate runs with (PR #50 review). `machine`: the
    hal.machine_config.MachineConfig the Program tab resolves for this
    Generate and hands the gate. Offline (or None: scripts, tests) the gate's
    table holds the program's tools at X0 Z0 (cut_regions.run_rs274), so
    {}. Online, the active tool table's X / Z words as LinuxCNC applies them
    (applied totals, X on the radius: tools/tool_table_io); a config or table
    the gate can't use either refuses here, fail closed, as the gate would."""
    if machine is None or not machine.online:
        return {}, None

    def refuse(why):
        return {}, ValidationResult(
            severity=Severity.ERROR, category="planning",
            message=f"Facing block: the tool offsets can't be checked: {why}",
            recommendation="Fix the LinuxCNC configuration or tool table, then Generate again.",
            consequence="No program is generated.")

    if not machine.usable:
        return refuse(machine.note())
    from tools.tool_table_io import load_tool_table
    try:
        # "radius": the file's X word as written (what LinuxCNC applies)
        cards = load_tool_table(machine.tool_table_path, unversioned_x_units="radius")
    except (OSError, ValueError) as exc:
        return refuse(f"the active tool table {machine.tool_table_path} can't be read ({exc})")
    rows = {c.tool_number: c for c in cards}
    if tool.tool_number not in rows:
        return refuse(f"T{tool.tool_number} is not in the active tool table "
                      f"{machine.tool_table_path}")
    # the row's applied totals (the file's X / Z words), as serialize_tool writes them
    return {n: (c.x_offset + c.x_wear, c.z_offset + c.z_wear) for n, c in rows.items()}, None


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
    """The APPROACH ENVELOPE (diameter, Z): the bar's X extent from the back
    face up to Z start, the approach Z. It is a motion input - the writer's
    park retract clears it (outputs/gcode_writer._compute_safe_retract_x) -
    and not the material: the material is models.stock.initial_material_rect
    (audit 1.6, owner ruling 2026-12-11), whose front is the raw face."""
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
            # Zero-length â€” skip unless it's a dwell (intentionally stationary).
            # Arcs below tolerance are dropped too: a turned profile never
            # contains a full circle, and sub-tolerance arcs are kernel noise
            # (e.g. the rounded join a fallback offset puts at a corner-break
            # kink), which would otherwise fail pre-output validation.
            if move.move_type != MoveType.DWELL:
                continue
        filtered.append(move)

    return filtered
