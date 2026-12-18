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
from validation.inscribed_depth import (ABOVE, AT_OR_BELOW, UNRESOLVED, VERDICTS, best_depth,
                                        deeper, depth_verdict)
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
                                         # deeper than the rule allows; hit_depth is
                                         # then its thickness normal to the feed
    doc_dia: float = 0.0                 # the DOC it was held to (DIAMETER), feeds only
    # The verdicts (validation/inscribed_depth): is the hit proven deeper than
    # HIT_DEPTH (contact) / than the move's error rule (exceeds), proven not,
    # or unresolved? Decisions use these, never hit_depth (a lower bound,
    # shown only). Every report must carry both (no default verdict).
    contact: str = ""
    exceeds: str = ""

    def __post_init__(self):
        if self.contact not in VERDICTS or self.exceeds not in VERDICTS:
            raise ValueError(f"RapidReport needs contact / exceeds verdicts from "
                             f"{VERDICTS}, got {self.contact!r} / {self.exceeds!r}")

    @property
    def collides(self) -> bool:
        """Touches material (fail closed: an unresolved contact counts)."""
        return deeper(self.contact)

    @property
    def error(self) -> bool:
        """Stops Generate: proven deeper than the rule allows, or unresolved."""
        return self.collides and deeper(self.exceeds)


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
    """Diameter of the largest circle PROVEN to fit inside geom (a lower bound,
    0 for empty / slivers thinner than HIT_DEPTH): for showing a depth only.
    Every decision uses _verdict (validation/inscribed_depth)."""
    return best_depth(geom, HIT_DEPTH)


def _verdict(geom, floor: float):
    """Is geom deeper than floor: ABOVE / AT_OR_BELOW / UNRESOLVED, with the
    proven depth (inscribed_depth.depth_verdict)."""
    return depth_verdict(geom, floor, noise=HIT_DEPTH)


def contact_verdict(region, material, floor: float = HIT_ERROR):
    """(the material in `region`, its verdict against `floor`): contact()
    with the reason kept, so a caller can say when clearance could not be
    established (UNRESOLVED) rather than that it was cut."""
    g = region.intersection(material)
    return g, _verdict(g, floor)


def contact(region, material, floor: float = HIT_ERROR):
    """The material in `region` when it is deeper than `floor`, else empty:
    the gate's contact rule - a rapid is refused past HIT_ERROR
    (operator_findings). The facing-only check judges its own feed hits by
    the same rule (audit 1.5), so no second threshold exists. Fail closed: a
    depth that can't be proven at or below the floor is a contact."""
    g, v = contact_verdict(region, material, floor)
    return g if deeper(v) else Polygon()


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


FACE_EDGE_TOL = 1e-4      # in: polygon noise on the one-nose-radius strip and on
                          # the depth-of-cut comparison


def leftover_doc_dia(plan_results) -> float:
    """The depth of cut (DIAMETER, the DOC field) a feed may take of the
    program's leftover face material: the profile blocks' roughing DOC
    (RoughingParams.doc_dia; face passes step by it too). 0 with no profile
    block. shortcut: one DOC per program, the smallest of its profile blocks
    (fail closed); make it per block if a multi-block program with mixed DOCs
    is refused by it."""
    docs = [pr.roughing_params.doc_dia for pr in plan_results
            if getattr(pr, "roughing_params", None) is not None]
    return min(docs) if docs else 0.0


def beyond_face_edge(cut, band, nose_radius: float):
    """The part of `cut` (a feed's sweep intersected with leftover face
    material) more than one nose radius from the face band (band_at_start):
    the face-band-edge clause of leftover_feed_refused."""
    if cut.is_empty or band is None or band.is_empty:
        return cut
    return cut.difference(band.buffer(nose_radius + FACE_EDGE_TOL))


