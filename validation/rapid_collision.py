"""Do the program's rapids touch material that is still there? (basic check)

Replays the G-code as LinuxCNC runs it (rs274, validation/cut_regions.py:
parse_canon) IN ORDER, keeping the material that remains:

    remaining = stock
    feed move  -> remaining -= what the insert sweeps (nose circle + insert outline)
    rapid move -> hit = (what the insert sweeps) & remaining     -> a COLLISION if not empty
                  clearance = distance from the insert sweep to remaining

The tool's body is validation/tool_body (audit 1.2, owner ruling 2026-12-11),
in the tool's Q frame: the true outline when the tool card gives the size; else
the edge-angle envelope, run out past the material (more than the real tool,
and a refusal it causes says so); else the nose alone. A feed removes the
body's `cut`, a rapid is tested with its `contact`. Coordinates (r, z) radius
space; reported X values are diameters.

Built 2026-11-12 to choose the roughing retract rule for pockets (owner: "use
the tools we've got for gouging/collision detection and run some sims").
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from shapely.geometry import box

from validation.cut_regions import (NOSE_QUAD_SEGS, _translate, nose_offset,
                                    parse_canon, run_rs274)
from validation.tool_body import ENVELOPE, reach_over, tool_body

HIT_DEPTH = 0.0002       # in: material thinner than this (largest inscribed circle's
                         # diameter) is contact / polygon noise, not a collision
HIT_ERROR = 0.003        # in: a rapid hitting deeper than this stops Generate. The
                         # nose-radius scallops a straight retract at a free bar end
                         # brushes are <= .0024 (corpus 2026-11-12): reported, not refused.


@dataclass
class RapidReport:
    index: int                           # rapid number in the program (0-based, rapids only)
    section: str
    start: Tuple[float, float]           # (X dia, Z)
    end: Tuple[float, float]
    hit_area: float                      # in^2 of remaining material inside the sweep
    hit_depth: float                     # in, thickest part of it (inscribed circle diameter)
    clearance: float                     # in, insert sweep to remaining material (0 if hit)
    hit_bounds: Optional[Tuple[float, float, float, float]] = None   # X dia min/max, Z min/max
    hit_geom: object = None              # the material hit, (r, z) (for drawing)
    block: str = ""                      # block type (multi-block program check)
    assumed: str = ""                    # tier-2 body: what the check assumed (tool_body.note)
    leftover: str = ""                   # the leftover face material hit (its extent), if any
    feed: bool = False                   # a FEED cutting into leftover face material

    @property
    def collides(self) -> bool:
        return self.hit_depth > HIT_DEPTH


def _drill_silhouette(tool) -> Polygon:
    """A drill as the screens draw it (geometry/tool_outline, Q9): tip at the
    controlled point (0, 0), conical point to the full diameter, body +Z."""
    from geometry.tool_outline import tool_outline
    from models.tool import InsertSpec
    spec = InsertSpec(orientation=9, nose_radius=tool.nose_radius, front_angle=0.0,
                      back_angle=0.0, shape="drill", ic=2.0 * tool.nose_radius,
                      point_angle=tool.tip_angle)
    return Polygon(tool_outline(spec).outline)


def _sweep(tool, pts, body):
    """What the tool sweeps on this move: the nose circle plus `body` (a
    ToolBody's cut for a feed, its contact for a rapid), or a drill's
    silhouette."""
    from models.tool import ToolType
    from validation.material_sweep import sweep
    if tool.tool_type == ToolType.DRILLING:
        # A drill is not a nose circle: a circle of radius D/2 about the tip
        # reaches D/2 ahead of the point (a false hit on every approach to a
        # clearance plane closer than D/2 to the face) and is wider than the
        # point's cone. Straight moves only (a drill never arcs).
        w = _drill_silhouette(tool)
        hulls = [Polygon(_translate(w, *a) + _translate(w, *b)).convex_hull
                 for a, b in zip(pts, pts[1:], strict=False)]
        return unary_union(hulls or [Polygon(_translate(w, *pts[0]))])
    off = nose_offset(tool)
    cpts = [(r + off[0], z + off[1]) for r, z in pts]
    R = max(tool.nose_radius, 1e-6)
    g = LineString(cpts).buffer(R, NOSE_QUAD_SEGS) if len(cpts) > 1 \
        else Point(cpts[0]).buffer(R, NOSE_QUAD_SEGS)
    if not body.is_empty:
        g = unary_union([g, sweep(body, pts) if len(pts) > 1
                         else Polygon(_translate(body, *pts[0]))])
    return g


def _depth(geom) -> float:
    """Diameter of the largest circle inside geom (0 for empty / slivers)."""
    import shapely
    # A piece too small in area to hold a circle of HIT_DEPTH can't be deeper:
    # skip the (costly) inscribed-circle search for contacts and slivers.
    floor = math.pi * HIT_DEPTH * HIT_DEPTH / 4.0
    if geom.is_empty or geom.area < floor:
        return 0.0
    parts = getattr(geom, "geoms", [geom])
    best = 0.0
    for g in parts:
        if g.geom_type != "Polygon" or g.area < floor:
            continue
        best = max(best, 2.0 * shapely.maximum_inscribed_circle(g, 1e-5).length)
    return best


def material_at_start(pr, mode_id: bool):
    """The material before the block runs, (r, z): the whole bar, raw up to
    its front face (validation/cut_regions.stock_polygon, models.stock.
    initial_material_rect). Owner ruling 2026-12-11 (audit 1.6) supersedes
    the 2026-11-12 rule that stock in front of Z0 stood only within the face
    passes' band: the operator chooses how much of the face to machine, and
    what is not faced stays as material for this check (leftover_at_start
    names it)."""
    from validation.cut_regions import stock_polygon
    return stock_polygon(pr.stock, mode_id)


def band_at_start(plan_results):
    """What the program's profile blocks face in front of their finished
    faces (validation/cut_regions.face_band_polygon), (r, z)."""
    from models.profile import MachiningMode
    from validation.cut_regions import face_band_polygon
    parts = [face_band_polygon(pr.stock, pr.profile.mode == MachiningMode.ID)
             for pr in plan_results]
    parts = [p for p in parts if not p.is_empty]
    return unary_union(parts) if parts else Polygon()


def leftover_at_start(plan_results):
    """The face material the program leaves in front of its faces by choice,
    (r, z): each profile block's leftover (validation/cut_regions.
    leftover_polygon) that no block of the program faces (band_at_start)."""
    from models.profile import MachiningMode
    from validation.cut_regions import leftover_polygon
    parts = [leftover_polygon(pr.stock, pr.profile.mode == MachiningMode.ID)
             for pr in plan_results]
    parts = [p for p in parts if not p.is_empty]
    if not parts:
        return Polygon()
    return unary_union(parts).difference(band_at_start(plan_results)).buffer(0)


FACE_EDGE_TOL = 1e-4      # in: polygon noise on the one-nose-radius strip


def beyond_face_edge(cut, band, nose_radius: float):
    """THE FACE-BAND-EDGE RULE (audit 1.6, decision 2026-12-11, option (a)).

    A feed that cuts into leftover face material within one nose radius of
    the face band's edge (Face limit X, or the facing-only rectangle's edge)
    is the face operation forming that edge - the nose of a face cut that
    stops at Face limit X takes its radius past it - not a collision. So the
    part of `cut` (a feed's sweep intersected with leftover face material)
    within nose_radius of `band` (band_at_start) is excused; what is
    returned is the rest, which the replay refuses when it is thicker than
    HIT_ERROR. Rapids into leftover are never excused. The one place this
    rule lives."""
    if cut.is_empty or band is None or band.is_empty:
        return cut
    return cut.difference(band.buffer(nose_radius + FACE_EDGE_TOL))


def check_rapids(gcode: str, plan_result) -> List[RapidReport]:
    """Every rapid of ONE profile block's program with what it hits and its clearance."""
    from models.profile import MachiningMode
    pr = plan_result
    mode_id = pr.profile.mode == MachiningMode.ID
    tools = {pr.tool.tool_number: pr.tool}
    ft = getattr(pr, "finish_tool", None)
    if ft is not None:
        tools[ft.tool_number] = ft
    moves = parse_canon(run_rs274(gcode, tools.values()))
    return _replay(moves, tools, material_at_start(pr, mode_id), leftover_at_start([pr]),
                   band_at_start([pr]))


def program_material(plan_results, ops=()):
    """Material before a multi-block program runs, (r, z).

    Union of every profile block's bar (material_at_start), minus the largest
    pilot hole any of them records (an OD block on a drilled bar usually leaves
    its pilot at 0). With no profile block, an approximation from the thread /
    groove blocks: ops = [(internal, diameter, lowest_z)] -> OD: solid to that
    diameter; ID: a 1" wall outside it; from Z0 to .25 past the lowest Z."""
    from models.profile import MachiningMode
    parts, r_pilot = [], 0.0
    for pr in plan_results:
        parts.append(material_at_start(pr, pr.profile.mode == MachiningMode.ID))
        r_pilot = max(r_pilot, pr.stock.pilot_hole_dia / 2.0)
    if not parts:
        for internal, dia, z_low in ops:
            r = dia / 2.0
            parts.append(box(r, z_low - 0.25, r + 1.0, 0.0) if internal
                         else box(0.0, z_low - 0.25, r, 0.0))
    if not parts:
        return Polygon()
    mat = unary_union(parts)
    if r_pilot > 0:
        mat = mat.difference(box(0.0, -1e3, r_pilot, 1e3))
    return mat


def check_program_rapids(gcode: str, tools: dict, material, ini_path: str | None = None,
                         tool_table: str | None = None, leftover=None,
                         band=None) -> List[RapidReport]:
    """Every rapid of the WHOLE (multi-block) program as LinuxCNC runs it, in
    order, against the material still there (debug campaign A4b/A4d): tool
    changes, block-to-block moves and thread / groove blocks included.
    tools: {number: ToolDef} for every tool the program loads.
    ini_path / tool_table: the machine's files (cut_regions.run_rs274); None = offline."""
    moves = parse_canon(run_rs274(gcode, tools.values(), ini_path, tool_table))
    unknown = sorted({mv.tool for mv in moves if mv.tool and mv.tool not in tools})
    if unknown:
        from validation.cut_regions import CutRegionsUnavailable
        raise CutRegionsUnavailable(
            f"the program loads T{', T'.join(map(str, unknown))} but the check has no "
            f"geometry for it")
    return _replay(moves, tools, material, leftover, band)


def _replay(moves, tools, remaining, leftover=None, band=None) -> List[RapidReport]:
    """Replay moves in order: feeds remove what they sweep, rapids are tested
    against what remains. Each tool's body (validation/tool_body) is in its
    own Q frame, so ID and OD work need no flag; a tier-2 envelope runs out
    past the material and every point of the program (reach_over).

    leftover: the face material the blocks leave in front of their faces by
    choice (leftover_at_start; owner ruling 2026-12-11). It is part of
    `remaining`; a rapid that runs into it is reported naming it, and so is a
    FEED that cuts into it (feed=True) beyond the face-band-edge rule
    (beyond_face_edge; band: band_at_start) - the leftover is material no
    move was planned to cut."""
    out: List[RapidReport] = []
    pending: list = []                 # feed sweeps not yet taken off `remaining`
    reach = reach_over(remaining, (mv.pts for mv in moves))
    bodies: dict = {}
    left = (Polygon() if leftover is None or leftover.is_empty
            else leftover.intersection(remaining).buffer(0))
    for mv in moves:
        t = tools.get(mv.tool)
        if t is None or t.is_reference:
            # A reference tool (F9) has no cutting edge to sweep: its moves are
            # not checked (reference_tool_findings says so) and remove nothing,
            # so the other tools are checked against MORE material, never less.
            continue
        from models.tool_policy import sweep_geometry_known
        if not sweep_geometry_known(t):
            # A REAL tool with no nose radius and no edge angles sweeps a
            # hairline: its rapids could never collide. Fail closed, as
            # cut_regions.compute_sections does (PR #19 review).
            from validation.cut_regions import CutRegionsUnavailable
            from models.tool import no_cutting_geometry_hint
            raise CutRegionsUnavailable(
                f"T{mv.tool} has no nose radius or edge angles in the tool table, so its "
                f"rapids can't be checked. " + no_cutting_geometry_hint(mv.tool))
        if mv.tool not in bodies:
            bodies[mv.tool] = tool_body(t, reach)
        body = bodies[mv.tool]
        sweep = _sweep(t, mv.pts, body.contact if mv.rapid else body.cut)
        if mv.rapid and pending:       # one boolean per run of feeds (same result, faster)
            remaining = remaining.difference(unary_union(pending))
            if not remaining.is_valid:
                remaining = remaining.buffer(0)
            pending = []
        if mv.rapid:
            hit = sweep.intersection(remaining)
            area, depth, b = hit.area, _depth(hit), None
            clear = 0.0 if depth > HIT_DEPTH else sweep.distance(remaining)
            assumed = ""
            if depth > HIT_DEPTH:
                x0, z0, x1, z1 = hit.bounds
                b = (2 * x0, 2 * x1, z0, z1)
            if depth > HIT_ERROR and body.tier == ENVELOPE:
                # Every tier-2 refusal says what the check assumed (PR #40
                # review): the whole body - the cut's .25 of edge as much as
                # the run-out beyond it - is an assumption when the size is
                # not on the card, so the operator is always told how to give
                # the check the real shape. The simple, honest rule.
                assumed = body.note
            out.append(RapidReport(len(out), mv.section, (2 * mv.pts[0][0], mv.pts[0][1]),
                                   (2 * mv.pts[-1][0], mv.pts[-1][1]), area, depth, clear, b,
                                   hit if depth > HIT_DEPTH else None,
                                   getattr(mv, "block", ""), assumed,
                                   _leftover_hit(hit, left, leftover) if depth > HIT_ERROR else ""))
        else:
            pending.append(sweep)
            if not left.is_empty:
                cut = beyond_face_edge(sweep.intersection(left), band, t.nose_radius)
                depth = _depth(cut)
                # Fail closed beyond the face-band-edge allowance (PR #41
                # review): no HIT_ERROR slack on leftover face material, only
                # the polygon-noise floor HIT_DEPTH.
                if depth > HIT_DEPTH:
                    x0, z0, x1, z1 = cut.bounds
                    out.append(RapidReport(len(out), mv.section,
                                           (2 * mv.pts[0][0], mv.pts[0][1]),
                                           (2 * mv.pts[-1][0], mv.pts[-1][1]), cut.area, depth,
                                           0.0, (2 * x0, 2 * x1, z0, z1), cut,
                                           getattr(mv, "block", ""), "",
                                           _leftover_hit(cut, left, leftover, HIT_DEPTH), True))
                left = left.difference(sweep).buffer(0)
    return out


def _leftover_hit(hit, left, leftover, floor: float = HIT_ERROR) -> str:
    """The leftover face material a move runs into, as operator text (its
    extent), or "" when the hit is not in it."""
    if left.is_empty or hit.is_empty or _depth(hit.intersection(left)) <= floor:
        return ""
    pieces = [g for g in getattr(leftover, "geoms", [leftover]) if g.intersects(hit)]
    x0, z0, x1, z1 = unary_union(pieces or [leftover]).bounds
    return f"X{2 * x0:.4f}-X{2 * x1:.4f}, Z{z0:.4f} to Z{z1:.4f}"


def operator_findings(reports: List[RapidReport]):
    """(errors, notes) in operator wording: every rapid hitting deeper than
    HIT_ERROR is an error; shallower hits (nose scallops) are one note."""
    errors, brushes = [], []
    for r in reports:
        if not r.collides:
            continue
        x0, x1, z0, z1 = r.hit_bounds
        where = f"X{x0:.4f}-X{x1:.4f} Z{z1:.4f} to Z{z0:.4f}"
        # A feed into leftover face material is refused at any depth past the
        # noise floor (it was already reported only beyond the face-band-edge
        # allowance); rapids keep the HIT_ERROR scallop allowance.
        if r.hit_depth > (HIT_DEPTH if r.feed else HIT_ERROR):
            where_in = f"{r.block}, {r.section}" if r.block else r.section
            move = "A feed" if r.feed else "A rapid"
            what = ("face material left in front of the face" if r.leftover
                    else "material that is still there")
            text = (f"{move} ({where_in}) from X{r.start[0]:.4f} Z{r.start[1]:.4f} to "
                    f"X{r.end[0]:.4f} Z{r.end[1]:.4f} runs {r.hit_depth:.4f} into {what}, "
                    f"near {where}.")
            if r.leftover and r.feed:
                # PR #41 review: moving the approach does not move a cut.
                text += (f" That face material ({r.leftover}) is outside the block's face "
                         "band, so no face pass removes it, and this cut runs into it. Widen "
                         "the face band (Face limit X, or the facing-only rectangle) so the "
                         "face passes remove it, or keep the cut out of it: Approach X / "
                         "X start and the profile's first point set where the roughing, "
                         "cleanup and finish start on the face.")
            elif r.leftover:
                text += (f" That face material ({r.leftover}) is outside the block's face "
                         "band, so no face pass removes it; widen the face band (Face limit X, "
                         "or the facing-only rectangle) or move the approach so the tool "
                         "clears it.")
            errors.append(text + (f" {r.assumed}" if r.assumed else ""))
        else:
            brushes.append(r)
    notes = []
    if brushes:
        deep = max(r.hit_depth for r in brushes)
        notes.append(f"{len(brushes)} rapid(s) brush material up to {deep:.4f} deep (e.g. the "
                     f"nose-radius scallops on a free bar end) - harmless.")
    return errors, notes


def summary(reports: List[RapidReport]) -> dict:
    """Counts for regression output: collisions, hit area, closest rapid."""
    feeds = [r for r in reports if r.feed]
    reports = [r for r in reports if not r.feed]
    hits = [r for r in reports if r.collides]
    clear = [r.clearance for r in reports if not r.collides]
    return {"rapids": len(reports), "collisions": len(hits), "leftover_feeds": len(feeds),
            "hit_area": sum(r.hit_area for r in hits),
            "max_depth": max((r.hit_depth for r in hits), default=0.0),
            "min_clearance": min(clear) if clear else None,
            "first_collision": (None if not hits else
                                {"section": hits[0].section, "start": hits[0].start,
                                 "end": hits[0].end, "area": hits[0].hit_area,
                                 "depth": hits[0].hit_depth,
                                 "bounds": hits[0].hit_bounds})}
