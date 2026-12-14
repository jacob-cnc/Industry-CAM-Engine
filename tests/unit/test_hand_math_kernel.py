"""Kernel cross-checks of the owner-approved hand-math exceptions (audit 3.3).

Owner ruling 2026-12-11: keep the closed-form formulas marked HAND-MATH
EXCEPTION in the source, and prove each one against the kernel (Build123d /
OCCT) here, as properties over a sweep rather than single fixtures. The list
of exceptions is in .kiro/steering/architecture-rules.md; the marker <-> list
check is tests/architecture/test_hand_math_exceptions_listed.py.

Tolerance: formula and kernel must agree within AGREE (1e-9 in) everywhere;
the measured worst case is about 1e-15. If they disagree, the formula is
reported, not adjusted.

Kernel sketch plane: X = radius, Y = lathe Z (geometry-kernel-rules).
"""
import math
from types import SimpleNamespace

import pytest
from build123d import Edge, Face, Kind, Location, Side, Vector, Vertex, Wire
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from OCP.gp import gp_Dir2d

from geometry.face_ops import line_intersection
from geometry.kernel_offset import offset_face
from models.constants import TOLERANCE
from models.moves import MoveType, ToolMove
from models.params import FaceFeed
from models.profile import MachiningMode
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType, nose_centre_offset
from models.tool_policy import facing_orientations
from models.validation import PipelineStatus
from planners.comp_contour import (
    EDGE_SLIVER_LIMIT,
    _collinear_on,
    entry_corner_sliver,
    plan_comp_contour,
)
from planners.face_planner import (
    FACE_Z_CLEAR,
    RECT_ENTRY,
    FacePlanner,
    rect_nose,
    rect_nose_limits,
    rect_tip,
)

AGREE = 1e-9
NOSES = [0.004 + i * (0.0625 - 0.004) / 20 for i in range(21)]     # .004 to .0625
ANGLES = range(5, 86, 2)                                            # deg from the Z axis


# --- entry_corner_sliver / the turn that feeds it -----------------------------------

def kernel_sliver(r: float, p, f) -> float:
    """The face-edge sliver, measured on the kernel from the points alone.

    ``p`` = the chamfer start (radius, Z), ``f`` = the first cut's end. The comp
    entry comes straight down X = p from +Z, then turns onto the chamfer.
    LinuxCNC's G42 inside corner puts the nose centre C where it touches both
    lines: the inside-corner vertex of the entry+chamfer path offset by r to
    the tool's side (Build123d offset_2d, sharp join). The material at the
    face/chamfer edge that the nose disk at C does not cover is the wedge
    between the face plane (through p, square to the entry), the chamfer and
    the line from C to its touch point T on the chamfer; its thickness normal
    to the chamfer is measured with BRepExtrema (distance to a far line
    parallel to the chamfer).
    """
    P, F = Vector(*p), Vector(*f)
    path = Wire.make_polygon([P + Vector(0, 0.5), P, F], close=False)
    off = path.offset_2d(r, kind=Kind.INTERSECTION, side=Side.LEFT, closed=False)
    C = min((Vector(v.X, v.Y) for v in off.vertices()), key=lambda v: (v - P).length)
    assert C.X > P.X and C.Y > P.Y, "the nose centre must be outside and in front"
    chamfer = Edge.make_line(P, F)
    _, t = Vertex(C.X, C.Y, 0).closest_points(chamfer)
    T = Vector(t.X, t.Y)
    q = line_intersection((2 * C.X, C.Y), (2 * T.X, T.Y), (2 * P.X, P.Y), (2 * P.X + 2, P.Y))
    Q = Vector(q[0] / 2.0, q[1])
    wedge = Face(Wire.make_polygon([P, T, Q], close=True))
    nose = Face(Wire.make_circle(r).moved(Location((C.X, C.Y, 0))))
    faces = wedge.cut(nose).faces()
    assert len(faces) == 1, "one leftover piece at the face edge"
    n = (C - T).normalized()
    far = Edge.make_line(P - (F - P) + n, F + (F - P) + n)
    return 1.0 - faces[0].distance_to(far)


def _chamfer(deg: float, p=(0.0, 0.0), radial=0.3):
    a = math.radians(deg)
    return p, (p[0] + radial, p[1] - radial / math.tan(a))


def test_sliver_formula_vs_kernel():
    worst = 0.0
    for r in NOSES:
        for deg in ANGLES:
            p, f = _chamfer(deg)
            k = kernel_sliver(r, p, f)
            worst = max(worst, abs(entry_corner_sliver(r, math.radians(deg)) - k))
    assert worst <= AGREE, worst


def test_sliver_limit_side_vs_kernel():
    """Just either side of EDGE_SLIVER_LIMIT (the nose radius 1e-6 relative
    off the formula's threshold radius: the sliver ~2e-9 off .002), formula
    and kernel put the case on the same side of the limit."""
    checked = 0
    for deg in range(5, 86):
        turn = math.radians(deg)
        r_star = EDGE_SLIVER_LIMIT / entry_corner_sliver(1.0, turn)
        if not 0.004 <= r_star <= 0.0625:
            continue
        p, f = _chamfer(deg)
        for r, over in ((r_star * (1 - 1e-6), False), (r_star * (1 + 1e-6), True)):
            k = kernel_sliver(r, p, f)
            assert (entry_corner_sliver(r, turn) >= EDGE_SLIVER_LIMIT) is over
            assert (k >= EDGE_SLIVER_LIMIT) is over, (deg, r, k)
            checked += 1
    assert checked >= 40


