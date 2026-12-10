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
    from validation.tool_policy import check_drill_tool
    assert check_drill_tool(make_tool(tool_type, direction)).ok
    DrillingPlanner().plan(make_params(), make_tool(tool_type, direction))


@pytest.mark.parametrize("tool_type,direction", [
    (ToolType.THREADING, ToolDirection.NEUTRAL),
    (ToolType.GROOVING, ToolDirection.NEUTRAL),
    (ToolType.BORING, ToolDirection.RIGHT),
    (ToolType.TURNING, ToolDirection.RIGHT),
    (ToolType.TURNING, ToolDirection.LEFT),
])
def test_tools_that_cannot_drill_on_center_are_refused(tool_type, direction):
    """The tool policy refuses them before the planner runs (audit 1.3)."""
    from validation.tool_policy import check_drill_tool
    assert "can't drill on center" in check_drill_tool(make_tool(tool_type, direction)).text


@pytest.mark.parametrize("card_type,refused", [
    ("Twist Drill", False),
    ("Reference", True),          # F9: no cutting edge, moves not checked
    ("Grooving Internal", True),  # F5: an ID grooving blade
])
def test_gate_tool_types_drill_only_when_they_can(card_type, refused):
    """Gate 2026-12-09 (F1 + F5 + F9 combined): the Tools-tab types decide."""
    from tools.tool_card_data import ToolCardData, tool_card_to_tool_def
    card = ToolCardData(tool_number=6, tool_type=card_type, insert_code="N/A",
                        orientation=9 if card_type != "Grooving Internal" else 4,
                        description="", nose_radius=0.125 if card_type != "Reference" else 0.0,
                        front_angle=0.0, back_angle=0.0, x_offset=0.0, z_offset=0.0,
                        x_wear=0.0, z_wear=0.0, point_angle=118.0)
    from validation.tool_policy import check_drill_tool
    tool = tool_card_to_tool_def(card)
    check = check_drill_tool(tool)
    assert check.ok != refused
    if refused:
        assert "can't drill on center" in check.text
    else:
        DrillingPlanner().plan(make_params(), tool)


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


# --- review on PR #20: legacy shoulder / through depth, absurd peck counts ---

from models.program import migrate_legacy_drilling  # noqa: E402
from planners.drilling_planner import MAX_PECKS  # noqa: E402

LEGACY = {"operation": "drill", "z_start": 0.0, "depth": 0.5, "depth_to_tip": False,
          "through_hole": False, "clearance": 0.1, "r_plane": 0.1, "peck_enabled": True,
          "peck_increment": 0.15, "full_retract": True, "dwell": 0.0, "feed": 0.003,
          "spindle_rpm": 800, "tool_number": 6, "stock_dia": 1.0, "stock_length": 2.0}


@pytest.mark.parametrize("kw", [dict(depth_to_tip=False, through_hole=False),
                                dict(depth_to_tip=True, through_hole=True),
                                dict(depth_to_tip=False, through_hole=True)])
def test_legacy_shoulder_or_through_depth_keeps_the_tip_where_the_old_program_put_it(kw):
    # reviewer's example: D.250 118 deg, face Z0, depth .500 to the shoulder ->
    # the pre-rework planner put the tip at Z-0.5751
    out = migrate_legacy_drilling(dict(LEGACY, **kw), make_tool(dia=0.25))
    assert round(out["z_end"], 4) == -0.5751
    assert "converted" in out["load_note"] and "Z-0.5751" in out["load_note"]
    assert DrillingParams.from_saved(out, 6).z_end == out["z_end"]


def test_legacy_depth_to_tip_is_unchanged_and_has_no_note():
    out = migrate_legacy_drilling(dict(LEGACY, depth_to_tip=True), make_tool())
    assert out["z_end"] == -0.5 and "load_note" not in out


@pytest.mark.parametrize("tool", [None, make_tool(dia=0.0)])
def test_legacy_shoulder_depth_with_unknown_drill_is_not_guessed(tool):
    out = migrate_legacy_drilling(LEGACY, tool)
    assert out["z_end"] == -0.5
    assert "Check Z end" in out["load_note"]


def test_a_flat_point_legacy_tool_adds_no_tip_length():
    t = ToolDef(tool_number=6, nose_radius=0.125, tip_angle=180.0, edge_length=0.0,
                orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
                tool_type=ToolType.DRILLING)
    assert migrate_legacy_drilling(LEGACY, t)["z_end"] == -0.5


@pytest.mark.parametrize("style", ["full_retract", "chip_break"])
def test_a_hand_edited_tiny_peck_is_refused_before_planning(style):
    # reviewer's example: Z start .100, Z end -.500, peck .000001 = 600,000 pecks
    p = make_params(peck_style=style, peck_amount=0.000001)
    with pytest.raises(ValueError, match=r"0\.6000 from Z start.*more than 1000 pecks"):
        DrillingPlanner().plan(p, make_tool())


def test_the_peck_limit_itself_still_plans():
    p = make_params(peck_style="chip_break", z_start=0.0, z_end=-1.0,
                    peck_amount=1.0 / MAX_PECKS)
    feeds = [m for m in DrillingPlanner().plan(p, make_tool()) if m.move_type == MoveType.FEED]
    assert len(feeds) == MAX_PECKS