def cut_thickness(cut, pts, segment_sweep) -> float:
    """How thick a feed's cut into leftover face material is: the extent of
    the cut NORMAL to the feed direction (owner ruling 2026-12-14). For a
    straight feed, the cut projected on the feed's normal. For an arc (a
    densified polyline) the largest such extent over its segments, each
    segment's share of the cut being what that segment's own sweep
    (segment_sweep([a, b])) covers. Disjoint pieces under the tool count
    with the gap between them (fail closed). Inches, radius space."""
    best = 0.0
    for a, b in zip(pts, pts[1:], strict=False):
        dx, dz = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dz)
        if L < 1e-12:
            continue
        piece = cut if len(pts) == 2 else cut.intersection(segment_sweep([a, b]))
        coords = [p for g in getattr(piece, "geoms", [piece])
                  if g.geom_type == "Polygon" and not g.is_empty for p in g.exterior.coords]
        if coords:
            proj = [(-dz * x + dx * z) / L for x, z in coords]
            best = max(best, max(proj) - min(proj))
    return best


def leftover_feed_refused(cut, band, nose_radius: float, doc_dia: float, pts,
                          segment_sweep):
    """THE LEFTOVER-FEED RULE: may this feed cut this leftover face material?
    The one place it lives (audit 1.6; owner rulings 2026-12-11 and
    2026-12-14). Returns (refused, thickness).

    `cut` is the feed's sweep intersected with the leftover face material
    still standing: the bar's front outside every face band, raw up to Stock
    face Z, which the operator chose not to face. The feed may cut it when
    EITHER clause holds:

    1. Face-band edge (decision 2026-12-11, option (a)): the whole cut lies
       within one nose radius of the face band (Face limit X, or the
       facing-only rectangle's edge). That is the face operation forming the
       edge - the nose of a face cut, or of Finish with Facing coming down,
       at Face limit X takes its radius past it.
    2. Depth of cut (2026-12-14): the cut's thickness normal to the feed
       (cut_thickness) is at most the block's DOC. The DOC field is a
       DIAMETER and the thickness is material on the radius, so they are
       compared as doc_dia / 2 (DOC .060 dia: .030). Every feed of the block
       - face, rough, cleanup, finish - is held to the ROUGHING DOC
       (leftover_doc_dia): a cleanup or finish cut is meant to take only the
       allowance, so one that takes leftover deeper than the roughing DOC is
       refused.

    No double allowance: the thickness in clause 2 is measured on the WHOLE
    cut, the face-band-edge strip included, so a cut is allowed one nose
    radius at the band edge or one DOC, never the strip plus a DOC. Clause
    1 decides only when the DOC is smaller than the nose radius (e.g. DOC
    .020 dia = .010 with a .016 nose). Material thinner than HIT_DEPTH is
    polygon noise. Rapids are not judged here: a rapid into leftover is
    refused past the HIT_ERROR scallop allowance, as into any material."""
    # Fail closed: only a PROVEN at-or-below HIT_DEPTH skips the rule.
    if _verdict(cut, HIT_DEPTH).verdict == AT_OR_BELOW:
        return False, 0.0
    if _verdict(beyond_face_edge(cut, band, nose_radius), HIT_DEPTH).verdict == AT_OR_BELOW:
        return False, 0.0
    t = cut_thickness(cut, pts, segment_sweep)
    return t > doc_dia / 2.0 + FACE_EDGE_TOL, t


def roughing_leftover_refusal(tool_moves, stock, mode_id: bool, tool,
                              doc_dia: float) -> Optional[RapidReport]:
    """The first ROUGHING feed that the leftover-feed rule (leftover_feed_refused)
    refuses, or None: the face-band settings check's question (owner rulings
    2026-12-14; validation/pre_planning_validator.
    validate_face_band_reaches_profile) - would roughing really have to cut the
    unfaced face deeper than the rule allows?

    tool_moves: the block's planned moves in order (pipeline Step 9, ToolMove,
    X diameter). The face passes, roughing passes and the links between them
    run with cutter comp off, so these are the tip path the writer emits and
    LinuxCNC runs - the same path the G-code check (check_rapids) replays
    later. They are replayed from the bar here up to the first cleanup /
    finish move (comp on: that path is LinuxCNC's to compute, and the G-code
    check judges it). Face feeds remove what they cut, including the nose's
    reach into the leftover at the band edge; roughing and link feeds are
    judged. Rapids are not judged here (the G-code check does)."""
    from validation.cut_regions import stock_polygon
    start = _planned_leftover(stock, mode_id)
    if start is None:
        return None
    band, leftover = start
    canon = _rough_canon(tool_moves, tool)
    for r in _replay(canon, {tool.tool_number: tool}, stock_polygon(stock, mode_id),
                     leftover, band, doc_dia):
        if r.feed and r.section == "rough":
            return r
    return None


