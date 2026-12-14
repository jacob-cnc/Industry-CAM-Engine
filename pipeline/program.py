"""The final multi-block program, outside the Program tab (audit 2026-12-10, 3.1 step 1).

`generate_program(blocks, ...)` builds the program the Generate button builds:
every enabled and visible block in order, written by ONE G-code writer (unique
N/O numbers, % and M2 only at the file's ends, every block but the last ends at
park, tool changes follow the tool actually loaded), the reference-tool header,
and then the whole-program gouge / rapid check (`check_program`) on the G-code
as LinuxCNC runs it. The result says whether the program may be handed on to
Edit / Run (`ProgramResult.ready`): only when no block was refused and the
check found nothing.

It takes the blocks as the Program tab holds them. The tab turns a saved file
into blocks through its fields (`ProgramTab._load_program_data` and the shown
block's field round trip, `ProgramTab.program_inputs`); that stays in the tab.

`gui/program_tab.py` keeps the Qt work: the status line, the dialogs, the
graph and sections shading, and the hand-off to Edit / Run.
"""

import logging
import traceback
from dataclasses import dataclass, field
from typing import Optional

from models.params import final_contour_tool
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute as pipeline_execute

logger = logging.getLogger(__name__)


def _facing_params(facing, stock: dict):
    """FacingParams from a block's saved "facing" settings, or None for a block
    saved before issue #26 (build_from_fields then reads its X Start / Z Start
    as they were meant: models.stock.legacy_facing)."""
    if not isinstance(facing, dict):
        return None
    from models.params import FacingParams, FaceFeed
    return FacingParams(
        face_roughing=bool(facing.get("face_roughing", True)),
        finish_with_facing=bool(facing.get("finish_with_facing", True)),
        stock_face_z=float(facing.get("stock_face_z", 0.1)),
        face_limit_x=float(facing.get("face_limit_x", 0.0)),
        approach_x=float(stock.get("x_start", 0.0)),
        approach_z=float(stock.get("z_start", 0.1)),
        feed_direction=FaceFeed.Z if facing.get("feed_direction") == "z" else FaceFeed.X,
        profile=bool(facing.get("profile", True)),
        rect_x_start=float(facing.get("rect_x_start", 1.0)),
        rect_x_end=float(facing.get("rect_x_end", 0.0)),
        rect_z_start=float(facing.get("rect_z_start", 0.05)),
        rect_z_end=float(facing.get("rect_z_end", 0.0)),
    )


@dataclass
class ProgramResult:
    """What one Generate produced. No Qt in it."""
    blocks: list = field(default_factory=list)  # the blocks generated (enabled + visible), in order
    gcode: str = ""                  # the whole program, shown even when not handed on
    first_plan_result: object = None
    section_inputs: list = field(default_factory=list)  # (standalone gcode, plan_result, uncut outlines) per profile block
    tools: dict = field(default_factory=dict)  # every tool the program loads (whole-program check)
    ops: list = field(default_factory=list)    # (internal, dia, lowest Z) of thread/groove blocks
    notes: list = field(default_factory=list)  # Generate notes: the program runs, read these
    thread_errors: list = field(default_factory=list)  # threading blocks that could not be checked / planned
    errors: list = field(default_factory=list)  # the whole-program check's findings (with thread_errors)
    uncut_outlines: list = field(default_factory=list)
    rings: Optional[dict] = None     # shaded cut sections, when the check ran to the end
    machine_config: object = None    # the INI / tool table this Generate used (None: not needed)
    # No program at all:
    refusal: str = ""                # why, as the status line says it
    refusal_validations: list = field(default_factory=list)  # a blocked profile block's validations
    stage: str = ""                  # where Generate stopped (the error dialog's stage)
    exception: Optional[BaseException] = None  # an error Generate raised
    traceback: str = ""

    @property
    def ready(self) -> bool:
        """The Edit / Run decision: a program, no block refused, no check finding."""
        return bool(self.gcode) and not self.refusal and self.exception is None and not self.errors


def block_is_internal(block) -> bool:
    if block.block_type in ("grooving_id", "threading_id", "id_profile"):
        return True
    return bool((block.params_data or {}).get("is_internal", False))


