"""Explicit facing in profile blocks (issue #26, owner rulings 2026-12-10).

Invariants over Face roughing x Finish with Facing x feed direction x OD/ID x
first segment (wall, chamfer, arc) x DOC smaller than / equal to / larger than
what there is to face x allowance 0 and above 0:

- face passes only with Face roughing on; their order is fixed by the side
  (OD X+ toward X-, ID X- toward X+) whatever the feed direction; the last
  level / column lands exactly on its limit (Z0 + the allowance / Face limit X)
  and none goes past it; a DOC at least the face amount gives one pass;
- no face move goes past Face limit X or below Z0 + the allowance;
- Finish with Facing on: the final contour starts on the face at Face limit X
  and runs along it into the segments with no retract or lift, at the finish
  feed (the roughing feed at allowance 0), and comp enters it on the face;
- both off: no face passes, and no contour move touches the face;
- the plain refusals.

rs274 (CI): every combination runs to the end in LinuxCNC's interpreter with no
gouge, nothing left to remove and no rapid into material.
"""

import itertools
import shutil

import pytest

from models.moves import MoveType, PassType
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

SIDES = {
    "od": dict(stock=1.4, pilot=0.0, face_limit=0.4, approach_x=1.4, tool=OD_TOOL, shapes={
        "wall": [(1.2, 0.0), (1.2, -0.6)],
        "chamfer": [(1.1, 0.0), (1.2, -0.05), (1.2, -0.6)],
        "arc": [(1.0, 0.0), (1.2, -0.1, 0.1), (1.2, -0.6)]}),
    "id": dict(stock=1.5, pilot=0.4, face_limit=1.3, approach_x=0.4, tool=ID_TOOL, shapes={
        "wall": [(0.8, 0.0), (0.8, -0.6)],
        "chamfer": [(0.9, 0.0), (0.8, -0.05), (0.8, -0.6)],
        "arc": [(1.0, 0.0), (0.8, -0.1, -0.1), (0.8, -0.6)]}),
}
STOCK_FACE = 0.05
COMBOS = [(True, True, FaceFeed.X), (True, True, FaceFeed.Z), (True, False, FaceFeed.X),
          (True, False, FaceFeed.Z), (False, True, FaceFeed.X), (False, False, FaceFeed.X)]
DOC_VS_FACE = {"smaller": 0.4, "equal": 1.0, "larger": 1.5}
ALLOWANCES = (0.0, 0.010)


def _rows(pts):
    return [{"type": "arc" if len(p) > 2 else "line", "x": p[0], "z": p[1],
             "radius": p[2] if len(p) > 2 else 0.0} for p in pts]


def _face_amount(side, fr, feed, allow):
    """(what there is to face on the radius, stock face Z) for this setting:
    Feed in X steps Z, Feed in Z steps X across the band."""
    s = SIDES[side]
    if not fr:                       # only the cleanup takes the face: keep it shallow
        return None, 0.004 + allow / 2.0
    if feed == FaceFeed.X:
        return STOCK_FACE - allow / 2.0, STOCK_FACE
    edge = s["pilot"] if side == "id" else s["stock"]
    return abs(edge - s["face_limit"]) / 2.0, STOCK_FACE


def _generate(side, shape, fr, fwf, feed, doc_vs, allow, stock_face=None, face_limit=None,
              doc=None):
    s = SIDES[side]
    amount, face_z = _face_amount(side, fr, feed, allow)
    if doc is None:
        doc = 2.0 * amount * DOC_VS_FACE[doc_vs] if amount is not None else 0.06
    facing = FacingParams(
        face_roughing=fr, finish_with_facing=fwf,
        stock_face_z=face_z if stock_face is None else stock_face,
        face_limit_x=s["face_limit"] if face_limit is None else face_limit,
        approach_x=s["approach_x"], approach_z=0.05, feed_direction=feed)
    rows = _rows(s["shapes"][shape])
    profile, stock, roughing, finishing = build_from_fields(
        segments=rows, stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=-0.6, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=doc, feed=ROUGH_FEED, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=1, finish_doc_dia=max(allow, 0.002), finish_feed=FINISH_FEED,
        tool_def=s["tool"], facing=facing)
    return execute(profile, stock, s["tool"], roughing, finishing), facing, doc


