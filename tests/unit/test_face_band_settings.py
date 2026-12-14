"""The settings check "the face band must reach the profile at the face end"
(validation/pre_planning_validator.validate_face_band_reaches_profile; owner
ruling 2026-12-14, PR #41).

With raw face material in front of Z0, a face band whose edge (Face limit X)
is outside the profile's diameter at the face leaves an unfaced ring that
roughing would have to cut, Stock face Z thick, in one pass. Invariants over
random OD / ID profiles and face bands: an edge at or inside the profile's
face diameter never trips the check; outside it always does, naming the
value that works; nothing in front of Z0 never trips it.
"""
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from models.constants import TOLERANCE
from models.params import FaceFeed, FacingParams
from models.profile import MachiningMode
from models.stock import StockDef
from pipeline.model_builder import profile_from_fields
from validation.pre_planning_validator import (profile_face_diameter,
                                               validate_face_band_reaches_profile)


def _rows(pts):
    return [{"type": "line", "x": x, "z": z} for x, z in pts]


def _shape(mode_id, kind, fd, a):
    """A profile whose diameter at the face is fd: a wall, a step, a face
    segment along Z0 from a to fd, or a chamfer leaving the face at fd."""
    s = -1.0 if mode_id else 1.0             # away from the face, toward the material
    return {"wall": [(fd, 0.0), (fd, -0.5)],
            "step": [(fd, 0.0), (fd, -0.3), (fd + s * 0.1, -0.3), (fd + s * 0.1, -0.6)],
            "face": [(a, 0.0), (fd, 0.0), (fd, -0.4)],
            "chamfer": [(fd, 0.0), (fd + s * 0.1, -0.05), (fd + s * 0.1, -0.5)]}[kind]


@st.composite
def cases(draw):
    mode_id = draw(st.booleans())
    kind = draw(st.sampled_from(["wall", "step", "face", "chamfer"]))
    pilot = 0.4 if mode_id else 0.0
    if mode_id:
        fd = draw(st.integers(600, 1200)) / 1000.0
        stock = fd + 0.3
        a = draw(st.floats(fd + 0.05, stock - 0.05))
        limit = draw(st.floats(pilot + 0.01, stock))
    else:
        fd = draw(st.integers(100, 1200)) / 1000.0
        stock = fd + 0.4
        a = draw(st.floats(0.0, fd - 0.05))
        limit = draw(st.floats(0.0, stock - 0.01))
    face_z = draw(st.floats(0.01, 0.2))
    return mode_id, kind, fd, a, stock, pilot, limit, face_z


def _setup(mode_id, kind, fd, a, stock, pilot, limit, face_z, face_at_z0=False, ops=(True, False)):
    profile = profile_from_fields(_rows(_shape(mode_id, kind, fd, a)), "id" if mode_id else "od")
    facing = FacingParams(ops[0], ops[1], face_z, limit, limit, 0.05, FaceFeed.X)
    st_ = StockDef(diameter=stock, x_start=limit, z_start=max(face_z, 0.05), z_end=-0.6,
                   mode=MachiningMode.ID if mode_id else MachiningMode.OD, pilot_hole_dia=pilot,
                   face_at_z0=face_at_z0, facing=facing)
    return profile, st_


@settings(max_examples=150, deadline=None)
@given(cases())
def test_the_check_trips_exactly_when_the_band_stops_short_of_the_profile(case):
    mode_id, kind, fd, a, stock, pilot, limit, face_z = case
    profile, stock_def = _setup(*case)
    assert profile_face_diameter(profile) == pytest.approx(fd, abs=1e-6)
    out = validate_face_band_reaches_profile(profile, stock_def)
    short = (fd - limit if mode_id else limit - fd) > TOLERANCE
    assert bool(out) == short, (case, out)
    if short:
        need = "or more" if mode_id else "or less"
        assert f"Set Face limit X to {fd:.3f} {need}." in out[0].message
        assert out[0].severity.value == "error" and out[0].category == "settings"


@settings(max_examples=60, deadline=None)
@given(cases(), st.sampled_from(["at_z0", "ops_off"]))
def test_nothing_in_front_of_z0_never_trips_it(case, how):
    profile, stock_def = _setup(*case, face_at_z0=how == "at_z0",
                                ops=(False, False) if how == "ops_off" else (True, False))
    assert validate_face_band_reaches_profile(profile, stock_def) == []


def test_the_face_diameter_follows_a_corner_break_on_the_face_edge():
    """A .020 chamfer at V1 (the face / first segment corner) of a Ø1.200
    wall: the contour leaves the face at Ø1.160, so that is the face end."""
    profile = profile_from_fields(_rows([(1.2, 0.0), (1.2, -0.5)]), "od",
                                  [{"type": "chamfer", "size": 0.02}])
    assert profile_face_diameter(profile) == pytest.approx(1.16, abs=1e-6)


@pytest.mark.parametrize("x_start,refused", [(1.0, True), (0.6, False), (0.3, False)])
def test_the_old_x_start_api_is_checked_before_planning(x_start, refused):
    """The settings grid's legacy step (first point Ø0.600, X Start on a 1.4
    bar, Z Start .050): X Start 1.000 is refused before planning with the
    stated value; at or inside the first point it plans."""
    from models.validation import PipelineStatus
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute
    from tests.integration.test_tool_reach import CNMG, _rows as rows
    p, s, r, f = build_from_fields(
        segments=rows(0.6, (0.6, -0.4), (1.0, -0.4), (1.0, -1.0)), stock_dia=1.4,
        x_start=x_start, z_start=0.05, z_end=-1.0, stock_back_z=None, mode="od",
        pilot_hole_dia=0.0, doc_dia=0.06, feed=0.008, strategy="staircase",
        fin_allowance=0.004, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=1, finish_feed=0.003, tool_def=CNMG, x_park=3.0, z_park=1.0)
    res = execute(p, s, CNMG, r, f)
    msgs = [v.message for v in res.validations if v.category == "settings"]
    if refused:
        assert res.status == PipelineStatus.BLOCKED_BY_ERROR and res.plan_result is None
        assert msgs == ["Face limit X (\u00d81.000) is larger than the profile's diameter at "
                        "the face (\u00d80.600). Roughing would have to cut the unfaced face "
                        "between \u00d80.600 and \u00d81.000 in one pass. Set Face limit X to "
                        "0.600 or less."]
    else:
        assert msgs == [] and res.plan_result is not None
