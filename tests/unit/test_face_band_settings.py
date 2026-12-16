"""The settings check "the face band must reach the profile at the face end"
(validation/pre_planning_validator.validate_face_band_reaches_profile; owner
rulings 2026-12-14, PR #41 and its re-review).

With raw face material in front of Z0, a face band whose edge (Face limit X)
is outside the profile's diameter at the face leaves an unfaced ring. The
check refuses only when ROUGHING would cut that ring beyond the leftover-feed
rule (the face-band-edge strip / the DOC): the planned face and rough moves
are replayed (validation/rapid_collision.roughing_leftover_refusal).
Invariants over random OD / ID profiles and face bands:

- a band reaching the profile, or nothing in front of Z0, never trips it;
- a shortfall within the finish allowance plus the nose radius never trips it
  (roughing stops at the allowance; the face nose clears the strip);
- a refusal says roughing would cut, and the Face limit X it names plans;
- with LinuxCNC's rs274 (CI): the check refuses exactly when the G-code check
  on the same program (the check turned off) refuses a roughing feed.
"""
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from models.params import FaceFeed, FacingParams
from pipeline.model_builder import build_from_fields, profile_from_fields
from validation.pre_planning_validator import profile_face_diameter

STOCK = {"od": (1.4, 0.0), "id": (1.5, 0.4)}


def _rows(pts):
    return [{"type": "line", "x": x, "z": z} for x, z in pts]


def _case(mode, kind, fd, a, limit, face_z, fin, doc, strategy):
    from tests.integration.test_tool_reach import BAR, CNMG
    stock, pilot = STOCK[mode]
    rows = ([(fd, 0.0), (fd, -0.6)] if kind == "wall" else
            [(a, 0.0), (fd, 0.0), (fd, -0.6)])
    facing = FacingParams(True, False, face_z, limit, pilot if mode == "id" else stock,
                          max(0.05, face_z), FaceFeed.X)
    tool = BAR if mode == "id" else CNMG
    return dict(segments=_rows(rows), stock_dia=stock, x_start=0.0, z_start=0.0, z_end=-0.6,
                mode=mode, pilot_hole_dia=pilot, doc_dia=doc, feed=0.008, strategy=strategy,
                fin_allowance=fin, peck_enabled=False, peck_length=None, spindle_rpm=900,
                finish_passes=1, finish_feed=0.003, tool_def=tool, facing=facing)


def _run(kw, prefix="Face limit X ("):
    """(result, this check's settings messages). The profile-face check
    (test_profile_face_settings.py, issue #49) refuses some of these random
    cases on the other side of Face limit X; its messages are not this
    check's (prefix "" gives every settings message)."""
    from pipeline.pipeline import execute
    p, s, r, f = build_from_fields(**kw)
    res = execute(p, s, kw["tool_def"], r, f)
    return res, [v.message for v in res.validations
                 if v.category == "settings" and v.message.startswith(prefix)]


@st.composite
def cases(draw):
    mode = draw(st.sampled_from(["od", "id"]))
    kind = draw(st.sampled_from(["wall", "face"]))
    stock, pilot = STOCK[mode]
    fd = draw(st.floats(0.65, 1.15)) if mode == "id" else draw(st.floats(0.35, 1.15))
    a = (draw(st.floats(fd + 0.03, stock - 0.01)) if mode == "id"
         else draw(st.floats(0.01, fd - 0.03)))
    fin = draw(st.sampled_from([0.0, 0.004, 0.02]))
    doc = draw(st.sampled_from([0.04, 0.06, 0.08]))
    return (mode, kind, fd, a, fin, doc, draw(st.sampled_from(["staircase", "offset_contour"])),
            draw(st.floats(0.008, 0.1)))


def _limit(mode, fd, shortfall_dia):
    return fd - shortfall_dia if mode == "id" else fd + shortfall_dia