def _cases():
    for side, shape, (fr, fwf, feed), allow in itertools.product(
            SIDES, ("wall", "chamfer", "arc"), COMBOS, ALLOWANCES):
        for doc_vs in (DOC_VS_FACE if fr else ("equal",)):
            yield pytest.param(side, shape, fr, fwf, feed, doc_vs, allow,
                               id=f"{side}-{shape}-FR{int(fr)}-FwF{int(fwf)}-{feed.value}-"
                                  f"{doc_vs}-{allow}")


def _path(p):
    return [(p.x_level, p.z_start)] + [(m.x, m.z) for m in p.moves]


@pytest.mark.parametrize("side,shape,fr,fwf,feed,doc_vs,allow", list(_cases()))
def test_facing_invariants(side, shape, fr, fwf, feed, doc_vs, allow):
    s = SIDES[side]
    res, facing, doc = _generate(side, shape, fr, fwf, feed, doc_vs, allow)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    fin_r = allow / 2.0
    away = 1.0 if side == "od" else -1.0          # toward the stock surface (OD) / pilot (ID)
    limit = facing.face_limit_x
    first_x = s["shapes"][shape][0][0]

    # --- face roughing: only when on; order fixed by the side; last exactly on its limit
    faces = plan.face_passes
    if not fr:
        assert faces == []
    else:
        assert faces
        for p in faces:
            for m in p.moves:
                if m.move_type == MoveType.FEED:
                    assert (m.x - limit) * away >= -1e-9, (m.x, limit)    # never past Face limit X
                    assert m.z >= fin_r - 1e-9                             # never below Z0 + allowance
        if feed == FaceFeed.X:
            levels = [p.moves[-1].z for p in faces]
            assert levels == sorted(levels, reverse=True) and len(set(levels)) == len(levels)
            assert levels[-1] == fin_r                                     # exactly on the limit
            for p in faces:                                                # each cuts toward Face limit X
                assert (p.moves[0].x - p.moves[-1].x) * away > 0
                assert p.moves[-1].x == limit
            if DOC_VS_FACE[doc_vs] >= 1.0:
                assert len(levels) == 1
        else:
            cols = [p.x_level for p in faces]
            assert cols == sorted(cols, reverse=(side == "od")) and len(set(cols)) == len(cols)
            assert cols[-1] == limit                                       # exactly on the limit
            steps = [abs(a - b) for a, b in zip([s["stock"] if side == "od" else s["pilot"]] + cols, cols)]
            assert max(steps) <= doc + 1e-9
            for p in faces:
                plunge = [m for m in p.moves if m.move_type == MoveType.FEED]
                assert len(plunge) == 1 and plunge[0].z == fin_r and plunge[0].x == p.x_level
            if DOC_VS_FACE[doc_vs] >= 1.0:
                assert len(cols) == 1

    # --- the final contour (the finish pass; at allowance 0 it uses the roughing feed)
    (finish,) = plan.finish_passes
    contour_feed = ROUGH_FEED if allow == 0.0 else FINISH_FEED
    assert {m.feed for m in finish.moves} == {contour_feed}
    contours = [finish] + list(plan.cleanup_passes)
    if fwf:
        for p in contours:
            level = 0.0 if p is finish else fin_r
            # the cleanup runs one allowance (on the diameter) off Face limit X
            start_x = limit if p is finish else limit + away * allow
            path = _path(p)
            assert path[0] == pytest.approx((start_x, level), abs=1e-9), path[:3]
            # along the face toward the first point, then down into the segments:
            # every move a cut (no rapid), and never back up in Z (no lift)
            assert all(m.move_type != MoveType.RAPID for m in p.moves)
            zs = [z for _, z in path]
            assert all(b <= a + 1e-9 for a, b in zip(zs, zs[1:])), zs
            assert path[1][1] == pytest.approx(level, abs=1e-9)
            assert (path[1][0] - path[0][0]) * away > 0                    # OD X- to X+, ID X+ to X-
            # comp enters on the face, one nose radius beyond its start
            cc = p.comp_contour
            assert cc.face_entry and cc.start == pytest.approx(path[0], abs=1e-9)
    else:
        # the comp contour (what comp cuts) starts at or beyond the first point
        # and never runs on the face: no point of it on the face side of the
        # first point (more than the allowance) at or in front of Z0
        for p in contours:
            cc = p.comp_contour
            for x, z in [cc.start] + [(m.x, m.z) for m in cc.contour]:
                on_face = (first_x - x) * away > 2.0 * allow + 1e-6 and z > -1e-6
                assert not on_face, (p.pass_type, (x, z), first_x)


