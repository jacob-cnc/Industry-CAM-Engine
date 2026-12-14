"""Audit 1.6: one material model (models.stock.initial_material_rect).

Owner ruling 2026-12-11: the whole bar is raw up to its front face; z_start
is the approach Z only; stock_front_z is the raw face (Stock face Z for a
profile block's facing settings, F19: no air face passes). Invariants over
random valid stock settings:

- every consumer (cut regions, the rapid check, the facing-only check's work,
  the DXF bar, the graph's stock rectangle, the header's Stock Face Z) gets
  the same bar;
- face band + leftover tile the bar's front exactly (the operator's choice of
  how much to face; neither is ever an error by itself);
- material only shrinks under the replay of feeds.
"""
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from shapely.geometry import box

from models.params import FacingParams, FaceFeed
from models.profile import MachiningMode
from models.stock import (StockDef, face_band, initial_material_rect, leftover_face_rects,
                          stock_front_z)


@st.composite
def stocks(draw):
    mode_id = draw(st.booleans())
    dia = draw(st.floats(0.5, 4.0))
    pilot = draw(st.floats(0.1, dia * 0.6)) if mode_id else 0.0
    z_end = -draw(st.floats(0.1, 2.0))
    kind = draw(st.sampled_from(["profile", "facing_only", "bare"]))
    face_z = draw(st.floats(0.0, 0.2))
    approach = draw(st.floats(0.0, 0.3))
    facing = None
    if kind == "profile":
        limit = draw(st.floats(pilot, dia)) if mode_id else draw(st.floats(0.0, dia))
        facing = FacingParams(draw(st.booleans()), draw(st.booleans()), face_z, limit,
                              limit, approach, FaceFeed.X)
    elif kind == "facing_only":
        a, b = sorted(draw(st.floats(pilot, dia)) for _ in range(2))
        xs, xe = (a, b) if mode_id else (b, a)
        facing = FacingParams(True, True, 0.0, 0.0, xs, approach, FaceFeed.X, profile=False,
                              rect_x_start=xs, rect_x_end=xe, rect_z_start=face_z,
                              rect_z_end=0.0)
    stock = StockDef(diameter=dia, x_start=draw(st.floats(0.0, dia)),
                     z_start=max(approach, face_z), z_end=z_end,
                     mode=MachiningMode.ID if mode_id else MachiningMode.OD,
                     pilot_hole_dia=pilot, face_at_z0=draw(st.booleans()) and kind != "facing_only",
                     facing=facing)
    return stock, mode_id


@settings(max_examples=300, deadline=None)
@given(stocks())
def test_every_consumer_gets_the_same_bar(case):
    from outputs.dxf_exporter import _material_outline
    from validation.cut_regions import stock_polygon
    from validation.rapid_collision import material_at_start
    stock, mode_id = case
    r_in, r_out, z_back, z_front = initial_material_rect(stock, mode_id)
    want = box(r_in, z_back, r_out, z_front)
    assert stock_polygon(stock, mode_id).equals(want)
    pr = SimpleNamespace(stock=stock, profile=SimpleNamespace(mode=stock.mode), mode=stock.mode,
                         face_passes=[])
    assert material_at_start(pr, mode_id).equals(want)
    dxf = _material_outline(pr)
    assert box(dxf[0][0] / 2, dxf[2][1], dxf[1][0] / 2, dxf[0][1]).equals(want)
    assert z_front == max(stock_front_z(stock), 0.0)
    assert z_front <= max(stock.z_start, 0.0) + 1e-12 or stock.facing is not None


@settings(max_examples=300, deadline=None)
@given(stocks())
def test_band_and_leftover_tile_the_front(case):
    from shapely.ops import unary_union
    stock, mode_id = case
    r_in, r_out, _back, front = initial_material_rect(stock, mode_id)
    rect = stock.facing and stock.facing.rect_x_start is not None and not stock.facing.profile
    z_lo = 0.0
    if front <= z_lo:
        assert leftover_face_rects(stock, mode_id) == []
        return
    band = face_band(stock, mode_id)
    parts = [box(a, z0, b, z1) for a, b, z0, z1 in leftover_face_rects(stock, mode_id)]
    if band is not None and band[1] > band[0]:
        parts.append(box(band[0], band[2], band[1], front))
    got = unary_union(parts)
    front_box = box(r_in, z_lo, r_out, front)
    if not rect:
        assert got.symmetric_difference(front_box).area < 1e-9
    assert got.difference(front_box).area < 1e-9