@settings(max_examples=25, deadline=None)
@given(cases(), st.floats(0.0, 1.0))
def test_a_band_reaching_the_profile_or_short_within_allowance_and_nose_never_trips(c, k):
    """Shortfall (dia) from -.1 (band past the profile) up to the allowance
    plus twice the nose radius: roughing never cuts beyond the strip."""
    mode, kind, fd, a, fin, doc, strategy, face_z = c
    from tests.integration.test_tool_reach import BAR, CNMG
    R = (BAR if mode == "id" else CNMG).nose_radius
    short = -0.1 + k * (0.1 + fin + 2 * R - 0.001)
    _res, msgs = _run(_case(mode, kind, fd, a, _limit(mode, fd, short), face_z, fin, doc,
                            strategy))
    assert msgs == []


@settings(max_examples=20, deadline=None)
@given(cases(), st.floats(0.0, 0.12))
def test_a_refusal_says_roughing_would_cut_and_its_value_plans(c, short):
    mode, kind, fd, a, fin, doc, strategy, face_z = c
    kw = _case(mode, kind, fd, a, _limit(mode, fd, short), face_z, fin, doc, strategy)
    res, msgs = _run(kw)
    if not msgs:
        return
    assert res.plan_result is None
    m = msgs[0]
    assert "Roughing would have to cut the unfaced face" in m and "the rough feed" in m
    need = "or more" if mode == "id" else "or less"
    value = float(m.split("Set Face limit X to ")[1].split(" ")[0])
    assert need in m
    assert value == pytest.approx(fd - fin if mode == "id" else fd + fin, abs=1e-4)
    from dataclasses import replace
    kw["facing"] = replace(kw["facing"], face_limit_x=value)
    assert _run(kw)[1] == []


@settings(max_examples=15, deadline=None)
@given(cases(), st.floats(0.0, 0.12), st.sampled_from(["at_z0", "ops_off"]))
def test_nothing_in_front_of_z0_never_trips_it(c, short, how):
    from dataclasses import replace
    mode, kind, fd, a, fin, doc, strategy, face_z = c
    kw = _case(mode, kind, fd, a, _limit(mode, fd, short), face_z, fin, doc, strategy)
    kw["facing"] = (replace(kw["facing"], stock_face_z=fin / 2.0) if how == "at_z0" else
                    replace(kw["facing"], face_roughing=False, finish_with_facing=False))
    assert _run(kw)[1] == []


def test_the_re_review_case_plans():
    """PR #41 re-review: OD wall Ø1.100, Face limit X Ø1.110, Stock face Z
    .080, allowance .020, DOC .080, T4 R.016: roughing stops at the allowance,
    so it never reaches the .005 shortfall; the finish cuts it within the
    nose strip."""
    res, msgs = _run(_case("od", "wall", 1.1, 0.0, 1.11, 0.08, 0.02, 0.08, "staircase"))
    assert msgs == [] and res.plan_result is not None


def test_the_face_diameter_follows_a_corner_break_on_the_face_edge():
    """A .020 chamfer at V1 (the face / first segment corner) of a Ø1.200
    wall: the contour leaves the face at Ø1.160, so that is the face end."""
    profile = profile_from_fields(_rows([(1.2, 0.0), (1.2, -0.5)]), "od",
                                  [{"type": "chamfer", "size": 0.02}])
    assert profile_face_diameter(profile) == pytest.approx(1.16, abs=1e-6)


@pytest.mark.parametrize("kind,mode,fd", [("wall", "od", 0.8), ("face", "od", 0.8),
                                          ("wall", "id", 0.9), ("face", "id", 0.9)])
def test_the_face_diameter_is_where_the_contour_leaves_the_face(kind, mode, fd):
    a = 0.3 if mode == "od" else 1.3
    rows = [(fd, 0.0), (fd, -0.5)] if kind == "wall" else [(a, 0.0), (fd, 0.0), (fd, -0.5)]
    assert profile_face_diameter(profile_from_fields(_rows(rows), mode)) == \
        pytest.approx(fd, abs=1e-6)