def program_envelope(blocks) -> dict:
    """Clear lines and park for thread/groove approaches and departures.

    od_clear_x: outside the largest stock OD (and any groove/thread
    diameter) + .050; id_clear_x: inside the smallest pilot hole / ID
    groove or thread diameter - .050. Park from the first profile block.
    """
    clearance = 0.050
    ods, ids, park = [], [], None
    for b in blocks:
        d = b.params_data or {}
        if b.is_profile:
            st = d.get("stock", {})
            if st.get("diameter"):
                ods.append(float(st["diameter"]))
            if st.get("pilot_hole_dia"):
                ids.append(float(st["pilot_hole_dia"]))
            if park is None:
                park = (float(st.get("x_park", 3.0)), float(st.get("z_park", 3.0)))
        elif b.is_grooving:
            sd = d.get("start_diameter")
            if sd:
                (ids if block_is_internal(b) else ods).append(float(sd))
        elif b.is_threading:
            for key in ("major_diameter", "pilot_dia", "minor_diameter"):
                v = d.get(key)
                if v:
                    (ids if block_is_internal(b) else ods).append(float(v))
    park = park or (3.0, 3.0)
    return {
        "od_clear_x": (max(ods) if ods else 1.0) + clearance,
        "id_clear_x": max(0.0, (min(ids) if ids else 0.0) - clearance),
        "park_x": park[0], "park_z": park[1],
    }