def _g42_tool(nose):
    return ToolDef(4, nose, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                   ToolType.TURNING, front_angle=95.0, back_angle=175.0)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(nose=st.floats(0.004, 0.0625), deg=st.floats(5.0, 85.0),
       px=st.floats(0.3, 2.0), pz=st.sampled_from([0.0, 0.001]))
def test_comp_entry_sliver_vs_kernel(nose, deg, px, pz):
    """End to end through plan_comp_contour (its atan2 turn and the formula):
    an OD face chamfer reached from X start outside it, entered straight down
    under G42. Kernel sliver >= .002 <=> the planner keeps the collinear entry
    with that sliver noted, or refuses a cut too steep for one; below it the
    entry is straight down at the chamfer start."""
    a = math.radians(deg)
    fx, fz = px + 0.4, pz - 0.2 / math.tan(a)        # .2 radial: room for comp's corner clip
    k = kernel_sliver(nose, (px / 2.0, pz), (fx / 2.0, fz))
    assume(abs(k - EDGE_SLIVER_LIMIT) > AGREE)
    moves = [ToolMove(MoveType.FEED, px, pz, feed=0.003),      # lead in from X start: air
             ToolMove(MoveType.FEED, fx, fz, feed=0.003),      # the chamfer
             ToolMove(MoveType.FEED, fx, fz - 0.3, feed=0.003)]
    start = (px + 0.3, pz + 0.001)
    try:
        cc = plan_comp_contour(moves, start, _g42_tool(nose), False, pz + 0.05, False,
                               "Finish")
    except ValueError as exc:
        assert "sliver" in str(exc) and k >= EDGE_SLIVER_LIMIT, (str(exc), k)
        return
    assert cc.comp_code == "G42" and cc.start == pytest.approx((px, pz), abs=1e-12)
    if k >= EDGE_SLIVER_LIMIT:
        assert cc.collinear and abs(cc.edge_sliver - k) <= AGREE, (cc.edge_sliver, k)
    else:
        assert not cc.collinear and cc.edge_sliver == 0.0
        assert cc.entry[0] == pytest.approx(px, abs=1e-12)


# --- _collinear_on --------------------------------------------------------------------

_TOL = 1e-6          # _collinear_on's default


def _occt_collinear(start, a, b, tol=_TOL) -> bool:
    d1 = gp_Dir2d((a.x - start[0]) / 2.0, a.z - start[1])
    d2 = gp_Dir2d((b.x - a.x) / 2.0, b.z - a.z)
    return d1.IsEqual(d2, math.asin(tol))


_TURNS = [0.0, 1e-12, 1e-9, 1e-7, 5e-7, 9e-7, 1.1e-6, 2e-6, 1e-5, 1e-3, 0.3, 1.5,
          math.pi / 2, math.pi - 1e-3, math.pi - 1e-7, math.pi]      # pi = reversed


@settings(max_examples=400, deadline=None)
@given(sx=st.floats(0.0, 3.0), sz=st.floats(-2.0, 0.5), heading=st.floats(-math.pi, math.pi),
       l1=st.floats(1e-5, 2.0), l2=st.floats(1e-5, 2.0),
       turn=st.one_of(st.sampled_from(_TURNS), st.floats(-math.pi, math.pi)),
       sign=st.sampled_from([1.0, -1.0]))
def test_collinear_on_vs_occt(sx, sz, heading, l1, l2, turn, sign):
    """Random segment pairs, including exactly / nearly collinear, nearly at
    the tolerance either side, perpendicular and reversed (turn = pi). Points
    are (X diameter, Z); the move pair start -> a -> b."""
    turn *= sign
    assume(abs(abs(math.sin(turn)) - _TOL) > 1e-3 * _TOL)   # off the tolerance edge itself
    a = SimpleNamespace(x=sx + 2 * l1 * math.cos(heading), z=sz + l1 * math.sin(heading))
    b = SimpleNamespace(x=a.x + 2 * l2 * math.cos(heading + turn),
                        z=a.z + l2 * math.sin(heading + turn))
    assert _collinear_on((sx, sz), a, b) == _occt_collinear((sx, sz), a, b)


def test_collinear_on_zero_length_is_false():
    """A zero-length move has no direction (gp_Dir2d refuses it): never collinear."""
    a = SimpleNamespace(x=1.0, z=0.0)
    assert not _collinear_on((1.0, 0.0), a, SimpleNamespace(x=1.2, z=-0.1))
    assert not _collinear_on((0.8, 0.1), a, SimpleNamespace(x=1.0, z=0.0))


# --- rect_nose_limits ----------------------------------------------------------------

def _band(x0: float, x1: float) -> Face:
    """X x0..x1 (radius) by a Z extent far larger than any nose."""
    return Face(Wire.make_polygon([(x0, -1.0), (x1, -1.0), (x1, 0.0), (x0, 0.0)], close=True))


def _x_extent(face: Face, amount: float):
    xs = [v.X for v in offset_face(face, amount, what="test rectangle").vertices()]
    return min(xs), max(xs)


def kernel_rect_limits(mode, xs, xe, edge, R):
    """rect_nose_limits' answer from offset_face: the rectangle shrunk by R
    gives the nose-centre limits; the bar grown by R gives "wholly outside the
    bar" (OD) / "wholly inside the pilot" (ID); an OD X end on the centreline
    takes the rectangle reflected across the axis (the far side is the same
    face), whose shrunk extent contains the axis."""
    xs_r, xe_r, edge_r = xs / 2.0, xe / 2.0, edge / 2.0
    if mode == MachiningMode.OD:
        on_axis = xe_r <= TOLERANCE / 2.0
        lo, hi = _x_extent(_band(-xs_r if on_axis else xe_r, xs_r), -R)
        if on_axis:
            assert lo <= 0.0 <= hi
        c_xs, c_xe = hi, (0.0 if on_axis else lo)
        if xs_r >= edge_r - TOLERANCE / 2.0:                # X start at / beyond the bar
            c_xs = max(c_xs, _x_extent(_band(-edge_r, edge_r), R)[1])
        return c_xs, c_xe
    lo, hi = _x_extent(_band(xs_r, xe_r), -R)
    c_xs = lo
    if xs_r <= edge_r + TOLERANCE / 2.0:                    # X start at / inside the pilot
        c_xs = min(c_xs, _x_extent(_band(edge_r, edge_r + 1.0), R)[0])
    return c_xs, hi


