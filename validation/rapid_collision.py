"""Do the program's rapids touch material that is still there? (basic check)

Replays the G-code as LinuxCNC runs it (rs274, validation/cut_regions.py:
parse_canon) IN ORDER, keeping the material that remains:

    remaining = stock
    feed move  -> remaining -= what the insert sweeps (nose circle + insert outline)
    rapid move -> hit = (what the insert sweeps) & remaining     -> a COLLISION if not empty
                  clearance = distance from the insert sweep to remaining

The insert outline is cut_regions' wedge (front / back edge angles from the tool
table, WEDGE_LEN long); the holder beyond it is not modelled. Coordinates
(r, z) radius space; reported X values are diameters.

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

from models.stock import stock_front_z, face_inner_x, facing_rect
from validation.cut_regions import (NOSE_QUAD_SEGS, _translate, _wedge, nose_offset,
                                    parse_canon, run_rs274)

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


def _sweep(tool, pts, mode_id: bool):
    from models.tool import ToolType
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
    w = _wedge(tool, mode_id)
    if w is not None:
        hulls = [Polygon(_translate(w, *a) + _translate(w, *b)).convex_hull
                 for a, b in zip(cpts, cpts[1:])] or [Polygon(_translate(w, *cpts[0]))]
        g = unary_union([g] + hulls)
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
    """The material before the block runs, (r, z).

    Behind Z0: the bar, from the axis (OD) / pilot hole (ID) to the stock OD.
    In front of Z0 (up to Z start) only where the block FACES it: Z0 is the
    faced surface and Z start is a cushion that may be stock or air (owner
    2026-11-11); stock proud of Z0 means the operator faces it, so it lies
    within the face passes' band (OD: X start to the stock OD; ID: pilot hole
    to X start) and nowhere else (owner 2026-11-12, GCH bores: "the Z0 datum
    is the true face of the stock")."""
    st = pr.stock
    if facing_rect(st) is not None:            # a facing-only block (issue #26)
        from validation.cut_regions import stock_polygon
        return stock_polygon(st, mode_id)
    r_in = st.pilot_hole_dia / 2.0 if mode_id else 0.0
    R = st.diameter / 2.0
    body = box(r_in, st.z_end, R, 0.0)
    front = stock_front_z(st)
    # The block faces it with face passes, or (issue #26) with Finish with
    # Facing alone, where the cleanup takes the face; the band stops at the
    # block's Face limit X (X start for a StockDef without facing settings).
    facing = getattr(st, "facing", None)
    faces = bool(pr.face_passes) or (facing is not None and facing.finish_with_facing)
    if front > 0.0 and faces:
        inner = face_inner_x(st) / 2.0
        band = (box(r_in, 0.0, inner, front) if mode_id
                else box(inner, 0.0, R, front))
        body = unary_union([body, band])
    return body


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
    return _replay(moves, tools, material_at_start(pr, mode_id), lambda mv: mode_id)


ID_BLOCKS = ("id_profile", "grooving_id", "threading_id")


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
                         tool_table: str | None = None) -> List[RapidReport]:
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
    return _replay(moves, tools, material, lambda mv: mv.block in ID_BLOCKS)


def _replay(moves, tools, remaining, mode_of) -> List[RapidReport]:
    """Replay moves in order: feeds remove what they sweep, rapids are tested
    against what remains. mode_of(move) -> True for inside (ID) work."""
    out: List[RapidReport] = []
    pending: list = []                 # feed sweeps not yet taken off `remaining`
    for mv in moves:
        t = tools.get(mv.tool)
        if t is None or t.is_reference:
            # A reference tool (F9) has no cutting edge to sweep: its moves are
            # not checked (reference_tool_findings says so) and remove nothing,
            # so the other tools are checked against MORE material, never less.
            continue
        mode_id = mode_of(mv)
        if t.nose_radius < 1e-4 and _wedge(t, mode_id) is None:
            # A REAL tool with no nose radius and no edge angles sweeps a
            # hairline: its rapids could never collide. Fail closed, as
            # cut_regions.compute_sections does (PR #19 review).
            from validation.cut_regions import CutRegionsUnavailable
            from models.tool import no_cutting_geometry_hint
            raise CutRegionsUnavailable(
                f"T{mv.tool} has no nose radius or edge angles in the tool table, so its "
                f"rapids can't be checked. " + no_cutting_geometry_hint(mv.tool))
        sweep = _sweep(t, mv.pts, mode_id)
        if mv.rapid and pending:       # one boolean per run of feeds (same result, faster)
            remaining = remaining.difference(unary_union(pending))
            if not remaining.is_valid:
                remaining = remaining.buffer(0)
            pending = []
        if mv.rapid:
            hit = sweep.intersection(remaining)
            area, depth, b = hit.area, _depth(hit), None
            clear = 0.0 if depth > HIT_DEPTH else sweep.distance(remaining)
            if depth > HIT_DEPTH:
                x0, z0, x1, z1 = hit.bounds
                b = (2 * x0, 2 * x1, z0, z1)
            out.append(RapidReport(len(out), mv.section, (2 * mv.pts[0][0], mv.pts[0][1]),
                                   (2 * mv.pts[-1][0], mv.pts[-1][1]), area, depth, clear, b,
                                   hit if depth > HIT_DEPTH else None,
                                   getattr(mv, "block", "")))
        else:
            pending.append(sweep)
    return out


