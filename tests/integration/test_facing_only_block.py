"""Facing-only profile blocks (Profile Off; owner ruling 2026-12-10, issue #26).

The block faces the rectangle X start..X end (diameter) by Z start (the raw
face) .. Z end (the finished face), starting at (X start, Z start). OD:
X start > X end (outside in); ID: X start < X end (bore out).

Invariants over OD / ID x Feed in X / Feed in Z x allowance 0 / .010 x Z end
0 / -.020 x X end x DOC smaller / larger than what there is x 1-2 finish
passes and a spring pass:

- every cutting move lies in the rectangle;
- the tool comes in and leaves at the clearance Z; below it, a rapid only runs
  where the block has already cut (in front of the last cut level, inside the
  rectangle's X range);
- pass order from X start toward X end (columns) / from Z start down (levels),
  the last exactly on its limit (X end / Z end + the allowance), one pass when
  the DOC covers what there is;
- finish face pass(es) from X end to X start (OD X- to X+, ID X+ to X-), the
  last at Z end, at the finish feed (roughing feed at allowance 0),
  uncompensated, out to the clearance;
- the plain refusals, and the air notes.

rs274 (CI): every case runs to the end, with no gouge, no rapid into material,
and nothing left in the rectangle.
"""

import itertools
import shutil

import pytest

from models.moves import MoveType
from models.params import FacingParams, FaceFeed
from models.tool import ToolDef, ToolOrientation, ToolDirection, ToolType
from models.validation import PipelineStatus
from outputs.gcode_writer import GCodeWriter
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute

OD_TOOL = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                  ToolType.TURNING, front_angle=95.0, back_angle=175.0)
ID_TOOL = ToolDef(1, 0.0157, 80.0, 0.375, ToolOrientation(3), ToolDirection.RIGHT,
                  ToolType.BORING, description="CCMT bar", front_angle=95.0, back_angle=175.0)
OK = (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS)
ROUGH_FEED, FINISH_FEED = 0.008, 0.003
ZS = 0.05
APPROACH_Z = 0.1
SIDES = {
    # stock, pilot, X start, X end choices, tool
    "od": dict(stock=1.4, pilot=0.0, xs=1.4, xe=(0.4, 0.0), tool=OD_TOOL),
    "id": dict(stock=1.5, pilot=0.4, xs=0.4, xe=(1.3,), tool=ID_TOOL),
}


def _facing(side, fr, feed, xs, xe, zs, ze, approach_z=APPROACH_Z):
    return FacingParams(face_roughing=fr, finish_with_facing=False, stock_face_z=0.0,
                        face_limit_x=0.0, approach_x=0.0, approach_z=approach_z,
                        feed_direction=feed, profile=False, rect_x_start=xs, rect_x_end=xe,
                        rect_z_start=zs, rect_z_end=ze)


def _run(side, fr=True, feed=FaceFeed.X, allow=0.010, ze=0.0, xs=None, xe=None, zs=ZS,
         doc=0.04, passes=1, spring=False, approach_z=APPROACH_Z):
    s = SIDES[side]
    xs = s["xs"] if xs is None else xs
    xe = s["xe"][0] if xe is None else xe
    facing = _facing(side, fr, feed, xs, xe, zs, ze, approach_z)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[], stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=0.0, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=doc, feed=ROUGH_FEED, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=passes, finish_doc_dia=max(allow, 0.002) / passes,
        finish_feed=FINISH_FEED, finish_spring_pass=spring, tool_def=s["tool"],
        facing=facing, stock_back_z=None)
    return execute(profile, stock, s["tool"], roughing, finishing), facing


def _amount(side, feed, xs, xe, zs, ze, allow):
    """What there is to face, on the radius: Z for Feed in X, X for Feed in Z."""
    return (zs - ze - allow / 2.0) if feed == FaceFeed.X else abs(xs - xe) / 2.0


def _cases():
    for side, feed, allow, ze, doc_vs, (passes, spring) in itertools.product(
            SIDES, (FaceFeed.X, FaceFeed.Z), (0.0, 0.010), (0.0, -0.020), ("small", "large"),
            ((1, False), (2, True))):
        if allow == 0.0 and passes > 1:
            continue
        for xe in SIDES[side]["xe"]:
            yield pytest.param(side, feed, allow, ze, xe, doc_vs, passes, spring,
                               id=f"{side}-{feed.value}-fin{allow}-ze{ze}-xe{xe}-{doc_vs}-p{passes}"
                                  f"{'s' if spring else ''}")


def _doc(side, feed, xe, ze, allow, doc_vs):
    s = SIDES[side]
    if doc_vs == "small":
        return 0.04
    return 2.0 * _amount(side, feed, s["xs"], xe, ZS, ze, allow) * 1.2