@st.composite
def _rects(draw):
    """Facing-only rectangles wide enough for the nose (narrower ones are
    refused by model_builder._check_facing_tool), X start inside, at and beyond
    the bar edge, OD X end on and off the centreline."""
    R = draw(st.floats(0.004, 0.0625))
    od = draw(st.booleans())
    where = draw(st.sampled_from(["inside", "at", "beyond"]))
    if od:
        edge = draw(st.floats(0.5, 3.0))
        xs = {"at": edge, "beyond": edge + draw(st.floats(0.01, 0.5)),
              "inside": draw(st.floats(min(edge, 4 * R + 0.01), edge - 0.002))}[where]
        on_axis = draw(st.booleans())
        if on_axis:
            assume(xs / 2.0 > R + 0.001)
            xe = 0.0
        else:
            assume(xs - 4 * R - 0.004 > 0.001)
            xe = draw(st.floats(0.001, xs - 4 * R - 0.004))
        return MachiningMode.OD, xs, xe, edge, R
    edge = draw(st.floats(0.2, 1.0))
    xs = {"at": edge, "inside": edge - draw(st.floats(0.01, 0.15)),
          "beyond": edge + draw(st.floats(0.002, 0.5))}[where]
    assume(xs >= 0.0)
    xe = xs + 4 * R + 0.004 + draw(st.floats(0.0, 1.0))
    return MachiningMode.ID, xs, xe, edge, R


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow,
                                                                  HealthCheck.filter_too_much])
@given(case=_rects())
def test_rect_nose_limits_vs_offset_face(case):
    mode, xs, xe, edge, R = case
    got = rect_nose_limits(SimpleNamespace(nose_radius=R), mode, xs, xe, edge)
    want = kernel_rect_limits(mode, xs, xe, edge, R)
    assert abs(got[0] - want[0]) <= AGREE and abs(got[1] - want[1]) <= AGREE, (case, got, want)


# --- the nose as a kernel disk ------------------------------------------------------

def _nose_disk(cr: float, cz: float, R: float) -> Face:
    return Face(Wire.make_circle(R).moved(Location((cr, cz, 0))))


def _box(r0, z0, r1, z1) -> Face:
    return Face(Wire.make_polygon([(r0, z0), (r1, z0), (r1, z1), (r0, z1)], close=True))


def _overlap(a: Face, b: Face) -> float:
    common = a & b
    return 0.0 if common is None else common.area


def _low_z(cr, cz, R) -> float:
    return _nose_disk(cr, cz, R).bounding_box().min.Y      # optimal: exact for a circle


def _facing_tool(q, R):
    return ToolDef(4, R, 80.0, 0.5, ToolOrientation(q), ToolDirection.RIGHT, ToolType.TURNING,
                   front_angle=95.0, back_angle=175.0)


# --- rect_tip / rect_nose -------------------------------------------------------------

@settings(max_examples=200, deadline=None)
@given(q=st.integers(1, 9), R=st.floats(0.004, 0.0625), cr=st.floats(0.0, 1.5),
       cz=st.floats(-1.0, 0.5))
def test_rect_tip_puts_the_tip_on_the_nose_box(q, R, cr, cz):
    """The programmed point is the imaginary tip of the kernel nose disk: on
    its bounding box at a corner (Q1-Q4), an edge midpoint (Q5-Q8) or the
    centre (Q9); rect_nose is its inverse."""
    tool = _facing_tool(q, R)
    x, z = rect_tip(tool, cr, cz)
    assert rect_nose(tool, x, z) == pytest.approx((cr, cz), abs=1e-12)
    bb = _nose_disk(cr, cz, R).bounding_box()

    def where(v, lo, mid, hi):
        hits = [k for k, w in (("lo", lo), ("mid", mid), ("hi", hi)) if abs(v - w) <= AGREE]
        assert len(hits) == 1, (v, lo, mid, hi)
        return hits[0]

    on = (where(x / 2.0, bb.min.X, cr, bb.max.X), where(z, bb.min.Y, cz, bb.max.Y))
    mids = on.count("mid")
    assert mids == (2 if q == 9 else 1 if q >= 5 else 0), (q, on)


# --- FacePlanner.plan_rect --------------------------------------------------------------

