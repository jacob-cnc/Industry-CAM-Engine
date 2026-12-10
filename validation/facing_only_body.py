"""Facing-only blocks: the whole insert, not just its nose (issue #26, PR #33
re-review).

Imports from: models/, geometry/, validation/
"""

from typing import List

from models.constants import TOLERANCE
from models.moves import MoveType
from models.params import FaceFeed
from models.stock import StockDef
from models.tool import ToolDef
from models.validation import ValidationResult, Severity


def facing_only_body_check(tool_moves, tool: ToolDef, stock: StockDef,
                            is_id: bool) -> List[ValidationResult]:
    """The whole insert, not just its nose, on every facing-only move (PR #33
    re-review). The true-scale insert (geometry/tool_outline, from the tool's
    Q, nose radius, edge angles, shape and IC: models.tool.insert_spec_of) is
    swept along the planned moves through the block's stock model
    (validation/cut_regions.stock_polygon) with the material sweep the Run tab
    draws (validation/material_sweep.run_material), material removed move by
    move. Refused (ERROR, before output; the toolpath is not changed):

    - a feed whose insert cuts the ring beyond an X start inside the bar (the
      part this block must leave);
    - a feed whose non-cutting insert body leads into material not cut yet
      (a rub), or a rapid into material.
    """
    from shapely.geometry import box
    from geometry.tool_outline import tool_outline
    from models.stock import facing_rect
    from models.tool import insert_spec_of
    from validation.cut_regions import stock_polygon
    from validation.material_sweep import FEEDS, _hit, run_material
    xs, xe, zs, ze = facing_rect(stock)
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    spec = insert_spec_of(tool)
    name = f"T{tool.tool_number} (Q{q}, {spec.shape if spec.shape != 'custom' else 'insert'}" \
           f"{f' IC {spec.ic:.4f}' if spec.ic > 0 else ', size unknown: nominal IC'})"
    try:
        outline = tool_outline(spec)
    except ValueError as exc:
        return [ValidationResult(
            severity=Severity.ERROR, category="planning",
            message=(f"Facing block: {name}'s insert can't be drawn ({exc}), so its body can't "
                     "be checked against the work."),
            recommendation=f"Enter T{tool.tool_number}'s insert and edge angles in the Tools tab.",
            consequence="No program is generated.",
        )]
    edge = stock.pilot_hole_dia if is_id else stock.diameter
    inside = (xs > edge + TOLERANCE) if is_id else (xs < edge - TOLERANCE)
    ring = None
    if inside:
        ring = (box(stock.pilot_hole_dia / 2.0, ze, xs / 2.0, zs) if is_id
                else box(xs / 2.0, ze, stock.diameter / 2.0, zs))
    pts = [(m.x / 2.0, m.z) for m in tool_moves]
    items = [("feed" if m.move_type == MoveType.FEED else "rapid", outline, [a, b])
             for a, b, m in zip(pts, pts[1:], tool_moves[1:])]
    run = run_material(stock_polygon(stock, is_id), items)
    feed_dir = "Feed in Z" if stock.facing.feed_direction == FaceFeed.Z else "Feed in X"
    side = "pilot hole" if is_id else "stock OD"
    for k, cut in enumerate(run.cuts):
        if cut is None:
            continue
        m = tool_moves[k + 1]
        at = f"X{m.x:.4f} Z{m.z:.4f}"
        if ring is not None and items[k][0] in FEEDS and not cut.removed.is_empty:
            hit = _hit(cut.removed, ring)
            if not hit.is_empty:
                b = hit.bounds
                return [ValidationResult(
                    severity=Severity.ERROR, category="planning",
                    message=(f"Facing block: {name}'s insert cuts the face beyond X start "
                             f"\u00d8{xs:.4f} on the feed to {at} (near X{2 * b[0]:.4f}-"
                             f"X{2 * b[2]:.4f} Z{b[1]:.4f}-Z{b[3]:.4f}). X start is inside the "
                             f"bar, so that ring is part to be left, and the insert's body "
                             f"reaches past its nose there."),
                    recommendation=(f"Set X start to the {side} (\u00d8{edge:.4f}) so the "
                                    f"face is cut to the edge, or use a tool whose end "
                                    f"clearance clears the ring beyond X start."),
                    consequence="No program is generated.",
                )]
        if not cut.rub.is_empty:
            b = cut.rub.bounds
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: on the feed to {at}, {name}'s insert body (not its "
                         f"cutting edge) runs into material not cut yet, near X{2 * b[0]:.4f}-"
                         f"X{2 * b[2]:.4f} Z{b[1]:.4f}-Z{b[3]:.4f}: Q{q} can't face this way "
                         f"with {feed_dir}."),
                recommendation=(("Use Feed in X, or a tool with Q3 or Q8 for Feed in Z."
                                 if feed_dir == "Feed in Z" else
                                 "Use Feed in Z, or a tool with a different orientation.")
                                + " The toolpath is not changed to dodge it."),
                consequence="No program is generated.",
            )]
        if not cut.rapid_hit.is_empty:
            b = cut.rapid_hit.bounds
            return [ValidationResult(
                severity=Severity.ERROR, category="planning",
                message=(f"Facing block: the rapid to {at} runs {name}'s insert into material "
                         f"near X{2 * b[0]:.4f}-X{2 * b[2]:.4f} Z{b[1]:.4f}-Z{b[3]:.4f}. This "
                         "is an engine fault - report it with this program's inputs."),
                recommendation="Nothing to change in the settings; report it.",
                consequence="No program is generated.",
            )]
    return []
