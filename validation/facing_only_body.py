"""Facing-only blocks: the whole insert, not just its nose (issue #26, PR #33
re-review).

Imports from: models/, geometry/, validation/
"""

from dataclasses import replace
from typing import List

from models.constants import TOLERANCE
from models.moves import MoveType, PassType
from models.params import FaceFeed
from models.validation import ValidationResult, Severity


def _segments(emitted, offsets, point, unit):
    """(segments, shifted) of the written program: each motion line as
    (start, end, EmittedMove) from where the controlled point really is.
    A G43 / G49 moves that point by (old - new offset) with the slides still,
    by the gate's own rule (cut_regions.apply_tool_length_offset; offsets:
    {tool: (X radius, Z)} from the tool table the gate runs with, the tool
    the last T M6 loaded). shifted: {segment index: active offset} for the
    first move after an offset change that moved the point. point(move) ->
    (r, z) and unit(value) give the coordinates as replayed (exact, or as
    printed)."""
    from validation.cut_regions import apply_tool_length_offset
    segs, shifted = [], {}
    pos, active, tool, moved = None, (0.0, 0.0), 0, None
    for e in emitted:
        if e.move is None:
            if e.event == "tool":
                tool = e.tool
            elif e.event in ("G43", "G49"):
                x, z = offsets.get(tool, (0.0, 0.0)) if e.event == "G43" else (0.0, 0.0)
                before = pos
                pos, active = apply_tool_length_offset(
                    pos, active, f"{unit(x)!r} 0 {unit(z)!r}, 0 0 0, 0 0 0")
                if pos != before:
                    moved = active
            continue
        new = point(e.move)
        if pos is not None:
            if moved is not None:
                shifted[len(segs)], moved = moved, None
            segs.append((pos, new, e))
        pos = new
    return segs, shifted


def _near(hit, fallback) -> str:
    """Where a hit is, as operator text: its extent, or the cut's when the
    hit itself has no extent (geometry the check could not examine)."""
    g = hit if hit is not None and not hit.is_empty else fallback
    if g is None or g.is_empty:
        return "an unknown position"
    b = g.bounds
    return f"X{2 * b[0]:.4f}-X{2 * b[2]:.4f} Z{b[1]:.4f}-Z{b[3]:.4f}"


def _park_refusal(stock, tool, name, end, work, r, at, assumed) -> ValidationResult:
    """The plain settings refusal for a first rapid from the park position
    into the bar. The values offered are the nearest park positions (Park Z
    up in .050 steps at this Park X; Park X out from the stock OD in .050
    steps at this Park Z) whose rapid to the same point the gate's own
    replay (rapid_collision._replay) passes - so the fix named works."""
    from validation.cut_regions import CanonMove
    from validation.rapid_collision import _replay, hit_words, operator_findings

    def clears(x_dia, z):
        mv = CanonMove("park", tool.tool_number, True, [(x_dia / 2.0, z), end], "0")
        return not operator_findings(_replay([mv], {tool.tool_number: tool}, work))[0]

    xp, zp, od = stock.x_park, stock.z_park, stock.diameter
    z_need = next((round(zp + 0.05 * n, 4) for n in range(1, 101) if clears(xp, zp + 0.05 * n)),
                  None)
    x_need = next((round(od + 0.05 * n, 4) for n in range(1, 41) if clears(od + 0.05 * n, zp)),
                  None)
    x0, x1, z0, z1 = r.hit_bounds
    inside = (stock.pilot_hole_dia if stock.mode.value == "id" else 0.0) <= xp <= od
    fixes = []
    if z_need is not None:
        fixes.append(f"set Park Z to at least {z_need:.4f}")
    if x_need is not None:
        fixes.append(f"set Park X outside the bar, \u00d8{x_need:.4f} or more")
    return ValidationResult(
        severity=Severity.ERROR, category="settings",
        message=(f"Facing block: the park position (Park X \u00d8{xp:.4f}, Park Z {zp:+.4f}) "
                 + ("is in front of the face but inside the bar's diameter, so " if inside
                    else "is too close to the bar: ")
                 + f"the first rapid, from park to {at}, runs {name} {hit_words(r)} into the "
                 f"bar near X{x0:.4f}-X{x1:.4f} Z{z0:.4f}-Z{z1:.4f}. This is a settings problem."
                 + assumed),
        recommendation=(("S" + " or ".join(fixes)[1:] + ".") if fixes else
                        "Move the park position (Park X / Park Z) clear of the bar."),
        consequence="No program is generated.",
    )