@st.composite
def _plan_rect_cases(draw):
    R = draw(st.floats(0.004, 0.0625))
    od = draw(st.booleans())
    q = draw(st.sampled_from(facing_orientations(MachiningMode.OD if od else MachiningMode.ID)))
    if draw(st.booleans()):
        # X end just inside the bar edge: its column (the nose tangent to X end)
        # overlaps the bar by delta, a sliver the air test must keep.
        delta = draw(st.floats(1e-5, 0.05 * R))
        if od:
            bar_lo, bar_hi = 0.0, draw(st.floats(0.6, 3.0))
            xs, xe = bar_hi + draw(st.floats(0.0, 0.1)), bar_hi - 2.0 * delta
        else:
            bar_lo, bar_hi = draw(st.floats(0.2, 1.0)), 3.5
            xs, xe = max(0.0, bar_lo - draw(st.floats(0.0, 0.1))), bar_lo + 2.0 * delta
    elif od:
        bar_lo, bar_hi = 0.0, draw(st.floats(0.6, 3.0))
        xs = draw(st.sampled_from([bar_hi, bar_hi + draw(st.floats(0.002, 0.2)),
                                   bar_hi - draw(st.floats(0.01, 0.3))]))
        xe = draw(st.sampled_from([0.0, draw(st.floats(0.01, max(0.011, xs - 4 * R - 0.05)))]))
        assume(xs - xe > 4 * R + 0.01)
    else:
        bar_lo, bar_hi = draw(st.floats(0.2, 1.0)), 3.5
        xs = draw(st.sampled_from([bar_lo, bar_lo + draw(st.floats(0.01, 0.2)),
                                   max(0.0, bar_lo - draw(st.floats(0.002, 0.15)))]))
        xe = xs + 4 * R + 0.01 + draw(st.floats(0.0, 1.0))
    zs = draw(st.floats(0.005, 0.3))
    ze = draw(st.sampled_from([0.0, -draw(st.floats(0.001, 0.05))]))
    params = SimpleNamespace(fin_allowance=draw(st.sampled_from([0.0, 0.004, 0.02])),
                             doc_dia=draw(st.floats(0.01, 0.3)), feed=0.008)
    feed = draw(st.sampled_from([FaceFeed.X, FaceFeed.Z]))
    z_clear = zs + draw(st.floats(0.01, 0.2))
    mode = MachiningMode.OD if od else MachiningMode.ID
    return _facing_tool(q, R), params, mode, feed, xs, xe, zs, ze, z_clear, bar_lo, bar_hi


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow,
                                                                  HealthCheck.filter_too_much])
@given(case=_plan_rect_cases())
def test_plan_rect_nose_levels_and_air_vs_kernel(case):
    """plan_rect's nose-centre arithmetic (level + R, clearance + R, the
    column air test) against kernel nose disks: every pass enters at the
    clearance (disk's lowest Z = the clearance), cuts with the disk's lowest Z
    on a level at or above Z end + the allowance, the deepest exactly on it;
    Feed in Z keeps exactly the columns whose disk overlaps the bar (a kernel
    boolean), on the DOC grid from X start's nose limit toward X end's."""
    tool, params, mode, feed, xs, xe, zs, ze, z_clear, bar_lo, bar_hi = case
    R = tool.nose_radius
    passes = FacePlanner().plan_rect(tool, params, mode, feed, xs, xe, zs, ze, z_clear,
                                     bar_lo, bar_hi)
    # the allowance level: the top of the part below Z end grown by the allowance (kernel)
    fin_r = params.fin_allowance / 2.0
    zb = (offset_face(_box(-1.0, ze - 1.0, 4.0, ze), fin_r, what='test part').bounding_box().max.Y
          if fin_r > 0.0 else ze)
    if zs - zb <= TOLERANCE:
        assert passes == []
        return
    lows = []
    for p in passes:
        c0 = rect_nose(tool, p.moves[0].x, p.moves[0].z)
        assert abs(_low_z(*c0, R) - z_clear) <= AGREE
        for m in p.moves:
            if m.move_type == MoveType.FEED:
                low = _low_z(*rect_nose(tool, m.x, m.z), R)
                assert low >= zb - AGREE
                lows.append(low)
    if feed == FaceFeed.X:
        assert passes and abs(min(lows) - zb) <= AGREE
        return
    # Feed in Z: the air test vs the kernel, over the whole DOC grid
    od = mode == MachiningMode.OD
    bar = _box(0.0, -10.0, bar_hi / 2.0, 10.0) if od else _box(bar_lo / 2.0, -10.0, bar_hi / 2.0, 10.0)
    c_xs, c_xe = rect_nose_limits(tool, mode, xs, xe, bar_hi if od else bar_lo)
    away, step = (1.0 if od else -1.0), params.doc_dia / 2.0
    grid, k = [], 0
    while True:
        c = c_xs - away * k * step
        if (c - c_xe) * away <= TOLERANCE:
            c = c_xe
        grid.append(c)
        if c == c_xe:
            break
        k += 1
    kept = [rect_nose(tool, p.moves[1].x, p.moves[1].z)[0] for p in passes]
    edge = bar_hi / 2.0 if od else bar_lo / 2.0
    want = [c for c in grid if abs(abs(c - edge) - R) < 1e-7 or _overlap(_nose_disk(c, 0.0, R), bar) > 0.0]
    near = [c for c in grid if abs(abs(c - edge) - R) < 1e-7]
    assert [c for c in kept if c not in near] == pytest.approx([c for c in want if c not in near],
                                                               abs=1e-12)
    for p in passes:
        assert abs(_low_z(*rect_nose(tool, p.moves[1].x, p.moves[1].z), R) - zb) <= AGREE


# --- the facing-only block's finish (pipeline._execute_facing_only) -----------------------

def _forbidden(mode, xs, xe, zs, ze, stock, pilot):
    """Material the nose may never touch in a facing-only block, (r, z) kernel
    faces: the part below Z end, and the bar outside the rectangle radially
    (the ring beyond X start, the core / wall beyond X end) up to Z start."""
    big = 10.0
    xs_r, xe_r, s_r, p_r = xs / 2.0, xe / 2.0, stock / 2.0, pilot / 2.0
    if mode == MachiningMode.OD:
        out = [_box(-big, ze - big, s_r, ze)]
        if xs_r < s_r:
            out.append(_box(xs_r, ze - big, s_r, zs))
        if xe_r > TOLERANCE / 2.0:
            out.append(_box(-xe_r, ze - big, xe_r, zs))
        return out
    out = [_box(p_r, ze - big, s_r, ze)]
    if xs_r > p_r:
        out.append(_box(p_r, ze - big, xs_r, zs))
    out.append(_box(xe_r, ze - big, s_r, zs))
    return out


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow,
                                                                 HealthCheck.filter_too_much])
