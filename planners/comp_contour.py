"""Cutter-comp contour planning: how a cleanup / finish contour is entered,
cut and left under G41/G42 (planned here, emitted by outputs/gcode_writer.py).

Moved out of the G-code writer 2026-11-12 (hand-math inquiry C3): these are
CAM decisions about where the tool goes, so they belong before output, where
the pipeline can see them and the writer only formats them. The rules are the
writer's, unchanged (each one's history is in its comment):

  * the contour start skips approach artefacts at the head of the pass (ID
    face leads, an OD drop onto the face, a lead over an already-finished face);
  * comp entry: straight down the wall line; for an OD contour starting with
    a face (or at the centre) one nose radius before the start (+.002 past
    centre); collinear with a sloped first cut, except an OD face chamfer
    approached from an X start outside it: straight down onto its start
    (owner 2026-12-10);
  * a sliver first move is protected by ending the entry higher, in air;
  * arc pieces are re-joined (the kernel splits arcs <= 90 deg);
  * concave arcs no larger than the nose radius are cut as sharp corners;
  * a comp lead-out stops the nose at the contour end when material lies
    beyond it (kernel point-in-face queries, supplied by the pipeline);
  * line-line corners LinuxCNC comp cannot reach are refused here.

Geometry answers come from the kernel (a sharpened corner = the kernel's
line intersection); what remains is move arithmetic (directions, back-off
along a move) and check_concave_corners, which predicts LinuxCNC's OWN comp
arithmetic (R*tan(turn/2)) rather than part geometry. The closed-form sliver and
collinearity tests are owner-approved hand-math exceptions (marked HAND-MATH
EXCEPTION; listed in .kiro/steering/architecture-rules.md).

Points are (X diameter, Z).
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Callable, List, Optional, Tuple

from geometry.kernel import line_intersection, short_sweep
from models.constants import CONTOUR_FEED_IN_DIA  # noqa: F401  (documented: the writer's feed-in)
from models.moves import MoveType
from models.results import CompContour, SharpenedCorner
from models.tool import ToolDirection, nose_centre_offset

Point = Tuple[float, float]

# How far past the centreline the nose goes when a contour starts at X0, on
# top of the nose radius (owner 2026-11-11).
CENTRE_OVERSHOOT = 0.002
# Extra length of the comp entry / lead-out move beyond 2 x TNR (inches).
COMP_ENTRY_MARGIN = 0.010
# A straight-down entry onto an OD face chamfer stands while the sliver it
# leaves at the face/chamfer edge is below this (owner 2026-12-10, inches).
EDGE_SLIVER_LIMIT = 0.002
# A concave arc this close to the nose radius (or smaller) has no usable
# cutter-comp offset path (offset radius <= 0.0001").
SMALL_CONCAVE_ARC_MARGIN = 0.0001
_ARCS = (MoveType.ARC_CW, MoveType.ARC_CCW)


def comp_code_for(direction, is_id: bool) -> str:
    """G41/G42 for a tool direction and side (LinuxCNC G18 lathe rules)."""
    if direction == ToolDirection.NEUTRAL:
        return "G40"
    right_code, left_code = ("G41", "G42") if is_id else ("G42", "G41")
    return right_code if direction == ToolDirection.RIGHT else left_code


def _turns_left(move_type) -> bool:
    """Does this arc turn left in LinuxCNC's G18 plane (G03)? (outputs/gcode_dialect:
    internal ARC_CW is written as G03.)"""
    return move_type == MoveType.ARC_CW


def plan_comp_contour(moves, start: Point, tool, is_id: bool, z_clear_stock: float,
                      face_at_z0: bool, label: str,
                      part_contains: Optional[Callable[[Point], bool]] = None,
                      stock_contains: Optional[Callable[[Point], bool]] = None,
                      id_face_leg: bool = False) -> CompContour:
    """The comp plan of one contour pass starting from ``start``.

    ``part_contains`` / ``stock_contains`` say whether a point is strictly
    inside the finished part / the stock (kernel queries in the pipeline);
    without them no lead-out is planned. Raises ValueError for contours
    LinuxCNC comp cannot cut (small concave arc not between lines, a line too
    short before a concave corner).

    ``id_face_leg`` (issue #26, ID Finish with Facing): the pass's radial lead
    in from Face limit X is the face cut, not air across the bore mouth. It is
    kept and entered like the OD face: one nose radius beyond its start.
    """
    sx, sz = start
    has_tnr = tool.nose_radius > 0.0001
    comp_code = comp_code_for(tool.direction, is_id) if has_tnr else "G40"
    r = tool.nose_radius if has_tnr else 0.0
    moves = list(moves)

    # Contour start: skip approach artefacts at the head of the pass.
    k, px, pz = 0, sx, sz
    od_air_lead = False          # an OD inward lead from X start was skipped as air
    while k < len(moves) and moves[k].move_type in (MoveType.FEED, MoveType.RAPID):
        mv = moves[k]
        if abs(mv.x - px) < 1e-9 and abs(mv.z - pz) < 1e-9:   # zero length
            k += 1
            continue
        radial = abs(mv.z - pz) < 1e-9 and abs(mv.x - px) > 1e-9
        # ID lead across the mouth from the approach height (Z0+.001) down
        # to the contour start is air too, though not exactly radial. Kept,
        # comp treated it as a wall and stopped the nose short of a mouth
        # chamfer (up to .005 left proud; G-code section check 2026-11-11).
        near_radial = (abs(mv.z - pz) <= 0.002 and abs(mv.x - px) / 2.0 > 5.0 * abs(mv.z - pz)
                       and abs(mv.x - px) > 1e-9)
        # The same mouth lead on a nearly-closed bore is too steep for that
        # 5:1 ratio and was left in as a cut: opening .193 to .194 leads
        # .0005 out while dropping .001 in Z, so it read as axial. The nose
        # cannot resolve a lead this short in any case - it is shorter than
        # its own radius, so the nose sweeps the whole of it entering down the
        # wall - while comp WILL abort on the corner at its end ("straight
        # feed in concave corner cannot be reached", owner's .194 bore
        # 2026-11-19). Below the nose radius, at or in front of the face, it
        # is the same air lead and goes the same way.
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the length of an ID mouth lead (math.hypot in radius space), compared
        #     with the nose radius to treat a lead shorter than the nose as air.
        #   Kernel equivalent: Edge.make_line(start, end).length (BRepGProp).
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_mouth_lead_vs_kernel_length
        #   To remove: take the length from that kernel edge.
        lead_len = math.hypot((mv.x - px) / 2.0, mv.z - pz)
        short_mouth_lead = (lead_len < r and abs(mv.x - px) > 1e-9
                            and mv.z >= -1e-9 and pz >= -1e-9)
        if is_id and id_face_leg:
            break                         # the face cut starts here (issue #26)
        if is_id and (near_radial or short_mouth_lead) and not radial:
            radial = True
        # OD with the face already at Z0 (operator Z start <= allowance, no stock in front):
        # a lead moving INWARD from X start to the contour start runs over the
        # finished face in air. Kept, comp treated it as a wall and stopped the
        # nose short of a face chamfer (the ID mouth-chamfer problem, mirrored).
        # Such a lead at or in front of Z0 (OD X start outside the first point,
        # issue #24) is skipped the same way: it is approach motion, never cut;
        # the entry comes down from the clearance Z at the contour start. Kept
        # as a cut, comp made the corner at the contour start an inside corner
        # and the nose stopped short of a face chamfer or rounded edge (CI
        # 2026-12-09, the finish pass left up to .03 of the chamfer's
        # allowance). With stock in front of Z0 it is NOT air (owner ruling
        # 2026-12-11, audit 1.6, superseding 2026-11-12: the whole bar is raw up
        # to Stock face Z, validation/rapid_collision.material_at_start): outside
        # the face band raw face stands there, and the entry comes down through
        # it. That is judged by the leftover-feed rule: before planning ends by
        # the settings checks (validation/pre_planning_validator.
        # validate_face_band_reaches_profile, validate_profile_face_is_faced;
        # issue #49), then by the G-code check (rapid_collision.check_rapids).
        mostly_radial = abs(mv.x - px) / 2.0 > 5.0 * abs(mv.z - pz)
        in_front = pz >= -1e-9 and mv.z >= -1e-9
        if not is_id and mostly_radial and mv.x < px - 1e-9 and (face_at_z0 or in_front):
            px, pz = mv.x, mv.z
            k += 1
            od_air_lead = True
            continue
        tiny_axial = abs(mv.x - px) < 1e-9 and 0 < abs(mv.z - pz) < max(2.0 * r, 0.005)
        nxt_radial = (k + 1 < len(moves) and abs(moves[k + 1].z - mv.z) < 1e-9)
        if is_id and radial:                      # ID face lead: air
            px, pz = mv.x, mv.z
            k += 1
            continue
        if not is_id and tiny_axial and nxt_radial:   # OD drop onto the face
            px, pz = mv.x, mv.z
            k += 1
            continue
        break
    first = moves[k] if k < len(moves) else None
    feed = first.feed if first is not None and first.feed > 0 else 0.0

    min_len = 2.0 * r + COMP_ENTRY_MARGIN
    # If the contour starts straight down the entry line with a sliver
    # (2026-11-09 GCH ID cleanup: entry stopped at Z0+fin = .0015, first
    # move .0006 to .0009, then a concave chamfer corner), end the entry
    # higher - still in air on the same line - so that first contour move
    # is long enough for LinuxCNC to shorten it at the corner (R*tan(turn/2))
    # instead of aborting with "straight feed in concave corner cannot be
    # reached". The entry itself must stay air-only: LinuxCNC moves the
    # tool sideways onto the offset path along the whole entry move.
    if (first is not None and first.move_type == MoveType.FEED
            and abs(first.x - px) < 1e-9 and first.z < pz - 1e-9
            and pz - first.z < min_len):
        pz = first.z + min_len
    z_clear = max(z_clear_stock, pz + min_len)
    face_first = (first is not None and first.move_type == MoveType.FEED
                  and abs(first.z - pz) < 1e-9 and abs(first.x - px) > 1e-9)
    od_face_entry = ((not is_id) and face_first and comp_code == "G42") or (
        is_id and id_face_leg and face_first and comp_code == "G41")
    # A contour that starts AT THE CENTRE (X start 0 / segment 1 at X0) with
    # something other than a face - a dome, a cone point - is entered the same
    # way: across the centreline, then straight into the first cut.
    at_centre = abs(px) < 1e-6
    centre_entry = ((not is_id) and comp_code == "G42" and at_centre and not od_face_entry
                    and first is not None and first.x > px + 1e-9)
    if od_face_entry or centre_entry:
        outward = 1.0 if first.x > px else -1.0
        # one nose radius before the start (diameter) puts the nose centre on
        # it after LinuxCNC's inside-corner clip; at the centre go a further
        # .002 past, so no nib is left (owner 2026-11-11: nose radius + .002)
        past = r + (CENTRE_OVERSHOOT if at_centre else 0.0)
        entry_x = px - outward * 2.0 * past
        od_face_entry = True
    else:
        entry_x = px
    # Contour starting with a SLOPED line toward the chuck (a bore-mouth
    # chamfer, an OD chamfer at the face): enter collinear with it, from the
    # air behind its start. A vertical entry made a corner there that comp
    # treats as inside, stopping the nose short of the top of the chamfer.
    entry_z = pz
    # Only a genuinely sloped first cut (>= 15 deg off radial): a near-radial
    # lead (a face move .001 off level) would be extended almost flat and
    # far out - that sent an entry to X18.2 (caught 2026-11-11, never released).
    collinear = False
    # OD face chamfer with X start at or outside its start (the lead in from X
    # start skipped as air above, or none): owner 2026-12-10, come down at the
    # chamfer start's X from +Z, straight -Z onto it, then along the chamfer -
    # any allowance, whether or not a facing pass ran before. With comp on the
    # programmed entry X is the contour point; LinuxCNC makes the
    # -Z-to-chamfer corner an inside corner, which needs only R*tan(angle/2) of
    # the entry (<= R up to a 90 deg turn; the entry is >= 2R +
    # COMP_ENTRY_MARGIN, checked below). Replaces the collinear entry there,
    # unless that corner would leave a sliver of EDGE_SLIVER_LIMIT or more at
    # the face/chamfer edge (owner 2026-12-10): then the collinear entry, which
    # reaches the corner, and a note. X start inside the chamfer start (a lead
    # outward along the face) is unchanged.
    chamfer_drop = (not is_id and not od_face_entry and first is not None
                    and first.move_type == MoveType.FEED
                    and first.x > px + 1e-9 and first.z < pz - 1e-9 and pz >= -1e-9
                    and (od_air_lead or sx >= px - 1e-9))
    edge_sliver = 0.0
    if chamfer_drop and comp_code != "G40":
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the first cut's angle from the -Z comp entry (atan2 of its direction),
        #     fed to entry_corner_sliver.
        #   Kernel equivalent: OCP gp_Dir2d(0, -1).Angle(gp_Dir2d(first cut)); or the sliver
        #     measured on the kernel straight from (px, pz) and the first cut, as the test does.
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_comp_entry_sliver_vs_kernel
        #   To remove: measure the sliver on the kernel from the points, then delete this line
        #     and entry_corner_sliver.
        turn = math.atan2((first.x - px) / 2.0, pz - first.z)     # from the -Z entry
        sliver = entry_corner_sliver(r, turn)
        if sliver >= EDGE_SLIVER_LIMIT:
            chamfer_drop, edge_sliver = False, sliver
    if chamfer_drop and comp_code == "G40" and r > 0.0:
        # Comp off: LinuxCNC drives the imaginary tip. Put the nose's lowest X
        # on the chamfer start's X (nose centre one R outside it); for the OD
        # corners Q1/Q2/Q6 that tip X IS the chamfer start's X.
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the comp-off entry tip X that puts the nose's lowest X on the chamfer
        #     start's X (nose centre one R outside it, minus the tip's nose_centre_offset).
        #   Kernel equivalent: the tip whose kernel nose disk has bounding-box min X at the
        #     chamfer start's X.
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_comp_off_chamfer_drop_vs_kernel
        #   To remove: take that X from the kernel disk's bounding box.
        entry_x = px + 2.0 * (r - nose_centre_offset(tool)[0])
        od_face_entry = abs(entry_x - px) > 1e-9   # then step onto the chamfer start
    if (comp_code != "G40" and not od_face_entry and not chamfer_drop and first is not None
            and first.move_type == MoveType.FEED
            and abs(first.x - px) > 1e-9 and first.z < pz - 1e-9):
        ur, uz = (first.x - px) / 2.0, first.z - pz
        L = (ur * ur + uz * uz) ** 0.5
        if abs(uz) / L >= 0.2588:                   # sin 15 deg
            t = min_len / (abs(uz) / L)             # back along it until min_len above the start
            entry_x = px - 2.0 * (ur / L) * t
            entry_z = pz - (uz / L) * t
            collinear = is_id or entry_x >= 0.0     # never past the centreline on OD
            if not collinear:
                entry_x, entry_z = px, pz
    if edge_sliver > 0.0 and not collinear:
        # Neither entry is acceptable: straight down leaves the sliver, and a
        # first cut steeper than 75 deg from the Z axis (< 15 deg off radial)
        # has no collinear entry. Fail closed (owner limit 2026-12-10).
        deg = math.degrees(turn)
        r_max = EDGE_SLIVER_LIMIT / entry_corner_sliver(1.0, turn)
        name = label[:-len(": move")] if label.endswith(": move") else label.replace(" move", "")
        raise ValueError(
            f"{name}: the first cut from X{px:.4f} Z{pz:.4f} is {deg:.1f} deg from the Z "
            f"axis. With nose R{r:.4f}, a straight-down comp entry onto it would leave a "
            f"predicted {sliver:.5f} sliver at the face edge (the limit is "
            f"{EDGE_SLIVER_LIMIT:.4f}), and a cut that steep has no in-line entry. Use a "
            f"tool with a nose radius of {math.floor(r_max * 1e4) / 1e4:.4f} or less for "
            "this angle, or make the first cut no steeper than 75 deg from the Z axis.")

    contour = merge_arc_pieces(drop_zero_length_straight_moves(moves[k:], (px, pz)), (px, pz))
    if chamfer_drop:
        # The cleanup's chamfer can arrive in two collinear pieces (the
        # face-level extension, then the offset edge). LinuxCNC ends the entry
        # R*tan(angle/2) along the chamfer; a first piece shorter than that
        # would be run backwards after the corner. Cut it as one line.
        while (len(contour) > 1 and contour[0].move_type == MoveType.FEED
               and contour[1].move_type == MoveType.FEED
               and abs(contour[1].feed - contour[0].feed) < 1e-12
               and _collinear_on((px, pz), contour[0], contour[1])):
            contour = contour[1:]
    sharpened: List[SharpenedCorner] = []
    if comp_code != "G40":
        contour, sharpened = sharpen_small_concave_arcs(contour, (px, pz), r, comp_code, label)

    # Comp-on polyline for the concave-corner check (None = arc end), as the
    # writer will emit it: entry, contour, lead-out.
    path: list = ([(entry_x, entry_z), (px, pz)] if collinear
                  else [(entry_x, z_clear), (entry_x, pz)])
    if od_face_entry:
        path.append((px, pz))

    def _track(pt):
        if pt is None or path[-1] is None or \
                abs(pt[0] - path[-1][0]) > 1e-9 or abs(pt[1] - path[-1][1]) > 1e-9:
            path.append(pt)       # zero-length moves are suppressed in output

    pos = prev = (px, pz)
    for move in contour:
        prev = pos
        pos = (move.x, move.z)
        _track(None if move.move_type in _ARCS else pos)

    lead = None
    if comp_code != "G40" and part_contains is not None and stock_contains is not None:
        lead = comp_lead_out(prev, pos, r, comp_code, [m.z for m in contour],
                             part_contains, stock_contains)
        if lead is not None:
            _track(lead)
    if comp_code != "G40":
        check_concave_corners(path, r, comp_code, label)

    return CompContour(comp_code=comp_code, nose_radius=tool.nose_radius, feed=feed,
                       start=(px, pz), entry=(entry_x, entry_z), z_clear=z_clear,
                       collinear=collinear, face_entry=od_face_entry,
                       contour=tuple(contour), sharpened=tuple(sharpened), lead_out=lead,
                       edge_sliver=edge_sliver)


def entry_corner_sliver(r: float, turn: float) -> float:
    """Material a straight -Z comp entry leaves at the face edge of an OD
    chamfer (inches, normal to the chamfer); 0 for no nose radius.

    ``r`` = nose radius, ``turn`` = the chamfer's angle from the Z axis
    (radians, 0 < turn < 90 deg): the turn from the -Z entry onto the chamfer.
    In (Z, X-radius), chamfer start at the origin, part below the chamfer and
    behind the face Z = 0. LinuxCNC's G42 inside corner puts the nose centre
    where it touches both lines: on the entry offset line X = r, at
    Z = r*tan(turn/2) (in front of the face). The nose meets the face plane at
    X = r - sqrt(r^2 - (r*tan(turn/2))^2), so the face/chamfer edge keeps a
    sliver between the chamfer, the face plane and the nose arc. Its thickest
    point is that face crossing:

        sliver = r * (1 - sqrt(1 - tan^2(turn/2))) * cos(turn)

    e.g. .0010 for R.016 at 45 deg, .0029 for R.031 at 60 deg. Owner
    2026-12-10: below EDGE_SLIVER_LIMIT the straight-down entry stands.
    """
    if r <= 0.0 or not 0.0 < turn < math.pi / 2.0:
        return 0.0
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the face-edge sliver a straight -Z comp entry leaves: where the nose circle
    #     crosses the face plane, measured normal to the chamfer (closed form, docstring).
    #   Kernel equivalent: the face/chamfer wedge minus the nose disk at LinuxCNC's G42
    #     inside-corner centre (offset_2d corner); thickness normal to the chamfer (BRepExtrema).
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_sliver_formula_vs_kernel
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_sliver_limit_side_vs_kernel
    #   To remove: compute the sliver with that kernel boolean here (0.6-5 ms a call, measured
    #     2026-12-11) and keep the tests.
    t = math.tan(turn / 2.0)
    return r * (1.0 - math.sqrt(1.0 - t * t)) * math.cos(turn)


def _collinear_on(start: Point, a, b, tol: float = 1e-6) -> bool:
    """Do the lines start->a and a->b run on one line, the same way?"""
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: whether two moves run on one line the same way (normalised cross product
    #     below tol, dot product positive), in radius space.
    #   Kernel equivalent: OCP gp_Dir2d(d1).IsEqual(gp_Dir2d(d2), asin(tol)).
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_collinear_on_vs_occt
    #   To remove: return gp_Dir2d(d1).IsEqual(gp_Dir2d(d2), math.asin(tol)) after the
    #     zero-length check.
    d1 = ((a.x - start[0]) / 2.0, a.z - start[1])
    d2 = ((b.x - a.x) / 2.0, b.z - a.z)
    l1, l2 = math.hypot(*d1), math.hypot(*d2)
    if l1 < 1e-9 or l2 < 1e-9:
        return False
    cross = (d1[0] * d2[1] - d1[1] * d2[0]) / (l1 * l2)
    return abs(cross) < tol and d1[0] * d2[0] + d1[1] * d2[1] > 0.0


def drop_zero_length_straight_moves(moves, start: Point, tol: float = 1e-9) -> list:
    """The same contour without straight moves that go nowhere.

    A FEED or RAPID whose endpoint is its own start cuts nothing and tells
    LinuxCNC nothing, but it does leave a vertex behind, and the comp rules
    read vertices: `sharpen_small_concave_arcs` retargets only the LAST move
    arriving at a sharpened corner, so a duplicated arrival strands the first
    copy a hair short of the corner. The concave check then measures the
    approach from the stranded point and refuses a contour that is really a
    clean straight run (seen on build123d 0.11, which hands back a duplicated
    tangent point ~3e-10" long where 0.10 returned one point).

    `plan_comp_contour` already drops these at the head of a pass as approach
    artefacts; this is the same rule applied along the whole contour.

    ARCS ARE NOT DROPPED. A zero-length arc is a full circle, not a no-op.
    """
    out = []
    pos = start
    for m in moves:
        end = (m.x, m.z)
        if (m.move_type not in _ARCS and abs(end[0] - pos[0]) <= tol
                and abs(end[1] - pos[1]) <= tol):
            continue                    # goes nowhere: it would only leave a vertex
        out.append(m)
        pos = end
    return out


def merge_arc_pieces(moves, start: Point, tol: float = 1e-6) -> list:
    """Re-join consecutive arc moves on the same circle, same direction, feed
    and pass (the kernel splits arcs into <= 90 deg pieces, see
    geometry/arc_math.py). Keeps the G-code of an unsplit arc unchanged and
    lets the concave-arc rule see the whole arc."""
    out = []                 # merged moves
    run_start = None         # start point of out[-1]
    run_sweep = 0.0          # |sweep| accumulated in out[-1] (radians)
    pos = start
    for m in moves:
        end = (m.x, m.z)
        if m.move_type in _ARCS:
            centre = (pos[0] + m.center_i, pos[1] + m.center_k)
            piece = abs(short_sweep((pos[0] / 2.0, pos[1]), (end[0] / 2.0, end[1]),
                                    (centre[0] / 2.0, centre[1])))
            last = out[-1] if out else None
            if (last is not None and last.move_type == m.move_type
                    and abs(last.feed - m.feed) < 1e-12 and last.pass_type == m.pass_type):
                last_centre = (run_start[0] + last.center_i, run_start[1] + last.center_k)
                if (abs(last_centre[0] - centre[0]) < tol and abs(last_centre[1] - centre[1]) < tol
                        and run_sweep + piece < 2.0 * math.pi - 1e-6):
                    out[-1] = replace(last, x=m.x, z=m.z)
                    run_sweep += piece
                    pos = end
                    continue
            run_sweep = piece
        else:
            run_sweep = 0.0
        out.append(m)
        run_start = pos
        pos = end
    return out


def sharpen_small_concave_arcs(moves, start: Point, r: float, comp_code: str,
                               label: str) -> Tuple[list, List[SharpenedCorner]]:
    """Cut concave arcs with radius <= the nose radius as a sharp corner.

    Owner decision 2026-11-10: the nose cannot make an inside radius smaller
    than itself, so a concave fillet R <= TNR is cut exactly like the sharp
    inside corner (the tool leaves R = TNR there). LinuxCNC cannot offset such
    an arc under G41/G42 ("Tool radius not less than arc radius with comp").
    The two neighbouring lines are extended to their intersection and the arc
    is dropped; each one is returned so the operator is told (the writer adds
    a note and a program comment). Not silent: the part gets a larger corner
    radius than drawn.

    Concave = the arc turns toward the comp side: G03 turns left in G18
    (Z, X-radius), and left is the G41 side (same rule as
    check_concave_corners).
    """
    side = 1.0 if comp_code == "G41" else -1.0
    mv = list(moves)
    done: List[SharpenedCorner] = []
    i = 0
    while i < len(mv):
        m = mv[i]
        if m.move_type not in _ARCS:
            i += 1
            continue
        turn = 1.0 if _turns_left(m.move_type) else -1.0
        radius = math.hypot(m.center_i / 2.0, m.center_k)
        if turn * side <= 0 or radius > r + SMALL_CONCAVE_ARC_MARGIN:
            i += 1
            continue
        a_end = (mv[i - 1].x, mv[i - 1].z) if i > 0 else start
        where = f"{label}: concave arc R{radius:.4f} ending at X{m.x:.4f} Z{m.z:.4f}"
        prev_ok = i > 0 and mv[i - 1].move_type == MoveType.FEED
        next_ok = i + 1 < len(mv) and mv[i + 1].move_type == MoveType.FEED
        if not (prev_ok and next_ok):
            raise ValueError(
                f"{where} is not larger than the tool nose radius ({r:.4f}) and is "
                "not between two straight moves, so it cannot be cut as a sharp "
                "corner. Use a fillet larger than the nose radius, or a tool with "
                "a smaller nose radius.")
        p0 = (mv[i - 2].x, mv[i - 2].z) if i > 1 else start
        corner = line_intersection(p0, a_end, (m.x, m.z), (mv[i + 1].x, mv[i + 1].z))
        if corner is None:
            raise ValueError(f"{where}: the lines on either side are parallel; "
                             "it cannot be cut as a sharp corner.")
        mv[i - 1] = replace(mv[i - 1], x=corner[0], z=corner[1])
        del mv[i]
        done.append(SharpenedCorner(radius=radius, corner=corner))
    return mv, done


def check_concave_corners(path, r: float, comp_code: str, label: str) -> None:
    """Reject line-line corners LinuxCNC comp cannot reach (fail at planning).

    At a corner that turns toward the comp side LinuxCNC shortens the incoming
    line by R*tan(turn/2); if the line is shorter than that it aborts with
    "straight feed in concave corner cannot be reached by the tool without
    gouging". Points are (X diameter, Z); ``None`` marks the end of an arc
    (corners touching arcs are not checked here). Turn sign is in LinuxCNC's
    G18 plane (Z, X-radius): left (+) = G41 side.
    """
    side = 1.0 if comp_code == "G41" else -1.0
    for i in range(1, len(path) - 1):
        a, b, c = path[i - 1], path[i], path[i + 1]
        if a is None or b is None or c is None:
            continue
        d1 = (b[1] - a[1], (b[0] - a[0]) / 2.0)
        d2 = (c[1] - b[1], (c[0] - b[0]) / 2.0)
        l1, l2 = math.hypot(*d1), math.hypot(*d2)
        if l1 < 1e-9 or l2 < 1e-9:
            continue
        cross = (d1[0] * d2[1] - d1[1] * d2[0]) / (l1 * l2)
        dot = (d1[0] * d2[0] + d1[1] * d2[1]) / (l1 * l2)
        if side * cross <= 1e-9:
            continue                          # straight or convex
        turn = math.atan2(abs(cross), dot)
        need = r * math.tan(turn / 2.0)
        if l1 < need - 1e-6:
            raise ValueError(
                f"{label}: the move to X{b[0]:.4f} Z{b[1]:.4f} is {l1:.4f}\" long "
                f"but cutter comp needs {need:.4f}\" before that concave corner "
                "(LinuxCNC would stop with 'straight feed in concave corner "
                "cannot be reached'). Use a smaller nose radius or a longer "
                "segment.")


def comp_lead_out(prev: Point, end: Point, r: float, comp_code: str, contour_z: List[float],
                  part_contains: Callable[[Point], bool],
                  stock_contains: Callable[[Point], bool]) -> Optional[Point]:
    """End of a lead-out that stops the nose AT the contour end when material
    lies beyond it, else None.

    With comp on, LinuxCNC ends the last move with the nose centre on the
    endpoint, so the nose overhangs the end by R along the move (sim
    2026-11-08: OD finish reported Z-0.8155 for Z-0.8). Into air that is fine
    (it cleans e.g. the pilot-hole edge); into material it would cut R past
    the programmed part. Then a compensated lead-out toward the tool's air
    side is added before G40, so LinuxCNC clips the last move.
    """
    dx_r, dz = (end[0] - prev[0]) / 2.0, end[1] - prev[1]
    length = math.hypot(dx_r, dz)
    if length < 1e-9:
        return None
    ux_r, uz = dx_r / length, dz / length
    probe = (end[0] + 2.0 * ux_r * (r + 0.002), end[1] + uz * (r + 0.002))
    zs = list(contour_z) + [end[1]]
    in_span = min(zs) - 1e-9 <= probe[1] <= max(zs) + 1e-9
    material = part_contains(probe) or (stock_contains(probe) and not in_span)
    if not material:
        return None
    # Air side = the comp side: left normal for G41, right for G42, in the
    # (Z, X-radius) plane LinuxCNC uses for G18.
    nz, nx = (-ux_r, uz) if comp_code == "G41" else (ux_r, -uz)
    lead = 2.0 * r + COMP_ENTRY_MARGIN
    return (end[0] + 2.0 * nx * lead, end[1] + nz * lead)