def test_offline_face_stock_deeper_than_one_step_is_refused():
    """Face roughing off + Finish with Facing on: the cleanup takes the face in
    one cut, up to one roughing step (half the DOC); more is refused with both
    numbers."""
    with pytest.raises(ValueError) as e:
        _generate("od", "wall", False, True, FaceFeed.X, "equal", 0.010, stock_face=0.050)
    msg = str(e.value)
    assert "0.0450" in msg and "0.0300" in msg and "Face roughing" in msg
    # exactly one step is accepted
    res, _f, _d = _generate("od", "wall", False, True, FaceFeed.X, "equal", 0.010, stock_face=0.035)
    assert res.status in OK


@pytest.mark.parametrize("side,limit", [("od", 1.2), ("od", 1.3), ("id", 0.8), ("id", 0.6)])
def test_finish_with_facing_needs_face_limit_on_the_face_side(side, limit):
    with pytest.raises(ValueError, match="Face limit X"):
        _generate(side, "wall", True, True, FaceFeed.X, "smaller", 0.010, face_limit=limit)


def test_face_roughing_with_nothing_in_front_is_a_note():
    res, _f, _d = _generate("od", "wall", True, False, FaceFeed.X, "smaller", 0.010, stock_face=0.0)
    assert res.status in OK
    assert res.plan_result.face_passes == []
    assert any("nothing in front of the face" in v.message for v in res.validations)


def test_od_approach_x_inside_the_first_point_is_refused_without_finish_with_facing():
    s = SIDES["od"]
    facing = FacingParams(False, False, 0.0, 0.4, 0.8, 0.05)
    with pytest.raises(ValueError, match="Approach X"):
        build_from_fields(
            segments=_rows(s["shapes"]["wall"]), stock_dia=1.4, x_start=0.0, z_start=0.0,
            z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.06, feed=ROUGH_FEED,
            strategy="staircase", fin_allowance=0.01, peck_enabled=False, peck_length=None,
            spindle_rpm=900, finish_passes=1, finish_doc_dia=0.01, finish_feed=FINISH_FEED,
            tool_def=OD_TOOL, facing=facing)


@pytest.mark.parametrize("mode,xs,zs,first,fr,fwf", [
    ("od", 0.0, 0.1, 1.0, True, True),     # full face, the default program
    ("od", 1.4, 0.1, 1.0, False, False),   # X Start at the stock: no facing
    ("od", 1.2, 0.1, 1.0, True, False),    # X Start outside the first point: ring only
    ("od", 1.0, 0.1, 1.0, True, False),    # X Start at the first point: ring only
    ("od", 0.0, 0.002, 1.0, False, True),  # face already at Z0: the contour skims it
    ("od", 0.0, 0.1, 0.0, True, True),     # a dome from the centre
    ("id", 1.2, 0.1, 0.8, True, False),    # ID: no program finished along its face
    ("id", 0.8, 0.1, 0.8, False, False),   # ID X Start at the bore: no face passes
    ("id", 0.4, 0.1, 0.8, False, False),   # ID X Start at the pilot
])
def test_programs_saved_before_issue_26_read_as_they_meant(mode, xs, zs, first, fr, fwf):
    from models.profile import MachiningMode
    from models.stock import legacy_facing
    f = legacy_facing(MachiningMode(mode), xs, zs, 0.01, 1.4, 0.4 if mode == "id" else 0.0, first)
    assert (f.face_roughing, f.finish_with_facing) == (fr, fwf)
    assert (f.stock_face_z, f.face_limit_x, f.approach_x, f.approach_z) == (zs, xs, xs, zs)
    assert f.feed_direction == FaceFeed.X


# --- Finish with Facing on every finish pass (PR #33 review) -----------------

def _multi(side, shape, passes, spring, allow=0.012, finish_tool=None):
    s = SIDES[side]
    facing = FacingParams(True, True, STOCK_FACE, s["face_limit"], s["approach_x"], 0.05)
    profile, stock, roughing, finishing = build_from_fields(
        segments=_rows(s["shapes"][shape]), stock_dia=s["stock"], x_start=0.0, z_start=0.0,
        z_end=-0.6, mode=side, pilot_hole_dia=s["pilot"], doc_dia=0.04, feed=ROUGH_FEED,
        strategy="staircase", fin_allowance=allow, peck_enabled=False, peck_length=None,
        spindle_rpm=900, finish_passes=passes, finish_doc_dia=allow / passes,
        finish_feed=FINISH_FEED, finish_spring_pass=spring, tool_def=s["tool"], facing=facing)
    return execute(profile, stock, s["tool"], roughing, finishing, finish_tool=finish_tool), facing


