"""Zone construction for Industry CAM Engine.

Builds machining zones (Finished Part, Finish Allowance, Material to Rough,
True Face) using Build123d boolean operations on 2D Faces.

The ONLY place where Build123d is used for zone construction.
Imports from: models/, tools/
"""

from dataclasses import dataclass
from typing import List
import logging
import math

from build123d import BuildSketch, BuildLine, Line, RadiusArc, ThreePointArc, make_face

from models.profile import ClosedProfile, SegmentType, MachiningMode
from models.stock import StockDef
from models.tool import ToolDef
from models.params import RoughingParams
from models.constants import TOLERANCE

logger = logging.getLogger(__name__)


@dataclass
class ZoneSet:
    """The complete set of machining zones constructed from profile + stock."""
    finished_part: object       # Build123d Face
    finish_allowance: object    # Build123d Face
    material_to_rough: object   # Build123d Face
    true_face: object           # Build123d Face
    stock_face: object          # Build123d Face
    roughing_boundary_wire: object  # Build123d Wire
    profile_boundary_wire: object   # Build123d Wire


def build_zones(
    profile: ClosedProfile,
    stock: StockDef,
    tool: ToolDef,
    roughing_params: RoughingParams,
) -> ZoneSet:
    """Construct all machining zones using Build123d boolean operations on 2D Faces.

    Steps:
    1. Build closed profile contour (user segments + closure segments)
    2. Create Finished Part face from closed contour
    3. Offset profile by fin_allowance (radius) → Roughing Boundary
       (TNR handled by G41/G42, not coordinate offset)
    4. Create Stock face from stock parameters
    5. Boolean operations to derive all zones
    6. Create True Face zone from X_start, Z_start, Stock_OD, Z=0

    All coordinates in RADIUS for Build123d sketch plane.
    X in sketch = lathe X radius
    Y in sketch = lathe Z
    """
    mode = profile.mode

    # Step 1: Build closed profile contour
    profile_coords = profile_to_radius_coords(profile)
    closure_coords = _compute_closure_coords(profile, stock, profile_coords)
    all_coords = profile_coords + closure_coords

    # Build the finished part face from closed contour
    finished_part_face = _build_face_from_coords(all_coords, profile)
    # One region or nothing: the validators and queries read the FIRST face
    # only, so a profile that closes into several regions would leave all but
    # one unprotected (campaign A3, 2026-12-08).
    n_faces = len(finished_part_face.faces()) if hasattr(finished_part_face, "faces") else 1
    if n_faces != 1:
        raise RuntimeError(
            f"The profile closes into {n_faces} separate regions instead of one part "
            f"outline (it crosses itself or its closure). Check the segment order and "
            f"arc directions; nothing was generated.")

    # Preserve unmachined stock behind this operation in the protected part zone.
    # The operation depth must not truncate the physical workpiece for validation.
    # More than a sliver only: a back face within TOLERANCE of the operation end is
    # the same face (and a near-zero-height rectangle is not a face to the kernel).
    if stock.physical_z_end < stock.z_end - TOLERANCE:
        retained_stock = _build_stock_face(
            stock.diameter / 2.0, stock.z_end, stock.physical_z_end,
            mode, stock.pilot_hole_dia / 2.0,
        )
        finished_part_face = finished_part_face + retained_stock

    # Step 2: Compute fin_allowance in radius
    fin_allowance_radius = roughing_params.fin_allowance / 2.0  # diameter to radius

    # Step 3: Offset profile to get roughing boundary (keep zone)
    # Use Kind.INTERSECTION for sharp corners (no fillets)
    # Keep zone is ALWAYS larger than finished part (protective buffer on all sides)
    # Positive offset expands the face outward in all directions
    offset_amount = fin_allowance_radius

    from geometry.kernel_offset import offset_face
    keep_zone_face = offset_face(finished_part_face, offset_amount,
                                 what="finished part (finish allowance band)")

    # Clip the keep zone to stock boundaries (offset may extend beyond Z_end or below X=0)
    # Build a clipping rectangle matching the stock extent
    clip_face = _build_stock_face(stock.diameter / 2.0, stock.z_start, stock.physical_z_end, mode, stock.pilot_hole_dia / 2.0)
    
    # Intersect keep_zone with clip to remove anything outside stock
    clip_faces = clip_face.faces() if hasattr(clip_face, 'faces') else []
    keep_faces_raw = keep_zone_face.faces() if hasattr(keep_zone_face, 'faces') else []
    
    if clip_faces and keep_faces_raw:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        common_op = BRepAlgoAPI_Common(keep_faces_raw[0].wrapped, clip_faces[0].wrapped)
        common_op.Build()
        if common_op.IsDone():
            from build123d import Face as B3dFace
            keep_zone_face = B3dFace(common_op.Shape())
        # If common fails, keep the unclipped version (offset is still valid, just extends slightly)

    # Step 4: Build stock face for MTR computation
    # MTR stock starts at Z=fin_allowance (not Z_start) to exclude True Face Zone
    stock_radius = stock.diameter / 2.0
    
    # The zone stock face is the APPROACH ENVELOPE, up to Z start (the
    # approach Z), not the material: planners clip the cleanup contour to it
    # (zone_query). The material is models.stock.initial_material_rect, whose
    # front is the raw face (audit 1.6, owner ruling 2026-12-11).
    stock_face = _build_stock_face(stock_radius, stock.z_start, stock.physical_z_end, mode, stock.pilot_hole_dia / 2.0)
    
    # MTR stock: only the turning area (below face, between roughing boundary X and stock OD)
    # For OD: from the first roughing boundary X to stock OD, Z=fin_allowance to Z_end
    # For ID: Z_end is clipped by fin_allowance (leave room for finish pass at bore bottom)
    if mode == MachiningMode.ID:
        mtr_z_end = stock.z_end + fin_allowance_radius
    else:
        mtr_z_end = stock.z_end
    mtr_stock_face = _build_stock_face(stock_radius, fin_allowance_radius, mtr_z_end, mode, stock.pilot_hole_dia / 2.0)

    # Step 5: Boolean subtract — MTR = mtr_stock - keep_zone
    stock_faces = mtr_stock_face.faces() if hasattr(mtr_stock_face, 'faces') else []
    keep_faces = keep_zone_face.faces() if hasattr(keep_zone_face, 'faces') else []

    if not stock_faces or not keep_faces:
        missing = " and ".join(
            name for name, got in (("the stock area to rough", stock_faces),
                                   ("the finish-allowance keep zone", keep_faces))
            if not got)
        raise RuntimeError(
            f"The geometry kernel produced no face for {missing}. With stock "
            f"\u00d8{stock.diameter:.4f} from Z{stock.z_start:+.4f} to "
            f"Z{stock.physical_z_end:+.4f} (pilot \u00d8{stock.pilot_hole_dia:.4f}, finish "
            f"allowance {roughing_params.fin_allowance:.4f}), this usually means the "
            "profile leaves nothing to cut, or the finish allowance is larger than the "
            "material available. Check the stock size and the profile against each other.")

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    cut_op = BRepAlgoAPI_Cut(stock_faces[0].wrapped, keep_faces[0].wrapped)
    cut_op.Build()
    # Architecture rule: this failure must stay a hard stop. Never substitute an
    # approximate material-to-rough zone - every pass would be planned against it.
    if not cut_op.IsDone():
        raise RuntimeError(
            "The geometry kernel could not subtract the finished part from the stock, "
            f"so there is no material-to-rough zone. Stock \u00d8{stock.diameter:.4f} "
            f"from Z{stock.z_start:+.4f} to Z{stock.physical_z_end:+.4f}, finish "
            f"allowance {roughing_params.fin_allowance:.4f}. No program can be "
            "generated from this input - check the profile for self-intersections or "
            "segments outside the stock.")
    
    from build123d import Face as B3dFace
    material_to_rough_face = B3dFace(cut_op.Shape())

    # Step 6: True Face Zone
    true_face_face = _build_true_face(stock, mode)

    # Step 6b: Finish Allowance Zone = keep_zone - finished_part (thin band only)
    # This is the area between the profile and the roughing boundary
    keep_faces_for_fa = keep_zone_face.faces() if hasattr(keep_zone_face, 'faces') else []
    fp_faces = finished_part_face.faces() if hasattr(finished_part_face, 'faces') else []
    
    if keep_faces_for_fa and fp_faces:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut as BRepCut_FA
        fa_cut = BRepCut_FA(keep_faces_for_fa[0].wrapped, fp_faces[0].wrapped)
        fa_cut.Build()
        if fa_cut.IsDone():
            finish_allowance_face = B3dFace(fa_cut.Shape())
        else:
            finish_allowance_face = keep_zone_face  # Fallback to full keep zone
    else:
        finish_allowance_face = keep_zone_face

    return ZoneSet(
        finished_part=finished_part_face,
        finish_allowance=finish_allowance_face,
        material_to_rough=material_to_rough_face,
        true_face=true_face_face,
        stock_face=stock_face,
        roughing_boundary_wire=None,
        profile_boundary_wire=None,
    )


