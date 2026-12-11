"""Tool-capability policy: is this tool right for this block? (audit 2026-12-10, 1.3)

The one place the engine answers that question, before anything is planned.
One function per block kind; each returns a ToolCheck: ok, or the first
refusal as a ValidationResult (plain message + fix), plus notes.

    check_profile_tool       OD / ID profile (roughing or finishing tool)
    check_facing_only_tool   OD / ID facing-only block (then check_profile_tool)
    check_groove_tool        OD / ID groove, parting
    check_thread_tool        OD / ID thread
    check_drill_tool         on-center drilling
    check_program_tool       every tool a program loads (reference-tool findings)

Every entry that can plan with a tool calls it before planning, so any
caller gets the refusal:
- pipeline.pipeline._execute: profile and facing-only blocks;
- planners.grooving_planner.groove_plunges: grooves (check_groove_tool);
- planners.threading_planner.ThreadingPlanner.plan_thread: threads;
- planners.drilling_planner.DrillingPlanner.plan: drilling;
- pipeline.model_builder: facing-only, where the block is built;
- gui/program_tab: the same functions, at the points it always refused, so
  Generate stops with the same message in the same order.
The rules and their messages are the ones the Program tab, models.tool and
the planners held before (gate 2026-12-09, F1, F5, F9, F18, F22, campaign
D8/D9); they were moved here, not changed.

It lives in models/ because that is the one layer both planners/ and
validation/ may import (validation/architecture_check.ALLOWED_IMPORTS).

Rules that need the block's own geometry stay with it: the facing-only nose
fit (pipeline.model_builder), the ID pilot depth (pre_planning_validator,
F6), tool reach (geometry/tool_reach).

Imports from: models/ only.
"""

from dataclasses import dataclass

from models.constants import TOLERANCE
from models.profile import MachiningMode
from models.tool import (
    BLOCK_REFUSED_CARD_TYPES,
    ID_ORIENTATIONS,
    OD_ORIENTATIONS,
    Q_TIP_DIRECTION,
    REFERENCE_TYPE,
    ToolDirection,
    ToolType,
    insert_size_known,
    insert_size_refusal,
    reference_insert_warning,
)
from models.validation import Severity, ValidationResult


@dataclass(frozen=True)
class ToolCheck:
    """The policy's answer for one tool in one block."""
    refusal: ValidationResult | None = None
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.refusal is None

    @property
    def text(self) -> str:
        """The refusal as the operator reads it: the message, then the fix."""
        if self.refusal is None:
            return ""
        r = self.refusal
        return f"{r.message} {r.recommendation}" if r.recommendation else r.message

    def raise_if_refused(self, prefix: str = "") -> None:
        """For the Program tab's Generate: a refusal stops it as a ValueError."""
        if self.refusal is not None:
            raise ValueError(prefix + self.text)


OK = ToolCheck()


def _refuse(message: str, recommendation: str | None = None) -> ToolCheck:
    return ToolCheck(ValidationResult(severity=Severity.ERROR, category="safety",
                                      message=message, recommendation=recommendation))


def _q(tool) -> int:
    return int(getattr(tool.orientation, "value", tool.orientation) or 0)


def _first(*checks) -> ToolCheck:
    """The first refusal of lazily evaluated checks (callables), else OK."""
    for check in checks:
        result = check()
        if not result.ok:
            return result
    return OK


def _from_results(results) -> ToolCheck:
    """A pre_planning_validator list (empty = passes) as a ToolCheck."""
    return ToolCheck(results[0]) if results else OK


# --------------------------------------------------------------------------
# The rules as lists of ValidationResult (empty = passes), moved here from
# validation.pre_planning_validator (audit 1.3)
# --------------------------------------------------------------------------

def validate_id_block_tool(tool, block_label: str, operation: str,
                           role: str) -> list[ValidationResult]:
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


def validate_block_tool_type(tool, block_kind: str) -> list[ValidationResult]:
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
                           groove_width: float) -> list[ValidationResult]:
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


# --------------------------------------------------------------------------
# Rules shared by several block kinds
# --------------------------------------------------------------------------

def _not_reference(tool, kind: str) -> ToolCheck:
    """F9: a Reference tool's moves are left out of the gouge / rapid checks,
    so its plunges would post unchecked; only profile blocks (the owner's
    reference programs) may use one. kind: the real tool the block needs."""
    if not tool.is_reference:
        return OK
    return _refuse(f"T{tool.tool_number} is a reference tool; reference tools are only "
                   f"allowed in profile blocks, whose moves are not gouge-checked.",
                   f"Pick a real {kind} tool.")


def _card_type_allowed(tool, block_kind: str) -> ToolCheck:
    """Gate 2026-12-09: a Tools-tab type that clearly cannot do the block (a
    drill, the other side's grooving blade), models.tool.BLOCK_REFUSED_CARD_TYPES."""
    return _from_results(validate_block_tool_type(tool, block_kind))