def contour_leftover_refusal(tool_moves, contour_passes, stock, mode_id: bool, tool,
                             finish_tool, doc_dia: float) -> Optional[RapidReport]:
    """The first CLEANUP / FINISH feed that the leftover-feed rule
    (leftover_feed_refused) refuses, or None: the profile-face settings
    check's question (issue #49, owner ruling 2026-12-16; validation/
    pre_planning_validator.validate_profile_face_is_faced) - would the
    contour passes have to cut the unfaced face deeper than the rule allows?

    The face and roughing moves are replayed first, as roughing_leftover_refusal
    does (a refusal there is the face-band check's), then every cleanup and
    finish pass from its planned comp contour (pass.comp_contour,
    planners/comp_contour.py) as the writer emits it (outputs/gcode_writer.
    _emit_contour_pass): the comp entry from the clearance Z (collinear with
    the first cut, or straight down and onto the face start), the contour,
    the lead-out; a later finish pass's planned link before it, and the last
    cleanup pass's retract. The comp-off feed in at the clearance Z is left
    out: that Z is the approach Z, never below the raw face (models.stock.
    stock_front_z), so it cuts none of the leftover. Rapids are not judged
    and remove nothing (the G-code check judges them).

    shortcut: the comp-on moves are taken as the tip path (nose centre = the
    programmed point + nose_centre_offset), as with cutter comp off.
    LinuxCNC's G41/G42 path puts the nose centre one nose radius off the
    programmed path along its normal: the same point on the radial and axial
    moves that cut the face (the -Z entry and the face along Z0), up to
    ~.3 R apart on a slope or an arc. The G-code check with LinuxCNC's own
    rs274 stays the record behind this settings check; build the comp offset
    here if tests/unit/test_profile_face_settings.py's rs274 agreement test
    ever finds a case it decides differently."""
    from models.moves import MoveType, PassType
    from validation.cut_regions import CanonMove, stock_polygon
    start = _planned_leftover(stock, mode_id)
    if start is None:
        return None
    band, leftover = start
    canon = _rough_canon(tool_moves, tool)
    tools = {tool.tool_number: tool, finish_tool.tool_number: finish_tool}
    cleanups = [p for p in contour_passes if p.pass_type == PassType.CLEANUP]
    finishes = [p for p in contour_passes if p.pass_type == PassType.FINISH]
    pos = None

    def to(section, t, x, z, mv=None, rapid=False):
        """Move the tip to (x, z), X diameter: a feed (an arc when mv is
        one), or a rapid; zero-length moves are not emitted."""
        nonlocal pos
        end = (x / 2.0, z)
        if pos is not None and (abs(end[0] - pos[0]) > 1e-9 or abs(end[1] - pos[1]) > 1e-9):
            canon.append(CanonMove(section, t.tool_number, rapid, _planned_pts(pos, end, mv), ""))
        pos = end

    def planned(section, t, mv):
        to(section, t, mv.x, mv.z, mv, mv.move_type == MoveType.RAPID)

    for section, t, passes in (("cleanup", tool, cleanups), ("finish", finish_tool, finishes)):
        for n, p in enumerate(passes):
            plan = p.comp_contour
            if plan is None:
                continue
            if section == "finish" and n > 0:
                for mv in p.approach_moves:
                    planned(section, t, mv)
            (ex, ez), (px, pz) = plan.entry, plan.start
            pos = None                       # reached by rapids, comp off
            if plan.collinear:
                to(section, t, ex, ez, rapid=True)
            else:
                to(section, t, ex, plan.z_clear, rapid=True)
                to(section, t, ex, pz)
            if plan.collinear or plan.face_entry:
                to(section, t, px, pz)
            for mv in plan.contour:
                planned(section, t, mv)
            if plan.lead_out is not None:
                to(section, t, *plan.lead_out)
        if section == "cleanup" and cleanups:
            for mv in cleanups[-1].retract_moves or ():
                planned(section, t, mv)
    for r in _replay(canon, tools, stock_polygon(stock, mode_id), leftover, band, doc_dia):
        if r.feed and r.section in ("cleanup", "finish"):
            return r
    return None


