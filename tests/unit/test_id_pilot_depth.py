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
