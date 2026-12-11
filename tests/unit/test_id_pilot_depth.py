"""F6 (#16): an ID groove or ID thread that reaches below the bottom of its
pilot hole is refused before planning (owner ruling 2026-12-09: option A, a
Pilot Depth per ID block; blank = through to the stock back face).

The comparison is made on Z as the G-code prints it (4 decimals in inch, 3 in
mm): refused when the block's deepest Z is below the pilot depth, equal passes.
"""
import pytest
from hypothesis import given, settings, strategies as st

from validation.pre_planning_validator import validate_id_pilot_depth

import tests.integration.test_multiblock_program as mb  # noqa: F401  (QApplication)


def _printed(z, unit="inch"):
    """Z as the writer formats it (outputs/gcode_writer.py: z.4f in, z.3f mm)."""
    return float(f"{z * 25.4:.3f}") if unit == "metric" else float(f"{z:.4f}")


# --- the check itself --------------------------------------------------------

def test_equal_depth_passes():
    assert validate_id_pilot_depth("Groove", "ID groove", -1.25, -1.25) == []


def test_one_printed_digit_deeper_is_refused_with_both_numbers():
    found = validate_id_pilot_depth("Bore groove", "ID groove", -1.2501, -1.25)
    assert len(found) == 1 and found[0].severity.value == "error"
    msg = found[0].message
    for part in ("'Bore groove'", "ID groove", "Z-1.2501 in", "Z-1.2500 in", "0.0001 in below"):
        assert part in msg, msg
    assert "Pilot Depth" in found[0].recommendation and "Z-1.2500" in found[0].recommendation


def test_blank_pilot_depth_is_through_and_never_refuses():
    for deepest in (0.0, -0.5, -11.9999, -1000.0):
        assert validate_id_pilot_depth("T", "ID thread", deepest, None) == []


def test_float_noise_below_the_printed_digit_is_not_a_refusal():
    """-1.25 computed as -1.2500000001 prints as Z-1.2500: equal, passes."""
    assert validate_id_pilot_depth("G", "ID groove", -1.25 - 1e-10, -1.25) == []


def test_metric_programs_compare_at_the_mm_precision_they_print():
    assert validate_id_pilot_depth("G", "ID groove", -1.25, -1.25, "metric") == []
    found = validate_id_pilot_depth("G", "ID groove", -1.2501, -1.25, "metric")
    assert found and "Z-31.753 mm" in found[0].message and "Z-31.750 mm" in found[0].message


@settings(max_examples=400, deadline=None)
@given(pilot=st.integers(-120000, 0), delta=st.integers(-50, 50),
       unit=st.sampled_from(["inch", "metric"]))
def test_refused_exactly_when_the_printed_deepest_z_is_below_the_printed_pilot(
        pilot, delta, unit):
    """Over pilot depths from Z0 to Z-12 and blocks up to .005 either side:
    refused iff the printed deepest Z < the printed pilot depth, and a refusal
    always carries both printed numbers."""
    pilot_z, deepest_z = pilot / 1e4, (pilot + delta) / 1e4
    found = validate_id_pilot_depth("B", "ID groove", deepest_z, pilot_z, unit)
    assert bool(found) == (_printed(deepest_z, unit) < _printed(pilot_z, unit))
    if found:
        d = 3 if unit == "metric" else 4
        assert f"Z{_printed(deepest_z, unit):.{d}f}" in found[0].message
        assert f"Z{_printed(pilot_z, unit):.{d}f}" in found[0].message
    assert validate_id_pilot_depth("B", "ID groove", deepest_z, None, unit) == []


# --- the fields ----------------------------------------------------------------

