"""Gate 2026-12-09 review: groove and thread blocks refuse a Tools-tab type that
clearly cannot do them, before planning (models.tool.BLOCK_REFUSED_CARD_TYPES).

- thread (OD / ID): the drill types, Grooving/Parting, Grooving Internal;
- OD groove: the drill types, Grooving Internal;
- ID groove: the drill types, Grooving/Parting.

Nothing else is refused by this table: Custom, turning and boring pass it,
and the right grooving / threading types reach the planner. On a groove block
F18's own check (validate_grooving_tool, PR #28) then also needs a grooving
tool with a blade width. The tool goes through the real card -> ToolDef path
(tools.tool_card_data.tool_card_to_tool_def).
"""
import pytest

from models.tool import BLOCK_REFUSED_CARD_TYPES, DRILL_CARD_TYPES
from tests.integration.test_multiblock_program import _groove, _thread
from tests.integration.test_reference_tool import _generate, _resolver
from tools.tool_card_data import DRILL_TYPES, GROOVING_TYPES, TOOL_TYPES
from validation.pre_planning_validator import validate_block_tool_type

REACHED = "PLANNER_REACHED"


def _block(kind, tool=4):
    if kind == "OD groove":
        return _groove(1, tool=tool)
    if kind == "ID groove":
        return _groove(1, tool=tool, internal=True, start_dia=0.4, z_start=-0.3,
                       z_end=-0.35, depth=0.04)
    block = _thread(1, tool=tool, major=0.5 if kind == "ID thread" else 0.9, end_z=-0.4)
    if kind == "ID thread":
        block["block_type"] = "threading_id"
        block["params"]["is_internal"] = True
    return block


def _run(monkeypatch, kind, card_type, orientation=None, tool=4):
    """Generate one block with fixture tool `tool` retyped; the planners are
    replaced by a sentinel, so a refusal before planning never shows it."""
    from planners.grooving_planner import GroovingPlanner
    from planners.threading_planner import ThreadingPlanner

    def _sentinel(*a, **k):
        raise AssertionError(REACHED)
    # Generate plans a groove through corner_plunge_positions (F18); the
    # groove panel's plunge count preview calls compute_plunge_positions.
    monkeypatch.setattr(GroovingPlanner, "corner_plunge_positions", _sentinel)
    monkeypatch.setattr(ThreadingPlanner, "plan_thread", _sentinel)
    change = {"tool_type": card_type}
    if orientation is not None:
        change["orientation"] = orientation
    if card_type in GROOVING_TYPES:
        change["blade_width"] = 0.05     # F18: a grooving tool needs its blade width
    resolver = _resolver(**{str(tool): change})
    assert resolver(tool).card_type == card_type
    code, _errors, _notes, exceptions = _generate([_block(kind, tool)], resolver)
    assert not code
    return exceptions


_REFUSED = [(kind, t) for kind, (types, _n) in BLOCK_REFUSED_CARD_TYPES.items() for t in types]


@pytest.mark.parametrize("kind,card_type", _REFUSED)
def test_wrong_tool_type_is_refused_before_planning(monkeypatch, kind, card_type):
    needs = BLOCK_REFUSED_CARD_TYPES[kind][1]
    assert _run(monkeypatch, kind, card_type) == [
        f"T4 is a {card_type} tool; an {kind} block needs {needs} tool."]


@pytest.mark.parametrize("kind,card_type,q,tool", [
    ("OD groove", "Custom", None, 3),           # T3 Custom Q1
    ("OD groove", "Turning RH", None, 4),       # T4 Turning RH Q2
    ("ID groove", "Boring Bar", None, 1),       # T1 Boring Bar Q3
    ("ID groove", "Custom", 3, 3),
])
def test_types_the_table_passes_on_a_groove_meet_the_grooving_tool_check(monkeypatch, kind,
                                                                         card_type, q, tool):
    """The table refuses only what clearly can't do the block; F18's
    validate_grooving_tool then needs a grooving tool with a blade width
    (PR #28 review), still before planning."""
    groover = "Grooving Internal" if kind == "ID groove" else "Grooving/Parting"
    (msg,) = _run(monkeypatch, kind, card_type, orientation=q, tool=tool)
    assert f"T{tool} is a " in msg and "not a grooving tool" in msg, msg
    assert f"needs a {groover} tool with a measured blade width" in msg


@pytest.mark.parametrize("kind,card_type,q,tool", [
    ("OD groove", "Grooving/Parting", 2, 4),
    ("ID groove", "Grooving Internal", 4, 4),
    ("OD thread", "Threading External", None, 2),
    ("OD thread", "Custom", None, 3),
    ("OD thread", "Turning RH", None, 4),
    ("ID thread", "Threading Internal", 8, 2),
    ("ID thread", "Custom", 3, 3),
    ("ID thread", "Boring Bar", None, 1),
])
def test_custom_turning_and_matching_types_still_reach_the_planner(monkeypatch, kind,
                                                                    card_type, q, tool):
    exceptions = _run(monkeypatch, kind, card_type, orientation=q, tool=tool)
    assert exceptions == [REACHED], exceptions


@pytest.mark.parametrize("kind", list(BLOCK_REFUSED_CARD_TYPES))
@pytest.mark.parametrize("card_type", TOOL_TYPES)
def test_only_the_table_types_are_refused(kind, card_type):
    """Every Tools-tab type: refused exactly when the table lists it."""
    from models.tool import ToolDef, ToolDirection, ToolOrientation
    tool = ToolDef(tool_number=4, nose_radius=0.016, tip_angle=80.0, edge_length=0.0,
                   orientation=ToolOrientation(2), direction=ToolDirection.NEUTRAL,
                   card_type=card_type)
    found = validate_block_tool_type(tool, kind)
    assert bool(found) == (card_type in BLOCK_REFUSED_CARD_TYPES[kind][0])


def test_table_names_are_real_tools_tab_types():
    assert DRILL_TYPES == DRILL_CARD_TYPES
    for types, _needs in BLOCK_REFUSED_CARD_TYPES.values():
        assert set(types) <= set(TOOL_TYPES)


def test_a_tool_not_from_a_card_is_not_judged():
    from models.tool import ToolDef, ToolDirection, ToolOrientation
    tool = ToolDef(tool_number=4, nose_radius=0.016, tip_angle=80.0, edge_length=0.0,
                   orientation=ToolOrientation(2), direction=ToolDirection.RIGHT)
    assert all(validate_block_tool_type(tool, k) == [] for k in BLOCK_REFUSED_CARD_TYPES)
