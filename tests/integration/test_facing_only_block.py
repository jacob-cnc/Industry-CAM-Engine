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

import pytest
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from models.moves import MoveType
from models.params import FacingParams, FaceFeed
from models.tool import ToolDef, ToolOrientation, ToolDirection, ToolType, nose_centre_offset
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from models.tool_policy import facing_orientations
from pipeline.pipeline import execute
from models.profile import MachiningMode

# Real inserts with the shape and IC the card carries (the facing-only check
# refuses a tool without them): a CNMG .500 and a CCMT .375 bar, 95/175.
OD_TOOL = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                  ToolType.TURNING, front_angle=95.0, back_angle=175.0,
                  insert_shape="C", insert_ic=0.5)
ID_TOOL = ToolDef(1, 0.0157, 80.0, 0.375, ToolOrientation(3), ToolDirection.RIGHT,
                  ToolType.BORING, description="CCMT bar", front_angle=95.0, back_angle=175.0,
                  insert_shape="C", insert_ic=0.375)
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
        finish_passes=passes,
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


def _body_refused(side, q, feed, xs):
    """Which of these cases the insert-body check may refuse (PR #33
    re-review), for this file's 95/175 inserts: an X start inside the bar,
    where the insert reaches past its nose into the ring that must stay (every
    Q but ID Q7, whose body lies on the X end side); and ID Q7 with Feed in Z,
    whose body can lead into the uncut face beside a column (refused when it
    does - with the nominal IC .5 this file's bar's body lands beyond X end,
    the reviewer's .0625-.375 C inserts are refused below)."""
    inside = xs != SIDES[side]["xs"][0]
    if side == "id" and q == 7:
        return True        # body beyond X end (Feed in X) or rubbing (Feed in Z): X end 1.3
    return inside


@pytest.mark.parametrize("side,q,feed,allow,ze,xs,xe,passes,spring", list(_cases()))
def test_nose_stays_in_the_rectangle_and_finishes_it_exactly(side, q, feed, allow, ze, xs, xe,
                                                             passes, spring):
    res, tool = _run(side, q, feed=feed, allow=allow, ze=ze, xs=xs, xe=xe, passes=passes,
                     spring=spring)
    inside = xs != SIDES[side]["xs"][0]
    if inside and not (side == "id" and q == 7):
        assert res.plan_result is None                 # the ring beyond X start is cut
    if res.plan_result is None:
        # only the insert-body refusals, only where they can happen
        assert _body_refused(side, q, feed, xs), [v.message for v in res.validations]
        msg = " ".join(v.message for v in res.validations if v.severity.value == "error")
        assert f"T{tool.tool_number} (Q{q}" in msg and "body" in msg
        if inside and not (side == "id" and q == 7):
            assert "beyond X start" in msg
        return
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
@pytest.mark.parametrize("change", ["extra move", "missing move"])
def test_writer_emits_every_planned_move_of_a_finish_face_pass(side, change):
    """Audit 1.5: a facing-only finish pass is emitted move by move, each
    labelled by what it does - no fixed list of 5 for a sixth move to be
    dropped against (or a missing one invented): the G-code is the motion
    the checks judged."""
    res, _tool = _run(side)
    plan = res.plan_result
    p = plan.finish_passes[0]
    whats = ["clearance Z over X end", "feed down at X end", "face cut to X start",
             "45 deg pull-off", "clearance Z"]
    if change == "extra move":
        moves = list(p.moves) + [dataclasses.replace(p.moves[-1], z=p.moves[-1].z + 0.05)]
        whats.append("clearance Z")
    else:
        moves, whats = list(p.moves)[:-1], whats[:-1]
    bad = dataclasses.replace(plan, finish_passes=[dataclasses.replace(p, moves=moves)]
                              + list(plan.finish_passes[1:]))
    lines = [ln for ln in GCodeWriter().write(bad).splitlines() if "; Finish face pass 1: " in ln]
    assert [ln.split("; Finish face pass 1: ")[1] for ln in lines] == whats
    from models.gcode_format import coord_text
    assert [ln.split()[2:4] for ln in lines] == [
        [f"X{coord_text(m.x, 'inch')}", f"Z{coord_text(m.z, 'inch')}"] for m in moves]


@pytest.mark.parametrize("side", list(SIDES))
@pytest.mark.parametrize("q", range(1, 10))
def test_only_facing_orientations_are_accepted(side, q):
    if q in facing_orientations(MachiningMode(side)):
        res, _t = _run(side, q)
        # accepted before planning; ID Q7 is then refused by the body check
        # at this X end (1.3 < the stock OD)
        if side == "id" and q == 7:
            assert res.plan_result is None and "body" in _errors(res)
        else:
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