class ProgramBuilder:
    """One Generate's blocks, written into the program's one writer. Each
    `*_block` method is the Program tab's per-block Generate code; the notes,
    errors, tools and operations it finds go into `result`."""

    def __init__(self, tool_resolver=None, active_tool=None, stock_back_z: float = -1.0,
                 unit_mode: str = "inch", machine_config=None):
        self.tool_resolver = tool_resolver      # Callable[[int], Optional[ToolDef]]: the tool table
        self.active_tool = active_tool          # the Tools tab's tool, without a tool table
        self.stock_back_z = stock_back_z        # the Stock Back Face field (all profile blocks)
        self.unit_mode = unit_mode
        self.result = ProgramResult(machine_config=machine_config)

    def machine_config(self):
        """The INI / tool table this Generate trusts (hal/machine_config),
        resolved once per Generate."""
        if self.result.machine_config is None:
            from hal.machine_config import active_machine_config
            self.result.machine_config = active_machine_config()
        return self.result.machine_config

    def profile_block(self, block, writer, first=True, last=True):
        """Generate a profile block through the full pipeline.

        Returns (program_text, plan_result, standalone_text) or (None, None, None)
        when the block is refused (result.refusal says why). program_text is
        written by the program's shared ``writer`` (first/last decide the % /
        preamble / M2 framing); standalone_text is the block as a complete
        program of its own, for the per-block checks.
        """
        r = self.result
        data = block.params_data
        facing_only = bool(data) and isinstance(data.get("facing"), dict) \
            and not data["facing"].get("profile", True)
        if not data or (not data.get("segments") and not facing_only):
            r.refusal = f"Error: Block '{block.display_label}' has no segments"
            return None, None, None

        stock = data.get("stock", {})
        roughing = data.get("roughing", {})
        finishing = data.get("finishing", {})
        segments = data.get("segments", [])
        corner_breaks = data.get("corner_breaks", [])

        # Resolve tool
        tool_num = roughing.get("tool_number", block.tool_number)
        tool_def = None
        if self.tool_resolver:
            # The tool table is authoritative: never substitute another tool or
            # a built-in default (TNR would silently differ from the machine).
            tool_def = self.require_tool(tool_num, block, "roughing")
        if tool_def is None:
            tool_def = self.active_tool
        if tool_def is None:
            tool_def = ToolDef(
                tool_number=tool_num,
                nose_radius=0.016, tip_angle=80.0, edge_length=0.375,
                orientation=ToolOrientation.OD_FRONT_RIGHT,
                direction=ToolDirection.RIGHT,
                tool_type=ToolType.TURNING,
                description=f"T{tool_num}",
            )

        # Determine mode from block type
        mode = "id" if block.block_type == "id_profile" else "od"

        # Finish allowance 0 (owner ruling 2026-12-09, issue #31): the final
        # contour is cut with the ROUGHING tool at the roughing feed and speed.
        # The finish panel's tool, feed and speed are not used, so they are not
        # resolved, checked or required here: a stale or unsuitable finish tool
        # saved in the block must not stop Generate (PR #32 review).
        zero_allowance = float(roughing.get("fin_allowance", 0.010)) == 0.0

        profile, stock_def, roughing_params, finishing_params = build_from_fields(
            segments=segments,
            stock_dia=stock.get("diameter", 1.0),
            x_start=stock.get("x_start", 0.0),
            z_start=stock.get("z_start", 0.1),
            z_end=stock.get("z_end", -1.0),
            stock_back_z=self.stock_back_z,
            mode=mode,
            pilot_hole_dia=stock.get("pilot_hole_dia", 0.0),
            doc_dia=roughing.get("doc_dia", 0.030),
            feed=roughing.get("feed", 0.005),
            strategy=roughing.get("strategy", "staircase"),
            fin_allowance=roughing.get("fin_allowance", 0.010),
            peck_enabled=roughing.get("peck_enabled", False),
            peck_length=roughing.get("peck_length", None),
            spindle_rpm=roughing.get("spindle_rpm", 1200.0),
            finish_passes=finishing.get("passes", 1),
            finish_feed=(roughing.get("feed", 0.005) if zero_allowance
                         else finishing.get("feed", 0.003)),
            finish_spring_pass=bool(finishing.get("spring_pass", False)),
            tool_def=tool_def,
            x_park=stock.get("x_park", 3.0),
            z_park=stock.get("z_park", 3.0),
            corner_breaks=corner_breaks,
            facing=_facing_params(data.get("facing"), stock),
        )

        # Resolve finish tool
        finish_tool_def = None
        finish_tool_num = finishing.get("tool_number", tool_num)
        ignored_finish_tool = (finish_tool_num if zero_allowance
                               and finish_tool_num != tool_def.tool_number else None)
        # The same rule as the preview (ProgramTab._final_contour_nose_radius).
        contour_tool_num = final_contour_tool(
            float(roughing.get("fin_allowance", 0.010)), tool_def.tool_number, finish_tool_num)
        # A facing-only block cuts with its one tool (issue #26 rev 3).
        if contour_tool_num != tool_def.tool_number and not facing_only:
            if self.tool_resolver:
                finish_tool_def = self.require_tool(finish_tool_num, block, "finishing")
            if finish_tool_def is None:
                finish_tool_def = ToolDef(
                    tool_number=finish_tool_num,
                    nose_radius=0.008, tip_angle=35.0, edge_length=0.375,
                    orientation=ToolOrientation.OD_FRONT_RIGHT,
                    direction=ToolDirection.RIGHT,
                    tool_type=ToolType.TURNING,
                    description=f"Finish T{finish_tool_num}",
                )

        # The tool policy (audit 1.3): the pipeline refuses the same tools, but
        # Generate stops here first, with the refusal as its error.
        from models.profile import MachiningMode
        from models.tool_policy import check_profile_tool
        for role, td in (("roughing", tool_def), ("finishing", finish_tool_def)):
            if td is not None:
                check_profile_tool(td, MachiningMode(mode), block.display_label,
                                   role).raise_if_refused()

        # machine: the config the gouge / rapid gate runs with this Generate,
        # so a facing-only block judges the same tool offsets (PR #50 review)
        pipeline_result = pipeline_execute(
            profile=profile, stock=stock_def, tool=tool_def,
            roughing_params=roughing_params, finishing_params=finishing_params,
            finish_tool=finish_tool_def, block_label=block.display_label,
            machine=self.machine_config(),
        )

        if pipeline_result.status not in (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS):
            errors = [v for v in pipeline_result.validations if v.severity.value == "error"]
            first_msg = errors[0].message if errors else "Pipeline blocked"
            r.refusal = f"Error in '{block.display_label}': {first_msg}"
            r.refusal_validations = pipeline_result.validations
            r.stage = f"pipeline ({block.display_label})"
            return None, None, None

        plan_result = pipeline_result.plan_result
        # Allowance 0: one Generate note naming what of the finish panel is not
        # used (the pipeline's note), plus a saved finish tool if there is one.
        if zero_allowance:
            note = next((v.message for v in pipeline_result.validations
                         if v.severity.value == "warning"
                         and v.message.startswith("Finish allowance 0")), None)
            if note is not None:
                if ignored_finish_tool is not None:
                    note += (f" The finish tool saved in this block (T{ignored_finish_tool}) "
                             f"is ignored; T{tool_def.tool_number} cuts the final contour.")
                r.notes.append(f"{block.display_label}: {note}")
        # Material the tool can't reach is left uncut (geometry/tool_reach.py):
        # tell the operator where, why and which insert would reach it.
        for v in pipeline_result.validations:
            if v.category == "tool_reach" and v.severity.value == "warning":
                r.notes.append(f"{block.display_label}: {v.message}")
                if v.outline:
                    r.uncut_outlines.append(v.outline)
        block_writer = GCodeWriter()
        standalone = block_writer.write(plan_result, unit_mode=self.unit_mode)
        for note in block_writer.notes:
            logger.warning("Generate note (%s): %s", block.display_label, note)
            r.notes.append(f"{block.display_label}: {note}")
        gcode_text = writer.write(plan_result, unit_mode=self.unit_mode,
                                  program_start=first, program_end=last)
        return gcode_text, plan_result, standalone

    def threading_block(self, block, writer, clear_x=None, first=False, marker="", env=None):
        """G-code lines for a threading block (field-driven, owner plan 2026-11-12).

        Plan errors (Z speed, pilot, taper, ...) go to the Generate checks and
        stop the hand-off to Edit / Run; warnings become Generate notes."""
        from models import thread_data
        from planners.threading_planner import ThreadingPlanner
        from validation.cycle_time import _limits

        r = self.result
        data = block.params_data
        if not data:
            return ["; === THREADING BLOCK (no parameters set) ==="]
        internal = block.block_type == "threading_id"
        fields, notes = thread_data.from_saved(data, internal)
        for note in notes:
            r.notes.append(f"{block.display_label}: {note}")
        params = thread_data.params_from_fields(fields, internal)
        block.tool_number = params.tool_number          # the panel's Tool field
        tool_def = self.resolve_tool_for_block(block)
        from models.tool_policy import check_thread_tool
        check_thread_tool(tool_def, block.display_label, internal).raise_if_refused()
        if internal:
            # the bore the insert works in: out to the thread's root (audit 1.2,
            # the edge-angle envelope for a tool of unknown size)
            self.refuse_below_pilot(block, "ID thread", min(params.start_z, params.end_z),
                                    thread_tool=tool_def,
                                    bore_dia=max(params.x_start, params.x_end)
                                    + max(0.0, params.root_offset))
        # Z speed / acceleration limits from the INI LinuxCNC runs (audit 1.4):
        # online the active INI or nothing (fail closed), offline the repo's.
        cfg = self.machine_config()
        not_generated = [f"; === THREADING ({params.designation}) NOT GENERATED - see the checks ==="]
        if not cfg.usable:
            r.thread_errors.append(
                f"{block.display_label}: the threading speed can't be checked - {cfg.note()}")
            return not_generated
        try:
            lim = _limits(cfg.ini_path)
        except OSError as exc:
            r.thread_errors.append(
                f"{block.display_label}: can't read the Z limits from {cfg.ini_path} ({exc}) - "
                f"the threading speed can't be checked")
            return not_generated
        vz, az = lim.vz, lim.az
        if not (vz < 1e9 and az < 1e9):          # _limits' default: no limit in the INI
            r.thread_errors.append(
                f"{block.display_label}: {cfg.ini_path} gives no Z speed / acceleration limit "
                f"([AXIS_Z] or [TRAJ]) - the threading speed can't be checked")
            return not_generated
        plan = ThreadingPlanner().plan_thread(params, vz, az, tool=tool_def,
                                              block_label=block.display_label)
        for w in plan.warnings:
            r.notes.append(f"{block.display_label}: {w}")
        if plan.errors:
            r.thread_errors.extend(f"{block.display_label}: {e}" for e in plan.errors)
            return [f"; === THREADING ({params.designation}) NOT GENERATED - see the checks ==="]

        r.tools[tool_def.tool_number] = tool_def
        r.ops.append((internal, params.pilot_dia if internal else
                      max(params.x_start, params.x_end),
                      min(params.start_z, params.end_z)))
        lines = self.block_entry(writer, tool_def, params.spindle_rpm, first, marker, env)
        lines.extend(writer.write_threading_block(
            params, plan, tool_def, unit_mode=self.unit_mode, clear_x=clear_x))
        return lines

    def block_entry(self, writer, tool_def, rpm, first, marker, env):
        """Program start (first block) or tool change (only when the loaded tool
        differs), then the block marker. The tool is already at park."""
        env = env or {"park_x": 3.0, "park_z": 3.0}
        lines = []
        if first:
            lines.extend(writer.write_program_start(
                tool_def, rpm, env["park_x"], env["park_z"], unit_mode=self.unit_mode))
        if marker:
            lines.append(marker)
        if not first and writer.loaded_tool != tool_def.tool_number:
            lines.extend(writer.write_tool_change(
                tool_def, rpm, park_x=env["park_x"], park_z=env["park_z"]))
        return lines

    def grooving_block(self, block, writer, clear_x=None, first=False, marker="", env=None):
        """Generate G-code lines for a grooving/parting block."""
        from models.program import GroovingParams

        r = self.result
        data = block.params_data
        if not data:
            return ["; === GROOVING BLOCK (no parameters set) ==="]

        # the panel's Tool field is the block's tool (campaign A2b)
        if data.get("tool_number"):
            block.tool_number = int(data["tool_number"])
        tool_def = self.resolve_tool_for_block(block)
        internal = block.block_type == "grooving_id"
        from models.tool_policy import check_groove_tool
        groove_width = abs(float(data.get("z_start", -0.5)) - float(data.get("z_end", -0.625)))
        check_groove_tool(tool_def, block.display_label, internal,
                          groove_width).raise_if_refused()
        params = GroovingParams(
            groove_type=data.get("groove_type", "single"),
            is_internal=block.block_type == "grooving_id",
            z_start=data.get("z_start", -0.5),
            z_end=data.get("z_end", -0.625),
            groove_depth=data.get("groove_depth", 0.100),
            start_diameter=data.get("start_diameter", 1.0),
            peck_enabled=data.get("peck_enabled", True),
            peck_depth=data.get("peck_depth", 0.030),
            peck_retract=data.get("peck_retract", 0.010),
            feed=data.get("feed", 0.002),
            spindle_rpm=data.get("spindle_rpm", 800),
            tool_number=block.tool_number,
            # F18: always the tool table's blade (check_groove_tool refused
            # a non-grooving tool, a missing width and a too-narrow groove)
            blade_width=tool_def.blade_width,
        )
        # ONE groove result (audit 1.1): the tool table's blade width, the
        # point the Q names, the programmed plunge Z and the blade's physical
        # Z interval at each plunge. The writer emits it and the pilot-depth
        # check measures it; neither recomputes it.
        from planners.grooving_planner import groove_plunges
        from models.tool import groove_point, groove_touch_off
        plunges = groove_plunges(params, tool_def, block.display_label)
        if internal:
            self.refuse_below_pilot(block, "ID groove", groove=plunges)
        r.tools[tool_def.tool_number] = tool_def
        r.ops.append((params.is_internal, float(params.start_diameter),
                      min(float(params.z_start), float(params.z_end))))
        lines = self.block_entry(writer, tool_def, data.get("spindle_rpm", 800),
                                 first, marker, env)

        stock_dia = data.get("start_diameter", 1.0) + 0.25   # legacy; clear_x wins
        label = block.display_label
        q = plunges.orientation
        r.notes.append(
            f"{label}: T{tool_def.tool_number} Q{q} - the program drives the blade's "
            f"{groove_point(q)}; {groove_touch_off(q)}. Blade width "
            f"{plunges.blade_width:.4f} from the tool table.")
        saved_w = data.get("blade_width")        # files saved before F18 carry a panel width
        if saved_w is not None and abs(float(saved_w) - plunges.blade_width) > 1e-4:
            r.notes.append(
                f"{label}: the blade width {float(saved_w):.4f} saved with this groove is "
                f"ignored; T{tool_def.tool_number}'s tool-table blade width "
                f"{plunges.blade_width:.4f} is used.")
        lines.extend(writer.write_grooving_block(
            params, plunges, tool_def, stock_dia=stock_dia,
            unit_mode=self.unit_mode, clear_x=clear_x,
        ))
        return lines

    def drilling_block(self, block, writer, first=False, marker="", env=None):
        """G-code lines for an on-center axial drilling block, written into the
        program's one writer (campaign Phase 1): program start or a tool change
        only when the loaded tool differs, then the canned-cycle motion (rapid
        to X0 at park Z, along the centreline to Z start, the pecks, back to
        Z start); the caller departs along the centreline to park.

        No stock: the path needs none. Fails closed on a missing tool, a tool
        that can't drill on center (models.tool_policy.check_drill_tool),
        or nonsense input (planners/drilling_planner, with the raw error chained)."""
        from models.program import DrillingParams
        from planners.drilling_planner import DrillingPlanner

        r = self.result
        data = block.params_data
        if not data:
            raise ValueError(
                f"Drilling block '{block.display_label}' has no parameters. Select the "
                f"block, check its Drilling Parameters, then generate again.")
        # the panel's Tool field is the block's tool (campaign A2b)
        if data.get("tool_number"):
            block.tool_number = int(data["tool_number"])
        tool_def = self.resolve_tool_for_block(block)        # refuses a missing tool
        params = DrillingParams.from_saved(data, block.tool_number)
        if data.get("load_note"):            # converted from the pre-rework format
            r.notes.append(f"{block.display_label}: {data['load_note']}")
        try:
            moves = DrillingPlanner().plan(params, tool_def)
        except ValueError as exc:
            raise ValueError(f"Drilling block '{block.display_label}': {exc}") from exc
        r.tools[tool_def.tool_number] = tool_def
        lines = self.block_entry(writer, tool_def, params.spindle_rpm, first, marker, env)
        lines.extend(writer.write_drilling_block(
            params, moves, tool_def, unit_mode=self.unit_mode))
        return lines

    def refuse_below_pilot(self, block, operation: str, end_z: float = 0.0, thread_tool=None,
                           groove=None, bore_dia=None) -> None:
        """Stop Generate, before the block is written, when an ID groove or ID
        thread reaches below its own Pilot Depth (F6). Both are measured from
        the Z the G-code prints: a groove from the blade interval of its
        deepest plunge (planners.grooving_planner.groove_plunges, the same
        result the writer emits); a thread from its Z end and its insert's
        reach (validation.pre_planning_validator.validate_id_groove/
        thread_pilot_depth)."""
        from validation.pre_planning_validator import (validate_id_groove_pilot_depth,
                                                       validate_id_thread_pilot_depth)
        # a file's value was checked on load (ProgramTab._load_program_data);
        # the fields only hold blank or a Z of 0 or below
        pilot = (block.params_data or {}).get("pilot_depth")
        if groove is not None:
            errors = validate_id_groove_pilot_depth(block.display_label, groove, pilot,
                                                    self.unit_mode)
        else:
            errors = validate_id_thread_pilot_depth(thread_tool, block.display_label, end_z,
                                                    pilot, self.unit_mode, bore_dia)
        if errors:
            raise ValueError(f"{errors[0].message} {errors[0].recommendation}")

    def require_tool(self, tool_number: int, block, role: str):
        """Resolve a tool from the Tools tab table or fail generation clearly."""
        tool_def = self.tool_resolver(tool_number)
        if tool_def is None:
            raise ValueError(
                f"Tool T{tool_number} ({role}) for block '{block.display_label}' is not in "
                f"the tool table. Add it in the Tools tab or choose another tool, then "
                f"regenerate.")
        return tool_def

    def resolve_tool_for_block(self, block):
        """Look up ToolDef for a block from the tool table."""
        tool_def = None
        if self.tool_resolver:
            tool_def = self.require_tool(block.tool_number, block, "block")
        if tool_def is None:
            tool_def = ToolDef(
                tool_number=block.tool_number,
                nose_radius=0.0, tip_angle=60.0, edge_length=0.375,
                orientation=ToolOrientation.OD_FRONT_RIGHT,
                direction=ToolDirection.RIGHT,
                tool_type=ToolType.TURNING,
                description=f"T{block.tool_number}",
            )
        return tool_def