@pytest.mark.parametrize("side,feed,allow,ze,xe,doc_vs,passes,spring", list(_cases()))
def test_rectangle_invariants(side, feed, allow, ze, xe, doc_vs, passes, spring):
    s = SIDES[side]
    xs = s["xs"]
    doc = _doc(side, feed, xe, ze, allow, doc_vs)
    res, facing = _run(side, feed=feed, allow=allow, ze=ze, xe=xe, doc=doc, passes=passes,
                       spring=spring)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    fin_r = allow / 2.0
    lo, hi = min(xs, xe), max(xs, xe)
    away = 1.0 if side == "od" else -1.0              # toward X start
    z_clear = APPROACH_Z
    assert plan.roughing_passes == [] and plan.cleanup_passes == [] and plan.finish_tool is None

    # --- face roughing: in the rectangle, in and out at the clearance, order, last exact
    faces = plan.face_passes
    assert faces
    cut_floor = ZS
    for p in faces:
        assert p.moves[0].move_type == MoveType.RAPID and p.moves[0].z == z_clear
        assert p.moves[-1].move_type == MoveType.RAPID and p.moves[-1].z == z_clear
        for m in p.moves:
            if m.move_type == MoveType.FEED:
                assert lo - 1e-9 <= m.x <= hi + 1e-9 and ze - 1e-9 <= m.z <= ZS + 1e-9, m
                assert m.feed == ROUGH_FEED
                cut_floor = min(cut_floor, m.z)
            elif m.z < z_clear - 1e-9:
                # below the clearance only over what is already cut (or in
                # front of Z start)
                assert m.z >= cut_floor - 1e-9 and lo - 0.021 <= m.x <= hi + 0.021, (m, cut_floor)
    if feed == FaceFeed.X:
        levels = [p.z_end for p in faces]
        assert levels == sorted(levels, reverse=True) and len(set(levels)) == len(levels)
        assert levels[-1] == ze + fin_r                                  # exactly on its limit
        for p in faces:
            cut = [m for m in p.moves if m.move_type == MoveType.FEED]
            assert (cut[0].x, cut[-1].x) == (xs, xe)                     # X start toward X end
            assert all(m.z == p.z_end for m in cut[1:])
    else:
        cols = [p.x_level for p in faces]
        assert all((a - b) * away > 0 for a, b in zip([xs] + cols, cols))
        assert cols[-1] == xe                                            # exactly on its limit
        for p in faces:
            (plunge,) = [m for m in p.moves if m.move_type == MoveType.FEED]
            assert plunge.x == p.x_level and plunge.z == ze + fin_r
    if doc_vs == "large":
        assert len(faces) == 1

    # --- finish face passes: X end to X start, last at Z end, out to the clearance
    cuts = [p for p in plan.finish_passes if not p.is_spring_pass]
    if allow == 0.0 and feed == FaceFeed.X:
        assert cuts == []                       # the last level is Z end (issue #31)
    else:
        assert len(cuts) == passes
        for k, p in enumerate(cuts):
            level = ze + fin_r * (passes - 1 - k) / passes
            assert p.z_start == pytest.approx(level, abs=1e-12)
            assert (p.x_level, p.moves[-1].x) == (xe, xs)
            assert (xs - xe) * away > 0                                  # OD X- to X+, ID X+ to X-
            assert {m.feed for m in p.moves} == {ROUGH_FEED if allow == 0.0 else FINISH_FEED}
            cc = p.comp_contour
            assert cc.comp_code == "G40" and cc.start == (xe, level)
            assert cc.z_clear == pytest.approx(z_clear)
        assert cuts[-1].z_start == ze
        springs = [p for p in plan.finish_passes if p.is_spring_pass]
        assert len(springs) == int(spring)
        for sp in springs:
            assert [(m.x, m.z) for m in sp.moves] == [(m.x, m.z) for m in cuts[-1].moves]
        last = plan.finish_passes[-1]
        assert [(m.x, m.z) for m in last.retract_moves] == [(xs, z_clear)]
    for m in plan.tool_moves:
        if m.move_type == MoveType.FEED:
            assert lo - 1e-9 <= m.x <= hi + 1e-9 and ze - 1e-9 <= m.z <= ZS + 1e-9, m
    GCodeWriter().write(plan)


def test_a_low_approach_z_is_raised_in_front_of_z_start():
    res, _f = _run("od", approach_z=0.03)                # behind Z start .05
    assert res.status in OK
    assert {p.moves[0].z for p in res.plan_result.face_passes} == {ZS + 0.050}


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
    res, _f = _run(side, xs=xs, feed=feed)
    assert res.status == PipelineStatus.SUCCESS_WITH_WARNINGS
    assert any("start in air" in v.message for v in res.validations)
    s = SIDES[side]
    if feed == FaceFeed.Z:                    # no column over air only
        edge = s["pilot"] if side == "id" else s["stock"]
        away = 1.0 if side == "od" else -1.0
        assert all((edge - p.x_level) * away > 0 for p in res.plan_result.face_passes)


def test_face_roughing_off_skims_only_the_allowance():
    res, _f = _run("od", fr=False, zs=0.004, allow=0.010)
    assert res.status in OK
    plan = res.plan_result
    assert plan.face_passes == [] and len(plan.finish_passes) == 1
    assert plan.finish_passes[0].z_start == 0.0


needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None,
                                 reason="LinuxCNC rs274 not installed")


def _rs274_cases():
    for side, feed, allow, ze, (passes, spring) in itertools.product(
            SIDES, (FaceFeed.X, FaceFeed.Z), (0.0, 0.010), (0.0, -0.020), ((1, False), (2, True))):
        if allow == 0.0 and passes > 1:
            continue
        for xe in SIDES[side]["xe"]:
            yield pytest.param(side, feed, allow, ze, xe, passes, spring,
                               id=f"{side}-{feed.value}-fin{allow}-ze{ze}-xe{xe}-p{passes}"
                                  f"{'s' if spring else ''}")


@needs_rs274
@pytest.mark.parametrize("side,feed,allow,ze,xe,passes,spring", list(_rs274_cases()))
def test_facing_only_block_runs_clean_in_linuxcnc(side, feed, allow, ze, xe, passes, spring):
    from shapely.geometry import box
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    s = SIDES[side]
    res, _facing = _run(side, feed=feed, allow=allow, ze=ze, xe=xe, passes=passes, spring=spring)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [s["tool"]])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    # nothing is left in the rectangle (away from its X end corner, where the
    # nose radius leaves its fillet)
    lo, hi = sorted((s["xs"] / 2.0, xe / 2.0))
    left = sections.finished.intersection(box(lo + 0.03, ze + 1e-4, hi - 0.03, ZS))
    assert left.area < 1e-6, left.bounds
