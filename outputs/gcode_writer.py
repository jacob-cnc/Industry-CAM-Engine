"""Position-tracking G-code writer for Industry CAM Engine.

Generates clean, readable G-code with descriptive comments on every line.
Always outputs both X and Z on motion commands for operator clarity.

Imports from: models/ only
"""

import textwrap
from typing import List, Optional

from models.results import PlanResult
from models.moves import EmittedMove, ToolMove, MoveType
from models.profile import SegmentType, CornerBreakType
from models.tool import ToolDef, ToolDirection
from models.program import ThreadingParams, GroovingParams, GroovePlunges, DrillingParams
from models.results import ThreadPlan
from models.stock import stock_front_z, facing_rect
from models.constants import TOLERANCE, CONTOUR_FEED_IN_DIA, SAFE_X_CLEARANCE_DIA
from models.gcode_format import coord_format


class GCodeWriter:
    """G-code writer with full coordinate output and descriptive comments.

    Features:
    - Always outputs both X and Z on motion lines (operator readability)
    - Descriptive comments on every line (pass number, move type, context)
    - G41/G42 cutter compensation active for ALL cutting passes when TNR > 0
    - Same-tool optimization (skip tool change if roughing == finishing tool)
    - Arc validation before emitting
    """

    def __init__(self, arc_format: str = "ijk"):
        self._arc_format = arc_format
        self._x: float = 0.0
        self._z: float = 0.0
        self._feed: Optional[float] = None
        self._last_x_move: Optional[str] = None   # "rapid" / "feed" / "arc": last move that changed X
        self._n: int = 10
        self._metric: bool = False
        # models.gcode_format is the one print rule; write() and every
        # write_*_block entry point reset these for their unit mode.
        self._conv, self._fmt = coord_format("inch")
        self._ocode: int = 9000
        # Tool LinuxCNC has loaded at this point of the program (set by every
        # T M6 this writer emits). Multi-block programs decide tool changes
        # from this, never from a block's own tool number (campaign A2a).
        self.loaded_tool: Optional[int] = None

    def write(self, plan_result: PlanResult, unit_mode: str = "inch", *,
              program_start: bool = True, program_end: bool = True) -> str:
        """Generate complete G-code program from PlanResult.

        Multi-block programs (debug campaign Phase 1) use ONE writer for every
        block so N and O numbers never repeat, and call this per profile block:
          program_start=False: no leading %, no G49, and the block's tool is
            loaded with a mandatory stop (M5/M0/T M6) only when it differs
            from ``loaded_tool``; N/O numbering continues.
          program_end=False: the block ends with G40 + the material-aware
            retract to park instead of M5/M2/%; the next block starts at park.

        Args:
            plan_result: Pipeline output (always in inches).
            unit_mode: Output unit system - "inch" or "metric".
                When "metric", coordinates and feeds are multiplied by 25.4
                and formatted with 3 decimal places. When "inch", values are
                output unchanged with 4 decimal places.

        Raises:
            ValueError: If unit_mode is not "inch" or "metric".
        """
        if unit_mode not in ("inch", "metric"):
            raise ValueError(
                f"Invalid unit_mode '{unit_mode}'. Must be 'inch' or 'metric'."
            )

        if program_start:
            self._x = 0.0
            self._z = 0.0
            self._n = 10
            self._ocode = 9000
            self.loaded_tool = None
        self._feed = None
        self._last_x_move = None
        # Every motion line this write emits, in order (models.moves.
        # EmittedMove): what the checks replay as the program really moves.
        self.emitted: List[EmittedMove] = []
        # Operator notes from this write (e.g. concave fillets the tool nose
        # cannot follow). The Program tab shows them after Generate.
        self.notes: List[str] = []
        self._metric = unit_mode == "metric"
        self._conv, self._fmt = coord_format(unit_mode)
        lines = []

        pr = plan_result
        is_id = pr.mode.value == "id"

        # Determine if roughing and finishing use different tools
        finish_tool = pr.finish_tool if pr.finish_tool is not None else pr.tool
        same_tool = (finish_tool.tool_number == pr.tool.tool_number)

        # Safe boundary X: the side the tool approaches/retracts from
        # OD: stock OD + 0.010" clearance (0.005" per side above stock surface)
        # ID: pilot hole - 0.010" clearance (inside empty space, away from bore wall)
        if is_id:
            safe_x = max(0.0, pr.stock.pilot_hole_dia - SAFE_X_CLEARANCE_DIA)
        else:
            safe_x = pr.stock.diameter + SAFE_X_CLEARANCE_DIA

        # RS274 file delimiter — required for LinuxCNC cutter-comp look-ahead.
        # Only at the start of the file: a second % ends the program.
        if program_start:
            lines.append("%")
            lines.append("")

        # Header (ASCII only — LinuxCNC's C parser does not handle UTF-8)
        fmt = self._fmt
        conv = self._conv
        lines.append("; Industry CAM Engine - Generated Program")
        lines.append(f"; Units: {'metric (mm)' if self._metric else 'inch'}")
        lines.append(f"; Mode: {pr.mode.value.upper()}")
        lines.append(";")

        # --- Stock Definition ---
        lines.append("; === STOCK ===")
        lines.append(f"; Diameter: {pr.stock.diameter * conv:{fmt}}")
        lines.append(f"; X Start: {pr.stock.x_start * conv:{fmt}}")
        lines.append(f"; Z Start: {pr.stock.z_start * conv:{fmt}}")
        lines.append(f"; Z End: {pr.stock.z_end * conv:{fmt}}")
        # where the bar's face is (Z start can be approach clearance only): the
        # sim's material removal reads it back (outputs/program_header.py)
        lines.append(f"; Stock Face Z: {stock_front_z(pr.stock) * conv:{fmt}}")
        lines.append(f"; X Park: {pr.stock.x_park * conv:{fmt}}")
        lines.append(f"; Z Park: {pr.stock.z_park * conv:{fmt}}")
        if pr.stock.pilot_hole_dia > 0:
            lines.append(f"; Pilot Hole Dia: {pr.stock.pilot_hole_dia * conv:{fmt}}")
        lines.append(";")

        # --- Tool Definition ---
        lines.append("; === TOOL ===")
        lines.append(f"; Tool Number: T{pr.tool.tool_number}")
        lines.append(f"; Description: {pr.tool.description}")
        lines.append(f"; Nose Radius: {pr.tool.nose_radius * conv:{fmt}}")
        lines.append(f"; Tip Angle: {pr.tool.tip_angle:.1f} deg")
        lines.append(f"; Edge Length: {pr.tool.edge_length * conv:{fmt}}")
        lines.append(f"; Orientation: {pr.tool.orientation.value}")
        lines.append(f"; Direction: {pr.tool.direction.value}")
        lines.append(f"; Type: {pr.tool.tool_type.value}")
        lines.append(";")

        # --- Feeds & Speeds ---
        lines.append("; === FEEDS & SPEEDS ===")
        lines.append(f"; Spindle RPM: {pr.roughing_params.spindle_rpm:.0f}")
        lines.append(f"; Roughing Strategy: {pr.roughing_params.strategy.value}")
        lines.append(f"; Roughing DOC (dia): {pr.roughing_params.doc_dia * conv:{fmt}}")
        lines.append(f"; Roughing Feed: {pr.roughing_params.feed * conv:{fmt}}")
        lines.append(f"; Finish Allowance (dia): {pr.roughing_params.fin_allowance * conv:{fmt}}")
        if pr.roughing_params.peck_enabled and pr.roughing_params.peck_length:
            lines.append(f"; Peck Length: {pr.roughing_params.peck_length * conv:{fmt}}")
        lines.append(f"; Finish Passes: {pr.finishing_params.passes}")
        lines.append(f"; Spring Pass: {1 if pr.finishing_params.spring_pass else 0}")
        lines.append(f"; Finish DOC (dia): {pr.finishing_params.doc_dia * conv:{fmt}}")
        lines.append(f"; Finish Feed: {pr.finishing_params.feed * conv:{fmt}}")
        lines.append(";")

        # --- Material left uncut (the tool can't reach it; geometry/tool_reach.py) ---
        uncut = [v for v in (pr.validations or [])
                 if getattr(v, "category", "") == "tool_reach"
                 and getattr(getattr(v, "severity", None), "value", "") == "warning"]
        if uncut:
            lines.append("; === UNCUT: THIS TOOL CAN'T REACH (cut in its own block) ===")
            for v in uncut:
                for chunk in textwrap.wrap(v.message, 100):
                    lines.append(f"; {chunk}")
            lines.append("; The PROFILE below is the contour this tool follows.")
            lines.append(";")

        # --- Profile Segments ---
        lines.append(f"; === PROFILE ({len(pr.profile.segments)} segments) ===")
        lines.append(f"; Z Start: {pr.profile.z_start * conv:{fmt}}")
        lines.append(f"; Z End: {pr.profile.z_end * conv:{fmt}}")
        for i, seg in enumerate(pr.profile.segments):
            seg_type = seg.segment_type.value.upper()
            if seg.segment_type == SegmentType.ARC:
                if seg.quadrant:
                    q_label = "Q" if seg.quadrant_sign > 0 else "-Q"
                    lines.append(
                        f"; Seg {i+1}: {seg_type} X{seg.x * conv:{fmt}} Z{seg.z * conv:{fmt}} {q_label}"
                    )
                else:
                    lines.append(
                        f"; Seg {i+1}: {seg_type} X{seg.x * conv:{fmt}} Z{seg.z * conv:{fmt}} R{seg.radius * conv:{fmt}}"
                    )
            else:
                lines.append(f"; Seg {i+1}: {seg_type} X{seg.x * conv:{fmt}} Z{seg.z * conv:{fmt}}")
            # Corner break after this segment (if any)
            if i < len(pr.profile.corner_breaks) and pr.profile.corner_breaks[i] is not None:
                cb = pr.profile.corner_breaks[i]
                if cb.break_type == CornerBreakType.FILLET:
                    lines.append(f";        Corner: FILLET R{cb.radius * conv:{fmt}}")
                elif cb.break_type == CornerBreakType.CHAMFER:
                    lines.append(f";        Corner: CHAMFER {cb.size * conv:{fmt}} x {cb.angle:.1f} deg")
        lines.append(";")

        # --- Summary ---
        lines.append(f"; Passes: {pr.pass_count} total, Moves: {pr.move_count}")
        lines.append(f"; Generation time: {pr.generation_time_ms:.1f} ms")
        from outputs.engine_version import header_line
        lines.append(header_line())
        lines.append("")

        # Warnings. Wrapped: LinuxCNC refuses lines over 255 characters, and a long
        # warning on one line used to make the whole program unloadable.
        # (Uncut-region warnings are already in their own header section.)
        for v in pr.validations:
            if v.severity.value == "warning" and getattr(v, "category", "") != "tool_reach":
                for k, chunk in enumerate(textwrap.wrap(v.message, 100) or [""]):
                    lines.append(f"; WARNING: {chunk}" if k == 0 else f";          {chunk}")

        # Safety preamble
        unit_code = "G21" if self._metric else "G20"
        unit_label = "mm" if self._metric else "inch"
        if program_start:
            lines.append(self._line(f"{unit_code} G7 G18 G40 G49 G80", f"Safety line - {unit_label}, diameter mode, ZX plane, comp off"))
        else:
            # no G49 here: the loaded tool's length offset must stay on
            lines.append(self._line(f"{unit_code} G7 G18 G40 G80", f"Block safety line - {unit_label}, diameter mode, ZX plane, comp off"))
        lines.append(self._line("G90 G95", "Absolute positioning, feed per revolution"))
        lines.append("")

        # Spindle — manual spindle, M3 enables encoder feedback for G95
        lines.append(self._line(f"S{pr.roughing_params.spindle_rpm:.0f} M3", "Spindle CW - enables encoder for feed/rev"))

        # Park position
        park_x = pr.stock.x_park
        park_z = pr.stock.z_park
        lines.append(self._rapid(park_x, park_z, "Move to park position"))
        self._x = park_x
        self._z = park_z
        lines.append("")

        # Tool call (LinuxCNC standard: Tn M6, then G43)
        # Only a tool that cuts is loaded (one-pass programs, issue #14): a
        # finish-only program (allowance = the whole removal) has nothing for the
        # roughing tool to do, so it starts on the finish tool instead of making
        # the operator mount the roughing tool only to change it straight away.
        rough_cuts = bool(pr.face_passes or pr.roughing_passes or pr.cleanup_passes)
        first_tool = pr.tool if rough_cuts or not pr.finish_passes else finish_tool
        if program_start:
            lines.append(self._line(f"T{first_tool.tool_number} M6", f"Load tool T{first_tool.tool_number} - {first_tool.description}"))
            lines.append(self._line("G43", "Tool length comp on"))
            lines.extend(self._tool_check_lines(first_tool))
        elif self.loaded_tool != first_tool.tool_number:
            lines.append(self._line("M5", "Spindle stop for tool change"))
            lines.append(self._line("M0", "Mandatory stop - change tool"))
            lines.append(self._line(f"T{first_tool.tool_number} M6", f"Load tool T{first_tool.tool_number} - {first_tool.description}"))
            lines.append(self._line("G43", "Tool length comp on"))
            lines.extend(self._tool_check_lines(first_tool))
            lines.append(self._line(f"S{pr.roughing_params.spindle_rpm:.0f} M3", "Spindle CW - resume"))
        else:
            lines.append(f"; T{first_tool.tool_number} already loaded")
        self.loaded_tool = first_tool.tool_number
        lines.append("")

        # Roughing runs UNCOMPENSATED (G40). With the correct Q the control point
        # is the imaginary tip, so straight X/Z cuts are exact and angled cuts
        # only ever leave extra material (<= 0.414 x TNR normal to the surface),
        # which the finish passes remove. Comp through the roughing zigzag put
        # the tool on the wrong side of every step-out and LinuxCNC refused
        # step-outs shorter than TNR ("Straight feed in concave corner ...",
        # lathe 2026-11-08). Cleanup/finish contours engage G41/G42 per pass.
        lines.append(self._line("G40", "Cutter comp off - roughing is uncompensated"))
        lines.append(self._optional_stop("before cutting (tool at park)"))
        lines.append("")

        # === FACE PASSES ===
        facing = getattr(pr.stock, "facing", None)
        if pr.face_passes and facing is not None and (facing.feed_direction.value == "z"
                                                      or not facing.profile):
            # Feed in Z columns and facing-only blocks (issue #26): each pass
            # carries its whole motion (in from the clearance, the cut, 45 deg
            # pull-off, back out), as planned and validated by the pipeline.
            lines.append(f"; === FACE PASSES ({len(pr.face_passes)} passes, "
                         f"feed in {facing.feed_direction.value.upper()}) ===")
            for i, p in enumerate(pr.face_passes):
                for move in p.moves:
                    if move.move_type != MoveType.RAPID:
                        what = (f"feed Z to {move.z:.4f}" if abs(move.x - self._x) < 1e-9
                                else f"face cut to X{move.x:.4f}")
                    elif move.z >= p.z_start - 1e-9:
                        what = "clearance Z"
                    elif abs(move.x - self._x) > 1e-9 and abs(move.z - self._z) > 1e-9:
                        what = "45 deg pull-off"
                    else:
                        what = "rapid down in the cleared cut"
                    line = self._emit_move(move, f"Face pass {i+1}: {what}")
                    if line:
                        lines.append(line)
            lines.append("")
        elif pr.face_passes:
            lines.append(f"; === FACE PASSES ({len(pr.face_passes)} passes) ===")
            lines.append(self._rapid(safe_x, pr.stock.z_start, f"Approach: {'Pilot hole' if is_id else 'Stock OD'}, Z_start"))
            self._x = safe_x
            self._z = pr.stock.z_start

            for i, p in enumerate(pr.face_passes):
                # Position in Z for this pass (feed from safe boundary — cutting into face material)
                face_z = p.moves[0].z if p.moves else pr.stock.z_start
                lines.append(self._feed_line(safe_x, face_z, pr.roughing_params.feed, f"Face pass {i+1}: feed Z to {face_z:.4f}"))
                # Face cut: feed from safe boundary to X_start at constant Z
                for move in p.moves:
                    lines.append(self._emit_move(move, f"Face pass {i+1}: feed to X_start"))
                # Retract X to safe boundary at previous pass Z (safe level)
                retract_z = pr.stock.z_start if i == 0 else pr.face_passes[i-1].moves[0].z
                lines.append(self._rapid(safe_x, retract_z, f"Retract X to {'pilot hole' if is_id else 'stock OD'}, Z={retract_z:.4f} (prev pass)"))
            lines.append("")

        # === ROUGHING PASSES ===
        # Approach and retract of every pass are planned (planners/rough_links.py,
        # owner rule 2026-11-12) and validated by the pipeline; emitted as planned.
        if pr.roughing_passes:
            lines.append(f"; === ROUGHING PASSES ({len(pr.roughing_passes)} passes) ===")
            for i, p in enumerate(pr.roughing_passes):
                if p.retract_moves is None:
                    raise ValueError(f"Rough pass {i+1} is missing its planned retract.")
                for move in p.approach_moves:
                    kind = "feed X to DOC level" if move.move_type == MoveType.FEED else "approach"
                    lines.append(self._emit_move(move, f"Rough pass {i+1}: {kind}"))
                for move in p.moves:
                    lines.append(self._emit_move(move, f"Rough pass {i+1} cut"))
                for move in p.retract_moves:
                    diagonal = abs(move.z - self._z) > 1e-9 and abs(move.x - self._x) > 1e-9
                    lines.append(self._emit_move(
                        move, f"Rough pass {i+1}: {'45 deg pull-off' if diagonal else 'retract X'} "
                              f"to X{move.x:.4f}"))
            lines.append("")

        # === CLEANUP PASS ===
        if pr.cleanup_passes:
            lines.append("; === CLEANUP PASS (semi-finish, roughing boundary contour) ===")
            # Each pass starts where its planned comp contour says (the first one at
            # the pass's x_level / z_start, pipeline/_plan_comp_contours).
            for p in pr.cleanup_passes:
                lines.extend(self._emit_contour_pass(p, "Cleanup move", is_id))

            if pr.cleanup_passes[-1].retract_moves is None:
                raise ValueError(
                    f"The last of {len(pr.cleanup_passes)} cleanup pass(es) has no planned "
                    "retract, so the writer has no safe way out of the cut. This is a "
                    "planner fault, not a settings problem - report it with this program's "
                    "inputs.")
            lines.append(self._line("G40", "Cutter comp off - exit"))
            for retract in pr.cleanup_passes[-1].retract_moves:
                lines.append(self._emit_move(retract, "Diagonal retract after cleanup"))
            if not same_tool and pr.finish_passes:
                # Different tool — retract to park, stop for tool change.
                # Not when nothing follows: a zero-allowance program ends on
                # this pass (issue #14), so a change to the finish tool there
                # would only stop the machine for a tool that never cuts.
                lines.append(self._line("G40", "Cutter comp off for tool change"))
                lines.extend(self._safe_retract_to_park(
                    park_x, park_z, is_id, pr.stock_boundary, "Retract to park for tool change"
                ))
                lines.append(self._line("M5", "Spindle stop for tool change"))
                lines.append(self._line("M0", "Mandatory stop - change tool"))
                lines.append(self._line(f"T{finish_tool.tool_number} M6", f"Load finish tool T{finish_tool.tool_number} - {finish_tool.description}"))
                self.loaded_tool = finish_tool.tool_number
                lines.append(self._line("G43", "Tool length comp on"))
                lines.extend(self._tool_check_lines(finish_tool))
                lines.append(self._line(f"S{pr.roughing_params.spindle_rpm:.0f} M3", "Spindle CW - resume"))
            lines.append("")

        # === FINISH PASS ===
        if pr.finish_passes:
            cuts = sum(not p.is_spring_pass for p in pr.finish_passes)
            springs = sum(p.is_spring_pass for p in pr.finish_passes)
            if cuts != pr.finishing_params.passes or springs != int(pr.finishing_params.spring_pass):
                raise ValueError(
                    f"The planner produced {cuts} finish cut(s) and {springs} spring "
                    f"pass(es), but the block asks for {pr.finishing_params.passes} and "
                    f"{int(pr.finishing_params.spring_pass)}. Refusing to emit a program "
                    "that does not match the finishing settings.")
            previous_cut = None
            cut_number = 0
            for planned in pr.finish_passes:
                if planned.is_spring_pass:
                    continue
                cut_number += 1
                signature = []
                for move in planned.moves:
                    values = [move.x, move.z]
                    if move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
                        values += [move.center_i, move.center_k] if self._arc_format == "ijk" else [abs(move.radius)]
                    signature.append((move.move_type, tuple(format(value * conv, fmt) for value in values)))
                if signature == previous_cut:
                    raise ValueError(
                        f"Finish cutting pass {cut_number} of {cuts} lands on exactly the same "
                        "path as the one before it once rounded to the output's decimal "
                        f"places, so it would cut air. {pr.finishing_params.passes} passes "
                        f"over a {pr.roughing_params.fin_allowance:.4f} allowance leaves "
                        f"only {pr.finishing_params.doc_dia:.4f} per pass: use fewer "
                        "passes, or a larger finish allowance.")
                previous_cut = signature
            # Tool change needed unless the finish tool is already in (a cleanup
            # pass changed to it, or a finish-only program started on it)
            if self.loaded_tool != finish_tool.tool_number:
                lines.append("; === TOOL CHANGE (roughing → finishing) ===")
                lines.append(self._line("G40", "Cutter comp off for tool change"))
                lines.extend(self._safe_retract_to_park(
                    park_x, park_z, is_id, pr.stock_boundary, "Retract to park for tool change"
                ))
                lines.append(self._line("M5", "Spindle stop for tool change"))
                lines.append(self._line("M0", "Mandatory stop - change tool"))
                lines.append(self._line(f"T{finish_tool.tool_number} M6", f"Load finish tool T{finish_tool.tool_number} - {finish_tool.description}"))
                self.loaded_tool = finish_tool.tool_number
                lines.append(self._line("G43", "Tool length comp on"))
                lines.extend(self._tool_check_lines(finish_tool))
                lines.append(self._line(f"S{pr.roughing_params.spindle_rpm:.0f} M3", "Spindle CW - resume"))
                lines.append("")

            lines.append(self._optional_stop("before the finish pass - measure, adjust wear"))
            lines.append("; === FINISH PASS (profile contour) ===")

            facing_only = facing_rect(pr.stock) is not None
            for pass_number, p in enumerate(pr.finish_passes):
                if facing_only:
                    # A facing-only block's finish face pass carries its whole
                    # motion, planned on the nose and programmed as the tip, G40
                    # (pipeline._execute_facing_only, issue #26): every planned
                    # move emitted as validated, each labelled by what it does,
                    # as the face passes above are (audit 1.5).
                    label = ("Spring pass (repeat final face pass)" if p.is_spring_pass
                             else f"Finish face pass {pass_number + 1}")
                    lines.append(f"; {label}")
                    for k, move in enumerate(p.moves):
                        if move.move_type != MoveType.RAPID:
                            what = ("feed down at X end" if abs(move.x - self._x) < 1e-9
                                    else "face cut to X start")
                        elif k == 0:
                            what = "clearance Z over X end"
                        elif abs(move.x - self._x) > 1e-9 and abs(move.z - self._z) > 1e-9:
                            what = "45 deg pull-off"
                        else:
                            what = "clearance Z"
                        line = self._emit_move(move, f"{label}: {what}")
                        if line:
                            lines.append(line)
                    continue
                if pass_number > 0:
                    if not p.approach_moves:
                        raise ValueError(
                            f"Finish pass {pass_number + 1} of {len(pr.finish_passes)} has "
                            "no planned retract/approach link from the pass before it, so "
                            "the writer has no safe path between them. This is a planner "
                            "fault, not a settings problem - report it with this program's "
                            "inputs.")
                    lines.append(self._line("G40", "Cutter comp off - exit"))
                    for link in p.approach_moves:
                        lines.append(self._emit_move(link, "Finish retract/approach"))
                label = "Spring pass (repeat final contour)" if p.is_spring_pass else f"Finish cutting pass {pass_number + 1}"
                lines.append(f"; {label}")
                lines.extend(self._emit_contour_pass(p, f"{label}: move", is_id))
            lines.append("")

        if pr.finish_passes:
            if pr.finish_passes[-1].retract_moves is None:
                raise ValueError(
                    f"The last of {len(pr.finish_passes)} finish/spring pass(es) has no "
                    "planned retract, so the writer has no safe way out of the final cut. "
                    "This is a planner fault, not a settings problem - report it with this "
                    "program's inputs.")
            lines.append(self._line("G40", "Cutter comp off - exit"))
            for retract in pr.finish_passes[-1].retract_moves:
                lines.append(self._emit_move(retract, "Diagonal retract after final finish/spring"))

        # End
        if not program_end:
            # Next block starts from park; this retract is computed from THIS
            # block's last position and material (campaign A1b).
            lines.append("; --- block end: return to park ---")
            lines.append(self._line("G40", "Cutter comp cancel"))
            lines.extend(self._safe_retract_to_park(
                park_x, park_z, is_id, pr.stock_boundary, "Return to park"
            ))
            return "\n".join(lines) + "\n"
        lines.append("; === PROGRAM END ===")
        lines.append(self._line("G40", "Cutter comp cancel"))
        lines.extend(self._safe_retract_to_park(
            park_x, park_z, is_id, pr.stock_boundary, "Return to park"
        ))
        lines.append(self._line("M5", "Spindle stop"))
        lines.append(self._line("M2", "Program end"))
        lines.append("%")   # RS274 closing delimiter

        return "\n".join(lines) + "\n"

    # Tool-table check tolerance on nose DIAMETER (inches).
    _TOOL_CHECK_DIA_TOL = 0.00005

    def _tool_check_lines(self, tool) -> List[str]:
        """Runtime check that LinuxCNC's loaded tool matches this program.

        After T M6 / G43, compares tool number (#5400), nose diameter (#5410)
        and orientation (#5413) with the values the program was generated
        for. On mismatch: show both and PAUSE (M0) — the operator fixes the
        table and restarts, or resumes deliberately. Comp uses LinuxCNC's live
        table at run time, so a TNR edited after generation would otherwise
        silently change the cut.
        """
        self._ocode = getattr(self, "_ocode", 9000) + 1
        o = f"o{self._ocode}"
        dia = 2.0 * tool.nose_radius * self._conv
        q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
        t = tool.tool_number
        tol = self._TOOL_CHECK_DIA_TOL * self._conv
        fmt = ".6f"
        return [
            f"; --- tool check: program generated for T{t} D{dia:{fmt}} Q{q} ---",
            f"{o} if [[#5400 NE {t}] OR [ABS[#5410 - {dia:{fmt}}] GT {tol:{fmt}}] OR [#5413 NE {q}]]",
            f"  (DEBUG, TOOL MISMATCH: program expects T{t} D{dia:.4f} Q{q} - LinuxCNC has T#5400 D#5410 Q#5413. Fix tool table and regenerate, or Resume to continue anyway.)",
            "  M0",
            f"{o} endif",
        ]

    def _emit_contour_pass(self, p, label: str, is_id: bool) -> List[str]:
        """Emit one cleanup/finish contour from its planned comp contour
        (p.comp_contour, planners/comp_contour.py: entry, contour, lead-out).

        What stays here is sequencing from the current position, comp off:
        rise to the clearance Z, rapid to CONTOUR_FEED_IN_DIA short of the
        entry X, feed in (owner 2026-11-11) - unless the planned link already
        fed in to that X. Then comp on, the entry move, the contour, and the
        lead-out. The caller emits G40 before the exit retract.
        """
        plan = p.comp_contour
        if plan is None:
            raise ValueError(f"{label}: contour pass has no planned comp entry "
                             "(pipeline/_plan_comp_contours).")
        out: List[str] = []
        comp_code, feed = plan.comp_code, plan.feed
        px, pz = plan.start
        entry_x, entry_z = plan.entry
        z_clear = plan.z_clear
        # Safe approach: rise, traverse at clearance (comp off).
        if self._z < z_clear - 1e-9:
            out.append(self._rapid(self._x, z_clear, "Contour approach: rise to clearance Z (comp off)"))
        # Final X approach (owner 2026-11-11): rapid to CONTOUR_FEED_IN_DIA short of the
        # entry X on the approach side, then feed the rest - every entry identical. Skipped
        # only when the planned link already fed in to this X (finish pass 2+, spring pass).
        side = -1.0 if is_id else 1.0
        feed_from = entry_x + side * CONTOUR_FEED_IN_DIA
        if is_id:
            feed_from = max(feed_from, 0.0)          # never across the centreline on ID
        already_fed = abs(self._x - entry_x) <= 1e-9 and self._last_x_move == "feed"
        if not already_fed:
            if abs(self._x - feed_from) > 1e-9 or abs(self._z - z_clear) > 1e-9:
                out.append(self._rapid(feed_from, z_clear, "Contour approach: above entry point, feed-in start (comp off)"))
            out.append(self._feed_line(entry_x, z_clear, feed, "Contour approach: feed in to entry X (comp off)"))
        if plan.collinear:
            if abs(self._z - entry_z) > 1e-9:
                out.append(self._rapid(entry_x, entry_z, "Contour approach: down to entry, in line with the first cut (comp off)"))
            out.append(self._line(comp_code, f"Cutter comp on (TNR={plan.nose_radius:.4f})"))
            out.append(self._feed_line(px, pz, feed, "Comp entry move (in air, in line with the first cut)"))
        elif comp_code != "G40":
            out.append(self._line(comp_code, f"Cutter comp on (TNR={plan.nose_radius:.4f})"))
            out.append(self._feed_line(entry_x, pz, feed, "Comp entry move (in air)"))
        else:
            out.append(self._feed_line(entry_x, pz, feed, "Contour approach: feed down (no TNR)"))
        if plan.face_entry:
            out.append(self._feed_line(px, pz, feed, "Comp entry: onto face start"))

        conv, fmt = self._conv, self._fmt
        if plan.edge_sliver > 0.0:
            name = label[:-len(": move")] if label.endswith(": move") else label.replace(" move", "")
            note = (f"{name}: a straight-down entry onto the chamfer at X{px * conv:{fmt}} "
                    f"Z{pz * conv:{fmt}} would leave a predicted {plan.edge_sliver * conv:{fmt}} "
                    f"sliver at the face edge (nose R{plan.nose_radius * conv:{fmt}}); "
                    "entered in line with the chamfer instead.")
            self.notes.append(note)
            out.append(f"; NOTE: {note}")
        for corner in plan.sharpened:
            note = (f"{label}: concave R{corner.radius * conv:{fmt}} at "
                    f"X{corner.corner[0] * conv:{fmt}} Z{corner.corner[1] * conv:{fmt}} is not "
                    f"larger than the tool nose radius ({plan.nose_radius * conv:{fmt}}); cut as a "
                    f"sharp corner - the tool leaves R{plan.nose_radius * conv:{fmt}} there.")
            self.notes.append(note)
            out.append(f"; NOTE: {note}")
        for j, move in enumerate(plan.contour):
            out.append(self._emit_move(move, f"{label} {j+1}"))
        if plan.lead_out is not None:
            out.append(self._feed_line(plan.lead_out[0], plan.lead_out[1], 0.0,
                                       "Comp lead-out (stops nose at contour end; material beyond)"))
        return out

    def _emit_move(self, move: ToolMove, comment: str) -> str:
        """Emit a single G-code line — always includes both X and Z.

        Suppresses zero-length moves (tool already at target position).
        """
        # Skip zero-length moves (approach already positioned the tool here)
        if move.move_type in (MoveType.FEED, MoveType.RAPID):
            if abs(move.x - self._x) < 1e-6 and abs(move.z - self._z) < 1e-6:
                return ""

        if move.move_type == MoveType.RAPID:
            line = self._rapid(move.x, move.z, comment)
        elif move.move_type == MoveType.FEED:
            line = self._feed_line(move.x, move.z, move.feed, comment)
        elif move.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
            line = self._arc(move, comment)
        elif move.move_type == MoveType.DWELL:
            return self._dwell(move.feed, comment)
        else:
            return ""
        self._record_planned(move)
        return line

    def _record(self, move: ToolMove, comment: str) -> None:
        """Note an emitted motion line (self.emitted)."""
        if hasattr(self, "emitted"):
            self.emitted.append(EmittedMove(move, comment, False))

    def _record_planned(self, move: ToolMove) -> None:
        """The motion line just emitted is this planned move (_emit_move)."""
        if getattr(self, "emitted", None):
            self.emitted[-1] = EmittedMove(move, self.emitted[-1].comment, True)

    def _rapid(self, x: float, z: float, comment: str) -> str:
        """Emit G00 — always shows both X and Z."""
        fmt = self._fmt
        conv = self._conv
        line = f"G00 X{x * conv:{fmt}} Z{z * conv:{fmt}}"
        if abs(x - self._x) > 1e-9:
            self._last_x_move = "rapid"
        self._x = x
        self._z = z
        self._record(ToolMove(MoveType.RAPID, x, z), comment)
        return self._line(line, comment)

    def _dwell(self, seconds: float, comment: str) -> str:
        """Emit G04 P[seconds] — dwell (chip-breaking pause in place)."""
        return self._line(f"G04 P{seconds:.3f}", comment)

    def _feed_line(self, x: float, z: float, feed: float, comment: str) -> str:
        """Emit G01 — always shows both X and Z."""
        fmt = self._fmt
        conv = self._conv
        parts = f"G01 X{x * conv:{fmt}} Z{z * conv:{fmt}}"
        if feed > 0 and (self._feed is None or abs(feed - self._feed) > 0.00001):
            parts += f" F{feed * conv:{fmt}}"
            self._feed = feed
        if abs(x - self._x) > 1e-9:
            self._last_x_move = "feed"
        self._x = x
        self._z = z
        self._record(ToolMove(MoveType.FEED, x, z, feed=feed), comment)
        return self._line(parts, comment)

    def _arc(self, move: ToolMove, comment: str) -> str:
        """Emit G02/G03 — always shows both X and Z."""
        fmt = self._fmt
        conv = self._conv
        # Internal arc -> LinuxCNC G-code: see outputs/gcode_dialect.py
        # (direction word swapped, I written as a RADIUS offset).
        from outputs.gcode_dialect import gcode_for_arc, i_word_from_center_i
        g_code = gcode_for_arc(move.move_type)
        parts = f"{g_code} X{move.x * conv:{fmt}} Z{move.z * conv:{fmt}}"
        if (f"{move.x * conv:{fmt}}", f"{move.z * conv:{fmt}}") == \
                (f"{self._x * conv:{fmt}}", f"{self._z * conv:{fmt}}"):
            raise ValueError(
                f"{comment}: an arc from X{self._x * conv:{fmt}} Z{self._z * conv:{fmt}} ends at "
                "its own start at output precision - LinuxCNC would cut a FULL circle there. "
                "Generation stopped; this is an engine fault, please report it.")

        if self._arc_format == "ijk":
            i_word = i_word_from_center_i(move.center_i)
            parts += f" I{i_word * conv:{fmt}} K{move.center_k * conv:{fmt}}"
        else:
            parts += f" R{abs(move.radius) * conv:{fmt}}"

        if move.feed > 0 and (self._feed is None or abs(move.feed - self._feed) > 0.00001):
            parts += f" F{move.feed * conv:{fmt}}"
            self._feed = move.feed

        if abs(move.x - self._x) > 1e-9:
            self._last_x_move = "arc"
        self._x = move.x
        self._z = move.z
        self._record(move, comment)
        return self._line(parts, comment)

    def _safe_retract_to_park(
        self, park_x: float, park_z: float, is_id: bool,
        stock_boundary: list, comment: str = "Return to park",
    ) -> List[str]:
        """Material-aware retract to park position.

        Instead of a single diagonal rapid (which may cut through the part),
        this performs a 3-move sequence:
          1. Retract X to safe clearance (clear of all material between current Z and park Z)
          2. Traverse Z to park Z
          3. Move X to park X

        For OD: safe X = max material diameter in the Z travel range + clearance
        For ID: safe X = min material diameter in the Z travel range - clearance

        Args:
            park_x: Park X position (diameter).
            park_z: Park Z position.
            is_id: True for ID/bore mode, False for OD mode.
            stock_boundary: List of (diameter, Z) coordinate pairs defining the
                material envelope (stock_boundary from PlanResult).
            comment: Comment for the retract sequence.

        Returns:
            List of G-code lines for the safe retract.
        """
        lines = []
        clearance = 0.050  # 0.050" diameter clearance beyond material

        # Compute the Z range the tool will traverse
        current_z = self._z
        z_min = min(current_z, park_z)
        z_max = max(current_z, park_z)

        # Find the maximum (OD) or minimum (ID) material X across the Z travel range
        safe_x = self._compute_safe_retract_x(
            stock_boundary, z_min, z_max, is_id, clearance
        )

        # Step 1: Retract X to safe clearance at current Z
        lines.append(self._rapid(safe_x, current_z, f"{comment} (1/3): retract X clear"))
        # Step 2: Traverse Z to park Z at safe X
        lines.append(self._rapid(safe_x, park_z, f"{comment} (2/3): traverse Z to park"))
        # Step 3: Move X to park position
        lines.append(self._rapid(park_x, park_z, f"{comment} (3/3): X to park"))

        return lines

    def _compute_safe_retract_x(
        self, stock_boundary: list, z_min: float, z_max: float,
        is_id: bool, clearance: float,
    ) -> float:
        """Compute the safe retract X that clears all material in a Z range.

        Walks the stock boundary polygon and finds the extreme X value
        for any segment that overlaps the Z travel range.

        For OD: returns the maximum diameter + clearance (retract outward).
        For ID: returns the minimum diameter - clearance (retract inward toward center).

        Falls back to a conservative default if boundary is empty.
        """
        if not stock_boundary or len(stock_boundary) < 2:
            # No boundary data — fall back to conservative value
            return self._x  # Stay where we are (caller handles park separately)

        if is_id:
            # ID: find the minimum X (smallest bore diameter) in the Z range
            # Start with a large value and find the tightest constraint
            extreme_x = float('inf')
            for i in range(len(stock_boundary) - 1):
                x1, z1 = stock_boundary[i]
                x2, z2 = stock_boundary[i + 1]
                # Check if this edge overlaps the Z travel range
                seg_z_min = min(z1, z2)
                seg_z_max = max(z1, z2)
                if seg_z_max < z_min - TOLERANCE or seg_z_min > z_max + TOLERANCE:
                    continue  # No overlap
                # This segment is in the Z range — track the minimum X
                extreme_x = min(extreme_x, x1, x2)
            # Also check first/last connecting segment (closed polygon)
            if len(stock_boundary) >= 2:
                x1, z1 = stock_boundary[-1]
                x2, z2 = stock_boundary[0]
                seg_z_min = min(z1, z2)
                seg_z_max = max(z1, z2)
                if not (seg_z_max < z_min - TOLERANCE or seg_z_min > z_max + TOLERANCE):
                    extreme_x = min(extreme_x, x1, x2)

            if extreme_x == float('inf'):
                extreme_x = 0.0  # Fallback for ID — retract to centerline
            return max(0.0, extreme_x - clearance)
        else:
            # OD: find the maximum X (largest stock diameter) in the Z range
            extreme_x = 0.0
            found = False
            for i in range(len(stock_boundary) - 1):
                x1, z1 = stock_boundary[i]
                x2, z2 = stock_boundary[i + 1]
                seg_z_min = min(z1, z2)
                seg_z_max = max(z1, z2)
                if seg_z_max < z_min - TOLERANCE or seg_z_min > z_max + TOLERANCE:
                    continue
                extreme_x = max(extreme_x, x1, x2)
                found = True
            # Close the polygon
            if len(stock_boundary) >= 2:
                x1, z1 = stock_boundary[-1]
                x2, z2 = stock_boundary[0]
                seg_z_min = min(z1, z2)
                seg_z_max = max(z1, z2)
                if not (seg_z_max < z_min - TOLERANCE or seg_z_min > z_max + TOLERANCE):
                    extreme_x = max(extreme_x, x1, x2)
                    found = True
            if not found:
                # No stock in the retract's Z range (the tool is already in
                # front of the stock envelope, e.g. an OD facing-only block at
                # its clearance Z): stay at this X, rise straight to park Z,
                # then X to park - the empty-boundary case above. Owner ruling
                # 2026-12-14 (PR #50, option B): retracting to X0 + clearance
                # here sent the tool across the whole face, through the face
                # material the block leaves. ID keeps its path.
                return self._x

            return extreme_x + clearance

    @staticmethod
    def _get_comp_code(direction: ToolDirection, is_id: bool = False) -> str:
        """G41/G42 for a front-tool lathe (G18, X+ away from centreline).

        Cutter comp side is relative to the direction of travel, so it depends
        on which side of the material the tool is on, not only on tool hand:
          RH tool cutting toward the chuck (-Z):
            OD - tool outside the part  -> G42
            ID - tool inside the bore   -> G41
          LH tool (cutting toward the tailstock) reverses travel -> swapped.
        Bench 2026-11-08: the old hand-only rule sent G42 for an ID pass and
        LinuxCNC put the control point 2 x TNR (0.032 radius) outside the
        programmed bore diameter.
        """
        if direction == ToolDirection.NEUTRAL:
            return "G40"
        right_code, left_code = ("G41", "G42") if is_id else ("G42", "G41")
        return right_code if direction == ToolDirection.RIGHT else left_code

    def _optional_stop(self, where: str) -> str:
        """M1: stops only when the Run tab's Optional Stop is on (owner
        2026-11-12, first-article prove-out). Placed where the tool is clear of
        the work: before each block's first cut and before the finish pass."""
        return self._line("M1", f"Optional stop - {where}")

    def _line(self, content: str, comment: str = "") -> str:
        """Format a G-code line with N-number and semicolon comment. A line
        that loads a tool (T M6) or sets / cancels its length offset (G43 /
        G49) is noted in self.emitted: it moves the controlled point."""
        if getattr(self, "emitted", None) is not None:
            words = content.split()
            tool = next((w for w in words if w[:1] == "T" and w[1:].isdigit()), None)
            if tool is not None and "M6" in words:
                self.emitted.append(EmittedMove(None, comment, False, "tool", int(tool[1:])))
            for code in ("G49", "G43"):
                if code in words:
                    self.emitted.append(EmittedMove(None, comment, False, code))
        line = f"N{self._n} {content}"
        if comment:
            line += f"  ; {comment}"
        self._n += 10
        return line

    # ------------------------------------------------------------------
    # Threading block output
    # ------------------------------------------------------------------

    def write_threading_block(
        self, params: ThreadingParams, plan: ThreadPlan, tool: ToolDef,
        unit_mode: str = "inch", clear_x: Optional[float] = None,
    ) -> List[str]:
        """G-code for a threading operation, as planned (ThreadingPlanner.plan_thread).

        Straight threads: one G76 per start from the drive line (= the owner's
        retract X: external max X + .020, internal pilot - .005), Z end is
        where the tool pulls out (E0 L0). Tapers: one G33 per pass - rapid to
        the pass start, G33 to Z end, rapid out to the retract X, rapid back
        along Z. The writer only emits.
        """
        if plan.errors:
            raise ValueError("Threading plan has errors: " + "; ".join(plan.errors))
        conv, fmt = coord_format(unit_mode)

        def n(v):
            return f"{v * conv:{fmt}}"

        lines = []
        is_id = params.is_internal
        side = "Internal" if is_id else "External"
        label = params.designation + (f" {params.thread_class}" if params.thread_class else "")
        lines.append(f"; === THREADING ({label}, {side}) ===")
        lines.append(f"; Pitch: {n(params.pitch)} ({'mm' if unit_mode == 'metric' else 'in'})"
                     + (f", {params.num_starts} starts, lead {n(plan.lead)}" if params.num_starts > 1 else ""))
        lines.append(f"; Major X: {n(params.x_start)} -> {n(params.x_end)}"
                     + (" (taper)" if params.is_taper else ""))
        lines.append(f"; Crest {n(plan.crest[0])}, root {n(plan.root[0])}, depth {n(plan.depth)} per side")
        if is_id:
            lines.append(f"; Pilot: {n(params.pilot_dia)}; retract at pilot - .005")
        else:
            lines.append("; Retract at major + .020")
        lines.append(f"; Passes: {params.num_passes} + {params.spring_passes} spring, "
                     f"entry angle {params.entry_angle:g} deg")
        lines.append(self._optional_stop("before threading"))
        lines.append("")
        lines.append(self._line("G7", "Diameter mode"))
        lines.append(self._line(f"S{params.spindle_rpm:.0f} M3",
                                f"Threading speed {params.spindle_rpm:.0f} RPM"))
        rx = plan.retract_x
        many = len(plan.z_starts) > 1
        if clear_x is not None and plan.z_starts:
            # from park: along the clear line, never straight at the work (A1c)
            lines.extend(self.approach_via_clear_line(
                clear_x, rx, plan.z_starts[0], "Thread approach"))
        if plan.mode == "g76":
            g = plan.g76
            word = (f"G76 P{n(g['P'])} Z{n(g['Z'])} I{n(g['I'])} J{n(g['J'])} K{n(g['K'])} "
                    f"R{g['R']:.1f} Q{g['Q']:.1f} H{g['H']} E{n(0.0)} L0")
            for k, z0 in enumerate(plan.z_starts):
                tag = f", start {k + 1} of {len(plan.z_starts)}" if many else ""
                lines.append(self._rapid(rx, z0, "Approach: drive line at the thread start"
                                         + tag))
                lines.append(self._line(word, f"Thread cycle: {label}{tag}"))
                self._x, self._z = rx, g["Z"]
                lines.append(self._rapid(rx, z0, "Retract along Z"))
        else:
            for k, (z0, passes) in enumerate(zip(plan.z_starts, plan.passes)):
                tag = f" (start {k + 1} of {len(plan.z_starts)})" if many else ""
                for i, tp in enumerate(passes):
                    lines.append(self._rapid(rx, tp.z_start, f"Pass {i + 1}{tag}: to the start"))
                    lines.append(self._rapid(tp.x_start, tp.z_start, None))
                    lines.append(self._line(f"G33 X{n(tp.x_end)} Z{n(tp.z_end)} K{n(plan.lead)}",
                                            "Tapered thread pass" if i == 0 else None))
                    self._x, self._z = tp.x_end, tp.z_end
                    lines.append(self._rapid(rx, tp.z_end, None))
                lines.append(self._rapid(rx, z0, "Retract along Z"))
        lines.append("")
        return lines

    # ------------------------------------------------------------------
    # Grooving block output
    # ------------------------------------------------------------------

    def write_grooving_block(
        self, params: GroovingParams, plunges: GroovePlunges, tool: ToolDef, stock_dia: float,
        park_x: float = 3.0, park_z: float = 3.0, unit_mode: str = "inch",
        clear_x: Optional[float] = None,
    ) -> List[str]:
        """Generate G-code lines for a grooving/parting operation.

        Produces a self-contained section with approach, plunge cycles
        (with optional peck), and retract for each plunge position.

        Args:
            params: Grooving parameters.
            plunges: the groove result from planners.grooving_planner.
                 groove_plunges (blade width, Q point, programmed plunge Z);
                 the writer only emits it.
            tool: Grooving tool definition.
            stock_dia: Stock OD for safe retract.
            park_x: Park X position (diameter).
            park_z: Park Z position.
            unit_mode: "inch" or "metric".

        Returns:
            List of G-code lines (strings).
        """
        conv, fmt = coord_format(unit_mode)

        lines = []
        is_id = params.is_internal

        # Safe X: the program's clear line when given (outside the largest stock
        # OD / inside the smallest pilot, campaign A1c); legacy estimate otherwise.
        if clear_x is not None:
            safe_x = clear_x
        elif is_id:
            safe_x = max(0.0, params.start_diameter - 0.100)
        else:
            safe_x = stock_dia + 0.050

        # Section header
        groove_width = params.groove_width
        op_type = "PARTING" if params.groove_type == "parting" else "GROOVING"
        mode_str = "ID" if is_id else "OD"
        lines.append(f"; === {op_type} ({mode_str}, Z={params.z_start:{fmt}} to Z={params.z_end:{fmt}}) ===")
        lines.append(f"; Width: {groove_width * conv:{fmt}}, Depth: {params.groove_depth * conv:{fmt}}")
        lines.append(f"; Blade: {plunges.blade_width * conv:{fmt}}")
        from models.tool import groove_point, groove_touch_off
        q = plunges.orientation
        lines.append(f"; Programmed point: T{tool.tool_number} Q{q} {groove_point(q)} "
                     f"of the blade - {groove_touch_off(q)}")
        lines.append("; (since 2026-12-09 the point the Q names is programmed; before, "
                     "every Q was programmed on the blade's +Z edge)")
        lines.append(f"; Start Dia: {params.start_diameter * conv:{fmt}}, Bottom Dia: {params.bottom_diameter * conv:{fmt}}")
        if params.peck_enabled:
            lines.append(f"; Peck: {params.peck_depth * conv:{fmt}} depth, {params.peck_retract * conv:{fmt}} retract")
        lines.append(self._optional_stop(f"before {op_type.lower()}"))
        lines.append("")

        lines.append(self._line("G7", "Diameter mode"))

        # Spindle
        lines.append(self._line(f"S{params.spindle_rpm:.0f} M3", f"Grooving speed {params.spindle_rpm:.0f} RPM"))

        positions = list(plunges.positions)
        if clear_x is not None and positions:
            lines.extend(self.approach_via_clear_line(
                safe_x, safe_x, positions[0], "Groove approach"))

        # Clearance above start surface
        clearance = 0.010
        if is_id:
            approach_x = params.start_diameter - clearance
        else:
            approach_x = params.start_diameter + clearance

        bottom_dia = params.bottom_diameter

        for plunge_idx, z_pos in enumerate(positions):
            lines.append(f"; --- Plunge {plunge_idx + 1}/{len(positions)} at Z={z_pos * conv:{fmt}} ---")

            # Rapid to safe X at plunge Z
            lines.append(self._rapid(safe_x, z_pos, f"Position at groove Z={z_pos:{fmt}}"))
            # Rapid to just above surface
            lines.append(self._rapid(approach_x, z_pos, "Rapid to surface + clearance"))

            if not params.peck_enabled:
                # Single plunge to depth
                lines.append(self._feed_line(
                    bottom_dia, z_pos, params.feed,
                    f"Plunge to depth (Dia {bottom_dia:{fmt}})"
                ))
                # Optional dwell at bottom for surface finish
                lines.append(self._dwell(0.5, "Dwell at groove bottom"))
            else:
                # Peck cycle
                peck_depth = params.peck_depth
                peck_retract = params.peck_retract
                x_current = params.start_diameter
                peck_num = 0

                if is_id:
                    # ID: increasing diameter
                    while x_current < bottom_dia - TOLERANCE:
                        peck_num += 1
                        x_target = min(x_current + peck_depth, bottom_dia)
                        lines.append(self._feed_line(
                            x_target, z_pos, params.feed,
                            f"Peck {peck_num}: plunge to {x_target:{fmt}}"
                        ))
                        x_current = x_target
                        if x_current < bottom_dia - TOLERANCE:
                            retract_x = x_current - peck_retract
                            lines.append(self._rapid(
                                retract_x, z_pos,
                                f"Peck retract {peck_retract:{fmt}}"
                            ))
                            # Rapid back to previous depth
                            lines.append(self._rapid(x_current, z_pos, "Return to prev depth"))
                else:
                    # OD: decreasing diameter
                    while x_current > bottom_dia + TOLERANCE:
                        peck_num += 1
                        x_target = max(x_current - peck_depth, bottom_dia)
                        lines.append(self._feed_line(
                            x_target, z_pos, params.feed,
                            f"Peck {peck_num}: plunge to {x_target:{fmt}}"
                        ))
                        x_current = x_target
                        if x_current > bottom_dia + TOLERANCE:
                            retract_x = x_current + peck_retract
                            lines.append(self._rapid(
                                retract_x, z_pos,
                                f"Peck retract {peck_retract:{fmt}}"
                            ))
                            # Rapid back to previous depth
                            lines.append(self._rapid(x_current, z_pos, "Return to prev depth"))

                # Dwell at final depth
                lines.append(self._dwell(0.3, "Dwell at groove bottom"))

            # Retract from groove
            lines.append(self._rapid(safe_x, z_pos, "Retract from groove"))
            lines.append("")

        return lines

    # ------------------------------------------------------------------
    # Drilling block output
    # ------------------------------------------------------------------

    def write_drilling_block(
        self, params: DrillingParams, moves: List[ToolMove], tool: ToolDef,
        unit_mode: str = "inch",
    ) -> List[str]:
        """G-code for an on-center axial drilling operation (canned-cycle motion).

        ``moves`` is the cycle from DrillingPlanner.plan(...) (the writer only
        emits): the rapid along the centreline to Z start, the pecks, the
        return to Z start. Before it, from wherever the tool is (park in a
        program), one rapid to X0 at the current Z. Explicit G0 / G1 / G4 -
        never a G8x canned cycle, which in G18 would drill along Y.

        Feed is per revolution (G95): the live HAL wires the spindle encoder to
        LinuxCNC (industry-cam.hal: encoder.04.velocity => spindle.0.speed-in).
        S is the drill RPM: the spindle is manual, S only sets the at-speed
        window (near-spindle) that holds the first feed move.
        """
        if unit_mode not in ("inch", "metric"):
            raise ValueError(
                f"Invalid unit_mode '{unit_mode}'. Must be 'inch' or 'metric'."
            )
        # Match write(): the move helpers below format with self._conv / self._fmt.
        self._metric = unit_mode == "metric"
        self._conv, self._fmt = coord_format(unit_mode)
        conv, fmt = self._conv, self._fmt
        unit = "mm" if self._metric else "in"

        style = {"none": "no peck (G81)", "full_retract": "full retract (G83)",
                 "chip_break": "chip break (G73)"}[params.peck_style]
        lines: List[str] = []
        lines.append(f"; === DRILLING (T{tool.tool_number}, on center X0) ===")
        lines.append(f"; Z start (R plane) {params.z_start * conv:{fmt}}, "
                     f"Z end (tip) {params.z_end * conv:{fmt}}")
        peck = f"; Peck: {style}"
        if params.peck_style != "none":
            peck += f", peck {params.peck_amount * conv:{fmt}}"
        if params.peck_style == "chip_break":
            peck += f", retract {params.retract_amount * conv:{fmt}}"
        lines.append(peck + (f", dwell {params.dwell:g} s" if params.dwell > 0 else ""))
        lines.append(f"; Feed {params.feed * conv:{fmt}} {unit}/rev (G95: the spindle encoder "
                     f"feeds spindle.0.speed-in); S{params.spindle_rpm:.0f} sets the at-speed "
                     f"window only (manual spindle)")
        lines.append(self._optional_stop("before drilling"))
        lines.append("")

        lines.append(self._line("G7 G95", "Diameter mode, feed per revolution"))
        self._feed = None        # G95 zeroes LinuxCNC's feed rate: the first G1 restates F
        lines.append(self._line(f"S{params.spindle_rpm:.0f} M3",
                                f"Drill speed {params.spindle_rpm:.0f} RPM"))
        if abs(self._x) > 1e-9:
            lines.append(self._rapid(0.0, self._z, "Rapid X to the centreline"))

        n_feed = 0
        for i, m in enumerate(moves):
            at_start = abs(m.z - params.z_start) < 1e-9
            if m.move_type == MoveType.DWELL:
                comment = f"Dwell {m.feed:g} s at the bottom"
            elif m.move_type == MoveType.FEED:
                n_feed += 1
                comment = ("Feed to Z end" if params.peck_style == "none"
                           else f"Peck {n_feed}: feed to Z{m.z * conv:{fmt}}")
            elif i == 0:
                comment = "Rapid along the centreline to Z start (R plane)"
            elif i == len(moves) - 1:
                comment = "Return to Z start"
            elif at_start:
                comment = "Retract to Z start"
            elif params.peck_style == "full_retract":
                comment = "Rapid back to just above the last depth"
            else:
                comment = "Chip break: back off"
            line = self._emit_move(m, comment)
            if line:
                lines.append(line)

        lines.append("")
        return lines

    # ------------------------------------------------------------------
    # Tool change sequence (reusable between blocks)
    # ------------------------------------------------------------------

    def write_tool_change(
        self, new_tool: ToolDef, rpm: float,
        park_x: float = 3.0, park_z: float = 3.0,
        engage_comp: bool = False,
        is_id: bool = False,
        stock_boundary: list = None,
    ) -> List[str]:
        """Generate G-code for a tool change between blocks.

        Sequence: G40 → safe retract to park → M5 → M0 → Tn M6 → G43 → S M3 → [comp]

        Args:
            new_tool: Tool to load.
            rpm: Spindle speed for the new operation.
            park_x: Park X (diameter).
            park_z: Park Z.
            engage_comp: Whether to engage cutter comp after tool change.
            is_id: True for ID/bore mode (affects retract direction).
            stock_boundary: Material boundary polygon for safe retract.
                If None, falls back to direct rapid (legacy behavior).

        Returns:
            List of G-code lines.
        """
        lines = []
        lines.append("; === TOOL CHANGE ===")
        lines.append(self._line("G7", "Diameter mode"))
        lines.append(self._line("G40", "Cutter comp off"))
        if stock_boundary:
            lines.extend(self._safe_retract_to_park(
                park_x, park_z, is_id, stock_boundary, "Retract to park"
            ))
        else:
            lines.append(self._rapid(park_x, park_z, "Retract to park"))
        lines.append(self._line("M5", "Spindle stop"))
        lines.append(self._line("M0", "Mandatory stop - change tool"))
        lines.append(self._line(
            f"T{new_tool.tool_number} M6",
            f"Load T{new_tool.tool_number} - {new_tool.description}"
        ))
        self.loaded_tool = new_tool.tool_number
        lines.append(self._line("G43", "Tool length comp on"))
        lines.extend(self._tool_check_lines(new_tool))
        lines.append(self._line(f"S{rpm:.0f} M3", f"Spindle CW at {rpm:.0f} RPM"))

        if engage_comp:
            has_tnr = new_tool.nose_radius > 0.0001
            comp_code = self._get_comp_code(new_tool.direction, is_id) if has_tnr else "G40"
            if has_tnr and comp_code != "G40":
                lines.append(self._line(f"{comp_code}", f"Cutter comp on (TNR={new_tool.nose_radius:.4f})"))
            else:
                lines.append(self._line("G40", "Cutter comp off (no TNR)"))

        lines.append("")
        return lines

    # ------------------------------------------------------------------
    # Multi-block program framing (debug campaign Phase 1)
    # ------------------------------------------------------------------

    def write_program_start(self, tool: ToolDef, rpm: float, park_x: float = 3.0,
                            park_z: float = 3.0, unit_mode: str = "inch") -> List[str]:
        """Preamble for a program whose FIRST block is not a profile (thread,
        groove): %, safety line, spindle, park, T M6 / G43 / tool check.
        A profile block writes its own (``write(program_start=True)``)."""
        if unit_mode not in ("inch", "metric"):
            raise ValueError(f"Invalid unit_mode '{unit_mode}'.")
        self._x, self._z = 0.0, 0.0
        self._n, self._ocode = 10, 9000
        self._feed, self._last_x_move = None, None
        self.notes = []
        self._metric = unit_mode == "metric"
        self._conv, self._fmt = coord_format(unit_mode)
        unit_code = "G21" if self._metric else "G20"
        from outputs.engine_version import header_line
        lines = ["%", "", "; Industry CAM Engine - Generated Program", header_line(),
                 f"; Units: {'metric (mm)' if self._metric else 'inch'}", ""]
        lines.append(self._line(f"{unit_code} G7 G18 G40 G49 G80",
                                "Safety line - diameter mode, ZX plane, comp off"))
        lines.append(self._line("G90 G95", "Absolute positioning, feed per revolution"))
        lines.append(self._line(f"S{rpm:.0f} M3", "Spindle CW - enables encoder for feed/rev"))
        lines.append(self._rapid(park_x, park_z, "Move to park position"))
        lines.append(self._line(f"T{tool.tool_number} M6",
                                f"Load tool T{tool.tool_number} - {tool.description}"))
        lines.append(self._line("G43", "Tool length comp on"))
        lines.extend(self._tool_check_lines(tool))
        self.loaded_tool = tool.tool_number
        lines.append("")
        return lines

    def write_program_end(self, park_x: float, park_z: float, clear_x: float) -> List[str]:
        """End for a program whose LAST block is not a profile: comp off,
        leave along the clear line to park, M5, M2, closing %."""
        lines = ["; === PROGRAM END ==="]
        lines.append(self._line("G40", "Cutter comp cancel"))
        lines.extend(self.depart_via_clear_line(clear_x, park_x, park_z, "Return to park"))
        lines.append(self._line("M5", "Spindle stop"))
        lines.append(self._line("M2", "Program end"))
        lines.append("%")
        return lines

    def approach_via_clear_line(self, clear_x: float, x: float, z: float,
                                comment: str = "Approach") -> List[str]:
        """Reach (x, z) from park without a diagonal through the work:
        X to the clear line at the current (park) Z, along the clear line to
        z, then X to x. The clear line is outside the stock OD (OD work) or
        inside the pilot hole (ID work); park Z is in front of the face."""
        return [
            self._rapid(clear_x, self._z, f"{comment} (1/3): X to the clear line"),
            self._rapid(clear_x, z, f"{comment} (2/3): along the clear line"),
            self._rapid(x, z, f"{comment} (3/3): to the start"),
        ]

    def depart_via_clear_line(self, clear_x: float, park_x: float, park_z: float,
                              comment: str = "Return to park") -> List[str]:
        """Mirror of approach_via_clear_line: X to the clear line at the
        current Z (skipped when already on it - no zero-length G0), along it
        to park Z, then X to park."""
        lines = []
        if abs(self._x - clear_x) > 1e-9:
            lines.append(self._rapid(clear_x, self._z, f"{comment} (1/3): X to the clear line"))
        lines.append(self._rapid(clear_x, park_z, f"{comment} (2/3): along the clear line to park Z"))
        lines.append(self._rapid(park_x, park_z, f"{comment} (3/3): X to park"))
        return lines