def _inside_tool(tool, block_label: str, operation: str, role: str) -> ToolCheck:
    """F5: an inside (ID) block refuses an OD orientation (Q1/Q2/Q6)."""
    return _from_results(validate_id_block_tool(tool, block_label, operation, role))


# --------------------------------------------------------------------------
# One function per block kind
# --------------------------------------------------------------------------

def check_profile_tool(tool, mode: MachiningMode, block_label: str, role: str) -> ToolCheck:
    """An OD or ID profile block's roughing or finishing tool.

    - A Reference tool passes (F9): it has no edge, hand or side to check; its
      moves are left out of the gouge / rapid checks and check_program_tool
      says so (and refuses one with a cutting geometry).
    - No edge angles (I = J = 0, campaign D8): geometry/tool_reach skips its
      check, so the insert's back edge could rub or gouge a flank falling
      toward the chuck with no warning.
    - No cutting hand with a nose radius (campaign D9: Custom, Grooving,
      Threading, Knurling types): G40, so tapers and arcs come out off size.
    - Side: an OD block refuses a boring tool or an inside orientation
      (Q3/Q4/Q8; owner slip 2026-11-09, a boring bar on an OD profile); an ID
      block refuses an outside orientation (F5). Q5/Q7/Q9 are not checked.
    """
    if tool.is_reference:
        return OK
    q = _q(tool)
    name = f"T{tool.tool_number}"
    if (abs(getattr(tool, "front_angle", 0.0)) < 1e-9
            and abs(getattr(tool, "back_angle", 0.0)) < 1e-9):
        hint = (" " + reference_insert_warning(tool.tool_number)
                if tool.reference_insert_on_real_tool else "")
        return _refuse(
            f"{name} ({role}) has no edge angles in the tool table (I and J are 0), so the "
            f"engine can't tell which flanks of block '{block_label}' it can reach.",
            f"Enter the insert's front and back angles for {name} in the Tools tab." + hint)
    if tool.direction == ToolDirection.NEUTRAL and tool.nose_radius > 1e-4:
        return _refuse(
            f"{name} ({role}) has no cutting hand (its Tools-tab type is not Turning RH/LH or "
            f"Boring Bar), so its R{tool.nose_radius:.4f} nose can't be compensated and block "
            f"'{block_label}' would cut tapers and arcs off size.",
            f"Set {name}'s type in the Tools tab, or choose a turning / boring tool.")
    if mode == MachiningMode.ID:
        return _inside_tool(tool, block_label, "ID profile", role)
    if tool.tool_type == ToolType.BORING or q in ID_ORIENTATIONS:
        return _refuse(
            f"{name} ({role}) is an inside/boring tool (Q{q}) but block '{block_label}' is an "
            f"OD profile.", "Choose an OD turning tool.")
    return OK


def facing_orientations(mode: MachiningMode) -> list:
    """Orientations (Q) that can face a facing-only block (issue #26, PR #33
    re-review), from models.tool.Q_TIP_DIRECTION: the cutting corner points
    toward the chuck or straight in toward the part (tip direction Z <= 0) and
    not away from this side (OD radial <= 0, ID >= 0), and there is a corner
    (not Q9). A corner pointing toward the tailstock (OD Q1/Q5, ID Q4/Q5) puts
    the insert behind the face it would cut."""
    is_id = mode == MachiningMode.ID
    return sorted(q for q, (dr, dz) in Q_TIP_DIRECTION.items()
                  if dz <= 0 and (dr, dz) != (0, 0) and (dr >= 0 if is_id else dr <= 0))


def check_facing_only_tool(tool, mode: MachiningMode) -> ToolCheck:
    """A facing-only block's tool (F22): an orientation in facing_orientations,
    and a known insert shape and size (the whole-insert body check,
    validation/facing_only_body, needs the real body; no nominal size). The
    block's tool is then also a profile tool (check_profile_tool)."""
    q = _q(tool)
    ok = facing_orientations(mode)
    side = "ID" if mode == MachiningMode.ID else "OD"
    if q not in ok:
        why = ("it has no orientation set" if q == 0 else
               "a round / centre orientation, with no cutting corner" if q == 9 else
               "its cutting corner points toward the tailstock (+Z), so its insert sits "
               "behind the face it would cut" if q in (1, 4, 5) else
               "its cutting corner points away from this side of the part")
        return _refuse(
            f"T{tool.tool_number} is Q{q}: {why}. A facing-only {side} block faces with the "
            f"corner pointing toward the chuck or straight in: Q{', Q'.join(map(str, ok))}.",
            "Choose a tool with one of those orientations.")
    if not insert_size_known(tool):
        return _refuse(insert_size_refusal(tool))
    return OK


