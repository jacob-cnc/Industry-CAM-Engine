"""Facing-only profile blocks (Profile Off; owner ruling 2026-12-10, issue #26).

The block faces the rectangle X start..X end (diameter) by Z start (the raw
face) .. Z end (the finished face), starting at (X start, Z start). OD:
X start > X end (outside in); ID: X start < X end (bore out). Every move is
planned on the PHYSICAL NOSE and programmed as the tool's imaginary tip for its
orientation (PR #33 re-review), so the checks here sweep the real nose circle
along the emitted moves (models.tool.nose_centre_offset), never the tip.

Invariants over every orientation a facing-only block accepts (OD Q2/Q6/Q7,
ID Q3/Q7/Q8) x Feed in X / Feed in Z x allowance 0 / .010 x Z end 0 / -.020 x
X end x X start at / inside the stock x 1 pass / 2 + spring:

- the swept nose (centreline folded) stays inside the rectangle, or in front
  of Z start (the clearance);
- the finish face pass's nose leaves the face exactly at Z end and reaches
  exactly X end (within .0001), and the face is flat at Z end across it;
- no rapid's nose runs into material still there (the stock model minus
  what the nose has swept so far);
- pass order from X start toward X end, the last exactly on its limit;
- refusals: the other orientations, a rectangle narrower than the nose, X order,
  Z order; X start in air is a note.

rs274 (CI): every case runs to the end, with no gouge (including the ring
beyond an X start inside the stock), no rapid into material, nothing left.
"""

import dataclasses
import itertools
import shutil

import pytest
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from models.moves import MoveType
from models.params import FacingParams, FaceFeed
from models.tool import ToolDef, ToolOrientation, ToolDirection, ToolType, nose_centre_offset
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields, facing_orientations
from pipeline.pipeline import execute
from models.profile import MachiningMode

OD_TOOL = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                  ToolType.TURNING, front_angle=95.0, back_angle=175.0)
ID_TOOL = ToolDef(1, 0.0157, 80.0, 0.375, ToolOrientation(3), ToolDirection.RIGHT,
                  ToolType.BORING, description="CCMT bar", front_angle=95.0, back_angle=175.0)
OK = (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS)
ROUGH_FEED, FINISH_FEED = 0.008, 0.003
ZS = 0.05
APPROACH_Z = 0.1
EPS = 1e-4
SIDES = {
    # stock, pilot, X start at the stock / inside it, X end choices, tool
    "od": dict(stock=1.4, pilot=0.0, xs=(1.4, 1.2), xe=(0.4, 0.0), tool=OD_TOOL),
    "id": dict(stock=1.5, pilot=0.4, xs=(0.4, 0.6), xe=(1.3,), tool=ID_TOOL),
}


def _tool(side, q):
    return dataclasses.replace(SIDES[side]["tool"], orientation=ToolOrientation(q))


def _run(side, q=None, fr=True, feed=FaceFeed.X, allow=0.010, ze=0.0, xs=None, xe=None,
         zs=ZS, doc=0.04, passes=1, spring=False, approach_z=APPROACH_Z):
    s = SIDES[side]
    tool = s["tool"] if q is None else _tool(side, q)
    xs = s["xs"][0] if xs is None else xs
    xe = s["xe"][0] if xe is None else xe
    facing = FacingParams(face_roughing=fr, finish_with_facing=False, stock_face_z=0.0,
                          face_limit_x=0.0, approach_x=0.0, approach_z=approach_z,
                          feed_direction=feed, profile=False, rect_x_start=xs, rect_x_end=xe,
                          rect_z_start=zs, rect_z_end=ze)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[], stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=0.0, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=doc, feed=ROUGH_FEED, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=passes, finish_doc_dia=max(allow, 0.002) / passes,
        finish_feed=FINISH_FEED, finish_spring_pass=spring, tool_def=tool,
        facing=facing, stock_back_z=None)
    return execute(profile, stock, tool, roughing, finishing), tool


