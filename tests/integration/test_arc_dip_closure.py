"""A back arc that dips below the profile's end vertex (debug campaign A3).

OD Dia 1.0 from Z0 to Z-1, then a concave R.4 arc out to Dia 1.6 at Z-1.0 that
dips to Z-1.0292 at Dia 1.3. The profile used to be closed at the END vertex's
Z (-1.0): the closure line cut back through the dip, the finished part came out
as two faces, only the first was validated, and roughing at Dia 1.1-1.5 fed to
Z-1.0292 - up to .013 into the part - with status SUCCESS.
"""

import math

import pytest

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType

R, CX, CZ = 0.4, 0.65, -1.0 + math.sqrt(0.4 ** 2 - 0.15 ** 2)   # arc centre (radius space)


def _surface_z(r):
    """Part surface Z under the dip at radius r (0.5 < r < 0.8)."""
    return CZ - math.sqrt(R * R - (r - CX) ** 2)


def _fields(mode="od"):
    tool = ToolDef(1, 0.015, 80, 0.4, ToolOrientation.OD_FRONT_LEFT, ToolDirection.RIGHT,
                   ToolType.TURNING, front_angle=95, back_angle=175)
    return dict(segments=[dict(type="line", x=1.0, z=0), dict(type="line", x=1.0, z=-1.0),
                          dict(type="arc", x=1.6, z=-1.0, radius=-0.4)],
                stock_dia=1.8, x_start=0.9, z_start=0.05, z_end=-99, stock_back_z=-2,
                mode=mode, pilot_hole_dia=0, doc_dia=0.1, feed=0.006, strategy="staircase",
                fin_allowance=0.01, peck_enabled=False, peck_length=None, spindle_rpm=500,
                finish_passes=1, finish_doc_dia=0.01, finish_feed=0.003, tool_def=tool), tool


def test_finished_part_is_one_face():
    from geometry.zone_builder import build_zones
    from pipeline.model_builder import build_from_fields
    f, tool = _fields()
    p, s, r, _fp = build_from_fields(**f)
    zones = build_zones(p, s, tool, r)
    assert len(zones.finished_part.faces()) == 1


def test_roughing_never_feeds_into_the_dip():
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute, PipelineStatus
    f, tool = _fields()
    p, s, r, fp = build_from_fields(**f)
    res = execute(p, s, tool, r, fp)
    assert res.status in (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS), \
        [v.message for v in res.validations]
    bad = []
    for p in res.plan_result.roughing_passes:
        for m in p.moves:
            r = m.x / 2.0
            # strictly inside the dip (r = 0.8 to float noise is its rim)
            if 0.5 < r < 0.8 - 1e-9 and m.z < _surface_z(r) - 1e-4:
                bad.append(f"rough to X{m.x:.4f} Z{m.z:.4f}, part surface at Z{_surface_z(r):.4f}")
    assert not bad, bad


def test_id_profile_without_pilot_hole_is_refused():
    """Campaign A5a: an ID profile with pilot 0 used to plan boring from solid."""
    from pipeline.model_builder import build_from_fields
    tool = ToolDef(1, 0.0157, 80, 0.4, ToolOrientation.ID_BACK_LEFT if hasattr(
        ToolOrientation, "ID_BACK_LEFT") else list(ToolOrientation)[2], ToolDirection.RIGHT,
        ToolType.BORING, front_angle=95, back_angle=175)
    f = dict(segments=[dict(type="line", x=0.4, z=0.0), dict(type="line", x=0.4, z=-0.5),
                       dict(type="line", x=0.25, z=-0.5)],
             stock_dia=1.0, x_start=0.25, z_start=0.05, z_end=-99, stock_back_z=-2, mode="id",
             pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006, strategy="staircase",
             fin_allowance=0.004, peck_enabled=False, peck_length=None, spindle_rpm=800,
             finish_passes=1, finish_doc_dia=0.002, finish_feed=0.003, tool_def=tool)
    with pytest.raises(ValueError, match="needs a pilot hole"):
        build_from_fields(**f)
    f["pilot_hole_dia"] = 0.25
    build_from_fields(**f)