def check_groove_tool(tool, block_label: str, internal: bool,
                      groove_width: float) -> ToolCheck:
    """An OD groove / parting or ID groove block: not a Reference tool (F9), a
    Tools-tab type that can groove this side (gate 2026-12-09), for ID an
    inside orientation (F5), then F18's grooving tool, Q, blade width and
    groove width (validate_grooving_tool)."""
    kind = "ID groove" if internal else "OD groove"
    return _first(
        lambda: _not_reference(tool, "grooving"),
        lambda: _card_type_allowed(tool, kind),
        lambda: _inside_tool(tool, block_label, "ID groove", "grooving") if internal else OK,
        lambda: _from_results(validate_grooving_tool(tool, block_label, internal,
                                                     groove_width)))


def check_thread_tool(tool, block_label: str, internal: bool) -> ToolCheck:
    """An OD or ID thread block: not a Reference tool (F9), a Tools-tab type
    that can thread (gate 2026-12-09), and for ID an inside orientation (F5)."""
    kind = "ID thread" if internal else "OD thread"
    return _first(
        lambda: _not_reference(tool, "threading"),
        lambda: _card_type_allowed(tool, kind),
        lambda: _inside_tool(tool, block_label, "ID thread", "threading") if internal else OK)


def check_drill_tool(tool) -> ToolCheck:
    """An on-center drilling block (F1): not a Reference tool (no cutting
    edge, and its moves are not checked), and not a tool whose edge would
    plunge into the face fed along the centreline: a handed turning / boring
    insert, a threading insert or a grooving blade. Drill types and Custom /
    Knurling (neutral, typed TURNING) are accepted."""
    t = f"T{tool.tool_number}"
    if tool.is_reference:
        return _refuse(f"{t} is a reference tool (no cutting edge) and can't drill on center.",
                       "Choose a drill for this block.")
    if (tool.tool_type in (ToolType.THREADING, ToolType.GROOVING, ToolType.BORING)
            or (tool.tool_type == ToolType.TURNING and tool.direction != ToolDirection.NEUTRAL)):
        return _refuse(f"{t} is a {tool.tool_type.value} tool and can't drill on center.",
                       f"Choose a drill (or set {t}'s type to a drill type in the Tools tab).")
    return OK


# --------------------------------------------------------------------------
# Every tool a program loads
# --------------------------------------------------------------------------

def edge_angles_known(tool) -> bool:
    """Do the tool table's I / J give an insert wedge (front < back)? 0 / 0 is
    unknown or round."""
    front, back = getattr(tool, "front_angle", 0.0), getattr(tool, "back_angle", 0.0)
    return not (front == 0.0 and back == 0.0 or back <= front)


def sweep_geometry_known(tool) -> bool:
    """Can the gouge / rapid checks sweep this tool? A nose radius or edge
    angles. A real tool with neither sweeps a hairline, so those checks fail
    closed on it (F9 / PR #19 review: models.tool.no_cutting_geometry_hint)."""
    return tool.nose_radius >= 1e-4 or edge_angles_known(tool)


def check_program_tool(tool) -> ToolCheck:
    """A tool the program loads, for the whole-program checks (F9).

    A Reference tool's moves are left out of the gouge / rapid checks, so the
    operator is told which tool and why (a note). A tool marked as a
    reference that HAS a cutting geometry (nose radius or edge angles) is
    refused: the mark would take a cutting tool out of the checks. A real
    tool whose insert is the reference insert gets a note saying how to make
    it a reference tool."""
    n = tool.tool_number
    notes = ((reference_insert_warning(n),)
             if getattr(tool, "reference_insert_on_real_tool", False) else ())
    if not tool.is_reference:
        return ToolCheck(notes=notes)
    if tool.nose_radius > 0.0 or tool.front_angle != 0.0 or tool.back_angle != 0.0:
        return ToolCheck(ValidationResult(
            severity=Severity.ERROR, category="safety",
            message=(f"T{n} is a {REFERENCE_TYPE} tool (its Tools-tab type) but the tool table "
                     f"gives it a cutting geometry (nose R{tool.nose_radius:.4f}, edge angles "
                     f"{tool.front_angle:.1f}/{tool.back_angle:.1f}). Reference tools are not "
                     f"gouge- or rapid-checked, so a tool that cuts must not be one. Set T{n}'s "
                     f"real tool type in the Tools tab, or remove D, I and J from its tool "
                     f"table row.")), notes)
    return ToolCheck(notes=notes + (
        f"T{n} is a reference tool (type '{REFERENCE_TYPE}'): it has no cutting edge, so its "
        f"moves were NOT checked for gouges or rapids into material. Any other tool in the "
        f"program was checked, as if T{n} had removed nothing. Make sure T{n}'s moves run "
        f"clear of the part.",))


def reference_tool_findings(tools: dict):
    """(errors, notes) for the tools a program loads (F9): check_program_tool
    over them in tool-number order."""
    errors, notes = [], []
    for n in sorted(tools):
        check = check_program_tool(tools[n])
        notes.extend(check.notes)
        if not check.ok:
            errors.append(check.text)
    return errors, notes