def operator_findings(reports: List[RapidReport]):
    """(errors, notes) in operator wording: every rapid hitting deeper than
    HIT_ERROR is an error; shallower hits (nose scallops) are one note."""
    errors, brushes = [], []
    for r in reports:
        if not r.collides:
            continue
        x0, x1, z0, z1 = r.hit_bounds
        where = f"X{x0:.4f}-X{x1:.4f} Z{z1:.4f} to Z{z0:.4f}"
        if r.hit_depth > HIT_ERROR:
            where_in = f"{r.block}, {r.section}" if r.block else r.section
            errors.append(f"A rapid ({where_in}) from X{r.start[0]:.4f} Z{r.start[1]:.4f} to "
                          f"X{r.end[0]:.4f} Z{r.end[1]:.4f} runs {r.hit_depth:.4f} into material "
                          f"that is still there, near {where}.")
        else:
            brushes.append(r)
    notes = []
    if brushes:
        deep = max(r.hit_depth for r in brushes)
        notes.append(f"{len(brushes)} rapid(s) brush material up to {deep:.4f} deep (e.g. the "
                     f"nose-radius scallops on a free bar end) - harmless.")
    return errors, notes


def reference_tool_findings(tools: dict):
    """(errors, notes) for the reference tools a program loads (feature F9).

    A reference tool's moves are left out of the gouge / rapid checks (they
    sweep nothing that can be modelled), so the operator is told which tool and
    why. A tool marked as a reference that HAS a cutting geometry (nose radius
    or edge angles) is an error: the mark would take a cutting tool out of the
    checks."""
    from models.tool import REFERENCE_TYPE, reference_insert_warning
    errors, notes = [], []
    for n in sorted(tools):
        t = tools[n]
        if getattr(t, "reference_insert_on_real_tool", False):
            notes.append(reference_insert_warning(n))
        if not t.is_reference:
            continue
        if t.nose_radius > 0.0 or t.front_angle != 0.0 or t.back_angle != 0.0:
            errors.append(
                f"T{n} is a {REFERENCE_TYPE} tool (its Tools-tab type) but the tool table gives "
                f"it a cutting geometry (nose R{t.nose_radius:.4f}, edge angles "
                f"{t.front_angle:.1f}/{t.back_angle:.1f}). Reference tools are not gouge- or "
                f"rapid-checked, so a tool that cuts must not be one. Set T{n}'s real tool type "
                f"in the Tools tab, or remove D, I and J from its tool table row.")
        else:
            notes.append(
                f"T{n} is a reference tool (type '{REFERENCE_TYPE}'): it has no cutting "
                f"edge, so its moves were NOT checked for gouges or rapids into material. "
                f"Any other tool in the program was checked, as if T{n} had removed nothing. "
                f"Make sure T{n}'s moves run clear of the part.")
    return errors, notes


def summary(reports: List[RapidReport]) -> dict:
    """Counts for regression output: collisions, hit area, closest rapid."""
    hits = [r for r in reports if r.collides]
    clear = [r.clearance for r in reports if not r.collides]
    return {"rapids": len(reports), "collisions": len(hits),
            "hit_area": sum(r.hit_area for r in hits),
            "max_depth": max((r.hit_depth for r in hits), default=0.0),
            "min_clearance": min(clear) if clear else None,
            "first_collision": (None if not hits else
                                {"section": hits[0].section, "start": hits[0].start,
                                 "end": hits[0].end, "area": hits[0].hit_area,
                                 "depth": hits[0].hit_depth,
                                 "bounds": hits[0].hit_bounds})}