MULTI = [(n, spring) for n in (1, 2, 3) for spring in (False, True) if (n, spring) != (1, False)]


@pytest.mark.parametrize("side", list(SIDES))
@pytest.mark.parametrize("shape", ["wall", "chamfer"])
@pytest.mark.parametrize("passes,spring", MULTI)
def test_every_finish_pass_runs_along_the_face(side, shape, passes, spring):
    """Each finish cutting pass starts on the face at its own offset (Z0 + its
    remaining allowance / 2, Face limit X -/+ that allowance) and runs along it
    into the profile with no lift; the spring pass repeats the final pass,
    face leg included."""
    res, facing = _multi(side, shape, passes, spring)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    allow = 0.012
    away = 1.0 if side == "od" else -1.0
    cuts = [p for p in plan.finish_passes if not p.is_spring_pass]
    assert len(cuts) == passes
    for k, p in enumerate(cuts):
        remaining = allow * (passes - k - 1) / passes
        path = _path(p)
        assert path[0] == pytest.approx((facing.face_limit_x + away * remaining, remaining / 2.0),
                                        abs=1e-9), (k, path[:3])
        assert path[1][1] == pytest.approx(remaining / 2.0, abs=1e-9)
        assert (path[1][0] - path[0][0]) * away > 0
        assert all(m.move_type != MoveType.RAPID for m in p.moves)
        zs = [z for _, z in path]
        assert all(b <= a + 1e-9 for a, b in zip(zs, zs[1:])), zs
        assert p.comp_contour.face_entry and p.comp_contour.start == pytest.approx(path[0], abs=1e-9)
        assert {m.feed for m in p.moves} == {FINISH_FEED}
    levels = [_path(p)[0][1] for p in cuts]
    assert levels == sorted(levels, reverse=True) and levels[-1] == 0.0
    springs = [p for p in plan.finish_passes if p.is_spring_pass]
    assert len(springs) == int(spring)
    for sp in springs:
        final = cuts[-1]
        assert _path(sp) == _path(final)
        assert sp.comp_contour.start == final.comp_contour.start and sp.comp_contour.face_entry
    GCodeWriter().write(plan)


def test_finish_only_face_stock_is_refused_without_face_roughing():
    """The finish only takes the finish allowance on the face: with the
    allowance covering the whole removal there is no cleanup, so face stock
    beyond it is refused with both numbers when Face roughing is off."""
    import dataclasses
    s = SIDES["od"]
    t5 = dataclasses.replace(OD_TOOL, tool_number=5)
    for fr, ok in ((False, False), (True, True)):
        facing = FacingParams(fr, True, 0.039, 0.4, 1.22, 0.05)
        profile, stock, roughing, finishing = build_from_fields(
            segments=_rows(s["shapes"]["wall"]), stock_dia=1.22, x_start=0.0, z_start=0.0,
            z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.06, feed=ROUGH_FEED,
            strategy="staircase", fin_allowance=0.020, peck_enabled=False, peck_length=None,
            spindle_rpm=900, finish_passes=1, finish_doc_dia=0.02, finish_feed=FINISH_FEED,
            tool_def=OD_TOOL, facing=facing)
        res = execute(profile, stock, OD_TOOL, roughing, finishing, finish_tool=t5)
        if ok:
            # Face roughing on: the face passes run first with the roughing tool,
            # down to Z0 + the allowance, even in a finish-only schedule
            assert res.status in OK, [v.message for v in res.validations]
            plan = res.plan_result
            assert plan.roughing_passes == [] and plan.cleanup_passes == []
            assert plan.face_passes and plan.face_passes[-1].moves[-1].z == 0.010
            assert all(m.feed == ROUGH_FEED for p in plan.face_passes for m in p.moves
                       if m.move_type == MoveType.FEED)
            code = GCodeWriter().write(plan)
            assert code.index("T4 M6") < code.index("FACE PASSES") < code.index("T5 M6")
        else:
            assert res.plan_result is None
            msg = " ".join(v.message + " " + v.recommendation for v in res.validations
                           if v.severity.value == "error")
            assert "0.0390" in msg and "0.0100" in msg
            assert "Face roughing" in msg and "Stock face Z" in msg


# --- Profile Off: a facing-only block (rev 3) --------------------------------

