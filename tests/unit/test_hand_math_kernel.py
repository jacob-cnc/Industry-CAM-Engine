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
from models.profile import MachiningMode
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from planners.comp_contour import (
    EDGE_SLIVER_LIMIT,
    _collinear_on,
    entry_corner_sliver,
    plan_comp_contour,
)
from planners.face_planner import rect_nose_limits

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
