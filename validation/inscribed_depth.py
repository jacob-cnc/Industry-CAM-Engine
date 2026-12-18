"""How deep is a hit? The diameter of the largest circle inside it, with a
VERDICT against a floor that is proven, not estimated (PR #73 review,
2026-12-18).

GEOS's maximum_inscribed_circle is a search that stops at a distance
tolerance (or an iteration budget). The circle it returns is a real circle
inside the polygon, so its diameter is a LOWER bound on the depth, but the
true depth can be larger. At the gate's 1e-5 tolerance GEOS 3.13.1 read a
triangle .0030017 deep as .0029951, and a rapid past HIT_ERROR (.003) passed
as "harmless"; GEOS 3.14.1 computes a triangle exactly but searches every
other shape the same way. So a depth estimate alone never clears a hit.

depth_verdict(geom, floor) answers "is geom deeper than floor?" three ways:

    ABOVE        a circle of diameter > floor is proven to fit inside geom
    AT_OR_BELOW  no circle of diameter > floor can fit (a proven upper bound)
    UNRESOLVED   neither was proven within the search budget

Every check that uses it treats UNRESOLVED as a failure (fail closed) but
never reports it as a measured exceedance. The magnitude (best_depth) is the
largest proven lower bound and is only ever shown, never used to decide.

Upper bounds, cheapest first: a circle of diameter D needs area pi D^2 / 4
and fits in the bounding box (D <= its smaller side); a triangle has the
exact incircle 4 A / P; otherwise a branch-and-bound over square cells. The
distance from a point to the boundary is 1-Lipschitz, so a cell of half-side
h whose centre is d (signed: negative outside) from the boundary holds no
point farther than d + h*sqrt(2): the largest such bound over the cells still
open is a proven upper bound on the inscribed radius. (The search's cells and
their tighter bound are in _search.)
"""
from __future__ import annotations

import heapq
import math
from typing import NamedTuple

import numpy as np
import shapely
from shapely.geometry import Polygon

ABOVE = "above"
AT_OR_BELOW = "at_or_below"
UNRESOLVED = "unresolved"
VERDICTS = (ABOVE, AT_OR_BELOW, UNRESOLVED)

MIC_TOLERANCE = 1e-5       # the GEOS search, for the lower bound (magnitude)
PROOF_EPS = 1e-12          # in (diameter): every proof must clear the floor by this much,
                           # so floating-point rounding can't make one; a depth within it
                           # of the floor is UNRESOLVED (fails closed)
SEARCH_BUDGET = 200000     # cells split before a verdict is left UNRESOLVED
BATCH = 256                # cells split per vectorised step


class Depth(NamedTuple):
    verdict: str           # ABOVE / AT_OR_BELOW / UNRESOLVED, against `floor`
    depth: float           # in: the largest PROVEN inscribed diameter (shown only)
    floor: float


# The accepted geometry (PR #76 review): what the gate's boolean operations
# return. Polygons are measured; points and lines (a touch, no area) hold no
# circle; collections are opened to any depth. Anything else - None (no
# geometry at all), an unknown type, an invalid areal part - can't be
# examined, so it is UNRESOLVED, never a clearance.
_LINEAR = ("Point", "MultiPoint", "LineString", "LinearRing", "MultiLineString")
_COLLECTIONS = ("MultiPolygon", "GeometryCollection")


class Unexaminable(ValueError):
    """The geometry is missing, of an unsupported type, or invalid."""


def _areal_parts(geom):
    """Every polygon in geom, however deeply nested: [] for a known empty or
    purely linear contact. Raises Unexaminable for anything else."""
    if geom is None:
        raise Unexaminable("no geometry")
    kind = getattr(geom, "geom_type", None)
    if kind is None:
        raise Unexaminable(f"not a geometry: {type(geom).__name__}")
    if geom.is_empty:
        return []
    if kind in _LINEAR:
        return []
    if kind == "Polygon":
        if not geom.is_valid:
            raise Unexaminable("invalid polygon")
        return [geom] if geom.area > 0.0 else []
    if kind in _COLLECTIONS:
        return [p for g in geom.geoms for p in _areal_parts(g)]
    raise Unexaminable(f"unsupported geometry {kind}")


def _polygons(geom):
    """The polygons of geom for the magnitude (best_depth): [] when it can't
    be examined (the verdict, not this, decides then)."""
    try:
        return _areal_parts(geom)
    except Unexaminable:
        return []


