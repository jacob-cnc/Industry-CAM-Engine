"""validation/pre_output_validator.linuxcnc_arc_refusal mirrors LinuxCNC 2.9.6's
I/K arc check (interp_arc.cc arc_data_ijk) exactly (PR #46 review): the
source-computed tolerances, the zero-radius refusal, both spiral branches, on
the words the writer prints, in inch and metric programs.

Each case is an arc in printed words, start X0 Z0, I0, so r1 = |K|. Its error
|r1 - r2| sits just inside or just outside one limit; the case asserts where it
sits, so the table checks itself. Under rs274 (CI) LinuxCNC gives the same
verdict for every case, without comp and with G41 / G42 on.
"""

import math
import os

import pytest

from models.constants import (CENTER_ARC_RADIUS_TOLERANCE_INCH, CENTER_ARC_RADIUS_TOLERANCE_MM,
                              RADIUS_TOLERANCE)
from models.moves import MoveType, PassType, ToolMove
from validation.pre_output_validator import (arc_refusal_any_unit, linuxcnc_arc_refusal,
                                             validate_contour_arcs)

TOL = {"inch": CENTER_ARC_RADIUS_TOLERANCE_INCH, "metric": CENTER_ARC_RADIUS_TOLERANCE_MM}
RTOL = {"inch": RADIUS_TOLERANCE, "metric": RADIUS_TOLERANCE * 25.4}
CONV = {"inch": 1.0, "metric": 25.4}

# (id, unit, X word, Z word, K word, refused, which limit)
CASES = [
    # the reviewer's probes: rounded .00283 accepted them, LinuxCNC refuses
    ("review-spiral", "inch", 0.1989, -0.0078, -1.0, True, "abs"),
    ("review-zero-radius", "inch", 0.0, -0.0001, -0.0001, True, "zero"),
    # |r1 - r2| = 2 * .001 * sqrt(2) -/+ (rel >> .1 % at R1)
    ("inch-abs-inside", "inch", 0.1818, -0.0013, -1.0, False, "abs"),
    ("inch-abs-outside", "inch", 0.1986, -0.0021, -1.0, True, "abs"),
    # rel = .1 % -/+ at R10 (abs .01 > tol): only the relative limit decides
    ("inch-rel-inside", "inch", 0.1811, 0.0096, -10.0, False, "rel"),
    ("inch-rel-outside", "inch", 0.1812, 0.0096, -10.0, True, "rel"),
    # |r1 - r2| = 100 * tol -/+ at R300 (rel < .1 %): only the absolute cap decides
    ("inch-abs100-inside", "inch", 0.2199, 0.2828, -300.0, False, "abs100"),
    ("inch-abs100-outside", "inch", 0.18, 0.2829, -300.0, True, "abs100"),
    # zero radius: r2 = .00005 (= the limit, not below it) accepted, r2 = 0 refused
    ("inch-zero-at-limit", "inch", 0.0001, -0.0001, -0.0001, False, "zero"),
    ("metric-abs-inside", "metric", 4.006, -0.052, -25.0, False, "abs"),
    ("metric-abs-outside", "metric", 4.031, -0.053, -25.0, True, "abs"),
    ("metric-rel-inside", "metric", 4.097, 0.246, -254.0, False, "rel"),
    ("metric-rel-outside", "metric", 4.098, 0.246, -254.0, True, "rel"),
    ("metric-abs100-inside", "metric", 4.299, 2.827, -3000.0, False, "abs100"),
    ("metric-abs100-outside", "metric", 4.0, 2.828, -3000.0, True, "abs100"),
    # metric zero radius limit .00005 * 25.4 = .00127 mm: r2 = 0 / .001 refused, .0015 not
    ("metric-zero", "metric", 0.0, -0.002, -0.002, True, "zero"),
    ("metric-zero-below", "metric", 0.002, -0.002, -0.002, True, "zero"),
    ("metric-zero-above", "metric", 0.003, -0.002, -0.002, False, "zero"),
]

# With comp on, LinuxCNC also refuses arcs the tool can't follow (not mirrored:
# planners/comp_contour.py plans around them), so the tiny accepted zero-limit
# arcs are run without comp only.
COMP_CASES = [c for c in CASES if c[6] != "zero" or c[5]]


def _move(unit, xw, zw, kw, move_type):
    c = CONV[unit]
    return ToolMove(move_type=move_type, x=xw / c, z=zw / c, center_i=0.0, center_k=kw / c,
                    radius=abs(kw) / c)


def _radii(xw, zw, kw):
    return abs(kw), math.hypot(xw / 2.0, zw - kw)      # G7: X word halved


def test_tolerances_are_the_source_expressions():
    # interp_internal.hh:74, :82, :78
    assert CENTER_ARC_RADIUS_TOLERANCE_INCH == 2 * 0.001 * math.sqrt(2)
    assert CENTER_ARC_RADIUS_TOLERANCE_MM == 2 * 0.01 * math.sqrt(2)
    assert RADIUS_TOLERANCE == 0.00005


def test_machine_ini_leaves_the_default_tolerances():
    """The validator assumes LinuxCNC's defaults: industry-cam.ini must not set
    [RS274NGC] CENTER_ARC_RADIUS_TOLERANCE_INCH / _MM (an override would need
    the validator to read it)."""
    ini = os.path.join(os.path.dirname(__file__), "..", "..", "industry-cam.ini")
    text = open(ini, encoding="utf-8").read().upper()
    assert "CENTER_ARC_RADIUS_TOLERANCE" not in text


