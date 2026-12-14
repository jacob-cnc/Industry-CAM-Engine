"""Face passes exist only where they remove material (owner ruling 2026-12-09,
issue #23 / F19), as the engine reads the stock: the bar from the axis (OD) or
pilot hole (ID) to the stock OD, up to its front face (models.stock.stock_front_z,
Z0 when Z start is at or below the allowance). The stock and the finished part
here are the cut-region check's own Shapely model (validation/cut_regions.py),
not the planner's arithmetic.

Found in F2 (PR #21): an OD with X start 0 and Z start at or below the allowance
got face passes in the air with the roughing tool."""
import itertools
import os
import sys

import pytest
from shapely.geometry import box

from validation.cut_regions import part_polygon, stock_polygon

sys.path.insert(0, os.path.dirname(__file__))
from test_tool_reach import BAR, CNMG, _rows  # noqa: E402


OD_STEP = dict(mode="od", rows=_rows(0.6, (0.6, -0.4), (1.0, -0.4), (1.0, -1.0)),
               stock=1.4, pilot=0.0, tool=CNMG, x_starts=(0.0, 0.6, 1.0, 1.4, 1.6))
ID_BORE = dict(mode="id", rows=_rows(0.8, (0.8, -0.3), (0.6, -0.3), (0.6, -0.8)),
               stock=1.5, pilot=0.4, tool=BAR, x_starts=(0.8, 1.0, 1.2))
FINS = (0.004, 0.02)
Z_STARTS = (0.0, 0.005, 0.05, 0.1)


def _run(shape, x_start, z_start, fin, strategy="staircase", planned=True):
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute
    p, s, r, f = build_from_fields(
        segments=shape["rows"], stock_dia=shape["stock"], x_start=x_start, z_start=z_start,
        z_end=min(x["z"] for x in shape["rows"]), stock_back_z=None, mode=shape["mode"],
        pilot_hole_dia=shape["pilot"], doc_dia=0.06, feed=0.008, strategy=strategy,
        fin_allowance=fin, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False,
        tool_def=shape["tool"], x_park=3.0, z_park=1.0, corner_breaks=[])
    res = execute(p, s, shape["tool"], r, f)
    if planned:
        assert res.plan_result is not None, [v.message for v in res.validations]
    return res


def _band_short_of_the_profile(shape, x_start, z_start, fin):
    """Stock in front of Z0 deeper than the DOC (.030 on the radius) above the
    roughing's first level, and an OD X start (= Face limit X) outside the
    profile's first point inside the bar: roughing would cut the unfaced
    face deeper than its DOC, which the owner rulings 2026-12-14 refuse
    (validation/pre_planning_validator.validate_face_band_reaches_profile).
    Z start .005 leaves .003 of it: within the DOC, so it plans."""
    first = shape["rows"][0]["x"]
    return (shape["mode"] == "od" and z_start - fin / 2.0 > 0.03
            and first < x_start < shape["stock"])


def _removed_per_pass(pr):
    """Area of stock-not-part each face pass newly sweeps: its X band (tip path,
    radius) from its level up to the previous pass's level (Z start for the first)."""
    mode_id = pr.profile.mode.value == "id"
    material = stock_polygon(pr.stock, mode_id).difference(
        part_polygon(pr.profile, pr.stock, mode_id))
    out, z_prev = [], pr.stock.z_start
    for fp in pr.face_passes:
        xs = [m.x / 2.0 for m in fp.moves]
        z = fp.moves[-1].z
        out.append(material.intersection(box(min(xs), z, max(xs), z_prev)).area)
        z_prev = z
    return out


CASES = [(name, sh, x, z, fin)
         for (name, sh), z, fin in itertools.product((("od", OD_STEP), ("id", ID_BORE)), Z_STARTS, FINS)
         for x in sh["x_starts"]]


@pytest.mark.parametrize("name,shape,x_start,z_start,fin", CASES,
                         ids=[f"{c[0]}-x{c[2]}-z{c[3]}-fin{c[4]}" for c in CASES])
def test_every_face_pass_removes_stock(name, shape, x_start, z_start, fin):
    if _band_short_of_the_profile(shape, x_start, z_start, fin):
        res = _run(shape, x_start, z_start, fin, planned=False)
        first = shape["rows"][0]["x"]
        assert res.plan_result is None
        assert any(f"Set Face limit X to {first + fin:.3f} or less" in v.message
                   for v in res.validations), [v.message for v in res.validations]
        return
    pr = _run(shape, x_start, z_start, fin).plan_result
    removed = _removed_per_pass(pr)
    assert all(a > 1e-9 for a in removed), (
        f"face pass(es) cutting only air: levels "
        f"{[round(fp.moves[-1].z, 4) for fp in pr.face_passes]}, removed {removed}")


@pytest.mark.parametrize("strategy", ("staircase", "offset_contour"))
@pytest.mark.parametrize("z_start", (0.0, 0.005))
def test_f2_case_od_x_start_0_z_start_at_allowance_has_no_face_passes(z_start, strategy):
    """The F2 finding: X start 0, Z start at or below the allowance (the face is
    already at Z0) - no face pass, nothing in the face band."""
    pr = _run(OD_STEP, 0.0, z_start, 0.02, strategy).plan_result
    assert pr.stock.face_at_z0
    assert pr.face_passes == []


def test_x_start_outside_the_bar_has_no_face_passes():
    """OD X start beyond the stock OD: the face band lies outside the bar."""
    assert _run(OD_STEP, 1.6, 0.1, 0.02).plan_result.face_passes == []


@pytest.mark.parametrize("shape,x_start", ((OD_STEP, 0.0), (OD_STEP, 0.6), (ID_BORE, 1.2)))
def test_stock_proud_of_z0_is_still_faced(shape, x_start):
    """Stock in front of Z0 inside the face band keeps its face passes, down to
    the last level at the allowance. (OD X start 1.0, outside the first point
    Ø0.600, was here until the owner ruling 2026-12-14 refused it before
    planning; X start at the first point is the partial band that remains.)"""
    pr = _run(shape, x_start, 0.1, 0.02).plan_result
    assert pr.face_passes
    assert pr.face_passes[-1].moves[-1].z == pytest.approx(0.01)
    assert all(a > 1e-9 for a in _removed_per_pass(pr))


@pytest.mark.needs_rs274
@pytest.mark.parametrize("shape,x_start,z_start", (
    (OD_STEP, 0.0, 0.0), (OD_STEP, 0.0, 0.005), (OD_STEP, 1.6, 0.1), (OD_STEP, 0.0, 0.1),
    (ID_BORE, 1.0, 0.0), (ID_BORE, 1.2, 0.1)))
def test_programs_run_to_end_under_rs274_and_cut_cleanly(shape, x_start, z_start):
    """rs274 runs the program to PROGRAM_END (run_rs274 raises otherwise), no
    rapid enters material, nothing cuts into the part, nothing is left."""
    from outputs.gcode_writer import GCodeWriter
    from validation.cut_regions import compute_sections
    from validation.rapid_collision import HIT_ERROR, check_rapids
    pr = _run(shape, x_start, z_start, 0.02).plan_result
    code = GCodeWriter().write(pr)
    hits = [r for r in check_rapids(code, pr) if r.hit_depth > HIT_ERROR]
    assert not hits, hits
    sec = compute_sections(code, pr)
    assert sec.gouge.is_empty, sec.gouge.area
    assert sec.not_removed.is_empty, sec.not_removed.area