@given(side=st.sampled_from(["od", "id"]), qi=st.integers(0, 2), fr=st.booleans(),
       feed=st.sampled_from([FaceFeed.X, FaceFeed.Z]), allow=st.sampled_from([0.0, 0.010]),
       ze=st.sampled_from([0.0, -0.02]), xs_i=st.integers(0, 1), passes=st.integers(1, 2),
       spring=st.booleans(), approach_z=st.sampled_from([0.055, 0.1]))
def test_facing_only_finish_vs_kernel(side, qi, fr, feed, allow, ze, xs_i, passes, spring,
                                      approach_z):
    """The facing-only finish's nose arithmetic (level + R, clearance + R, the
    45 deg pull-off) and its fail-closed in-rectangle check, against kernel
    disks on every move of an accepted program: no nose overlaps material it
    must not touch (forbidden faces above), each finish pass enters at the
    clearance and cuts with the disk's lowest Z on its level, the last at
    Z end; the pull-off is 45 deg."""
    from tests.integration.test_facing_only_block import SIDES, _run
    assume(fr or feed == FaceFeed.X)
    mode = MachiningMode.OD if side == "od" else MachiningMode.ID
    q = facing_orientations(mode)[qi]
    s = SIDES[side]
    xs = s["xs"][xs_i]
    try:
        res, tool = _run(side, q=q, fr=fr, feed=feed, allow=allow, ze=ze, xs=xs, passes=passes,
                         spring=spring, approach_z=approach_z)
    except ValueError:                       # a settings refusal: no program to check
        assume(False)
    assume(res.status in (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS))
    plan, R = res.plan_result, tool.nose_radius
    zs, xe = 0.05, s["xe"][0]
    z_clear = approach_z if approach_z >= zs + RECT_ENTRY else zs + FACE_Z_CLEAR
    bad = _forbidden(mode, xs, xe, zs, ze, s["stock"], s["pilot"])
    for m in plan.tool_moves:
        disk = _nose_disk(*rect_nose(tool, m.x, m.z), R)
        hit = max(_overlap(disk, f) for f in bad)
        assert hit <= 1e-12, (m, hit)
    levels = []
    for p in plan.finish_passes:
        c = [rect_nose(tool, m.x, m.z) for m in p.moves]
        assert abs(_low_z(*c[0], R) - z_clear) <= AGREE and abs(_low_z(*c[4], R) - z_clear) <= AGREE
        assert abs(_low_z(*c[1], R) - _low_z(*c[2], R)) <= AGREE
        levels.append(_low_z(*c[2], R))
        dr, dz = c[3][0] - c[2][0], c[3][1] - c[2][1]
        assert abs(abs(dr) - dz) <= 1e-12 and dz > 0.0          # 45 deg, up
    assert levels and abs(levels[-1] - ze) <= AGREE and min(levels) >= ze - AGREE


# --- comp-off chamfer drop (plan_comp_contour) ---------------------------------------

@settings(max_examples=150, deadline=None)
@given(q=st.integers(1, 9), nose=st.floats(0.004, 0.0625), px=st.floats(0.3, 2.0),
       deg=st.floats(15.0, 75.0))
def test_comp_off_chamfer_drop_vs_kernel(q, nose, px, deg):
    """Comp off (a neutral tool): the programmed entry X puts the kernel nose
    disk's lowest X on the chamfer start's X, for every Q."""
    tool = ToolDef(4, nose, 80.0, 0.5, ToolOrientation(q), ToolDirection.NEUTRAL,
                   ToolType.TURNING)
    fx, fz = px + 0.2, -0.1 / math.tan(math.radians(deg))
    moves = [ToolMove(MoveType.FEED, px, 0.0, feed=0.003),
             ToolMove(MoveType.FEED, fx, fz, feed=0.003),
             ToolMove(MoveType.FEED, fx, fz - 0.5, feed=0.003)]
    cc = plan_comp_contour(moves, (px + 0.3, 0.001), tool, False, 0.05, False, "Finish")
    assert cc.comp_code == "G40" and cc.start == pytest.approx((px, 0.0), abs=1e-12)
    centre_r = rect_nose(tool, cc.entry[0], 0.0)[0]
    assert abs(_nose_disk(centre_r, 0.0, nose).bounding_box().min.X - px / 2.0) <= AGREE


# --- the short ID mouth lead (plan_comp_contour) -------------------------------------

def _bar(nose):
    return ToolDef(1, nose, 80.0, 0.375, ToolOrientation(3), ToolDirection.RIGHT,
                   ToolType.BORING, front_angle=95.0, back_angle=175.0)