def _centres(tool, moves):
    off = nose_centre_offset(tool)
    return [(m.x / 2.0 + off[0], m.z + off[1]) for m in moves]


def _sweep(tool, start, moves, shrink=0.0):
    """The nose circle swept from ``start`` (a nose centre) along ``moves``,
    the centreline folded (the far side of the axis is the same face)."""
    pts = [start] + _centres(tool, moves)
    R = tool.nose_radius - shrink
    parts = [LineString([a, b]).buffer(R, 64) if a != b else Point(a).buffer(R, 64)
             for a, b in zip(pts, pts[1:])]
    g = unary_union(parts)
    mirror = g.intersection(box(-10, -10, 0, 10))
    if not mirror.is_empty:
        from shapely.affinity import scale
        g = unary_union([g.intersection(box(0, -10, 10, 10)), scale(mirror, -1, 1, origin=(0, 0))])
    return g


def _material(side, xs, xe, ze):
    """The stock model of the work before the block: the bar behind Z end, and
    in front of it the face from X end out to the stock (OD) / pilot out to X
    end (ID), up to Z start."""
    s = SIDES[side]
    R, r_in = s["stock"] / 2.0, s["pilot"] / 2.0
    front = box(xe / 2.0, ze, R, ZS) if side == "od" else box(r_in, ze, xe / 2.0, ZS)
    return unary_union([box(r_in, ze - 0.25, R, ze), front])


def _cases():
    for side in SIDES:
        for q, feed, allow, ze, xs, (passes, spring) in itertools.product(
                facing_orientations(MachiningMode(side)), (FaceFeed.X, FaceFeed.Z),
                (0.0, 0.010), (0.0, -0.020), SIDES[side]["xs"], ((1, False), (2, True))):
            if allow == 0.0 and passes > 1:
                continue
            for xe in SIDES[side]["xe"]:
                yield pytest.param(side, q, feed, allow, ze, xs, xe, passes, spring,
                                   id=f"{side}-Q{q}-{feed.value}-fin{allow}-ze{ze}-xs{xs}-xe{xe}"
                                      f"-p{passes}{'s' if spring else ''}")