def profile_to_radius_coords(profile: ClosedProfile) -> List[dict]:
    """Profile segments -> radius-space coordinate descriptors for Build123d,
    with corner breaks (chamfers / fillets) applied by the vertex solver
    (geometry/corner_breaks_od.py, OD and ID, validated against the owner's
    NX reference parts). Non-ok vertex reports are logged here; the
    Program tab shows them to the operator.

    (Until 2026-11-12 a pre-solver chord construction followed here; it was
    unreachable - MachiningMode is OD or ID - and has been removed.)
    """
    if not profile.segments:
        return []
    from geometry.corner_breaks_od import build_od_corner_coords
    result = build_od_corner_coords(profile)
    for rep in result.reports:
        if rep.status != "ok":
            logger.info("Corner break %s", rep.message)
    return result.coords


_DIP_CLOSURE_MARGIN = 0.002   # in: closure below a dipping arc's lowest point (A3)


def _compute_closure_coords(profile: ClosedProfile, stock: StockDef,
                            profile_coords: List[dict] = None) -> List[dict]:
    """Compute the 3 (or fewer) closure line segments.

    OD Mode: profile_end → [down to deepest Z] → (centerline, Z_deep) → (centerline, Z=0) → profile_start
    ID Mode: profile_end → [down to deepest Z] → (stock_OD_radius, Z_deep) → (stock_OD_radius, Z=0) → profile_start
    Z_deep = the contour's deepest Z (kernel, arc extrema included); the drop
    is only added when an arc dips below the end vertex.

    Uses actual profile_coords endpoints (which may be trimmed by corner breaks)
    to ensure the closure connects correctly.

    Returns segment descriptors in radius coordinates.
    """
    mode = profile.mode
    segments = profile.segments

    # Use actual profile coords endpoints if available (corner-break-aware)
    if profile_coords and len(profile_coords) > 0:
        profile_start_x_r = profile_coords[0]["x_radius"]
        profile_start_z = profile_coords[0]["z"]
        profile_end_x_r = profile_coords[-1]["x_radius"]
        profile_end_z = profile_coords[-1]["z"]
    else:
        profile_start_x_r = segments[0].x / 2.0
        profile_start_z = segments[0].z
        profile_end_x_r = segments[-1].x / 2.0
        profile_end_z = segments[-1].z

    closure = []

    if mode == MachiningMode.OD:
        # Closure to centerline (X=0)
        closure_x = 0.0
    else:
        # Closure to stock OD
        closure_x = stock.diameter / 2.0

    # The closure runs at the contour's DEEPEST Z, not the end vertex's Z: an
    # arc can dip below its end point, and a closure at the end Z cuts back
    # through the dip - the part splits into two faces and the dip is never
    # protected (debug campaign A3, 2026-12-08). The kernel decides the depth.
    z_close = profile_end_z
    if profile_coords and len(profile_coords) > 1:
        z_deep = contour_z_end(profile)
        if z_deep < profile_end_z - 1e-10:
            # a hair below the dip: closing exactly at its lowest point would
            # touch the arc there and pinch the face (kernel: not a face). The
            # strip is part material too (the part continues behind the dip).
            z_close = z_deep - _DIP_CLOSURE_MARGIN
    # Nor may it stop short of the OPERATION depth (stock.z_end). build_zones
    # protects the stock behind the operation from stock.z_end back; a closure
    # above it leaves a band between the two that is neither part nor retained
    # stock, and roughing cuts it. That happens when tool reach has bridged a
    # dip (geometry/tool_reach.make_reachable: the dip is LEFT UNCUT) - the
    # bridged contour ends at the end vertex, the operation depth is still the
    # dip's - and roughing fed .013 into the uncut dip (test_arc_dip_closure).
    # build123d 0.10 hid the band behind a doubled closure span that it built
    # into a face anyway; the 0.11 fix that collapses that span exposed it.
    # Closing at the operation depth makes part and retained stock meet.
    if stock.z_end < z_close - 1e-10 and stock.z_end < profile_end_z - 1e-10:
        z_close = stock.z_end
    if z_close < profile_end_z - 1e-10:
        # Segment 0: straight down from the end vertex to the deepest Z
        closure.append({
            "type": SegmentType.LINE,
            "x_radius": profile_end_x_r,
            "z": z_close,
            "radius": 0.0,
        })

    # Segment 1: (profile end X, deepest Z) → (closure_x, deepest Z)
    if abs(profile_end_x_r - closure_x) > 1e-10:
        closure.append({
            "type": SegmentType.LINE,
            "x_radius": closure_x,
            "z": z_close,
            "radius": 0.0,
        })

    # Segment 2: (closure_x, Z_end) → (closure_x, Z=0)
    closure.append({
        "type": SegmentType.LINE,
        "x_radius": closure_x,
        "z": 0.0,  # Z=0 is the face
        "radius": 0.0,
    })

    # Segment 3: (closure_x, Z=0) → profile_start
    if abs(closure_x - profile_start_x_r) > 1e-10 or abs(0.0 - profile_start_z) > 1e-10:
        closure.append({
            "type": SegmentType.LINE,
            "x_radius": profile_start_x_r,
            "z": profile_start_z,
            "radius": 0.0,
        })

    return closure