def test_blank_numeric_field_means_no_value_and_signals_once():
    from gui.components.numeric_field import NumericField, NumericFieldConfig
    f = NumericField(NumericFieldConfig(min_value=-12, max_value=0, decimals=4,
                                        default_value=-1.0, allow_blank=True))
    cleared, changed = [], []
    f.cleared.connect(lambda: cleared.append(1))
    f.value_changed.connect(changed.append)
    f.setText("-0.5")
    f.editingFinished.emit()
    assert f.value() == -0.5 and changed == [-0.5]
    f.setText("")
    assert f.is_valid()
    f.editingFinished.emit()
    f.editingFinished.emit()                  # Enter then focus-out: one change
    assert f.value() is None and cleared == [1]
    f.setText("0.25")                         # out of range (a Z behind Z0 only)
    assert not f.is_valid()
    f.editingFinished.emit()
    assert f.value() is None and f.text() == ""


def test_a_field_without_allow_blank_still_rejects_blank():
    from gui.components.numeric_field import NumericField, NumericFieldConfig
    f = NumericField(NumericFieldConfig(default_value=1.5))
    f.setText("")
    assert not f.is_valid()
    f.editingFinished.emit()
    assert f.value() == 1.5


def test_grooving_panel_pilot_depth_is_id_only_and_never_carried_over():
    from gui.components.grooving_panel import GroovingPanel
    p = GroovingPanel()
    p.set_internal(True)
    p._pilot_depth.set_value(-0.75)
    assert p.get_values()["pilot_depth"] == -0.75
    p.set_values({"z_start": -0.3})           # a block saved before F6 / through
    assert "pilot_depth" not in p.get_values()
    p._pilot_depth.set_value(-0.75)
    p.set_internal(False)                     # an OD groove has no pilot
    assert "pilot_depth" not in p.get_values()
    assert p._pilot_depth.isHidden()


def test_threading_panel_pilot_depth_is_internal_only_and_never_carried_over():
    from gui.components.threading_panel import ThreadingPanel
    p = ThreadingPanel()
    p.set_side(True)
    p._pilot_depth.set_value(-0.5)
    v = p.get_values()
    assert v["pilot_depth"] == -0.5
    p.set_values({k: x for k, x in v.items() if k != "pilot_depth"}, True)
    assert "pilot_depth" not in p.get_values()
    p.set_values(dict(v, pilot_depth=-0.4), True)
    assert p.get_values()["pilot_depth"] == -0.4
    p.set_side(False)
    assert "pilot_depth" not in p.get_values()


# --- the groove's deepest reach: the blade hangs off the PRINTED plunge Z ---------

def _groove_params(zs, ze, w):
    from models.program import GroovingParams
    return GroovingParams("single", True, zs, ze, 0.04, 1.0, False, 0.03, 0.01, 0.002, 600, 5, w)


def _groove_tool(q, w):
    """A grooving tool as the tool table gives it: Q and blade width (F18)."""
    from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
    return ToolDef(tool_number=5, nose_radius=0.0, tip_angle=0.0, edge_length=0.0,
                   orientation=ToolOrientation(q), direction=ToolDirection.NEUTRAL,
                   tool_type=ToolType.GROOVING, blade_width=w)


@pytest.fixture
def narrow_groove_allowed(monkeypatch):
    """groove_plunges with the tool policy's groove check passed: the two
    reproductions below keep their reviewer inputs, a groove narrower than the
    blade, which the policy (F18) refuses before planning. They test the pilot
    check's printed-Z rule on that groove result, not the planner entry."""
    import models.tool_policy as tp
    monkeypatch.setattr(tp, "check_groove_tool", lambda *a, **k: tp.OK)


def _plunges(zs, ze, w, q=4):
    from planners.grooving_planner import groove_plunges
    return groove_plunges(_groove_params(zs, ze, w), _groove_tool(q, w))