def _rs274_cases():
    for side in SIDES:
        for q, feed, allow, ze, xs in itertools.product(
                facing_orientations(MachiningMode(side)), (FaceFeed.X, FaceFeed.Z),
                (0.0, 0.010), (0.0, -0.020), SIDES[side]["xs"]):
            if xs != SIDES[side]["xs"][0] and not (side == "id" and q == 7):
                continue                     # refused before output (tested above)
            for xe in SIDES[side]["xe"]:
                yield pytest.param(side, q, feed, allow, ze, xs, xe,
                                   id=f"{side}-Q{q}-{feed.value}-fin{allow}-ze{ze}-xs{xs}-xe{xe}")


@pytest.mark.needs_rs274
@pytest.mark.parametrize("side,q,feed,allow,ze,xs,xe", list(_rs274_cases()))
def test_facing_only_block_runs_clean_in_linuxcnc(side, q, feed, allow, ze, xs, xe):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, tool = _run(side, q, feed=feed, allow=allow, ze=ze, xs=xs, xe=xe, passes=1)
    if res.plan_result is None and _body_refused(side, q, feed, xs):
        return                               # the insert-body refusal (tested above)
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


# --- The insert body, not just the nose (PR #33 re-review) -------------------

def _insert_tool(side, q, shape="C", ic=None):
    """A real insert as the Tools tab carries it: a 95 / 175 C insert, IC .500
    (OD, the repo's CNMG) or .375 (ID bar)."""
    base = _tool(side, q)
    return dataclasses.replace(base, insert_shape=shape,
                               insert_ic=(0.5 if side == "od" else 0.375) if ic is None else ic)


def _run_tool(side, tool, feed=FaceFeed.X, xs=None, allow=0.010, xe=None):
    s = SIDES[side]
    xs = s["xs"][0] if xs is None else xs
    facing = FacingParams(face_roughing=True, finish_with_facing=False, stock_face_z=0.0,
                          face_limit_x=0.0, approach_x=0.0, approach_z=APPROACH_Z,
                          feed_direction=feed, profile=False, rect_x_start=xs,
                          rect_x_end=s["xe"][0] if xe is None else xe, rect_z_start=ZS,
                          rect_z_end=0.0)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[], stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=0.0, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=0.04, feed=ROUGH_FEED, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=1, finish_feed=FINISH_FEED,
        tool_def=tool, facing=facing)
    return execute(profile, stock, tool, roughing, finishing)


def _errors(res):
    return " ".join(v.message + " " + v.recommendation for v in res.validations
                    if v.severity.value == "error")


@pytest.mark.parametrize("feed", [FaceFeed.X, FaceFeed.Z])
@pytest.mark.parametrize("allow", [0.0, 0.010])
def test_cnmg_with_x_start_inside_the_bar_is_refused(feed, allow):
    """Reviewer probe 1: Q2 CNMG (R.016, 95/175, IC .500), stock 1.4, X start 1.2.
    The insert's front edge reaches past its nose into the ring beyond X start
    (the probe measured 88.57 % of it removed)."""
    res = _run_tool("od", _insert_tool("od", 2), feed=feed, xs=1.2, allow=allow)
    assert res.plan_result is None
    msg = _errors(res)
    assert "T4 (Q2, C IC 0.5000)" in msg and "beyond X start" in msg and "1.2000" in msg
    assert "Set X start to the stock OD" in msg and "end clearance" in msg


@pytest.mark.parametrize("ic", [0.0625, 0.125, 0.1875, 0.25, 0.375])
@pytest.mark.parametrize("allow", [0.0, 0.010])
def test_id_q7_feed_in_z_is_refused_for_every_insert_size(ic, allow):
    """Earlier probe: ID Q7 C insert, pilot / X start .4, X end 1.3, Feed in Z.
    The insert body leads into the uncut face beside the first column."""
    res = _run_tool("id", _insert_tool("id", 7, ic=ic), feed=FaceFeed.Z, allow=allow)
    assert res.plan_result is None
    msg = _errors(res)
    assert "(Q7, C" in msg and "body" in msg and "Feed in Z" in msg
    assert "Use Feed in X, or a tool with Q3 or Q8" in msg


@pytest.mark.parametrize("side,q,feed", [
    ("od", 2, FaceFeed.X), ("od", 2, FaceFeed.Z),     # CNMG Q2, X start at the stock OD
    ("id", 3, FaceFeed.Z), ("id", 8, FaceFeed.Z),     # ID Q3 / Q8 Feed in Z
    ("id", 3, FaceFeed.X), ("id", 8, FaceFeed.X),
    ("id", 7, FaceFeed.X),                            # ID Q7 Feed in X, X end at the stock OD
])
@pytest.mark.parametrize("allow", [0.0, 0.010])
def test_real_inserts_still_face_at_the_bar_edge(side, q, feed, allow):
    res = _run_tool(side, _insert_tool(side, q), feed=feed, allow=allow,
                    xe=_must_pass_xe(side, q))
    assert res.status in OK, _errors(res)