def edge_from_coords(current: dict, target: dict):
    """The kernel edge from one coordinate descriptor to the next (radius
    space, sketch X = radius, Y = Z), or None for a zero-length step.

    Created in the caller's BuildLine context when one is active (that is how
    _build_face_from_coords adds it to its outline); a plain Edge otherwise.

    Arc segments use RadiusArc with the signed radius passed directly:
    ProfileMove.radius sign (+ = centre right of travel) is RadiusArc's
    side-of-chord convention. Quadrant arcs (Q / -Q) are true circular
    quarters (geometry/arc_entry.py), built through their exact end points.
    """
    cx, cz = current["x_radius"], current["z"]
    tx, tz = target["x_radius"], target["z"]
    if abs(cx - tx) < 1e-10 and abs(cz - tz) < 1e-10:
        return None
    if target.get("quadrant", False):
        # Ellipses are retired (owner, 2026-11-11); same-X quadrants are split
        # into two by normalize_profile before they get here.
        from geometry.arc_entry import quadrant_mid, quadrant_problem
        quadrant_sign = target.get("quadrant_sign", 1)
        problem = quadrant_problem(2 * cx, cz, 2 * tx, tz)
        if problem is None and abs(cx - tx) < 1e-5:
            problem = ("A same-X quadrant arc must be split into two quadrants "
                       "(geometry/arc_entry.normalize_profile).")
        if problem:
            raise ValueError(problem)
        return ThreePointArc((cx, cz), quadrant_mid((cx, cz), (tx, tz), quadrant_sign), (tx, tz))
    if target["type"] == SegmentType.ARC and target.get("radius", 0.0) != 0.0:
        return RadiusArc((cx, cz), (tx, tz), target["radius"])
    return Line((cx, cz), (tx, tz))