@pytest.mark.parametrize("side,q,feed,allow,ze,xs,xe,passes,spring", list(_cases()))
def test_nose_stays_in_the_rectangle_and_finishes_it_exactly(side, q, feed, allow, ze, xs, xe,
                                                             passes, spring):
    res, tool = _run(side, q, feed=feed, allow=allow, ze=ze, xs=xs, xe=xe, passes=passes,
                     spring=spring)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    R = tool.nose_radius
    lo, hi = sorted((xs / 2.0, xe / 2.0))
    if side == "od" and xe == 0.0:
        lo = 0.0
    # the clearance: the nose in front of Z start (+ the approach), or in the
    # rectangle; beyond an X start at the bar edge is air too (the nose starts
    # outside the bar there, so the edge has no lip)
    allowed = [box(lo, ze, hi, 10.0), box(-10.0, ZS, 10.0, 10.0)]
    edge_r = (SIDES[side]["stock"] if side == "od" else SIDES[side]["pilot"]) / 2.0
    if side == "od" and xs / 2.0 >= edge_r - 1e-9:
        allowed.append(box(edge_r, ze, 10.0, 10.0))
    if side == "id" and xs / 2.0 <= edge_r + 1e-9:
        allowed.append(box(-10.0, ze, edge_r, 10.0))
    allowed = unary_union(allowed)
    material = _material(side, xs, xe, ze)
    first = _centres(tool, plan.tool_moves[:1])[0]
    assert first[1] - R >= ZS - 1e-9                           # starts in front of the face
    pos, cleared = first, box(-10, ZS, 10, 10)
    for m in plan.tool_moves:
        sw = _sweep(tool, pos, [m])
        assert sw.difference(allowed).area < 1e-9, (m, sw.difference(allowed).bounds)
        if m.move_type == MoveType.RAPID:
            # touching what is cut is fine: judged 2e-5 inside the nose circle,
            # above the polygon chord error of the sweeps (~5e-6)
            hit = _sweep(tool, pos, [m], 2e-5).intersection(material).difference(cleared)
            assert hit.area < 1e-8, (m, hit.bounds)
        else:
            cleared = unary_union([cleared, sw])
        pos = _centres(tool, [m])[0]
    assert pos[1] - R >= ZS - 1e-9                             # ends in front of the face

    # pass order and the last exactly on its limit (nose-centre terms)
    fin_r = allow / 2.0
    away = 1.0 if side == "od" else -1.0
    faces = plan.face_passes
    assert faces
    if feed == FaceFeed.X:
        bottoms = [min(c[1] for c in _centres(tool, p.moves)) - R for p in faces]
        assert bottoms == sorted(bottoms, reverse=True)
        assert bottoms[-1] == pytest.approx(ze + fin_r, abs=1e-12)
    else:
        cols = [_centres(tool, [p.moves[1]])[0][0] for p in faces]
        assert all((a - b) * away > 0 for a, b in zip(cols, cols[1:]))
        end = 0.0 if (side == "od" and xe == 0.0) else xe / 2.0 + away * R
        assert cols[-1] == pytest.approx(end, abs=1e-12)

    # the finish face passes: last at Z end, X end to X start, feed, exact face
    cuts = [p for p in plan.finish_passes if not p.is_spring_pass]
    assert len(cuts) == passes
    for k, p in enumerate(cuts):
        level = ze + fin_r * (passes - 1 - k) / passes
        c = _centres(tool, p.moves)
        assert c[1][1] - R == pytest.approx(level, abs=1e-12)
        assert (c[2][0] - c[1][0]) * away > 0                    # OD X- to X+, ID X+ to X-
        assert {m.feed for m in p.moves if m.move_type == MoveType.FEED} == {
            ROUGH_FEED if allow == 0.0 else FINISH_FEED}
    last = cuts[-1]
    # its sweep from the clearance above X end: down X end, across the face
    face = _sweep(tool, _centres(tool, last.moves[:1])[0], last.moves[1:])
    bx = face.bounds                                            # (rmin, zmin, rmax, zmax)
    assert bx[1] == pytest.approx(ze, abs=EPS)                  # exactly at Z end
    reach = bx[0] if side == "od" else bx[2]                    # toward X end
    assert reach == pytest.approx(lo if side == "od" else hi, abs=EPS)
    # flat at Z end across the face (beyond the nose-radius fillet at the X ends)
    centre_face = side == "od" and xe == 0.0
    flat = box(0.0 if centre_face else lo + 1.05 * R, ze + EPS, hi - 1.05 * R, ze + R * 0.3)
    assert flat.difference(face).area < 1e-9
    springs = [p for p in plan.finish_passes if p.is_spring_pass]
    assert len(springs) == int(spring)
    for sp in springs:
        assert [(m.x, m.z) for m in sp.moves] == [(m.x, m.z) for m in last.moves]
    GCodeWriter().write(plan)


@pytest.mark.parametrize("side", list(SIDES))
@pytest.mark.parametrize("q", range(1, 10))
def test_only_facing_orientations_are_accepted(side, q):
    if q in facing_orientations(MachiningMode(side)):
        res, _t = _run(side, q)
        assert res.status in OK
    else:
        with pytest.raises(ValueError, match=rf"T\d+ is Q{q}"):
            _run(side, q)


def test_facing_orientations_follow_q_tip_direction():
    assert facing_orientations(MachiningMode.OD) == [2, 6, 7]
    assert facing_orientations(MachiningMode.ID) == [3, 7, 8]


@pytest.mark.parametrize("side,xs,xe", [("od", 0.03, 0.0), ("od", 0.5, 0.44), ("id", 0.5, 0.56)])
def test_a_rectangle_narrower_than_the_nose_is_refused(side, xs, xe):
    with pytest.raises(ValueError, match="too narrow"):
        _run(side, xs=xs, xe=xe)