def _triangle(g: Polygon):
    """The polygon as a plain triangle (exactly collinear and repeated
    vertices removed, so a shape whose ring carries extra points on its edges
    is still recognised), or None."""
    if g.interiors:
        return None
    s = shapely.simplify(g, 0.0, preserve_topology=False)
    if s.is_empty or s.geom_type != "Polygon" or s.interiors:
        return None
    return s if len(s.exterior.coords) == 4 else None


def _triangle_diameter(t: Polygon) -> float:
    """The incircle diameter of a triangle: 4 A / P."""
    return 4.0 * t.area / t.length


def _mic_lower(g: Polygon, tolerance: float = MIC_TOLERANCE) -> float:
    """GEOS's inscribed circle as a lower bound: its diameter, but only when
    its centre is really inside the polygon (else 0 - no proof)."""
    line = shapely.maximum_inscribed_circle(g, tolerance)
    if line.is_empty:
        return 0.0
    centre = shapely.points(line.coords[0])
    if not g.covers(centre):
        return 0.0
    return 2.0 * g.boundary.distance(centre)      # the circle there, measured again


def best_depth(geom, noise: float = 0.0) -> float:
    """The largest inscribed-circle diameter PROVEN to fit (a lower bound):
    the GEOS search, or the exact incircle for a triangle. For display and
    reports; decisions use depth_verdict. A part too small in area to hold a
    circle of diameter `noise` is skipped (0), as the old gate did."""
    best = 0.0
    for g in _polygons(geom):
        if 2.0 * math.sqrt(g.area / math.pi) < noise:
            continue
        t = _triangle(g)
        if t is not None:
            best = max(best, _triangle_diameter(t) - PROOF_EPS)
        best = max(best, _mic_lower(g))
    return max(best, 0.0)


def _edges(g: Polygon):
    """Every boundary segment of g (shell and holes) as two (N, 2) arrays."""
    a, b = [], []
    for ring in [g.exterior, *g.interiors]:
        c = np.asarray(ring.coords)
        a.append(c[:-1])
        b.append(c[1:])
    return np.concatenate(a), np.concatenate(b)


CHUNK = 1 << 20            # point-segment pairs per numpy step (bounds peak memory)