# Two outline coords this close describe no element at all (see sample_outline).
# Matches _COINCIDENT in geometry/corner_breaks_od.py, and is far below anything
# the machine can resolve: 1e-07" against a 5 micron (2e-04") encoder count.
# Seen at 5.9e-08 - the corner solver leaving 0.8999999414 where it meant 0.9.
_ZERO_LENGTH = 1e-7


def sample_outline(coords: List[dict], per_inch: float = 200.0, min_arc_points: int = 16) -> List[list]:
    """Points (r, z) along the outline the coords describe, ON the kernel's
    own edges (edge_from_coords), one list per entry: [coords[0]] for entry 0,
    then the element ending at entry k (lines: its two ends; arcs: sampled
    about `per_inch` points per inch, at least `min_arc_points`). For drawing
    exactly what the engine builds.

    An element the kernel cannot build (an arc whose radius is shorter than
    half its chord, an invalid quadrant - e.g. a row half-typed in the editor)
    is None: the caller decides how to show it. Generation never gets here
    with one; the zone builder raises."""
    if not coords:
        return []
    out = [[(coords[0]["x_radius"], coords[0]["z"])]]
    for a, b in zip(coords, coords[1:]):
        try:
            edge = edge_from_coords(a, b)
        except ValueError:
            out.append(None)
            continue
        start = (a["x_radius"], a["z"])
        end = (b["x_radius"], b["z"])
        # A zero-length element has no curve to ask about. build123d 0.11 raises
        # Standard_NullObject ("BRepAdaptor_Curve::No geometry") from .geom_type
        # on one, where 0.10 answered; the whole preview then fell back to
        # straight lines through the rows. These occur for real: a corner break
        # that exactly consumes its leg leaves the two coords coincident. It
        # draws as a point either way, so answer that without the kernel.
        if edge is None or math.dist(start, end) <= _ZERO_LENGTH \
                or edge.geom_type.name == "LINE":
            out.append([start, end])
            continue
        n = max(min_arc_points, int(edge.length * per_inch))
        pts = [edge.position_at(k / n) for k in range(n + 1)]
        out.append([(p.X, p.Y) for p in pts[:-1]] + [end])
    return out