@pytest.mark.parametrize("q,reach", [(4, 1.0), (3, 0.0), (8, 0.5)])
def test_groove_result_is_the_q_point_and_its_blade_interval(q, reach):
    """The one groove result (audit 1.1): the tool table's width, the plunges
    at the point the Q names, and the blade interval at each plunge - for
    every ID Q the blade covers the block's Z range exactly."""
    from planners.grooving_planner import GroovingPlanner
    zs, ze, w = -0.30, -0.41, 0.05
    g = _plunges(zs, ze, w, q)
    assert g.blade_width == w and g.orientation == q
    assert g.chuck_reach == pytest.approx(reach * w)
    assert list(g.positions) == pytest.approx(
        GroovingPlanner().corner_plunge_positions(zs, ze, w, q))
    lows, highs = zip(*g.blade_intervals)
    assert max(highs) == pytest.approx(zs) and min(lows) == pytest.approx(ze)
    assert all(hi - lo == pytest.approx(w) for lo, hi in g.blade_intervals)


@settings(max_examples=300, deadline=None)
@given(z_start=st.integers(-8000, -100), width=st.integers(10, 2000),
       blade=st.integers(200, 5000), pilot=st.integers(-9000, 0),
       q=st.sampled_from([3, 4, 8]), unit=st.sampled_from(["inch", "metric"]))
def test_groove_refused_exactly_when_the_blade_at_the_printed_plunge_passes_the_pilot(
        z_start, width, blade, pilot, q, unit):
    """For any groove, blade, ID Q and pilot (1e-4 in steps), in either unit:
    the groove is refused iff the blade's chuck-side edge, placed at the
    lowest PRINTED plunge Z by the groove result's own blade_at, is below the
    printed Pilot Depth (PR #29 re-review; audit 1.1)."""
    from models.gcode_format import coord_format, printed
    from validation.pre_planning_validator import validate_id_groove_pilot_depth
    zs, w, pz = z_start / 1e4, blade / 1e4, pilot / 1e4
    ze = zs - max(width / 1e4, w)               # F18 refuses a groove narrower than the blade
    g = _plunges(zs, ze, w, q)
    conv, _ = coord_format(unit)
    deepest = g.blade_at(printed(min(g.positions), unit) / conv)[0] * conv
    found = validate_id_groove_pilot_depth("G", g, pz, unit)
    assert bool(found) == (deepest < printed(pz, unit) - 1e-9)


def test_reviewer_groove_reproduction_inch(narrow_groove_allowed):
    """Q4 (tailstock-side corner, the blade hangs one width below the plunge):
    Z-0.6000..-0.6099, blade .059: one centred plunge at Z-0.57545, printed
    Z-0.5755, so the blade reaches Z-0.6345. Pilot Z-0.6344 was passed when
    the reach was rounded after the subtraction (Z-0.6344); now refused.
    (Generate refuses this narrow groove first since F18; the check itself
    still judges the printed Z.)"""
    from validation.pre_planning_validator import validate_id_groove_pilot_depth
    g = _plunges(-0.6, -0.6099, 0.059)
    assert g.positions == pytest.approx((-0.57545,))
    assert round(min(g.positions) - g.blade_width, 4) == -0.6344       # the old, raw rule
    found = validate_id_groove_pilot_depth("G", g, -0.6344)
    assert found and "Z-0.6345 in, 0.0001 in below" in found[0].message, found
    assert validate_id_groove_pilot_depth("G", g, -0.6345) == []


def test_groove_reproduction_mm(narrow_groove_allowed):
    """Metric program, Q4: Z-15.121..-15.420 mm, blade 1.5 mm: the plunge
    Z-14.5205 mm prints Z-14.521, so the blade reaches Z-16.021 mm; a
    Z-16.020 mm pilot (the raw reach, rounded) is refused. (The groove is
    narrower than the blade: narrow_groove_allowed, as in the inch case.)"""
    from validation.pre_planning_validator import validate_id_groove_pilot_depth
    g = _plunges(-15.121 / 25.4, -15.42 / 25.4, 1.5 / 25.4)
    assert round(min(g.positions) * 25.4 - 1.5, 3) == -16.020                # the old, raw rule
    found = validate_id_groove_pilot_depth("G", g, -16.02 / 25.4, "metric")
    assert found and "Z-16.021 mm, 0.001 mm below" in found[0].message, found
    assert validate_id_groove_pilot_depth("G", g, -16.021 / 25.4, "metric") == []


