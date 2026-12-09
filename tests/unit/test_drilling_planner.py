"""Unit tests for DrillingPlanner and DrillingParams (owner rulings 2026-12-09).

The cycle's motion is covered for any input by
tests/properties/test_drilling_properties.py; these pin one worked cycle per
style, the refusals that remain, and loading a block saved before the rework.
"""

import pytest

from models.moves import MoveType
from models.program import DrillingParams
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from planners.drilling_planner import G83_RAPID_DELTA, DrillingPlanner


def make_tool(tool_type=ToolType.DRILLING, direction=ToolDirection.NEUTRAL, dia=0.25):
    return ToolDef(tool_number=6, nose_radius=dia / 2.0, tip_angle=118.0, edge_length=0.0,
                   orientation=ToolOrientation.CENTER, direction=direction,
                   tool_type=tool_type, description="drill")


def make_params(**kw):
    base = dict(tool_number=6, spindle_rpm=1200, feed=0.004, z_start=0.1, z_end=-0.5,
                peck_style="none", peck_amount=0.25, retract_amount=0.01, dwell=0.0)
    base.update(kw)
    return DrillingParams(**base)


def path(p, tool=None):
    return [(m.move_type.name, round(m.z, 6))
            for m in DrillingPlanner().plan(p, tool or make_tool())]


def test_no_peck_g81():
    assert path(make_params()) == [("RAPID", 0.1), ("FEED", -0.5), ("RAPID", 0.1)]


def test_dwell_g82():
    assert path(make_params(dwell=0.5)) == [
        ("RAPID", 0.1), ("FEED", -0.5), ("DWELL", -0.5), ("RAPID", 0.1)]


def test_full_retract_g83():
    d = G83_RAPID_DELTA
    assert path(make_params(peck_style="full_retract")) == [
        ("RAPID", 0.1), ("FEED", -0.15), ("RAPID", 0.1), ("RAPID", round(-0.15 + d, 6)),
        ("FEED", -0.4), ("RAPID", 0.1), ("RAPID", round(-0.4 + d, 6)),
        ("FEED", -0.5), ("RAPID", 0.1)]


def test_chip_break_g73():
    assert path(make_params(peck_style="chip_break", retract_amount=0.02)) == [
        ("RAPID", 0.1), ("FEED", -0.15), ("RAPID", -0.13), ("FEED", -0.4),
        ("RAPID", -0.38), ("FEED", -0.5), ("RAPID", 0.1)]


def test_every_move_is_on_center():
    moves = DrillingPlanner().plan(make_params(peck_style="full_retract"), make_tool())
    assert {m.x for m in moves} == {0.0}


@pytest.mark.parametrize("tool_type,direction", [
    (ToolType.DRILLING, ToolDirection.NEUTRAL),
    (ToolType.TURNING, ToolDirection.NEUTRAL),          # Tools-tab Custom / Knurling
])
def test_drill_and_custom_tools_are_accepted(tool_type, direction):
    DrillingPlanner().plan(make_params(), make_tool(tool_type, direction))


@pytest.mark.parametrize("tool_type,direction", [
    (ToolType.THREADING, ToolDirection.NEUTRAL),
    (ToolType.GROOVING, ToolDirection.NEUTRAL),
    (ToolType.BORING, ToolDirection.RIGHT),
    (ToolType.TURNING, ToolDirection.RIGHT),
    (ToolType.TURNING, ToolDirection.LEFT),
])
def test_tools_that_cannot_drill_on_center_are_refused(tool_type, direction):
    with pytest.raises(ValueError, match="can't drill on center"):
        DrillingPlanner().plan(make_params(), make_tool(tool_type, direction))


@pytest.mark.parametrize("kw,match", [
    (dict(z_end=0.1), "must be below"),
    (dict(z_end=0.2), "must be below"),
    (dict(feed=0.0), "Feed"),
    (dict(spindle_rpm=0.0), "RPM"),
    (dict(peck_style="full_retract", peck_amount=0.0), "Peck amount"),
    (dict(peck_style="chip_break", peck_amount=-0.1), "Peck amount"),
    (dict(peck_style="chip_break", retract_amount=0.0), "retract amount"),
    (dict(peck_style="sideways"), "peck style"),
])
def test_nonsense_input_is_refused(kw, match):
    with pytest.raises(ValueError, match=match):
        DrillingPlanner().plan(make_params(**kw), make_tool())


def test_unused_amounts_are_not_checked():
    # no peck: peck / retract amounts don't matter; full retract: retract doesn't
    DrillingPlanner().plan(make_params(peck_amount=0.0, retract_amount=0.0), make_tool())
    DrillingPlanner().plan(make_params(peck_style="full_retract", retract_amount=0.0),
                           make_tool())


def test_a_drill_with_no_diameter_and_no_stock_still_plans():
    DrillingPlanner().plan(make_params(), make_tool(dia=0.0))


def test_a_block_saved_before_the_rework_loads():
    # PR #3-#6 format: face Z, depth, clearance plane, peck flags, stock fields
    old = {"operation": "spot", "z_start": 0.0, "depth": 0.5, "depth_to_tip": True,
           "through_hole": False, "clearance": 0.1, "r_plane": 0.1, "peck_enabled": True,
           "peck_increment": 0.15, "full_retract": False, "dwell": 0.25, "feed": 0.003,
           "spindle_rpm": 800, "tool_number": 6, "stock_dia": 1.0, "stock_length": 2.0}
    p = DrillingParams.from_saved(old, 6)
    assert (p.z_start, p.z_end, p.peck_style, p.peck_amount, p.dwell, p.feed,
            p.spindle_rpm) == (0.1, -0.5, "chip_break", 0.15, 0.25, 0.003, 800)
    assert DrillingParams.from_saved(dict(old, peck_enabled=False), 6).peck_style == "none"
    assert DrillingParams.from_saved(dict(old, full_retract=True), 6).peck_style == \
        "full_retract"


def test_new_format_round_trips():
    p = make_params(peck_style="chip_break", dwell=0.3)
    data = {k: getattr(p, k) for k in ("spindle_rpm", "feed", "z_start", "z_end",
                                       "peck_style", "peck_amount", "retract_amount",
                                       "dwell")}
    assert DrillingParams.from_saved(data, 6) == p