# Collinearity is judged on the cross product relative to both span lengths, so
# the test does not change meaning with part size.
_COLLINEAR_REL = 1e-9


def _collapse_retraced_spans(coords: List[dict]) -> List[dict]:
    """The same ring with any span it travels twice travelled once.

    `_compute_closure_coords` always closes profile_end -> (closure_x, z_end) ->
    (closure_x, 0) -> profile_start. When the profile's own last segment is a
    radial face that already reaches the closure line, that first closure leg
    lies on top of it, running back the way the profile just came:

        (0.40,0) -> (0.40,-0.50) -> (0.50,-0.50) -> (0.00,-0.50) -> (0.00,0)
                                     x 0.40..0.50 at z=-0.50 travelled twice

    The doubled span encloses no area, so the ring describes the same region
    either way - but it is not a simple closed curve. build123d 0.10 built a
    Face from it regardless; 0.11 rejects it ("Face can only be created with
    closed wires"), because Wire.combine merges the doubled span and hands back
    an open wire. That is not a kernel change: OCCT 7.8 and 7.9 return the same
    open wire. The ring has always been malformed; only the check is new.

    Dropping the shared vertex leaves (0.40,0) -> (0.40,-0.50) -> (0.00,-0.50)
    -> (0.00,0): the same enclosed area as a simple curve.

    Only straight spans are collapsed. An arc that doubled back would need its
    own handling, and none is known to occur: the closure legs are all lines.
    """
    pts = list(coords)
    collapsing = True
    while collapsing and len(pts) > 3:
        collapsing = False
        for i in range(len(pts)):
            n = len(pts)
            a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            # b and c carry the segments arriving AT them, so both must be lines.
            if any(p.get("type") is not SegmentType.LINE for p in (b, c)):
                continue
            if any(abs(float(p.get("radius") or 0.0)) > 0.0 for p in (b, c)):
                continue
            into = (b["x_radius"] - a["x_radius"], b["z"] - a["z"])
            back = (c["x_radius"] - b["x_radius"], c["z"] - b["z"])
            len_into, len_back = math.hypot(*into), math.hypot(*back)
            if len_into == 0.0 or len_back == 0.0:
                continue
            cross = into[0] * back[1] - into[1] * back[0]
            dot = into[0] * back[0] + into[1] * back[1]
            if abs(cross) <= _COLLINEAR_REL * len_into * len_back and dot < 0.0:
                del pts[(i + 1) % n]       # b is travelled to and straight back
                collapsing = True
                break
    return pts