@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(st.floats(0.0, 0.7), st.floats(-0.6, 0.1),
                          st.floats(0.0, 0.7), st.floats(-0.6, 0.1)), min_size=1, max_size=6))
def test_material_only_shrinks_under_feed_replay(segments):
    """Feeds take material away, rapids take nothing: replaying any feeds
    never adds area."""
    import validation.rapid_collision as rc
    from tests.integration.test_tool_reach import CNMG
    from validation.cut_regions import CanonMove
    from validation.tool_body import tool_body
    mat = box(0.0, -0.6, 0.7, 0.05)
    body = tool_body(CNMG, 1.0)
    area = mat.area
    for a, b, c, d in segments:
        mat = mat.difference(rc._sweep(CNMG, [(a, b), (c, d)], body.cut))
        assert mat.area <= area + 1e-12
        area = mat.area
    assert rc._replay([CanonMove("rough", 4, False, [(0.6, 0.0), (0.6, -0.3)], "")],
                      {4: CNMG}, box(0.0, -0.6, 0.7, 0.05)) == []


def test_graph_and_header_use_the_raw_face_not_the_approach_z():
    """OD wall, Face roughing off + Finish with Facing on, Stock face Z .008,
    Approach Z .050: the bar ends at .008 (was drawn and printed at .050)."""
    from outputs.gcode_writer import GCodeWriter
    from outputs.graph_adapter import convert
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute
    from tests.integration.test_tool_reach import CNMG
    facing = FacingParams(False, True, 0.008, 0.4, 1.4, 0.05, FaceFeed.X)
    p, s, r, f = build_from_fields(
        segments=[{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}],
        stock_dia=1.4, x_start=0.0, z_start=0.0, z_end=-0.6, mode="od", pilot_hole_dia=0.0,
        doc_dia=0.06, feed=0.008, strategy="staircase", fin_allowance=0.01,
        peck_enabled=False, peck_length=None, spindle_rpm=900, finish_passes=1,
        finish_feed=0.003, tool_def=CNMG, facing=facing)
    pr = execute(p, s, CNMG, r, f).plan_result
    assert pr.stock.z_start == pytest.approx(0.05)                     # the approach Z
    assert pr.stock_boundary[0][1] == pytest.approx(0.05)              # the approach envelope
    assert convert(pr).stock_rect[3] == pytest.approx(0.008)
    assert "; Stock Face Z: 0.0080" in GCodeWriter().write(pr)


@pytest.mark.parametrize("side", ["od", "id"])
def test_graph_and_dxf_draw_the_same_bar(side):
    """PR #41 review: the graph dropped the ID inner radius and drew stock in
    the pilot hole. Graph stock_rect, DXF STOCK and the material constructor
    agree for OD and ID (ID: Ø1.5 bar, Ø0.4 pilot)."""
    from outputs.dxf_exporter import _material_outline
    from outputs.graph_adapter import convert
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute
    from tests.integration.test_tool_reach import BAR, CNMG
    od = side == "od"
    rows = ([{"type": "line", "x": 1.2, "z": 0.0}, {"type": "line", "x": 1.2, "z": -0.6}] if od
            else [{"type": "line", "x": 0.8, "z": 0.0}, {"type": "line", "x": 0.8, "z": -0.6}])
    tool = CNMG if od else BAR
    facing = FacingParams(True, True, 0.05, 0.4 if od else 1.3, 1.4 if od else 0.4, 0.05)
    p, s, r, f = build_from_fields(
        segments=rows, stock_dia=1.4 if od else 1.5, x_start=0.0, z_start=0.0, z_end=-0.6,
        mode=side, pilot_hole_dia=0.0 if od else 0.4, doc_dia=0.04, feed=0.008,
        strategy="staircase", fin_allowance=0.01, peck_enabled=False, peck_length=None,
        spindle_rpm=900, finish_passes=1, finish_feed=0.003, tool_def=tool, facing=facing)
    pr = execute(p, s, tool, r, f).plan_result
    want = initial_material_rect(pr.stock, not od)
    assert convert(pr).stock_rect == pytest.approx(want)
    dxf = _material_outline(pr)
    assert (dxf[0][0] / 2, dxf[1][0] / 2, dxf[2][1], dxf[0][1]) == pytest.approx(want)
    assert want[0] == pytest.approx(0.0 if od else 0.2)