@pytest.mark.parametrize("x_start,refused", [(1.0, True), (0.6, False), (0.3, False)])
def test_the_old_x_start_api_is_checked(x_start, refused):
    """The settings grid's legacy step (first point Ø0.600, X Start on a 1.4
    bar, Z Start .050, allowance .004): X Start 1.000 is refused - the rough
    step-in takes the unfaced face's .048 against a .030 DOC - naming 0.604;
    at or inside the first point it plans."""
    from models.validation import PipelineStatus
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
        assert len(msgs) == 1
        m = msgs[0]
        assert m.startswith("Face limit X (\u00d81.000) is larger than the profile's diameter "
                            "at the face (\u00d80.600). Roughing would have to cut the unfaced "
                            "face between \u00d80.600 and \u00d81.000 in one pass: the rough feed ")
        assert "deeper than the depth of cut 0.0300 on the radius (DOC 0.0600 dia)" in m
        assert m.endswith("Set Face limit X to 0.604 or less (the profile's \u00d80.600 plus "
                          "the 0.004 finish allowance).")
    else:
        assert msgs == [] and res.plan_result is not None


def _reviewer_cases(n):
    """The PR #41 re-review's deterministic random set (seed 4102), first n."""
    rng = random.Random(4102)
    out = []
    for _ in range(n):
        mode = rng.choice(("od", "id"))
        is_id = mode == "id"
        stock, pilot = STOCK[mode]
        fd = rng.uniform(0.65, 1.15) if is_id else rng.uniform(0.35, 1.15)
        kind = rng.choice(("wall", "face"))
        a = 0.0
        if kind == "face":
            a = (rng.uniform(fd + 0.03, stock - 0.01) if is_id
                 else rng.uniform(0.01, max(0.02, fd - 0.03)))
        delta = rng.uniform(-0.12, 0.12)
        limit = fd - delta if is_id else fd + delta
        limit = min(stock - 0.002, max(pilot + 0.002 if is_id else 0.0, limit))
        face_z = rng.uniform(0.008, 0.10)
        fin = rng.choice((0.0, 0.004, 0.020))
        doc = rng.choice((0.04, 0.06, 0.08))
        strategy = rng.choice(("staircase", "offset_contour"))
        out.append(_case(mode, kind, fd, a, limit, face_z, fin, doc, strategy))
    return out


@pytest.mark.needs_rs274
def test_the_check_refuses_exactly_when_the_gcode_check_refuses_roughing(monkeypatch):
    """No false positive, no false negative against LinuxCNC: for the
    re-review's random cases, the settings check refuses exactly when the
    G-code check (validation/rapid_collision.check_rapids, rs274) refuses a
    roughing feed in the same program planned with the settings check off."""
    import pipeline.pipeline as pp
    from outputs.gcode_writer import GCodeWriter
    from validation.rapid_collision import check_rapids
    real = pp.validate_face_band_reaches_profile
    real_face = pp.validate_profile_face_is_faced
    checked = 0
    for kw in _reviewer_cases(40):
        _res, msgs = _run(kw)
        # the profile-face check (issue #49) off too: it refuses some of these
        # face cases for the cleanup / finish, which is not this check's question
        monkeypatch.setattr(pp, "validate_face_band_reaches_profile", lambda *a, **k: [])
        monkeypatch.setattr(pp, "validate_profile_face_is_faced", lambda *a, **k: [])
        try:
            res, _ = _run(kw)
        finally:
            monkeypatch.setattr(pp, "validate_face_band_reaches_profile", real)
            monkeypatch.setattr(pp, "validate_profile_face_is_faced", real_face)
        if res.plan_result is None:
            continue
        rough = [r for r in check_rapids(GCodeWriter().write(res.plan_result), res.plan_result)
                 if r.feed and r.section == "rough"]
        assert bool(msgs) == bool(rough), (kw, msgs, rough[:1])
        checked += 1
    assert checked >= 35