@pytest.mark.parametrize("q", [3, 4, 8])
def test_id_groove_at_exactly_the_pilot_depth_posts_and_one_digit_deeper_is_refused(q):
    """Audit 1.1: Q3/Q4/Q8 ID grooves Z-0.3000..-0.4100, blade .0500. The
    blade's chuck-side edge is Z-0.4100 for every Q (F18 places the Q point on
    the matching groove edge): Pilot Depth Z-0.4100 posts, Z-0.4099 is refused.
    Before audit 1.1 a Q3 groove would have been measured one blade too deep
    and a Q8 half a blade too deep."""
    from validation.pre_planning_validator import validate_id_groove_pilot_depth
    g = _plunges(-0.30, -0.41, 0.05, q)
    assert validate_id_groove_pilot_depth("G", g, -0.4100) == []
    found = validate_id_groove_pilot_depth("G", g, -0.4099)
    assert found and "Z-0.4100 in, 0.0001 in below" in found[0].message, found
    assert f"Q{q}" in found[0].message


# --- an internal threading insert's reach past Z end -----------------------------

@pytest.mark.parametrize("ic", [0.25, 0.375, 0.5])
def test_threading_insert_reach_is_half_the_60_degree_triangle_side(ic):
    """Q8 60 deg laydown insert, sharp: the kernel outline's chuck-side corner
    is half a side of the IC triangle (IC * sqrt(3) / 2) behind the tip."""
    import math
    from geometry.tool_outline import insert_reach_toward_chuck
    from models.tool import InsertSpec
    spec = InsertSpec(orientation=8, nose_radius=0.0, front_angle=60.0, back_angle=120.0,
                      shape="thread", ic=ic)
    assert insert_reach_toward_chuck(spec) == pytest.approx(ic * math.sqrt(3) / 2, abs=1e-7)
    assert insert_reach_toward_chuck(InsertSpec(8, 0.0, 60.0, 120.0, "thread", 0.0)) is None


def test_thread_check_adds_the_insert_reach_and_refuses_unknown_size():
    from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
    from validation.pre_planning_validator import validate_id_thread_pilot_depth

    def tool(ic):
        return ToolDef(tool_number=6, nose_radius=0.0, tip_angle=60.0, edge_length=0.0,
                       orientation=ToolOrientation(8), direction=ToolDirection.NEUTRAL,
                       tool_type=ToolType.THREADING, front_angle=60.0, back_angle=120.0,
                       insert_shape="thread", insert_ic=ic)
    # reviewer's case: IC .375 reaches Z-0.8248 from a Z-0.5000 end
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.5)
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.8248) == []
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.8247)
    # no size and no bore to judge the envelope across: refused as before
    unknown = validate_id_thread_pilot_depth(tool(0.0), "T", -0.5, -3.0)
    assert unknown and "insert size (IC) is not in the tool table" in unknown[0].message
    assert validate_id_thread_pilot_depth(tool(0.0), "T", -0.5, None) == []


@pytest.mark.parametrize("bore", [0.5, 1.0, 2.0])
@pytest.mark.parametrize("q", [3, 4, 8])
def test_thread_envelope_reaches_at_least_every_real_insert(bore, q):
    """Audit 1.2 tier 2: with no size on the card, the edge-angle envelope
    across the bore reaches at least as far toward the chuck as any 60 deg
    laydown insert that fits the bore (IC up to the bore's radius), so a pilot
    it passes is passed by every such insert; the refusal says what it
    assumed. With a size the true shape is used, unchanged."""
    import dataclasses
    from geometry.tool_outline import insert_reach_toward_chuck
    from models.tool import ToolOrientation, tool_insert
    from validation.pre_planning_validator import (_envelope_reach_toward_chuck,
                                                   validate_id_thread_pilot_depth)
    base = dataclasses.replace(_thread_tool(0.0), orientation=ToolOrientation(q))
    env = _envelope_reach_toward_chuck(base, bore)
    for ic in (0.125, 0.25, 0.375, 0.5):
        if ic > bore / 2.0:
            continue
        real = insert_reach_toward_chuck(tool_insert(dataclasses.replace(base, insert_ic=ic)))
        assert env >= real - 1e-9, (ic, env, real)
    assert validate_id_thread_pilot_depth(base, "T", -0.5, -0.5 - env - 1e-3, bore_dia=bore) == []
    found = validate_id_thread_pilot_depth(base, "T", -0.5, -0.5 - env + 1e-3, bore_dia=bore)
    assert found and "all the way back, across the" in found[0].message, found
    sized = dataclasses.replace(base, insert_ic=0.25)
    assert (validate_id_thread_pilot_depth(sized, "T", -0.5, -0.8, bore_dia=bore)
            == validate_id_thread_pilot_depth(sized, "T", -0.5, -0.8))