def _planned_leftover(stock, mode_id: bool):
    """(band, leftover) of the planned-move replays, (r, z): what the block
    faces (face_band_polygon) and the face material outside it (leftover_
    polygon), or None when nothing is left in front of the face."""
    from validation.cut_regions import face_band_polygon, leftover_polygon
    band = face_band_polygon(stock, mode_id)
    leftover = leftover_polygon(stock, mode_id)
    if leftover.is_empty:
        return None
    if not band.is_empty:
        leftover = leftover.difference(band).buffer(0)
    return band, leftover


def _rough_canon(tool_moves, tool):
    """The block's face and roughing feeds as the writer emits them, comp off
    (the tip path), for the planned-move replays (roughing_leftover_refusal):
    up to the last roughing move, before the first cleanup / finish move."""
    from models.moves import MoveType, PassType
    from validation.cut_regions import CanonMove
    moves = []
    for mv in tool_moves:
        if mv.pass_type in (PassType.CLEANUP, PassType.FINISH):
            break
        moves.append(mv)
    last_face = max((i for i, mv in enumerate(moves) if mv.pass_type == PassType.FACE),
                    default=-1)
    # the links after the last roughing move lead into the cleanup / finish,
    # whose approach the comp-contour planner decides: not roughing
    last_rough = max((i for i, mv in enumerate(moves) if mv.pass_type == PassType.ROUGH),
                     default=-1)
    moves = moves[:last_rough + 1]
    canon, prev, before = [], None, None
    for i, mv in enumerate(moves):
        end = (mv.x / 2.0, mv.z)
        # The writer emits the face passes' own approaches and retracts (from
        # the bar's edge, at the pass Z), not the face transitions: a face
        # pass's first move only positions, and the links between face
        # passes are not cuts. From the last face move on, the moves are
        # what the writer emits (the roughing links and passes).
        if mv.pass_type == PassType.FACE:
            cuts = before is not None and before.pass_type == PassType.FACE \
                and before.pass_index == mv.pass_index
        else:
            cuts = i > last_face
        before = mv
        if cuts and prev is not None and mv.move_type not in (MoveType.RAPID, MoveType.DWELL):
            section = "face" if mv.pass_type == PassType.FACE else "rough"
            canon.append(CanonMove(section, tool.tool_number, False,
                                   _planned_pts(prev, end, mv), ""))
        prev = end
    return canon


def _planned_pts(prev, end, mv):
    """The tip path (r, z) of a planned move from prev to end: an arc densified
    on its centre (center_i / center_k), else the straight line."""
    from models.moves import MoveType
    from validation.post_planning_validator import _densify_arc_move
    if mv is not None and mv.move_type in (MoveType.ARC_CW, MoveType.ARC_CCW):
        segs = _densify_arc_move(prev[0], prev[1], end[0], end[1], mv)
        return [segs[0].coords[0]] + [s.coords[1] for s in segs]
    return [prev, end]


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
                   band_at_start([pr]), leftover_doc_dia([pr]))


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
                         band=None, doc_dia: float = 0.0) -> List[RapidReport]:
    """Every rapid of the WHOLE (multi-block) program as LinuxCNC runs it, in
    order, against the material still there (debug campaign A4b/A4d): tool
    changes, block-to-block moves and thread / groove blocks included.
    tools: {number: ToolDef} for every tool the program loads.
    ini_path / tool_table: the machine's files (cut_regions.run_rs274); None = offline.
    leftover / band / doc_dia: leftover_at_start, band_at_start, leftover_doc_dia."""
    moves = parse_canon(run_rs274(gcode, tools.values(), ini_path, tool_table))
    unknown = sorted({mv.tool for mv in moves if mv.tool and mv.tool not in tools})
    if unknown:
        from validation.cut_regions import CutRegionsUnavailable
        raise CutRegionsUnavailable(
            f"the program loads T{', T'.join(map(str, unknown))} but the check has no "
            f"geometry for it")
    return _replay(moves, tools, material, leftover, band, doc_dia)