def generate_program(blocks, *, tool_resolver=None, active_tool=None, stock_back_z: float = -1.0,
                     unit_mode: str = "inch", machine_config=None) -> ProgramResult:
    """The program the Generate button builds from `blocks` (models.program.ProgramBlock).

    Only enabled + visible blocks are generated; `result.blocks` is empty when
    there are none. A refused block stops Generate with `result.refusal` (and
    the block's validations); an error any block raises stops it with
    `result.exception` and the `stage` it was raised in. Otherwise
    `result.gcode` is the whole program and `check_program` has judged it:
    `result.ready` is the Edit / Run decision.

    Defaults are the Program tab's: Stock Back Face -1.0, inch, and the INI /
    tool table hal.machine_config resolves (once, when a block or the check
    needs it).
    """
    b = ProgramBuilder(tool_resolver, active_tool, stock_back_z, unit_mode, machine_config)
    r = b.result
    r.blocks = [blk for blk in blocks if blk.enabled and blk.visible]
    if not r.blocks:
        return r
    r.stage = "block_iteration"
    try:
        # Generate each block into ONE program written by ONE writer
        # (debug campaign Phase 1): unique N/O numbers; % and M2 only at the
        # file's ends; every block but the last ends at park; tool changes
        # follow the tool actually loaded (writer.loaded_tool).
        all_gcode_sections = []
        writer = GCodeWriter()
        env = program_envelope(r.blocks)
        last_idx = len(r.blocks) - 1

        for block_idx, block in enumerate(r.blocks):
            r.stage = f"block_{block_idx + 1}_{block.block_type}"
            first, last = block_idx == 0, block_idx == last_idx
            marker = (f"; === BLOCK {block_idx + 1}: {block.display_label} "
                      f"[{block.block_type}] ===")

            if block.is_profile:
                # Profile block — run the full pipeline
                n_outlines = len(r.uncut_outlines)
                gcode_text, plan_result, standalone = b.profile_block(
                    block, writer, first=first, last=last)
                if gcode_text is None:
                    return r                    # refused: result.refusal says why
                if r.first_plan_result is None:
                    r.first_plan_result = plan_result
                r.tools[plan_result.tool.tool_number] = plan_result.tool
                if getattr(plan_result, "finish_tool", None) is not None:
                    r.tools[plan_result.finish_tool.tool_number] = plan_result.finish_tool
                if first:
                    gcode_text = gcode_text.replace("%\n", "%\n" + marker + "\n", 1)
                else:
                    gcode_text = marker + "\n" + gcode_text
                all_gcode_sections.append(gcode_text)
                # the per-block LinuxCNC checks run on the block as a complete
                # program of its own (validation/cut_regions.py)
                r.section_inputs.append(
                    (standalone, plan_result, list(r.uncut_outlines[n_outlines:])))
            else:
                clear_x = env["id_clear_x"] if block_is_internal(block) else env["od_clear_x"]
                if block.is_threading:
                    gcode_lines = b.threading_block(
                        block, writer, clear_x=clear_x, first=first, marker=marker, env=env)
                elif block.is_drilling:
                    # the hole's axis is the clear line: in front of the face
                    # it is air, behind it the drill's own hole
                    clear_x = 0.0
                    gcode_lines = b.drilling_block(
                        block, writer, first=first, marker=marker, env=env)
                else:
                    gcode_lines = b.grooving_block(
                        block, writer, clear_x=clear_x, first=first, marker=marker, env=env)
                if last:
                    gcode_lines.extend(writer.write_program_end(
                        env["park_x"], env["park_z"], clear_x))
                else:
                    gcode_lines.append("; --- block end: return to park ---")
                    gcode_lines.extend(writer.depart_via_clear_line(
                        clear_x, env["park_x"], env["park_z"]))
                all_gcode_sections.append("\n".join(gcode_lines) + "\n")

        combined_gcode = "\n".join(sec.rstrip("\n") for sec in all_gcode_sections) + "\n"
        # F9: the program itself says which tools Generate could not check
        # (reference tools), so the note travels with it to Edit/Run.
        ref_lines = "".join(
            f"; NOTE: T{n} is a reference tool - its moves were NOT gouge/rapid-checked\n"
            for n, t in sorted(r.tools.items()) if t.is_reference)
        if ref_lines and combined_gcode.startswith("%\n"):
            combined_gcode = "%\n" + ref_lines + combined_gcode[2:]
        r.gcode = combined_gcode
        r.stage = "program_check"
        b.machine_config()
        check_program(r)
    except Exception as exc:
        r.exception, r.traceback = exc, traceback.format_exc()
        return r
    r.stage = ""
    return r