def _must_pass_xe(side, q):
    """ID Q7's body lies beyond X end, where the face is raw: it can face only
    out to the stock OD (X end 1.5). Every other must-pass case keeps the
    default X end."""
    return SIDES["id"]["stock"] if (side, q) == ("id", 7) else None


@pytest.mark.parametrize("feed", [FaceFeed.X, FaceFeed.Z])
@pytest.mark.parametrize("xs", [0.4, 0.6])
def test_id_q7_body_beyond_x_end_is_refused(feed, xs):
    """Re-review probe 1: ID stock 1.5, pilot .4, X start .6 (and .4), X end 1.3,
    Q7 C IC .375. Outside the rectangle the face is raw at Z start, and the
    Q7 body runs over it beyond X end (or rubs the uncut face, Feed in Z)."""
    res = _run_tool("id", _insert_tool("id", 7), feed=feed, xs=xs)
    assert res.plan_result is None
    msg = _errors(res)
    assert "T1 (Q7, C IC 0.3750)" in msg and "body" in msg
    if feed == FaceFeed.X or xs == 0.6:
        assert "beyond X end" in msg and "Set X end to the stock OD" in msg


_ENVELOPE_NOTE = "took the tool as filling its edge angles (I95 J175) all the way back"


@pytest.mark.parametrize("feed", [FaceFeed.X, FaceFeed.Z])
@pytest.mark.parametrize("side,q", [(side, q) for side in SIDES
                                    for q in facing_orientations(MachiningMode(side))])
@pytest.mark.parametrize("shape", ["", "C"])
def test_unknown_size_uses_the_edge_angle_envelope(side, q, feed, shape):
    """Audit 1.2 (owner 2026-12-11): a tool without a size on its card is no
    longer refused for that alone. Re-review probe 2 stays answered without a
    nominal size: the body is the edge-angle envelope (validation/tool_body
    tier 2), which contains every real insert with those angles, so whatever
    the real .375 / .500 insert is refused for, the envelope is refused for
    too; and a refusal the envelope alone causes says what it assumed."""
    real = _insert_tool(side, q)
    unknown = dataclasses.replace(real, insert_shape=shape, insert_ic=0.0)
    for xs in SIDES[side]["xs"]:
        got = {}
        for name, tool in (("real", real), ("envelope", unknown)):
            res = _run_tool(side, tool, feed=feed, xs=xs)
            got[name] = (res.plan_result is None, _errors(res))
        if got["real"][0]:
            assert got["envelope"][0], (xs, got["real"][1])
        if got["envelope"][0]:
            assert f"T{unknown.tool_number} (Q{q}, size not on its card)" in got["envelope"][1]
            if not got["real"][0]:
                assert _ENVELOPE_NOTE in got["envelope"][1], got["envelope"][1]


def test_tier2_feeds_remove_the_cut_not_the_run_out_envelope(monkeypatch):
    """PR #40 review BLOCKER: OD facing-only X start 1.4, X end .4, Z start
    .05, Feed in X; T4 Q2 R.016 I60 J120, no size. When a feed removed the
    whole run-out envelope, the replay lost material that a later rapid (X0.4
    Z0.03 -> X0.42 Z0.04) then ran .11486 into, and the block returned
    SUCCESS. Feeds remove the body's cut, rapids are tested with its contact,
    as in every other replay: refused, saying what was assumed."""
    import validation.material_sweep as ms
    import validation.rapid_collision as rc
    from validation.tool_body import tool_body
    tool = dataclasses.replace(_insert_tool("od", 2), insert_shape="", insert_ic=0.0,
                               front_angle=60.0, back_angle=120.0, nose_radius=0.016)
    seen, replayed = [], []
    real, real_sweep = ms.run_material, rc._sweep
    monkeypatch.setattr(ms, "run_material", lambda stock, moves, **kw: seen.extend(moves)
                        or real(stock, moves, **kw))
    monkeypatch.setattr(rc, "_sweep", lambda t, pts, b: replayed.append(b)
                        or real_sweep(t, pts, b))
    res = _run_tool("od", tool, feed=FaceFeed.X, xs=1.4, xe=0.4)
    assert res.plan_result is None
    msg = _errors(res)
    assert "rapid" in msg and "runs T4 (Q2, size not on its card) into material" in msg, msg
    assert "filling its edge angles (I60 J120) all the way back" in msg
    body = tool_body(tool, 1.0)
    feeds = [o for kind, o, _p in seen if kind == "feed"]
    assert feeds and all(o is None for kind, o, _p in seen if kind == "rapid")
    from validation.material_sweep import outline_polygon
    assert all(outline_polygon(o).symmetric_difference(body.cut).area < 1e-9 for o in feeds)
    # rapids are the gate's replay (audit 1.5): the body's contact, which runs
    # out past the cut; feeds there remove the same cut
    assert any(not b.difference(body.cut).is_empty for b in replayed)
    assert any(b.symmetric_difference(body.cut).area < 1e-9 for b in replayed)