def _facing_only(side, fr, feed, allow, doc=0.04, stock_face=None, face_limit=None, passes=1,
                 spring=False):
    s = SIDES[side]
    facing = FacingParams(
        face_roughing=fr, finish_with_facing=False,
        stock_face_z=(STOCK_FACE if fr else allow / 2.0) if stock_face is None else stock_face,
        face_limit_x=s["face_limit"] if face_limit is None else face_limit,
        approach_x=0.0, approach_z=0.05, feed_direction=feed, profile=False)
    profile, stock, roughing, finishing = build_from_fields(
        segments=[], stock_dia=s["stock"], x_start=0.0, z_start=0.0, z_end=0.0, mode=side,
        pilot_hole_dia=s["pilot"], doc_dia=doc, feed=ROUGH_FEED, strategy="staircase",
        fin_allowance=allow, peck_enabled=False, peck_length=None, spindle_rpm=900,
        finish_passes=passes, finish_doc_dia=max(allow, 0.002), finish_feed=FINISH_FEED,
        finish_spring_pass=spring, tool_def=s["tool"], facing=facing, stock_back_z=-0.5)
    return execute(profile, stock, s["tool"], roughing, finishing), facing


def _facing_only_cases():
    for side, (fr, feed), allow, passes in itertools.product(
            SIDES, ((True, FaceFeed.X), (True, FaceFeed.Z), (False, FaceFeed.X)), ALLOWANCES, (1, 2)):
        if allow == 0.0 and passes > 1:
            continue
        yield pytest.param(side, fr, feed, allow, passes,
                           id=f"{side}-FR{int(fr)}-{feed.value}-{allow}-p{passes}")


@pytest.mark.parametrize("side,fr,feed,allow,passes", list(_facing_only_cases()))
def test_facing_only_block(side, fr, feed, allow, passes):
    s = SIDES[side]
    res, facing = _facing_only(side, fr, feed, allow, passes=passes)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    fin_r = allow / 2.0
    limit = facing.face_limit_x
    edge = s["pilot"] if side == "id" else s["stock"]
    away = 1.0 if side == "od" else -1.0
    assert plan.roughing_passes == [] and plan.cleanup_passes == [] and plan.finish_tool is None
    if fr:
        assert plan.face_passes
        last = plan.face_passes[-1]
        if feed == FaceFeed.X:
            assert last.moves[-1].z == fin_r and last.moves[-1].x == limit
        else:
            assert last.x_level == limit
    else:
        assert plan.face_passes == []
    finishes = [p for p in plan.finish_passes if not p.is_spring_pass]
    if allow == 0.0 and fr and feed == FaceFeed.X:
        assert finishes == []                    # the last roughing level is Z0 (issue #31)
    else:
        assert len(finishes) == passes
        assert finishes[-1].z_start == 0.0
        levels = [p.z_start for p in finishes]
        assert levels == sorted(levels, reverse=True)
        for p in finishes:
            # along the face from Face limit X: OD X- to X+, ID X+ to X-
            assert (p.x_level, p.moves[-1].x) == (limit, edge)
            assert (edge - limit) * away > 0
            # finish feed; at allowance 0 the roughing feed (issue #31)
            assert {m.feed for m in p.moves} == {ROUGH_FEED if allow == 0.0 else FINISH_FEED}
            assert p.comp_contour.face_entry and p.comp_contour.start == (limit, p.z_start)
    lo, hi = min(limit, edge), max(limit, edge)
    for m in plan.tool_moves:
        assert m.z >= -1e-9                                         # never behind Z0
        if m.move_type == MoveType.FEED:
            assert lo - 1e-9 <= m.x <= hi + 1e-9                    # never past the face
    GCodeWriter().write(plan)


@pytest.mark.parametrize("side,limit", [("od", 1.4), ("od", 1.6), ("id", 0.4), ("id", 0.3)])
def test_facing_only_face_limit_on_the_wrong_side_is_refused(side, limit):
    with pytest.raises(ValueError, match="Face limit X"):
        _facing_only(side, True, FaceFeed.X, 0.010, face_limit=limit)


def test_facing_only_stock_face_behind_z0_is_refused():
    with pytest.raises(ValueError, match="behind Z0"):
        _facing_only("od", True, FaceFeed.X, 0.010, stock_face=-0.01)


needs_rs274 = pytest.mark.skipif(shutil.which("rs274") is None,
                                 reason="LinuxCNC rs274 not installed")


