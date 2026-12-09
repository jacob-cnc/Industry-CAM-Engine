"""Silent fallbacks that answered a kernel / polygon failure with "nothing
there" now raise (debug campaign A4f, 2026-12-08)."""

from unittest import mock

import pytest

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType


def _zone_query():
    from geometry.zone_builder import build_zones
    from geometry.zone_query import ZoneQueryAPI
    from pipeline.model_builder import build_from_fields
    tool = ToolDef(4, 0.016, 80, 0.4, ToolOrientation.OD_FRONT_LEFT, ToolDirection.RIGHT,
                   ToolType.TURNING)
    p, s, r, _f = build_from_fields(
        segments=[dict(type="line", x=0.8, z=0.0), dict(type="line", x=0.8, z=-0.5),
                  dict(type="line", x=1.0, z=-0.5)],
        stock_dia=1.0, x_start=0.0, z_start=0.05, z_end=-1.0, stock_back_z=-2.0, mode="od",
        pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006, strategy="staircase",
        fin_allowance=0.01, peck_enabled=False, peck_length=None, spindle_rpm=1000,
        finish_passes=1, finish_doc_dia=0.002, finish_feed=0.003, tool_def=tool)
    return ZoneQueryAPI(build_zones(p, s, tool, r)), tool


def test_zone_query_answers_normally():
    zq, _ = _zone_query()
    assert zq.boundary_at_x(0.9)          # material between .8 and 1.0 near the face


def test_zone_query_kernel_failure_raises_not_empty():
    zq, _ = _zone_query()
    with mock.patch("geometry.zone_query.BRepAlgoAPI_Section", side_effect=RuntimeError("occt")):
        with pytest.raises(RuntimeError, match="kernel section failed"):
            zq.boundary_at_x(0.9)


def test_nose_clearance_polygon_failure_raises_not_none():
    from validation.nose_clearance import NoseClearance
    zq, tool = _zone_query()
    assert NoseClearance.build(zq, tool) is not None
    with mock.patch("validation.polygon_builder.ValidationPolygons.from_zone_query",
                    side_effect=ValueError("bad wire")):
        with pytest.raises(RuntimeError, match="nose clearance could not be computed"):
            NoseClearance.build(zq, tool)