def _replay(moves, tools, remaining, leftover=None, band=None,
            doc_dia: float = 0.0) -> List[RapidReport]:
    """Replay moves in order: feeds remove what they sweep, rapids are tested
    against what remains. Each tool's body (validation/tool_body) is in its
    own Q frame, so ID and OD work need no flag; a tier-2 envelope runs out
    past the material and every point of the program (reach_over).

    leftover: the face material the blocks leave in front of their faces by
    choice (leftover_at_start; owner ruling 2026-12-11). It is part of
    `remaining`; a rapid that runs into it is reported naming it, and so is a
    FEED that cuts into it (feed=True) when the leftover-feed rule refuses it
    (leftover_feed_refused; band: band_at_start; doc_dia: leftover_doc_dia)."""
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
            touch = _verdict(hit, HIT_DEPTH)
            over = (_verdict(hit, HIT_ERROR) if deeper(touch)
                    else touch._replace(floor=HIT_ERROR))
            area, depth, b = hit.area, max(touch.depth, over.depth), None
            clear = 0.0 if deeper(touch) else sweep.distance(remaining)
            assumed = ""
            if deeper(touch):
                x0, z0, x1, z1 = hit.bounds
                b = (2 * x0, 2 * x1, z0, z1)
            if deeper(over) and body.tier == ENVELOPE:
                # Every tier-2 refusal says what the check assumed (PR #40
                # review): the whole body - the cut's .25 of edge as much as
                # the run-out beyond it - is an assumption when the size is
                # not on the card, so the operator is always told how to give
                # the check the real shape. The simple, honest rule.
                assumed = body.note
            out.append(RapidReport(len(out), mv.section, (2 * mv.pts[0][0], mv.pts[0][1]),
                                   (2 * mv.pts[-1][0], mv.pts[-1][1]), area, depth, clear, b,
                                   hit if deeper(touch) else None,
                                   getattr(mv, "block", ""), assumed,
                                   _leftover_hit(hit, left, leftover) if deeper(over) else "",
                                   contact=touch.verdict, exceeds=over.verdict))
        else:
            pending.append(sweep)
            if not left.is_empty:
                cut = sweep.intersection(left)
                refused, thick = leftover_feed_refused(
                    cut, band, t.nose_radius, doc_dia, mv.pts,
                    lambda seg, _t=t, _b=body: _sweep(_t, seg, _b.cut))
                if refused:
                    x0, z0, x1, z1 = cut.bounds
                    out.append(RapidReport(len(out), mv.section,
                                           (2 * mv.pts[0][0], mv.pts[0][1]),
                                           (2 * mv.pts[-1][0], mv.pts[-1][1]), cut.area, thick,
                                           0.0, (2 * x0, 2 * x1, z0, z1), cut,
                                           getattr(mv, "block", ""), "",
                                           _leftover_hit(cut, left, leftover, HIT_DEPTH), True,
                                           doc_dia, contact=ABOVE, exceeds=ABOVE))
                left = left.difference(sweep).buffer(0)
    return out