def test_a_low_approach_z_is_raised_in_front_of_z_start():
    res, tool = _run("od", approach_z=0.03)                # behind Z start .05
    assert res.status in OK
    tops = {_centres(tool, p.moves[:1])[0][1] - tool.nose_radius for p in res.plan_result.face_passes}
    assert all(abs(t - (ZS + 0.050)) < 1e-12 for t in tops)


@pytest.mark.parametrize("side,xs,xe,match", [
    ("od", 1.0, 1.0, "the same"),
    ("id", 0.8, 0.8, "the same"),
    ("od", 0.4, 1.4, "larger than X end"),
    ("id", 1.3, 0.4, "smaller than X end"),
])
def test_x_start_and_x_end_are_refused_when_they_do_not_fit_the_side(side, xs, xe, match):
    with pytest.raises(ValueError, match=match):
        _run(side, xs=xs, xe=xe)


@pytest.mark.parametrize("zs,ze", [(0.0, 0.0), (0.0, 0.01), (-0.01, 0.0)])
def test_z_end_at_or_above_z_start_is_refused(zs, ze):
    with pytest.raises(ValueError, match="Z end"):
        _run("od", zs=zs, ze=ze)


def test_face_roughing_off_with_more_than_the_allowance_is_refused():
    with pytest.raises(ValueError, match="Face roughing is off"):
        _run("od", fr=False)


@pytest.mark.parametrize("side,xs,feed", [("od", 1.6, FaceFeed.X), ("od", 1.6, FaceFeed.Z),
                                          ("id", 0.3, FaceFeed.X), ("id", 0.3, FaceFeed.Z)])
def test_x_start_in_air_is_a_note(side, xs, feed):
    res, tool = _run(side, xs=xs, feed=feed)
    assert res.status == PipelineStatus.SUCCESS_WITH_WARNINGS
    assert any("start in air" in v.message for v in res.validations)
    if feed == FaceFeed.Z:                    # no column whose nose is all in air
        s = SIDES[side]
        R = tool.nose_radius
        for p in res.plan_result.face_passes:
            c = _centres(tool, [p.moves[1]])[0][0]
            assert (c - R < s["stock"] / 2.0) if side == "od" else (c + R > s["pilot"] / 2.0)


def test_face_roughing_off_skims_only_the_allowance():
    res, tool = _run("od", fr=False, zs=0.004, allow=0.010)
    assert res.status in OK
    plan = res.plan_result
    assert plan.face_passes == [] and len(plan.finish_passes) == 1
    c = _centres(tool, plan.finish_passes[0].moves)
    assert c[1][1] - tool.nose_radius == pytest.approx(0.0, abs=1e-12)


needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None,
                                 reason="LinuxCNC rs274 not installed")


def _rs274_cases():
    for side in SIDES:
        for q, feed, allow, ze, xs in itertools.product(
                facing_orientations(MachiningMode(side)), (FaceFeed.X, FaceFeed.Z),
                (0.0, 0.010), (0.0, -0.020), SIDES[side]["xs"]):
            for xe in SIDES[side]["xe"]:
                yield pytest.param(side, q, feed, allow, ze, xs, xe,
                                   id=f"{side}-Q{q}-{feed.value}-fin{allow}-ze{ze}-xs{xs}-xe{xe}")


@needs_rs274
@pytest.mark.parametrize("side,q,feed,allow,ze,xs,xe", list(_rs274_cases()))
def test_facing_only_block_runs_clean_in_linuxcnc(side, q, feed, allow, ze, xs, xe):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, tool = _run(side, q, feed=feed, allow=allow, ze=ze, xs=xs, xe=xe, passes=1)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [tool])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes      # incl. the ring beyond X start
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    # nothing is left in the rectangle away from the nose fillets at its X ends
    R = tool.nose_radius
    lo, hi = sorted((xs / 2.0, xe / 2.0))
    lo_in = 0.0 if (side == "od" and xe == 0.0) else lo + 1.6 * R
    left = sections.finished.intersection(box(lo_in, ze + 1e-4, hi - 1.6 * R, ZS))
    assert left.area < 1e-7, left.bounds