def _build_face_from_coords(coords: List[dict], profile: ClosedProfile, *, closed: bool = True) -> object:
    """Build a Build123d Face from coordinate descriptors.

    Uses BuildSketch + BuildLine + make_face pattern.
    The coords list contains segment endpoints. We draw lines/arcs between
    consecutive endpoints to form a closed wire.

    Arc segments use RadiusArc with signed radius passed directly:
      ProfileMove.radius sign = direction (+CW, -CCW)
      Build123d RadiusArc sign = which side of chord center goes on
      These conventions align: pass target["radius"] directly (no sign flip).

    Quadrant arc segments (Q / -Q) are true circular quarters (ThreePointArc);
    see geometry/arc_entry.py.
    """
    if closed:
        coords = _collapse_retraced_spans(coords)
    with BuildSketch() as sketch:
        with BuildLine() as contour:
            if not coords:
                raise ValueError(
                    "No profile coordinates were given, so there is no shape to build. "
                    "Add at least one profile segment.")

            for i in range(len(coords) if closed else len(coords) - 1):
                edge_from_coords(coords[i], coords[(i + 1) % len(coords)])

        if not closed:
            return contour.line
        make_face()

    return sketch.sketch


def _build_stock_face(stock_radius: float, z_start: float, z_end: float,
                      mode: MachiningMode, pilot_hole_radius: float) -> object:
    """Build the stock boundary as a Build123d Face (rectangle)."""
    if mode == MachiningMode.OD:
        # OD stock: rectangle from centerline to stock OD
        with BuildSketch() as sketch:
            with BuildLine():
                Line((0.0, z_start), (stock_radius, z_start))
                Line((stock_radius, z_start), (stock_radius, z_end))
                Line((stock_radius, z_end), (0.0, z_end))
                Line((0.0, z_end), (0.0, z_start))
            make_face()
        return sketch.sketch
    else:
        # ID stock: rectangle from pilot hole to stock OD
        with BuildSketch() as sketch:
            with BuildLine():
                Line((pilot_hole_radius, z_start), (stock_radius, z_start))
                Line((stock_radius, z_start), (stock_radius, z_end))
                Line((stock_radius, z_end), (pilot_hole_radius, z_end))
                Line((pilot_hole_radius, z_end), (pilot_hole_radius, z_start))
            make_face()
        return sketch.sketch


def _build_true_face(stock: StockDef, mode: MachiningMode) -> object:
    """Build the True Face Zone as a Build123d Face.

    OD: Rectangle from X_start to Stock_OD, Z=0 to Z_start
    ID: Rectangle from Pilot_hole to X_start, Z=0 to Z_start

    Returns None if the face zone has zero area (x_min == x_max or z_start == 0).
    """
    stock_radius = stock.diameter / 2.0
    x_start_radius = stock.x_start / 2.0
    z_start = stock.z_start

    if mode == MachiningMode.OD:
        x_min = x_start_radius
        x_max = stock_radius
    else:
        x_min = stock.pilot_hole_dia / 2.0
        x_max = x_start_radius

    # Guard: no face zone if dimensions collapse
    if abs(x_max - x_min) < 1e-6 or abs(z_start) < 1e-6:
        return None

    # True face zone: from Z=0 to Z_start (positive Z = material above face)
    with BuildSketch() as sketch:
        with BuildLine():
            Line((x_min, 0.0), (x_max, 0.0))
            Line((x_max, 0.0), (x_max, z_start))
            Line((x_max, z_start), (x_min, z_start))
            Line((x_min, z_start), (x_min, 0.0))
        make_face()
    return sketch.sketch


# A kernel bounding box is not exact: for an arc ending at Z-1.5 it reported
# -1.4999999999999865. Within this distance of the lowest profile vertex, the
# vertex's exact Z is the answer (2026-11-12, "wires not planar" on a contour that
# ends at the stock back face). Far below TOLERANCE: a genuine arc dip is never snapped.
_VERTEX_SNAP = 1e-9


def contour_z_end(profile: ClosedProfile) -> float:
    """Most negative Z on the actual open contour, including kernel arc extrema.

    The kernel's bounding box decides (an arc can dip below every vertex); when
    its minimum agrees with the lowest vertex within _VERTEX_SNAP, the vertex's
    exact Z is returned instead of the box's float noise.
    """
    coords = profile_to_radius_coords(profile)
    if not coords:
        raise ValueError("At least one profile point is required.")
    if len(coords) == 1:
        return coords[0]["z"]
    contour = _build_face_from_coords(coords, profile, closed=False)
    kernel_min = contour.bounding_box().min.Y
    vertex_min = min(c["z"] for c in coords)
    return vertex_min if abs(kernel_min - vertex_min) <= _VERTEX_SNAP else min(kernel_min, vertex_min)
