"""The settings check "the profile's face must not lie in the unfaced part of
the face" (validation/pre_planning_validator.validate_profile_face_is_faced;
issue #49, owner ruling 2026-12-16: option A, refuse with a settings message).

With raw face material in front of Z0, Face limit X can leave the centre of
the face (OD) unfaced while the profile has a face segment there, or starts at
X0 (a dome). The cleanup / finish then comes down through the raw face onto
it. The check replays the planned face, roughing and cleanup / finish moves
(validation/rapid_collision.contour_leftover_refusal) and refuses only when the
leftover-feed rule would. Invariants:

- a band covering the profile's face, or nothing in front of Z0, never trips it;
- a wall profile never trips it (its ring is the face-band check's);
- a refusal names the profile's face, Face limit X and Stock face Z, and the
  Face limit X it names clears the settings checks (the issue's OD and dome
  cases then plan);
- with LinuxCNC's rs274 (CI): on face-segment and dome cases it refuses
  exactly when the G-code check (this check off) refuses a cleanup / finish
  feed into the leftover.
"""
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from models.params import FaceFeed, FacingParams
from tests.unit.test_face_band_settings import _case, _reviewer_cases
from tests.unit.test_face_band_settings import _run as _band_run


def _run(kw):
    """(result, every settings message)."""
    return _band_run(kw, "")


def _profile_face_msgs(msgs):
    return [m for m in msgs if m.startswith("The profile")]


def _dome(face_z, limit, fin, strategy, fr=True, fwf=False):
    from tests.integration.test_tool_reach import CNMG
    rows = [{"type": "line", "x": 0.0, "z": 0.0},
            {"type": "arc", "x": 1.0, "z": -0.5, "radius": 0.5},
            {"type": "line", "x": 1.0, "z": -0.8}]
    return dict(segments=rows, stock_dia=1.2, x_start=0, z_start=0, z_end=-0.8,
                mode="od", pilot_hole_dia=0.0, doc_dia=0.06, feed=0.008, strategy=strategy,
                fin_allowance=fin, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
                finish_passes=1, finish_feed=0.003, tool_def=CNMG,
                facing=FacingParams(fr, fwf, face_z, limit, 1.2, 0.05, FaceFeed.X))


@st.composite
def od_faces(draw):
    fd = draw(st.floats(0.45, 1.15))
    a = draw(st.floats(0.01, fd - 0.03))
    return (fd, a, draw(st.sampled_from([0.0, 0.004, 0.02])),
            draw(st.sampled_from([0.04, 0.06, 0.08])),
            draw(st.sampled_from(["staircase", "offset_contour"])), draw(st.floats(0.008, 0.1)))


@settings(max_examples=15, deadline=None)
@given(od_faces(), st.floats(0.0, 1.0))
def test_a_band_covering_the_profiles_face_never_trips(c, k):
    fd, a, fin, doc, strategy, face_z = c
    _res, msgs = _run(_case("od", "face", fd, a, a * k, face_z, fin, doc, strategy))
    assert _profile_face_msgs(msgs) == []


@settings(max_examples=10, deadline=None)
@given(od_faces(), st.floats(0.0, 1.0), st.sampled_from(["at_z0", "ops_off"]))
def test_nothing_in_front_of_z0_never_trips(c, k, how):
    fd, a, fin, doc, strategy, face_z = c
    kw = _case("od", "face", fd, a, a + k * (fd - a), face_z, fin, doc, strategy)
    kw["facing"] = (replace(kw["facing"], stock_face_z=fin / 2.0) if how == "at_z0" else
                    replace(kw["facing"], face_roughing=False, finish_with_facing=False))
    assert _profile_face_msgs(_run(kw)[1]) == []


@settings(max_examples=10, deadline=None)
@given(st.sampled_from(["od", "id"]), st.floats(0.65, 1.15), st.floats(-0.12, 0.12),
       st.floats(0.008, 0.1), st.sampled_from([0.0, 0.004, 0.02]))
def test_a_wall_never_trips(mode, fd, delta, face_z, fin):
    stock = 1.5 if mode == "id" else 1.4
    limit = min(stock - 0.002, max(0.402 if mode == "id" else 0.0, fd + delta))
    _res, msgs = _run(_case(mode, "wall", fd, 0.0, limit, face_z, fin, 0.06, "staircase"))
    assert _profile_face_msgs(msgs) == []