@st.composite
def _mouth_leads(draw):
    """(nose, px, dx_r, pz, drop): a random lead, or (half the time) one whose
    length is within 5% of the nose radius, where the length decides."""
    nose, px = draw(st.floats(0.004, 0.0625)), draw(st.floats(0.2, 1.5))
    if draw(st.booleans()):
        length = nose * (1.0 + draw(st.floats(-0.05, 0.05)))
        lo = math.asin(min(1.0, 0.0022 / length))
        phi = draw(st.floats(lo, math.pi / 2.0 - 1e-3))
        drop = length * math.sin(phi)
        dx_r = length * math.cos(phi) * draw(st.sampled_from([1.0, -1.0]))
        return nose, px, dx_r, drop + draw(st.floats(0.0, 0.01)), drop
    return (nose, px, draw(st.floats(-0.08, 0.08)), draw(st.floats(0.0045, 0.03)),
            draw(st.floats(0.0021, 0.03)))


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.filter_too_much])
@given(case=_mouth_leads())
def test_mouth_lead_vs_kernel_length(case):
    """An ID lead at or in front of the face, not radial: it is skipped as air
    exactly when its kernel edge length is under the nose radius."""
    nose, px, dx_r, pz, drop = case
    assume(abs(dx_r) > 1e-6 and pz - drop >= 0.0 and drop > 0.002)
    x1, z1 = px + 2.0 * dx_r, pz - drop
    length = Edge.make_line((px / 2.0, pz), (x1 / 2.0, z1)).length
    assume(abs(length - nose) > AGREE)
    moves = [ToolMove(MoveType.FEED, x1, z1, feed=0.003),
             ToolMove(MoveType.FEED, x1, -0.5, feed=0.003)]
    try:
        cc = plan_comp_contour(moves, (px, pz), _bar(nose), True, 0.05, False, "Finish")
        skipped = cc.start == pytest.approx((x1, z1), abs=1e-12)
        assert skipped or cc.start == pytest.approx((px, pz), abs=1e-12)
    except ValueError as exc:
        assert "concave corner" in str(exc), str(exc)
        skipped = False
    assert skipped == (length < nose), (length, nose)


# --- post-planning nose gouge check (_nose_check) ------------------------------------

def _lcnc_centre_minus_tip(q: int, R: float):
    """Nose centre minus the controlled point, transcribed from LinuxCNC itself
    (src/emc/rs274ngc/interp_queue.cc, latheorigin_x / latheorigin_z: tip X =
    centre X - r for Q1/Q2/Q6, + r for Q3/Q4/Q8; tip Z = centre Z - r for
    Q2/Q3/Q7, + r for Q1/Q4/Q5). Deliberately NOT models.tool.nose_centre_offset,
    so the oracle does not share the production translation."""
    dr = R if q in (1, 2, 6) else -R if q in (3, 4, 8) else 0.0
    dz = R if q in (2, 3, 7) else -R if q in (1, 4, 5) else 0.0
    return dr, dz


def test_nose_centre_offset_matches_linuxcnc():
    for q in range(1, 10):
        assert nose_centre_offset(_facing_tool(q, 0.0313)) == pytest.approx(
            _lcnc_centre_minus_tip(q, 0.0313), abs=1e-15), q


_NOSE_TOL = 0.0005
_PART_BOX = (0.2, -0.8, 0.8, -0.2)                    # r0, z0, r1, z1 (radius, Z)


@st.composite
def _nose_paths(draw):
    """(part, tip a, tip b, Q, R) in radius space. Three kinds:
    - random: a random convex part and a random move;
    - top: the nose centre runs along r at a distance within 3% of R - tol
      above a box part's top face (decided by the Z offset and the depth);
    - side: the centre runs along Z at a distance within 3% of R - tol beside
      the box's outer face, for a Q with an X offset (decided by the X offset
      and the depth).
    Centres are placed with the LinuxCNC table above, then turned into tips."""
    from shapely.geometry import MultiPoint, box
    kind = draw(st.sampled_from(["random", "top", "side"]))
    R = draw(st.floats(0.004, 0.0625))
    if kind == "random":
        q = draw(st.integers(1, 9))
        pts = draw(st.lists(st.tuples(st.floats(0.0, 1.0), st.floats(-1.0, 0.0)), min_size=3,
                            max_size=6))
        a = draw(st.tuples(st.floats(-0.1, 1.1), st.floats(-1.1, 0.1)))
        b = draw(st.tuples(st.floats(-0.1, 1.1), st.floats(-1.1, 0.1)))
        return MultiPoint(pts).convex_hull, a, b, q, R
    d = R - _NOSE_TOL + draw(st.floats(-0.03 * R, 0.03 * R))
    r0, z0, r1, z1 = _PART_BOX
    if kind == "top":
        q = draw(st.integers(1, 9))
        u0, u1 = draw(st.floats(0.3, 0.5)), draw(st.floats(0.5, 0.7))
        c0, c1 = (u0, z1 + d), (u1, z1 + d)
    else:
        q = draw(st.sampled_from([1, 2, 3, 4, 6, 8]))
        u0, u1 = draw(st.floats(-0.7, -0.5)), draw(st.floats(-0.5, -0.3))
        c0, c1 = (r1 + d, u0), (r1 + d, u1)
    off = _lcnc_centre_minus_tip(q, R)
    a, b = (c0[0] - off[0], c0[1] - off[1]), (c1[0] - off[0], c1[1] - off[1])
    return box(*_PART_BOX), a, b, q, R


def _kernel_depth(part, c0, c1, R):
    """How far the swept nose runs into the part, on the kernel (BRepExtrema):
    R minus the centre path's distance to the part face, or, when the centre
    path itself enters it, R plus the deepest centre's distance to the part's
    outline (the centres judged are the move's end points, as in the check)."""
    face = Face(Wire.make_polygon(list(part.exterior.coords)[:-1], close=True))
    dist = Edge.make_line(c0, c1).distance_to(face)
    if dist > 0.0:
        return R - dist
    inside = [Vertex(*c, 0).distance_to(face.outer_wire()) for c in (c0, c1)
              if Vertex(*c, 0).distance_to(face) <= 0.0]
    return R + max(inside, default=0.0)


@settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.filter_too_much])
@given(case=_nose_paths())
def test_nose_check_vs_shapely_swept_disk(case):
    """The comp-off gouge verdict and its reported depth against an oracle
    that shares none of the check's arithmetic: the nose centres placed by
    LinuxCNC's own tip translation (interp_queue.cc), the swept nose as
    Shapely's buffered centre path (reported exactly when the path buffered by
    R - tol meets the part), and the depth measured on the kernel (the
    message's 4-place depth within half a unit of the last place). Cases
    within 2e-6 of the tolerance (the buffer's chord error) are not judged."""
    import re

    from shapely.geometry import LineString

    from validation.post_planning_validator import _nose_check

    part, a, b, q, R = case
    assume(part.geom_type == "Polygon" and part.area > 1e-4)
    tool = _facing_tool(q, R)
    assume(math.dist(a, b) > 1e-6)
    off = _lcnc_centre_minus_tip(q, R)
    c0, c1 = (a[0] + off[0], a[1] + off[1]), (b[0] + off[0], b[1] + off[1])
    centres = LineString([c0, c1])
    inner = centres.buffer(R - _NOSE_TOL - 2e-6, quad_segs=256).intersects(part)
    outer = centres.buffer(R - _NOSE_TOL + 2e-6, quad_segs=256).intersects(part)
    assume(inner == outer)
    move = ToolMove(MoveType.FEED, 2.0 * b[0], b[1], feed=0.003)
    found = _nose_check(0, move, 2.0 * a[0], a[1], tool, part, _NOSE_TOL)
    assert bool(found) == inner
    if found:
        reported = float(re.search(r"runs (\d+\.\d+) into", found[0].message).group(1))
        assert abs(reported - _kernel_depth(part, c0, c1, R)) <= 5e-5 + 1e-9, (
            reported, _kernel_depth(part, c0, c1, R))


# --- cleanup start X (CleanupPlanner.plan) --------------------------------------------

def _cleanup_cases():
    od = [{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}]
    od_ch = [{"type": "line", "x": 1.1, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.05},
             {"type": "line", "x": 1.2, "z": -0.6}]
    idw = [{"type": "line", "x": 0.8, "z": 0.0}, {"type": "line", "x": 0.8, "z": -0.6}]
    id_ch = [{"type": "line", "x": 0.9, "z": 0.0}, {"type": "line", "x": 0.8, "z": -0.05},
             {"type": "line", "x": 0.8, "z": -0.6}]
    for allow in (0.002, 0.004, 0.01, 0.02):
        for rows in (od, od_ch):
            for fr, fwf, limit, approach in ((True, True, 0.4, 1.4), (True, False, 0.0, 1.4),
                                             (False, False, 0.0, 1.3), (False, True, 0.6, 1.4)):
                yield pytest.param("od", rows, allow, fr, fwf, limit, approach,
                                   id=f"od-{len(rows)}-{allow}-{fr:d}{fwf:d}-{limit}")
        for rows in (idw, id_ch):
            for fr, limit in ((True, 1.3), (False, 1.1), (True, 1.5)):
                yield pytest.param("id", rows, allow, fr, True, limit, 0.4,
                                   id=f"id-{len(rows)}-{allow}-{fr:d}-{limit}")


@pytest.mark.parametrize("side,rows,allow,fr,fwf,limit,approach", list(_cleanup_cases()))
def test_cleanup_start_x_vs_offset_face(side, rows, allow, fr, fwf, limit, approach):
    """The cleanup's start X (X start + the allowance on OD; X start - the
    allowance for the ID Finish with Facing face leg) against the kernel: the
    X extent of offset_face of the face band inside X start (OD) / outside it
    (ID) grown by the allowance."""
    from models.params import FacingParams
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute

    od = side == "od"
    tool = (_g42_tool(0.016) if od else _bar(0.0157))
    facing = FacingParams(fr, fwf, 0.05 if fr else 0.008, limit, approach, 0.05, FaceFeed.X)
    try:
        profile, stock, roughing, finishing = build_from_fields(
            segments=rows, stock_dia=1.4 if od else 1.5, x_start=0, z_start=0, z_end=-0.6,
            mode=side, pilot_hole_dia=0.0 if od else 0.4, doc_dia=0.06, feed=0.008,
            strategy="staircase", fin_allowance=allow, peck_enabled=False, peck_length=None,
            spindle_rpm=1000, finish_passes=1, finish_feed=0.003, tool_def=tool, facing=facing)
    except ValueError:
        pytest.skip("settings refused before planning")
    res = execute(profile, stock, tool, roughing, finishing)
    assert res.status in (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS), \
        [v.message for v in res.validations]
    plan = res.plan_result
    assert plan.cleanup_passes
    xs_r, fin_r = plan.stock.x_start / 2.0, plan.roughing_params.fin_allowance / 2.0
    if od:
        want = 2.0 * _x_extent(_band(0.0, xs_r), fin_r)[1]
    else:
        assert plan.stock.facing.finish_with_facing
        want = 2.0 * _x_extent(_band(xs_r, xs_r + 1.0), fin_r)[0]
    for p in plan.cleanup_passes:
        assert abs(p.x_level - want) <= AGREE, (p.x_level, want)


# --- grooving blade and control point -------------------------------------------------

@settings(max_examples=200, deadline=None)
@given(q=st.sampled_from([1, 2, 3, 4, 6, 8]), w=st.floats(0.02, 0.25),
       zs=st.floats(-1.0, 0.0), mult=st.one_of(st.just(1.0), st.floats(1.05, 6.0)))