@needs_rs274
@pytest.mark.parametrize("side,fr,feed,allow,passes", list(_facing_only_cases()))
def test_facing_only_block_runs_clean_in_linuxcnc(side, fr, feed, allow, passes):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, _facing = _facing_only(side, fr, feed, allow, passes=passes)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [SIDES[side]["tool"]])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    # the face in front of Z0 inside the band is gone
    from shapely.geometry import box
    s = SIDES[side]
    lo_r, hi_r = sorted((_facing.face_limit_x / 2.0, (s["pilot"] if side == "id" else s["stock"]) / 2.0))
    left = sections.finished.intersection(box(lo_r + 0.03, 1e-4, hi_r - 0.03, 1.0))
    assert left.area < 1e-6, left.bounds


def _rs274_cases():
    for side, shape, (fr, fwf, feed), allow, doc in itertools.product(
            SIDES, ("wall", "chamfer", "arc"), COMBOS, ALLOWANCES, (0.04, 0.06)):
        yield pytest.param(side, shape, fr, fwf, feed, allow, doc,
                           id=f"{side}-{shape}-FR{int(fr)}-FwF{int(fwf)}-{feed.value}-{allow}-doc{doc}")


@needs_rs274
@pytest.mark.parametrize("side,shape,fr,fwf,feed,allow,doc", list(_rs274_cases()))
def test_facing_runs_clean_in_linuxcnc(side, shape, fr, fwf, feed, allow, doc):
    """A working roughing DOC (.040 / .060 on the diameter: Feed in X faces the
    .050 in 2 or 3 levels, Feed in Z crosses the band in many columns)."""
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, facing, _doc = _generate(side, shape, fr, fwf, feed, "equal", allow, doc=doc)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [SIDES[side]["tool"]])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    if fwf:
        # the part's face (Face limit X to the first point) is cut to Z0: nothing
        # is left in front of it, scallops included
        from shapely.geometry import box
        first_r = SIDES[side]["shapes"][shape][0][0] / 2.0
        lo, hi = sorted((facing.face_limit_x / 2.0, first_r))
        left = sections.finished.intersection(box(lo + 0.03, 1e-4, hi - 0.03, 1.0))
        assert left.area < 1e-6, left.bounds


@needs_rs274
@pytest.mark.parametrize("side", list(SIDES))
@pytest.mark.parametrize("shape", ["wall", "chamfer"])
@pytest.mark.parametrize("passes,spring", MULTI)
def test_every_finish_pass_on_the_face_runs_clean_in_linuxcnc(side, shape, passes, spring):
    from shapely.geometry import box
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, facing = _multi(side, shape, passes, spring)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [SIDES[side]["tool"]])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
    first_r = SIDES[side]["shapes"][shape][0][0] / 2.0
    lo, hi = sorted((facing.face_limit_x / 2.0, first_r))
    left = sections.finished.intersection(box(lo + 0.03, 1e-4, hi - 0.03, 1.0))
    assert left.area < 1e-6, left.bounds                    # nothing left on the face


@needs_rs274
def test_finish_only_with_face_roughing_runs_clean_in_linuxcnc():
    import dataclasses
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings
    s = SIDES["od"]
    t5 = dataclasses.replace(OD_TOOL, tool_number=5)
    facing = FacingParams(True, True, 0.039, 0.4, 1.22, 0.05)
    profile, stock, roughing, finishing = build_from_fields(
        segments=_rows(s["shapes"]["wall"]), stock_dia=1.22, x_start=0.0, z_start=0.0,
        z_end=-0.6, mode="od", pilot_hole_dia=0.0, doc_dia=0.06, feed=ROUGH_FEED,
        strategy="staircase", fin_allowance=0.020, peck_enabled=False, peck_length=None,
        spindle_rpm=900, finish_passes=1, finish_doc_dia=0.02, finish_feed=FINISH_FEED,
        tool_def=OD_TOOL, facing=facing)
    res = execute(profile, stock, OD_TOOL, roughing, finishing, finish_tool=t5)
    assert res.status in OK, [v.message for v in res.validations]
    plan = res.plan_result
    code = GCodeWriter().write(plan)
    assert "PROGRAM_END" in run_rs274(code, [OD_TOOL, t5])
    errors, _notes = operator_findings(check_rapids(code, plan))
    assert errors == [], errors
    sections = compute_sections(code, plan)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    # the finish tool took only the allowance on the face: everything in front
    # of Z0 + the allowance was removed by the face passes (roughing tool)
    # (judged from .001 above it: CI 48599638478 saw 1.8e-6 sq in of sweep noise
    # right at the face passes' level; the defect being guarded took .029)
    from shapely.geometry import box
    above = sections.finish.intersection(box(0.21, 0.011, 0.59, 1.0))
    assert above.area < 1e-6, (above.area, above.bounds)