@settings(max_examples=15, deadline=None)
@given(od_faces(), st.floats(0.0, 1.0))
def test_a_refusal_names_the_face_and_its_value_plans(c, k):
    fd, a, fin, doc, strategy, face_z = c
    limit = a + 0.002 + k * (fd + 0.1 - a)
    kw = _case("od", "face", fd, a, limit, face_z, fin, doc, strategy)
    res, msgs = _run(kw)
    msgs = _profile_face_msgs(msgs)
    if not msgs:
        return
    assert res.plan_result is None
    m = msgs[0]
    assert m.startswith(f"The profile's face from \u00d8{a:.4f}"[:22])
    assert "inside the unfaced centre of the face" in m and "would have to cut" in m
    value = float(m.split("Set Face limit X to ")[1].split(" ")[0].rstrip(","))
    assert value == pytest.approx(a, abs=1e-4) and value <= a
    # The named value clears both settings checks. Whether the block then plans
    # is the planner's: a face segment shorter than the allowance can still be
    # refused by the post-planning gouge check, as it is at any Face limit X.
    kw["facing"] = replace(kw["facing"], face_limit_x=value)
    assert _run(kw)[1] == []


def test_the_issue_49_od_case():
    """Random case 0 of the PR #41 review set: face Ã˜0.2806-Ã˜1.0300 at Z0,
    Face limit X Ã˜0.925, Stock face Z .0554, no allowance, DOC .080: the
    finish's centre entry comes down through .055 of raw face."""
    kw = _reviewer_cases(1)[0]
    res, msgs = _run(kw)
    assert res.plan_result is None and len(msgs) == 1
    m = msgs[0]
    assert m.startswith("The profile's face from \u00d80.2806 to \u00d80.9250 lies inside the "
                        "unfaced centre of the face (Face limit X \u00d80.9250, Stock face Z ")
    assert "The finish pass would have to cut that raw face in one pass: its feed " in m
    assert m.endswith("Set Face limit X to 0.2806 or less, so the face passes take that raw "
                      "face.")
    kw["facing"] = replace(kw["facing"], face_limit_x=0.2806)
    assert _run(kw)[1] == []


@pytest.mark.parametrize("face_z,limit,fin,strategy", [
    (0.02, 0.1, 0.004, "offset_contour"), (0.05, 0.2, 0.02, "offset_contour"),
    (0.008, 0.1, 0.004, "staircase")])
def test_a_dome_left_unfaced_at_the_centre_is_refused_and_x0_plans(face_z, limit, fin,
                                                                    strategy):
    """Issue #49's dome family: Face roughing on, Finish with Facing off, a
    face band stopping short of the centre. The cleanup's centre entry comes
    down through the raw centre."""
    kw = _dome(face_z, limit, fin, strategy)
    res, msgs = _run(kw)
    assert res.plan_result is None and len(msgs) == 1
    m = msgs[0]
    assert m.startswith("The profile starts at the centre, inside the unfaced centre of the "
                        f"face (Face limit X \u00d8{limit:.3f}, Stock face Z {face_z:.3f}).")
    assert m.endswith("Set Face limit X to 0.000, so the face passes take that raw face.")
    kw["facing"] = replace(kw["facing"], face_limit_x=0.0)
    res, msgs = _run(kw)
    assert msgs == [] and res.plan_result is not None


@pytest.mark.needs_rs274
def test_the_check_refuses_exactly_when_the_gcode_check_refuses_a_contour_feed(monkeypatch):
    """No false positive, no false negative against LinuxCNC: on the PR #41
    re-review's face-segment cases and a dome grid, the check refuses exactly
    when the G-code check (validation/rapid_collision.check_rapids, rs274)
    refuses a cleanup / finish feed in the same program planned with this
    check off."""
    import pipeline.pipeline as pp
    from outputs.gcode_writer import GCodeWriter
    from validation.rapid_collision import check_rapids
    real = pp.validate_profile_face_is_faced
    kws = [kw for kw in _reviewer_cases(60) if len(kw["segments"]) == 3 and kw["mode"] == "od"]
    kws += [_dome(fz, lim, fin, s) for fz in (0.008, 0.02, 0.05) for lim in (0.05, 0.1, 0.2)
            for fin in (0.004, 0.02) for s in ("staircase", "offset_contour")]
    checked = 0
    for kw in kws:
        _res, msgs = _run(kw)
        if [m for m in msgs if not m.startswith("The profile")]:
            continue                      # the face-band check's refusal
        monkeypatch.setattr(pp, "validate_profile_face_is_faced", lambda *a, **k: [])
        try:
            res, _ = _run(kw)
        finally:
            monkeypatch.setattr(pp, "validate_profile_face_is_faced", real)
        if res.plan_result is None:
            continue
        contour = [r for r in check_rapids(GCodeWriter().write(res.plan_result), res.plan_result)
                   if r.feed and r.section in ("cleanup", "finish")]
        assert bool(_profile_face_msgs(msgs)) == bool(contour), (kw, msgs, contour[:1])
        checked += 1
    assert checked >= 30