def test_groove_blade_vs_kernel_outline(q, w, zs, mult):
    """The groove's programmed Z of each plunge, its chuck reach and the blade
    interval at each plunge (groove_corner_z, groove_plunges,
    corner_plunge_positions, GroovePlunges.blade_at) against the kernel blade
    rectangle of geometry/tool_outline._groove (built from the Q's tip
    direction, not from groove_corner_z): each interval is that rectangle's Z
    bounds about the programmed point, and the blades cover the groove, the
    first starting at Z start and the last ending at Z end."""
    from shapely.geometry import box
    from shapely.ops import unary_union

    from geometry.tool_outline import tool_outline
    from models.program import GroovingParams
    from models.tool import ID_ORIENTATIONS, InsertSpec
    from planners.grooving_planner import groove_plunges

    ze = zs - w * mult
    params = GroovingParams("single", q in ID_ORIENTATIONS, zs, ze, 0.04, 1.0, False, 0.03,
                            0.01, 0.002, 600, 5, w)
    tool = ToolDef(tool_number=5, nose_radius=0.0, tip_angle=0.0, edge_length=0.0,
                   orientation=ToolOrientation(q), direction=ToolDirection.NEUTRAL,
                   tool_type=ToolType.GROOVING, blade_width=w)
    gp = groove_plunges(params, tool)
    oz = [p[1] for p in tool_outline(InsertSpec(q, 0.0, 0.0, 0.0, "groove", 0.5, w)).outline]
    lo, hi = min(oz), max(oz)
    assert abs(gp.chuck_reach + lo) <= AGREE
    for z, (zmin, zmax) in zip(gp.positions, gp.blade_intervals, strict=True):
        assert abs(zmin - (z + lo)) <= AGREE and abs(zmax - (z + hi)) <= AGREE
    ivs = gp.blade_intervals
    # compute_plunge_positions (pre-campaign) drops a last plunge within TOLERANCE of
    # the one before, so the last edge and the cover are judged to TOLERANCE.
    if len(ivs) > 1:
        assert abs(ivs[0][1] - zs) <= AGREE and abs(ivs[-1][0] - ze) <= TOLERANCE + AGREE
    cut = unary_union([box(a, 0.0, b, 1.0) for a, b in ivs])
    assert box(ze, 0.0, zs, 1.0).difference(cut).area <= TOLERANCE + AGREE
    assert cut.bounds[0] >= ze - TOLERANCE / 2.0 - AGREE
    assert cut.bounds[2] <= zs + TOLERANCE / 2.0 + AGREE


# --- Feed in Z face columns (FacePlanner._columns) -------------------------------------

@settings(max_examples=200, deadline=None)
@given(od=st.booleans(), doc=st.floats(0.005, 0.2), a=st.floats(0.2, 3.0),
       b=st.floats(0.2, 3.0), z_top=st.floats(0.005, 0.2))
def test_face_columns_pull_off_vs_kernel(od, doc, a, b, z_top):
    """Each Feed in Z column's pull-off: an edge at 45 deg to the axis
    (OCCT gp_Dir2d.Angle), up and toward the side the columns came from, ending
    in the region already cleared (between the column and where the columns
    started, Shapely) - unless clamped at the centreline."""
    from shapely.geometry import Point, box

    from planners.face_planner import FACE_PULL

    x_from, x_to = (max(a, b), min(a, b)) if od else (min(a, b), max(a, b))
    assume(abs(x_from - x_to) > 0.02)
    mode = MachiningMode.OD if od else MachiningMode.ID
    params = SimpleNamespace(doc_dia=doc, feed=0.008)
    passes = FacePlanner._columns(None, params, mode, x_from, x_to, min(a, b), max(a, b),
                                  z_top, 0.001)
    assert passes
    for p in passes:
        cut, pull = p.moves[1], p.moves[2]
        if pull.x <= 0.0:
            continue                                     # clamped at the centreline
        dr, dz = (pull.x - cut.x) / 2.0, pull.z - cut.z
        assert abs(dz - FACE_PULL) <= 1e-12
        assert abs(abs(gp_Dir2d(dr, dz).Angle(gp_Dir2d(0.0, 1.0))) - math.pi / 4.0) <= 1e-12
        assert (dr > 0.0) == od
        # cleared: from the column back to where the columns started, and the air beyond
        cleared = box(cut.x / 2.0, -1.0, 10.0, 1.0) if od else box(0.0, -1.0, cut.x / 2.0, 1.0)
        assert cleared.covers(Point(pull.x / 2.0, pull.z)), (pull, x_from)


# --- drill point lengths ---------------------------------------------------------------

@settings(max_examples=200, deadline=None)
@given(rad=st.floats(0.01, 0.75), point=st.floats(60.0, 180.0))
def test_drill_point_lengths_vs_kernel_angle(rad, point):
    """The drill outline's point (geometry/tool_outline._drill) and
    models/program.legacy_tip_length: the edge from the tip to the full
    diameter makes half the point angle with the axis (OCCT gp_Dir2d.Angle)."""
    from geometry.tool_outline import tool_outline
    from models.program import legacy_tip_length
    from models.tool import InsertSpec

    half = math.radians(point / 2.0)
    out = tool_outline(InsertSpec(orientation=9, nose_radius=rad, front_angle=0.0,
                                  back_angle=0.0, shape="drill", ic=2.0 * rad, point_angle=point))
    assert out.outline[0] == (0.0, 0.0)
    sr, sz = out.outline[1]
    assert sr == pytest.approx(rad, abs=1e-15)
    for length in (sz, legacy_tip_length(2.0 * rad, point)):
        if point >= 180.0:
            assert length == 0.0
            continue
        angle = gp_Dir2d(rad, length).Angle(gp_Dir2d(0.0, 1.0))
        assert abs(abs(angle) - half) <= 1e-12, (angle, half)