def _segment_distances(p, a, b):
    """(M, N): distance from each of M points to each of N segments a-b,
    worked CHUNK pairs at a time so memory stays bounded however many
    segments the hit has."""
    step = max(1, CHUNK // max(1, len(a)))
    if len(p) > step:
        return np.concatenate([_segment_distances(p[i:i + step], a, b)
                               for i in range(0, len(p), step)])
    ab = b - a
    ll = np.einsum("ij,ij->i", ab, ab)
    ll = np.where(ll > 0.0, ll, 1.0)
    ap = p[:, None, :] - a[None, :, :]
    t = np.clip(np.einsum("mnj,nj->mn", ap, ab) / ll, 0.0, 1.0)
    d = ap - t[..., None] * ab[None, :, :]
    return np.sqrt(np.einsum("mnj,mnj->mn", d, d))


def _frame(g: Polygon) -> Polygon:
    """g turned so its minimum rotated rectangle's long side runs along x: a
    long strip at any angle then splits into cells along it (distances are
    unchanged by the turn)."""
    from shapely import affinity
    rect = shapely.oriented_envelope(g)
    if rect.geom_type != "Polygon":
        return g
    c = np.asarray(rect.exterior.coords)
    e1, e2 = c[1] - c[0], c[2] - c[1]
    long_side = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2
    angle = math.atan2(long_side[1], long_side[0])
    return affinity.rotate(g, -angle, origin=(0.0, 0.0), use_radians=True)


def _search(g: Polygon, floor: float, lower: float, budget: int):
    """Branch and bound on the inscribed RADIUS against floor / 2: (verdict,
    best proven diameter, cells used).

    Cells are rectangles, halved across their longer side. A cell's bound is
    min over boundary segments e of max over its four corners of the distance
    to e: the distance to a segment is convex, so on a rectangle it peaks at
    a corner, and the distance to the boundary is at most the distance to any
    one segment - so no point of the cell is farther from the boundary. A
    cell's centre, when inside g, is a real inscribed circle (lower bound)."""
    half = floor / 2.0
    g = _frame(g)
    a, b = _edges(g)
    x0, z0, x1, z1 = g.bounds
    best_r = lower / 2.0
    heap = []

    def push(cells):
        nonlocal best_r
        cx = np.array([c[0] for c in cells])
        cz = np.array([c[1] for c in cells])
        hx = np.array([c[2] for c in cells])
        hz = np.array([c[3] for c in cells])
        corners = np.stack([np.stack([cx + sx * hx, cz + sz * hz], axis=1)
                            for sx, sz in ((-1, -1), (1, -1), (-1, 1), (1, 1))], axis=1)
        centres = np.stack([cx, cz], axis=1)
        dc = _segment_distances(centres, a, b).min(axis=1)
        inside = shapely.contains_xy(g, cx, cz)
        dk = _segment_distances(corners.reshape(-1, 2), a, b).reshape(len(cells), 4, -1)
        ub = dk.max(axis=1).min(axis=1)
        for k, (x, z, hxk, hzk) in enumerate(cells):
            if inside[k] and dc[k] > best_r:
                best_r = float(dc[k])      # a real circle of radius dc inside g
            if not inside[k] and dc[k] > math.hypot(hxk, hzk):
                continue                    # the whole cell is outside g
            if ub[k] > half - PROOF_EPS / 2.0:      # not yet proven at or below
                heapq.heappush(heap, (-float(ub[k]), x, z, hxk, hzk))

    push([((x0 + x1) / 2.0, (z0 + z1) / 2.0, (x1 - x0) / 2.0, (z1 - z0) / 2.0)])
    used = 0
    while True:
        if 2.0 * best_r > floor + PROOF_EPS:
            return ABOVE, 2.0 * best_r, used
        if not heap:
            return AT_OR_BELOW, 2.0 * best_r, used     # every cell's bound <= floor / 2
        if used >= budget:
            return UNRESOLVED, 2.0 * best_r, used
        children = []
        for _ in range(min(BATCH, len(heap), budget - used)):   # the highest bounds first
            _ub, x, z, hx, hz = heapq.heappop(heap)
            used += 1
            if hx >= hz:
                q = hx / 2.0
                children += [(x - q, z, q, hz), (x + q, z, q, hz)]
            else:
                q = hz / 2.0
                children += [(x, z - q, hx, q), (x, z + q, hx, q)]
        push(children)


def _part_verdict(g: Polygon, floor: float, budget: int, noise: float):
    """(verdict, proven diameter) for one polygon. The diameter is the
    magnitude best_depth would give, or more where the search proved more."""
    t = _triangle(g)
    if t is not None:
        d = _triangle_diameter(t)
        lower = max(d - PROOF_EPS, 0.0)
        if d > floor + 2.0 * PROOF_EPS:
            return ABOVE, lower
        if d < floor - 2.0 * PROOF_EPS:
            return AT_OR_BELOW, lower
        return UNRESOLVED, lower        # within rounding of the floor: no proof either way
    area_dia = 2.0 * math.sqrt(g.area / math.pi)
    lower = 0.0 if area_dia < noise else _mic_lower(g)
    if lower > floor + PROOF_EPS:
        return ABOVE, lower
    # cheap upper bounds: area and the bounding box's smaller side
    x0, z0, x1, z1 = g.bounds
    if area_dia <= floor - PROOF_EPS or min(x1 - x0, z1 - z0) <= floor - PROOF_EPS:
        return AT_OR_BELOW, lower
    verdict, proven, _used = _search(g, floor, lower, budget)
    return verdict, max(lower, proven)


def depth_verdict(geom, floor: float, budget: int | None = None,
                  noise: float = 0.0) -> Depth:
    """Is geom deeper than floor? ABOVE if any areal part is proven deeper;
    AT_OR_BELOW only if every part is proven not (a known empty or purely
    linear contact has none); UNRESOLVED otherwise, and for geometry that
    can't be examined (_areal_parts). `noise`: as best_depth, for the
    magnitude only."""
    budget = SEARCH_BUDGET if budget is None else budget
    try:
        parts = _areal_parts(geom)
    except Unexaminable:
        return Depth(UNRESOLVED, 0.0, floor)     # nothing to prove a clearance with
    verdicts, depth = [], 0.0
    for g in parts:
        v, d = _part_verdict(g, floor, budget, noise)
        verdicts.append(v)
        depth = max(depth, d)
    if ABOVE in verdicts:
        return Depth(ABOVE, depth, floor)
    if UNRESOLVED in verdicts:
        return Depth(UNRESOLVED, depth, floor)
    return Depth(AT_OR_BELOW, depth, floor)


def deeper(v: Depth | str) -> bool:
    """Fail closed: ABOVE and UNRESOLVED both count as deeper than the floor."""
    return (v.verdict if isinstance(v, Depth) else v) != AT_OR_BELOW