def _leftover_hit(hit, left, leftover, floor: float = HIT_ERROR) -> str:
    """The leftover face material a move runs into, as operator text (its
    extent), or "" when the hit is not in it."""
    if left.is_empty or hit.is_empty or not deeper(_verdict(hit.intersection(left), floor)):
        return ""
    pieces = [g for g in getattr(leftover, "geoms", [leftover]) if g.intersects(hit)]
    x0, z0, x1, z1 = unary_union(pieces or [leftover]).bounds
    return f"X{2 * x0:.4f}-X{2 * x1:.4f}, Z{z0:.4f} to Z{z1:.4f}"


def hit_words(r: RapidReport) -> str:
    """How deep a refused hit is, in operator words: the proven depth, or for
    an UNRESOLVED one what is proven and that the rest is not (never a
    measured exceedance)."""
    if r.exceeds == UNRESOLVED:
        return (f"at least {r.hit_depth:.4f} (not proven within the {HIT_ERROR:.4f} "
                "allowed)")
    return f"{r.hit_depth:.4f}"


def operator_findings(reports: List[RapidReport]):
    """(errors, notes) in operator wording: every rapid hitting deeper than
    HIT_ERROR is an error; shallower hits (nose scallops) are one note."""
    errors, brushes = [], []
    for r in reports:
        if not r.collides:
            continue
        x0, x1, z0, z1 = r.hit_bounds
        where = f"X{x0:.4f}-X{x1:.4f} Z{z1:.4f} to Z{z0:.4f}"
        # A feed is reported only when the leftover-feed rule refuses it
        # (leftover_feed_refused), so every feed report is an error; rapids
        # keep the HIT_ERROR scallop allowance. The verdict decides (r.error),
        # never hit_depth: an UNRESOLVED depth is an error too, said as such.
        if r.error:
            where_in = f"{r.block}, {r.section}" if r.block else r.section
            move = "A feed" if r.feed else "A rapid"
            what = ("face material left in front of the face" if r.leftover
                    else "material that is still there")
            ends = (f"{move} ({where_in}) from X{r.start[0]:.4f} Z{r.start[1]:.4f} to "
                    f"X{r.end[0]:.4f} Z{r.end[1]:.4f}")
            if r.feed:
                # leftover_feed_refused: thicker than the block's DOC (owner
                # ruling 2026-12-14). Moving the approach does not move a cut.
                text = (f"{ends} takes {r.hit_depth:.4f} of {what} (measured across the "
                        f"feed), deeper than the block's depth of cut {r.doc_dia / 2:.4f} on "
                        f"the radius (DOC {r.doc_dia:.4f} dia), near {where}. That face "
                        f"material ({r.leftover}) is outside the block's face band, so no "
                        "face pass removes it. Widen the face band (Face limit X, or the "
                        "facing-only rectangle) so the face passes remove it, or change X "
                        "start / the profile's first point so the cut stays out of it.")
                errors.append(text)
                continue
            if r.exceeds == UNRESOLVED:
                text = (f"{ends} runs into {what}, near {where}, and the check could not prove "
                        f"whether it is deeper than the {HIT_ERROR:.4f} allowed (at least "
                        f"{r.hit_depth:.4f} is proven). It is not handed on unless proven.")
            else:
                text = f"{ends} runs {r.hit_depth:.4f} into {what}, near {where}."
            if r.leftover:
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
    unresolved = [r for r in reports if r.collides and r.exceeds == UNRESOLVED]
    clear = [r.clearance for r in reports if not r.collides]
    return {"rapids": len(reports), "collisions": len(hits), "leftover_feeds": len(feeds),
            "errors": sum(r.error for r in reports), "unresolved": len(unresolved),
            "hit_area": sum(r.hit_area for r in hits),
            "max_depth": max((r.hit_depth for r in hits), default=0.0),
            "min_clearance": min(clear) if clear else None,
            "first_collision": (None if not hits else
                                {"section": hits[0].section, "start": hits[0].start,
                                 "end": hits[0].end, "area": hits[0].hit_area,
                                 "depth": hits[0].hit_depth,
                                 "bounds": hits[0].hit_bounds})}