def test_a_custom_tool_with_its_width_uses_its_true_shape():
    """A custom card (ground / brazed / form tool) with its width across its
    edges in the IC field is a known size: the true shape, as an insert."""
    tool = dataclasses.replace(_insert_tool("id", 7), insert_shape="custom", insert_ic=0.375)
    res = _run_tool("id", tool)
    assert res.plan_result is None
    assert "T1 (Q7, custom IC 0.3750)" in _errors(res)
    assert _ENVELOPE_NOTE not in _errors(res)


def test_od_x_end_inside_the_bar_is_raw_beyond_it():
    """OD X end > 0: the face from X end in to the centre is raw at Z start too;
    a CNMG Q2 facing to X end .4 leaves it (the body stays on the X start side)."""
    res = _run_tool("od", _insert_tool("od", 2), xe=0.4)
    assert res.status in OK, _errors(res)


def test_insert_without_edge_angles_is_refused():
    """Refused before planning by the tool policy's profile rule (audit 1.3),
    as the Program tab always did; the body check never sees it."""
    tool = dataclasses.replace(_insert_tool("od", 2), front_angle=0.0, back_angle=0.0)
    res = _run_tool("od", tool)
    assert res.plan_result is None
    assert "has no edge angles in the tool table (I and J are 0)" in _errors(res)


def test_the_card_carries_the_insert_shape_and_ic():
    from tools.tool_card_data import ToolCardData, insert_spec, tool_card_to_tool_def
    card = ToolCardData(tool_number=4, tool_type="Turning RH", insert_code="CNMG",
                        orientation=2, description="CNMG", nose_radius=0.016,
                        front_angle=95.0, back_angle=175.0, x_offset=0.0, z_offset=0.0,
                        x_wear=0.0, z_wear=0.0)
    tool = tool_card_to_tool_def(card)
    spec = insert_spec(card)
    assert (tool.insert_shape, tool.insert_ic) == (spec.shape, spec.ic)
    assert tool.insert_shape == "C"


@pytest.mark.needs_rs274
@pytest.mark.parametrize("side,q,feed", [
    ("od", 2, FaceFeed.X), ("od", 2, FaceFeed.Z),
    ("id", 3, FaceFeed.Z), ("id", 8, FaceFeed.Z), ("id", 7, FaceFeed.X),
])
@pytest.mark.parametrize("allow", [0.0, 0.010])
def test_real_inserts_at_the_bar_edge_run_clean_in_linuxcnc(side, q, feed, allow):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings
    tool = _insert_tool(side, q)
    res = _run_tool(side, tool, feed=feed, allow=allow, xe=_must_pass_xe(side, q))
    assert res.status in OK, _errors(res)
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [tool])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes


# --- An unresolved depth keeps its reason (PR #76 review) --------------------

def _unresolved_instead_of_above(monkeypatch):
    """Every verdict that would be ABOVE comes back UNRESOLVED: the check
    then cannot establish clearance, and must say so - not that it cut."""
    import validation.rapid_collision as rc
    from validation.inscribed_depth import ABOVE, UNRESOLVED
    real = rc._verdict

    def forced(g, floor):
        v = real(g, floor)
        return v._replace(verdict=UNRESOLVED) if v.verdict == ABOVE else v
    monkeypatch.setattr(rc, "_verdict", forced)


def test_unresolved_keep_region_contact_is_refused_as_unproven(monkeypatch):
    _unresolved_instead_of_above(monkeypatch)
    res = _run_tool("od", _insert_tool("od", 2), feed=FaceFeed.X, xs=1.2, allow=0.0)
    assert res.plan_result is None
    msg = _errors(res)
    assert "may cut the face beyond X start" in msg and "clearance is not established" in msg
    assert "reaches past its nose" not in msg


def test_unresolved_body_rub_is_refused_as_unproven(monkeypatch):
    _unresolved_instead_of_above(monkeypatch)
    res = _run_tool("id", _insert_tool("id", 7, ic=0.25), feed=FaceFeed.Z, allow=0.0)
    assert res.plan_result is None
    msg = _errors(res)
    assert "may run into material not cut yet" in msg
    assert "clearance is not established" in msg