@pytest.mark.parametrize("move_type", [MoveType.ARC_CW, MoveType.ARC_CCW])
@pytest.mark.parametrize("name,unit,xw,zw,kw,refused,limit", CASES, ids=[c[0] for c in CASES])
def test_arc_rule_matches_linuxcnc(name, unit, xw, zw, kw, refused, limit, move_type):
    r1, r2 = _radii(xw, zw, kw)
    err, tol = abs(r1 - r2), TOL[unit]
    # where the case sits (the table checks itself)
    if limit == "abs":
        assert err / max(r1, r2) > 0.001 and (err > tol) == refused
    elif limit == "rel":
        assert tol < err < 100 * tol and (err / max(r1, r2) > 0.001) == refused
    elif limit == "abs100":
        assert err / max(r1, r2) <= 0.001 and (err > 100 * tol) == refused
    else:
        assert (min(r1, r2) < RTOL[unit]) == refused
    why = linuxcnc_arc_refusal((0.0, 0.0), _move(unit, xw, zw, kw, move_type), unit)
    assert (why is not None) == refused, why
    if limit == "zero" and refused:
        assert why.startswith("zero-radius")


def test_review_probe_was_accepted_by_the_rounded_tolerance():
    """The reviewer's spiral probe sits between the source tolerance and the old
    rounded .00283 - the gap the review found."""
    r1, r2 = _radii(0.1989, -0.0078, -1.0)
    assert CENTER_ARC_RADIUS_TOLERANCE_INCH < abs(r1 - r2) < 0.00283


def test_metric_program_is_checked_too():
    """An arc LinuxCNC accepts in an inch program but refuses in a G21 one
    (tolerance .0283 mm = .0011 in) is refused: Generate doesn't know the unit."""
    m = ToolMove(move_type=MoveType.ARC_CW, x=0.1, z=-1.0 + math.sqrt(1.0015 ** 2 - 0.0025),
                 center_i=0.0, center_k=-1.0, radius=1.0)
    assert linuxcnc_arc_refusal((0.0, 0.0), m, "inch") is None
    assert linuxcnc_arc_refusal((0.0, 0.0), m, "metric") is not None
    assert arc_refusal_any_unit((0.0, 0.0), m).endswith("in a metric program")


def test_validate_contour_arcs_refuses_from_the_planned_start():
    from types import SimpleNamespace
    probe = _move("inch", 0.1989, -0.0078, -1.0, MoveType.ARC_CW)
    plan = SimpleNamespace(start=(0.0, 0.0), contour=(probe,))
    p = SimpleNamespace(pass_type=PassType.FINISH, pass_index=0, comp_contour=plan)
    (res,) = validate_contour_arcs([p])
    assert "LinuxCNC would refuse it" in res.message
    ok = _move("inch", 0.2, -0.005, -1.0, MoveType.ARC_CW)    # on its circle to .00001
    assert validate_contour_arcs([SimpleNamespace(
        pass_type=PassType.CLEANUP, pass_index=0,
        comp_contour=SimpleNamespace(start=(0.0, 0.0), contour=(ok,)))]) == []


def _program(unit, xw, zw, kw, g, comp):
    """The arc from X0 Z0, alone or after a comp entry along the X axis (the
    tangent of the short G03 at its start, so comp meets no corner)."""
    units = "G21" if unit == "metric" else "G20"
    f = 0.1 if unit == "inch" else 2.5
    lines = [f"{units} G7 G18 G90 G91.1 G94", "T4 M6 G43", "G00 X0 Z0"]
    if comp:
        back = -0.2 if unit == "inch" else -5.0
        lines += [f"G00 X{back} Z0", comp, f"G01 X{back / 2} Z0 F{f}", "G01 X0 Z0"]
    lines.append(f"G0{g} X{xw} Z{zw} I0 K{kw} F{f}")
    if comp:
        lines += ["G40", "G00 X50 Z50"]
    lines.append("M2")
    return "\n".join(lines) + "\n"


def _rs274_params():
    for comp, g in ((None, 2), (None, 3), ("G42", 3), ("G41", 3)):
        for c in (COMP_CASES if comp else CASES):
            yield pytest.param(*c, comp, g, id=f"{c[0]}-{comp or 'nocomp'}-G0{g}")


@pytest.mark.needs_rs274
@pytest.mark.parametrize("name,unit,xw,zw,kw,refused,limit,comp,g", list(_rs274_params()))
def test_rs274_agrees(name, unit, xw, zw, kw, refused, limit, comp, g):
    from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
    from validation.cut_regions import CutRegionsUnavailable, run_rs274
    tool = ToolDef(4, 0.016, 80.0, 0.5, ToolOrientation(2), ToolDirection.RIGHT,
                   ToolType.TURNING, front_angle=95.0, back_angle=175.0)
    code = _program(unit, xw, zw, kw, g, comp)
    try:
        run_rs274(code, [tool])
        linuxcnc_refused = False
    except CutRegionsUnavailable as exc:
        assert "did not run the program to the end" in str(exc), exc
        linuxcnc_refused = True
    assert linuxcnc_refused == refused, code