def check_program(r: ProgramResult) -> None:
    """The whole-program gouge / rapid gate: sets `r.errors` (the program is
    NOT handed on to Edit / Run when there are any), adds its notes, and sets
    `r.rings` (face / roughing / cleanup+finish / finished / uncut / gouge /
    not removed, per profile block, computed from its G-code through
    LinuxCNC's interpreter). If the check can't run it FAILS CLOSED: an error,
    and no rings (the tab then shades only the uncut regions, never a guessed
    picture)."""
    from validation.cut_regions import compute_sections, CutRegionsUnavailable, geom_rings
    from shapely.ops import unary_union
    from validation.rapid_collision import (HIT_ERROR, band_at_start, check_program_rapids,
                                            leftover_at_start, leftover_doc_dia,
                                            operator_findings, program_material)
    from models.tool_policy import reference_tool_findings
    parts = {k: [] for k in ("face", "rough", "cleanup", "finish", "finished", "uncut",
                             "gouge", "not_removed")}
    r.errors = list(r.thread_errors)
    # F9: reference tools (QCTP master) are left out of the checks below -
    # said in a note; one marked as reference but with a cutting geometry
    # is refused.
    ref_errors, ref_notes = reference_tool_findings(r.tools)
    r.errors.extend(ref_errors)
    r.notes.extend(ref_notes)
    # Audit 1.4: online the check judges with LinuxCNC's active INI and the
    # tool table it names (real offsets / nose / orientation); unreadable ->
    # FAIL CLOSED, never the checkout's files. Offline: as before (repo
    # INI, a table of the program's own tools).
    cfg = r.machine_config
    if not cfg.usable:
        r.errors.append(
            f"The gouge / rapid check could not run, so the program was not checked: "
            f"{cfg.note()}")
        return
    machine = ({"ini_path": cfg.ini_path, "tool_table": cfg.tool_table_path}
               if cfg.online else {})
    try:
        for gcode_text, plan_result, outlines in r.section_inputs:
            sec = compute_sections(gcode_text, plan_result, outlines, **machine)
            for k in parts:
                parts[k].append(getattr(sec, k))
            # The program as LinuxCNC runs it may not cut into the part
            # (a gouge - incl. an arc LinuxCNC would run as a full circle)
            # nor rapid into material that is still there (2026-11-12).
            for note in sec.notes:
                (r.errors if "cuts into the finished part" in note
                 else r.notes).append(note)
        # Rapids: the WHOLE program as LinuxCNC runs it, in order, with the
        # material carried from block to block (campaign A4b/A4d) - tool
        # changes, block-to-block moves, threads and grooves included.
        combined = r.gcode
        if combined:
            prs = [pr for _g, pr, _o in r.section_inputs]
            material = program_material(prs, r.ops)
            reports = check_program_rapids(combined, r.tools,
                                           material, leftover=leftover_at_start(prs),
                                           band=band_at_start(prs),
                                           doc_dia=leftover_doc_dia(prs), **machine)
            errors, notes = operator_findings(reports)
            r.errors.extend(errors)
            r.notes.extend(notes)
            # only the errors are hatched red; harmless brushes are a note
            parts["gouge"].extend(rep.hit_geom for rep in reports
                                  if rep.hit_geom is not None and rep.hit_depth > HIT_ERROR)
    except CutRegionsUnavailable as exc:
        # FAIL CLOSED (campaign A4c): this is the gouge / rapid-collision
        # check on the G-code as LinuxCNC runs it. If it can't run, the
        # program is shown but NOT handed to Edit/Run.
        r.errors.append(
            f"The gouge / rapid check could not run, so the program was not checked: {exc}")
        return
    except Exception as exc:                      # shading never crashes Generate ...
        logger.exception("cut sections failed")
        # ... but an unchecked program is never passed on (A4c)
        r.errors.append(
            f"The gouge / rapid check failed with an internal error, so the program was "
            f"not checked: {exc}")
        return
    r.rings = {k: geom_rings(unary_union(v)) if v else [] for k, v in parts.items()}