def facing_only_body_check(plan_result, emitted, tool_offsets=None) -> List[ValidationResult]:
    """The whole tool, not just its nose, on every move of a facing-only
    block's program (PR #33 re-review). `emitted`: the block's motion exactly
    as the G-code writer writes it (GCodeWriter.emitted: the planned moves,
    the park move and return-to-park retract the writer adds, and its T M6 /
    G43 / G49 lines; PR #50 review). `tool_offsets`: {tool: (X radius, Z)}
    of the tool table the program gate runs with (the active table online;
    None / {} = zero offsets, the gate's offline table). So this judges the
    same motion the program gate does. The tool's body (validation/tool_body,
    audit 1.2: the true-scale outline when the card gives the size, else the
    edge-angle envelope) is swept along the planned moves through the work -
    the whole bar, raw up to Z start (models.stock.initial_material_rect;
    nothing outside the rectangle is known to be faced) - material removed
    move by move. Refused (ERROR, before output; the toolpath is not changed):

    - a feed whose tool cuts the face outside the rectangle: the ring beyond
      an X start inside the bar, or the face beyond X end (unless X end is
      the centre, OD, or the stock OD, ID);
    - a feed whose non-cutting insert body leads into material not cut yet
      (a rub; judged only on a tool of known size - an envelope's edges are
      all taken as cutting);
    - whatever the program's rapid gate refuses on these moves: a rapid into
      material, or a feed into the leftover face deeper than the leftover-
      feed rule allows. Judged BY the gate (rapid_collision._replay with the
      gate's material, leftover, face band and DOC, check_rapids' inputs, on
      the coordinates as printed), so the two can't disagree (audit 1.5:
      this check had its own .004 graze rule and passed a .00366 contact the
      gate then refused).
    The feed hits above are judged by the gate's contact rule too
    (rapid_collision.contact, HIT_ERROR): one threshold. Every refusal made
    with a tier-2 body says what the check assumed.
    """
    from shapely.geometry import box
    from geometry.tool_outline import tool_outline
    from models.gcode_format import printed
    from models.profile import MachiningMode
    from models.stock import facing_rect
    from models.tool import tool_insert
    from validation.cut_regions import CanonMove
    from validation.material_sweep import FEEDS, run_material
    from validation.inscribed_depth import ABOVE, deeper
    from validation.rapid_collision import (HIT_ERROR, _replay, _verdict, band_at_start,
                                            contact_verdict, hit_words, leftover_at_start, leftover_doc_dia,
                                            material_at_start, operator_findings)
    from validation.tool_body import NOSE, reach_over, tool_body, tool_name
    pr = plan_result
    tool, stock = pr.tool, pr.stock
    # The motion as written, from the park move on, each line from where the
    # controlled point really is: a G43 / G49 moves it by (old - new offset)
    # (_segments). segs: exact coordinates; shown: as printed (inch), the
    # gate's. Aligned one to one.
    segs, shifted = _segments(emitted, tool_offsets or {}, lambda m: (m.x / 2.0, m.z),
                              lambda v: v)
    shown, _shifted = _segments(emitted, tool_offsets or {},
                                lambda m: (printed(m.x, "inch") / 2.0, printed(m.z, "inch")),
                                lambda v: printed(v, "inch"))
    is_id = pr.profile.mode == MachiningMode.ID
    xs, xe, zs, ze = facing_rect(stock)
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    # The work as the block's inputs prove it (PR #33 re-review): the bar from
    # the axis (OD) / pilot (ID) to the stock OD, raw at Z start everywhere.
    # Only the rectangle is this block's to cut; outside it nothing is known
    # to be faced, so the face there stands at Z start and must be left:
    # beyond X start when X start is inside the bar, and beyond X end unless
    # X end is the centre (OD) / the stock OD (ID).
    r_in = stock.pilot_hole_dia / 2.0 if is_id else 0.0
    R = stock.diameter / 2.0
    work = material_at_start(pr, is_id)         # the one material model (audit 1.6)
    body = tool_body(tool, reach_over(work, [[p for a, b, _e in segs for p in (a, b)]]))
    name = tool_name(tool, body)
    if body.tier == NOSE:
        try:
            tool_outline(tool_insert(tool))
            why = "no edge angles or blade width in the tool table"
        except ValueError as exc:
            why = str(exc)
        return [ValidationResult(
            severity=Severity.ERROR, category="planning",
            message=(f"Facing block: {name}'s insert can't be drawn ({why}), so its body can't "
                     "be checked against the work."),
            recommendation=f"Enter T{tool.tool_number}'s insert and edge angles in the Tools tab.",
            consequence="No program is generated.",
        )]
    assumed = f" {body.note}" if body.note else ""
    edge = stock.pilot_hole_dia if is_id else stock.diameter
    far_name, far_x = ("stock OD", stock.diameter) if is_id else ("centre", 0.0)
    keep = []        # (region, what, fixes)
    if (xs > edge + TOLERANCE) if is_id else (xs < edge - TOLERANCE):
        side = "pilot hole" if is_id else "stock OD"
        keep.append((box(r_in, ze, xs / 2.0, zs) if is_id else box(xs / 2.0, ze, R, zs),
                     f"beyond X start \u00d8{xs:.4f}. X start is inside the bar, so that ring "
                     "is part to be left",
                     f"Set X start to the {side} (\u00d8{edge:.4f}) so the face is cut to the "
                     "edge, or use a tool whose end clearance clears the ring beyond X start."))
    if (xe < stock.diameter - TOLERANCE) if is_id else (xe > TOLERANCE):
        keep.append((box(xe / 2.0, ze, R, zs) if is_id else box(0.0, ze, xe / 2.0, zs),
                     f"beyond X end \u00d8{xe:.4f}. Outside the rectangle the face is taken as "
                     "raw at Z start",
                     f"Set X end to the {far_name} (\u00d8{far_x:.4f}) "
                     "so the face is cut to it, or use a tool whose body clears the face beyond "
                     "X end."))
    # Feeds remove the body's cut (PR #40 review: a tier-2 feed removing the
    # whole run-out envelope erased material a later rapid then ran into),
    # each hit kept (graze 0) and judged below by the gate's contact rule.
    # Rapids are the gate's (below): they sweep nothing here.
    items = [("feed", body.cut_outline, [a, b]) if e.move.move_type == MoveType.FEED
             else ("rapid", None, [a, b]) for a, b, e in segs]
    run = run_material(work, items, graze=0.0)
    # The gate's replay of the same moves, as the G-code prints them (inch).
    # shortcut: a metric program prints to .001 mm (4e-5 in) instead; a hit
    # that close to HIT_ERROR could still differ - replay that unit if one does.
    canon = [CanonMove(("face" if e.move.pass_type == PassType.FACE else "finish")
                       if e.planned else "park", tool.tool_number,
                       e.move.move_type == MoveType.RAPID, [a, b], str(k))
             for k, (a, b, e) in enumerate(shown)]
    gate = {}
    for r in _replay(canon, {tool.tool_number: tool}, work, leftover_at_start([pr]),
                     band_at_start([pr]), leftover_doc_dia([pr])):
        if operator_findings([r])[0]:
            gate.setdefault(int(r.block), r)
    feed_dir = "Feed in Z" if stock.facing.feed_direction == FaceFeed.Z else "Feed in X"
    for k, cut in enumerate(run.cuts):
        a0, _b0, e = segs[k]
        m = e.move
        at = f"X{m.x:.4f} Z{m.z:.4f}"
        if cut is not None and items[k][0] in FEEDS and not cut.removed.is_empty:
            for region, what, fixes in keep:
                hit, v = contact_verdict(cut.removed, region)
                if not deeper(v):
                    continue
                b = _near(hit, cut.removed)
                cuts = (f"cuts the face {what}, on the feed to {at} (near {b}): the insert's "
                        "body reaches past its nose there." if v.verdict == ABOVE else
                        f"may cut the face {what}, on the feed to {at} (near {b}): the check "
                        f"could not prove that the insert stays within the {HIT_ERROR:.4f} "
                        "allowed there, so clearance is not established.")
                return [ValidationResult(
                    severity=Severity.ERROR, category="planning",
                    message=f"Facing block: {name}'s insert {cuts}" + assumed,
                    recommendation=fixes,
                    consequence="No program is generated.",
                )]
        rub = _verdict(cut.rub, HIT_ERROR) if cut is not None else None
        if rub is not None and deeper(rub):
            b = _near(cut.rub, cut.removed)
            runs = ("runs into material not cut yet" if rub.verdict == ABOVE else
                    "may run into material not cut yet (the check could not prove it stays "
                    f"within the {HIT_ERROR:.4f} allowed, so clearance is not established)")
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: on the feed to {at}, {name}'s insert body (not its "
                         f"cutting edge) {runs}, near {b}: Q{q} can't face this way "
                         f"with {feed_dir}."),
                recommendation=(("Use Feed in X, or a tool with Q3 or Q8 for Feed in Z."
                                 if feed_dir == "Feed in Z" else
                                 "Use Feed in Z, or a tool with a different orientation.")
                                + " The toolpath is not changed to dodge it."),
                consequence="No program is generated.",
            )]
        r = gate.get(k)
        if r is None:
            continue
        if r.feed:
            # the leftover-feed rule (rapid_collision.leftover_feed_refused)
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message="Facing block: " + operator_findings([replace(r, block="")])[0][0],
                recommendation="Widen the rectangle (X start / X end) to take that face "
                               "material, or keep the cut out of it.",
                consequence="No program is generated.",
            )]
        x0, x1, z0, z1 = r.hit_bounds
        offset = shifted.get(k)
        if offset is not None:
            # The first move after G43 starts where the tool table's offset
            # puts the controlled point (LinuxCNC moves it, not the slides).
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: after G43, T{tool.tool_number}'s tool-table offset "
                         f"(X{offset[0]:+.4f} on the radius, Z{offset[1]:+.4f}) puts the "
                         f"controlled point at X{2 * a0[0]:.4f} Z{a0[1]:.4f}, and the rapid from "
                         f"there to {at} runs {name} {hit_words(r)} into material near "
                         f"X{x0:.4f}-X{x1:.4f} Z{z0:.4f}-Z{z1:.4f}.{assumed}"),
                recommendation=(f"Check T{tool.tool_number}'s X / Z offsets in the active tool "
                                "table (touch the tool off again if they are wrong)."),
                consequence="No program is generated.",
            )]
        if not e.planned:
            # Motion the writer adds itself (the park move, the return to
            # park): the same gate verdict, said as what the program does.
            left = (f" That is face material this block leaves in front of the face "
                    f"({r.leftover}): it is outside the rectangle, so no pass removes it."
                    if r.leftover else "")
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: the program's rapid '{e.comment}' from X{2 * a0[0]:.4f} "
                         f"Z{a0[1]:.4f} to {at} runs {name} {hit_words(r)} into material "
                         f"near X{x0:.4f}-X{x1:.4f} Z{z0:.4f}-Z{z1:.4f}.{left}{assumed}"),
                recommendation=(
                    (f"Set X end to the {far_name} (\u00d8{far_x:.4f}) so the face passes take "
                     "that face material, or move " if r.leftover else "Move ")
                    + "the park position (Park X / Park Z) so the way to park clears it."),
                consequence="No program is generated.",
            )]
        first = next((x for x in emitted if x.move is not None), None)
        if k == 0 and first is not None and not first.planned \
                and first.comment == "Move to park position":
            # The first rapid starts at the park position: a settings error
            # (Park X / Park Z), not an engine fault.
            return [_park_refusal(stock, tool, name, shown[0][1], work, r, at, assumed)]
        if r.assumed:
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: the rapid to {at} runs {name} into material near "
                         f"X{x0:.4f}-X{x1:.4f} Z{z0:.4f}-Z{z1:.4f}. {r.assumed}"),
                recommendation=(f"Enter T{tool.tool_number}'s size on its Tools-tab card, "
                                "or report it with this program's inputs if the tool "
                                "really clears."),
                consequence="No program is generated.",
            )]
        return [ValidationResult(
            severity=Severity.ERROR, category="planning",
            message=(f"Facing block: the rapid to {at} runs {name}'s insert into material "
                     f"near X{x0:.4f}-X{x1:.4f} Z{z0:.4f}-Z{z1:.4f}. This "
                     "is an engine fault - report it with this program's inputs."),
            recommendation="Nothing to change in the settings; report it.",
            consequence="No program is generated.",
        )]
    return []
