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


# --- the groove's deepest reach comes from the plunges the writer emits ---------

@settings(max_examples=300, deadline=None)
@given(z_start=st.integers(-8000, -100), width=st.integers(10, 2000),
       blade=st.integers(200, 5000))
def test_groove_plunges_deepest_z_is_the_blade_at_the_emitted_plunges(z_start, width, blade):
    """For any groove and blade (1e-4 steps): deepest_z is the lowest blade
    edge at the emitted plunge Z values, every plunge is one blade wide with
    the planner's width, and the blade covers the groove's Z end."""
    from models.program import GroovingParams
    from planners.grooving_planner import GroovingPlanner
    zs, w = z_start / 1e4, blade / 1e4
    ze = zs - width / 1e4
    p = GroovingParams("single", True, zs, ze, 0.04, 1.0, False, 0.03, 0.01, 0.002, 600, 5, w)
    g = GroovingPlanner().groove_plunges(p)
    assert g.blade_width == w
    assert list(g.positions) == GroovingPlanner().compute_plunge_positions(zs, ze, w)
    assert all(hi == z and abs(hi - lo - w) < 1e-12
               for z, (lo, hi) in zip(g.positions, g.blade_spans))
    assert g.deepest_z == min(g.positions) - w
    # the planner cuts a groove up to blade + TOLERANCE wide in one plunge
    from models.constants import TOLERANCE
    assert g.deepest_z <= ze + TOLERANCE + 1e-9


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
    from models.tool import InsertSpec, ToolDef, ToolDirection, ToolOrientation, ToolType
    from validation.pre_planning_validator import validate_id_thread_pilot_depth

    def tool(ic):
        return ToolDef(tool_number=6, nose_radius=0.0, tip_angle=60.0, edge_length=0.0,
                       orientation=ToolOrientation(8), direction=ToolDirection.NEUTRAL,
                       tool_type=ToolType.THREADING, front_angle=60.0, back_angle=120.0,
                       insert=InsertSpec(8, 0.0, 60.0, 120.0, "thread", ic))
    # reviewer's case: IC .375 reaches Z-0.8248 from a Z-0.5000 end
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.5)
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.8248) == []
    assert validate_id_thread_pilot_depth(tool(0.375), "T", -0.5, -0.8247)
    unknown = validate_id_thread_pilot_depth(tool(0.0), "T", -0.5, -3.0)
    assert unknown and "insert size (IC) is not in the tool table" in unknown[0].message
    assert validate_id_thread_pilot_depth(tool(0.0), "T", -0.5, None) == []