def _thread_tool(ic=0.375):
    from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
    return ToolDef(tool_number=6, nose_radius=0.0, tip_angle=60.0, edge_length=0.0,
                   orientation=ToolOrientation(8), direction=ToolDirection.NEUTRAL,
                   tool_type=ToolType.THREADING, front_angle=60.0, back_angle=120.0,
                   insert_shape="thread", insert_ic=ic)


def test_reviewer_thread_reproduction_inch():
    """PR #29 re-review: Q8 60 deg, IC .375, Z end -0.5009904. G76 prints
    Z-0.5010 and the insert hangs 0.3247595 behind it, to Z-0.8257595.
    Pilot Z-0.8257 passed when the raw reach (-0.8257499) was rounded; now
    refused. The message carries the laydown-insert assumption."""
    from validation.pre_planning_validator import validate_id_thread_pilot_depth
    found = validate_id_thread_pilot_depth(_thread_tool(), "T", -0.5009904, -0.8257)
    assert found, "insert one printed digit into solid passed"
    msg = found[0].message
    assert "Z-0.82576 in" in msg and "Z-0.8257 in" in msg and "Z end Z-0.5010 in" in msg, msg
    assert "laydown triangular threading insert" in msg and "on-edge" in msg
    assert validate_id_thread_pilot_depth(_thread_tool(), "T", -0.5009904, -0.8258) == []


def test_thread_reproduction_mm():
    """Metric program, same insert: Z end -12.7006 mm prints -12.701, so the
    insert reaches Z-20.9499 mm; a Z-20.949 mm pilot (the raw reach,
    -20.94949, rounded) is refused."""
    from validation.pre_planning_validator import validate_id_thread_pilot_depth
    end = -12.7006 / 25.4
    found = validate_id_thread_pilot_depth(_thread_tool(), "T", end, -20.949 / 25.4, "metric")
    assert found and "Z end Z-12.701 mm" in found[0].message, found
    assert "below the bottom of its pilot hole at Z-20.949 mm" in found[0].message
    assert validate_id_thread_pilot_depth(_thread_tool(), "T", end, -20.950 / 25.4,
                                          "metric") == []


@settings(max_examples=300, deadline=None)
@given(end=st.integers(-60000, -1000), pilot=st.integers(-80000, -1000),
       unit=st.sampled_from(["inch", "metric"]))
def test_thread_refused_exactly_when_the_insert_at_the_printed_z_end_passes_the_pilot(
        end, pilot, unit):
    """Any Z end (1e-5 in steps, finer than either unit prints) and pilot:
    refused iff printed(Z end) - insert reach < printed(Pilot Depth)."""
    from geometry.tool_outline import insert_reach_toward_chuck
    from models.gcode_format import coord_format, printed
    from models.tool import tool_insert
    from validation.pre_planning_validator import validate_id_thread_pilot_depth
    tool = _thread_tool()
    e, pz = end / 1e5, pilot / 1e4
    conv, _ = coord_format(unit)
    deepest = printed(e, unit) - insert_reach_toward_chuck(tool_insert(tool)) * conv
    found = validate_id_thread_pilot_depth(tool, "T", e, pz, unit)
    assert bool(found) == (deepest < printed(pz, unit) - 1e-9)
