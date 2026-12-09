"""Tool-type orientation lists and saved-Q preservation (2026-11-08 review).

LinuxCNC 2.9.6 manual Fig 2.16, front-tool lathe: cutting corner relative to the
nose centre 1 -X+Z, 2 -X-Z, 3 +X-Z, 4 +X+Z, 5 +Z, 6 -X, 7 -Z, 8 +X, 9 centre.
"""
import dataclasses

import pytest
from PyQt5.QtWidgets import QApplication

from tools.tool_card_data import TYPE_ORIENTATIONS, ToolCardData

_app = QApplication.instance() or QApplication([])

EXPECTED = {
    "Turning RH": [2, 6],
    "Turning LH": [1, 6],
    "Boring Bar": [3, 4, 8],
    "Threading External": [6],
    "Threading Internal": [8],
    "Grooving/Parting": [2, 1, 6],
    "Grooving Internal": [3, 4, 8],    # chuck-side first, like OD Q2 (F18)
    "Knurling": [9],
}


@pytest.mark.parametrize("tool_type,expected", EXPECTED.items())
def test_type_orientations(tool_type, expected):
    assert TYPE_ORIENTATIONS[tool_type] == expected


def test_od_types_never_offer_inside_corners_or_plus_x():
    for t in ("Turning RH", "Turning LH", "Threading External", "Grooving/Parting"):
        assert not set(TYPE_ORIENTATIONS[t]) & {3, 4, 8}, t


def test_inside_types_offer_only_inside_orientations():
    """Every Q an inside type offers passes the F5 ID-block check."""
    from models.tool import ID_ORIENTATIONS
    for t in ("Boring Bar", "Threading Internal", "Grooving Internal"):
        assert set(TYPE_ORIENTATIONS[t]) <= ID_ORIENTATIONS, t


@pytest.mark.parametrize("tool_type,blade_shown", [
    ("Grooving/Parting", True), ("Grooving Internal", True), ("Turning RH", False)])
def test_grooving_types_show_blade_width_and_their_q_list(tool_type, blade_shown):
    from gui.components.tool_geometry_row import ToolGeometryRow
    q = TYPE_ORIENTATIONS[tool_type][0]
    insert = "Grooving" if "Groov" in tool_type else "CNMG"
    card = _card(tool_type=tool_type, insert_code=insert, orientation=q, blade_width=0.05)
    row = ToolGeometryRow(card)
    row.set_data(card)
    assert row._blade_width_container.isVisibleTo(row) == blade_shown
    offered = [row._orient_combo.itemText(i) for i in range(row._orient_combo.count())]
    assert offered == [f"Q{o}" for o in TYPE_ORIENTATIONS[tool_type]]
    assert row.get_data().orientation == q and row.get_data().tool_type == tool_type


@pytest.mark.parametrize("q,card_type", [(2, "Grooving/Parting"), (1, "Grooving/Parting"),
                                         (6, "Grooving/Parting"), (4, "Grooving Internal"),
                                         (3, "Grooving Internal"), (8, "Grooving Internal")])
def test_grooving_tool_def_maps_back_to_its_side(q, card_type):
    from tools.tool_card_data import tool_card_to_tool_def, tool_def_to_tool_card
    card = _card(tool_type=card_type, insert_code="Grooving", orientation=q)
    assert tool_def_to_tool_card(tool_card_to_tool_def(card)).tool_type == card_type


def _card(**kw):
    base = dict(tool_number=4, tool_type="Turning RH", insert_code="CNMG", orientation=1,
                description="", x_offset=0.0, z_offset=0.0, x_wear=0.0, z_wear=0.0,
                nose_radius=0.016, front_angle=95.0, back_angle=175.0, blade_width=0.0)
    names = {f.name for f in dataclasses.fields(ToolCardData)}
    return ToolCardData(**{k: v for k, v in {**base, **kw}.items() if k in names})


@pytest.mark.parametrize("tool_type,insert,saved_q", [
    ("Turning RH", "CNMG", 1),               # lathe T4 today
    ("Threading External", "60° UN/Metric", 2),  # lathe T2 today
    ("Boring Bar", "CCMT", 8),               # still listed
    ("Grooving Internal", "Grooving", 3),    # listed again (F18)
    ("Grooving Internal", "Grooving", 8),
    ("Grooving/Parting", "Grooving", 2),     # OD grooving unchanged
])
def test_saved_orientation_is_never_silently_changed(tool_type, insert, saved_q):
    from gui.components.tool_geometry_row import ToolGeometryRow
    row = ToolGeometryRow(_card(tool_type=tool_type, insert_code=insert, orientation=saved_q))
    row.set_data(_card(tool_type=tool_type, insert_code=insert, orientation=saved_q))
    assert row.get_data().orientation == saved_q
    text = row._orient_combo.currentText()
    if saved_q in TYPE_ORIENTATIONS[tool_type]:
        assert text == f"Q{saved_q}"
    else:
        assert text == f"Q{saved_q} (non-standard)"


@pytest.mark.parametrize("tool_type,q,corner", [
    ("Grooving/Parting", 2, "chuck-side"), ("Grooving/Parting", 1, "tailstock-side"),
    ("Grooving/Parting", 6, "centre"), ("Grooving Internal", 3, "chuck-side"),
    ("Grooving Internal", 4, "tailstock-side"), ("Grooving Internal", 8, "centre")])
def test_tool_card_says_which_corner_to_touch_off(tool_type, q, corner):
    """F18: the card names the corner the program drives for the chosen Q, and
    the blade width reaches the ToolDef the planner uses."""
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_card_data import tool_card_to_tool_def, touch_off_hint
    card = _card(tool_type=tool_type, insert_code="Grooving", orientation=q, blade_width=0.05)
    from models.tool import groove_point, groove_touch_off
    assert touch_off_hint(card) == f"Q{q}: the program drives the {groove_point(q)}; {groove_touch_off(q)}"
    assert (corner == "centre") == ("blade centreline" in touch_off_hint(card))
    assert "centre corner" not in touch_off_hint(card)
    assert "enter the blade width" in touch_off_hint(dataclasses.replace(card, blade_width=0.0))
    assert tool_card_to_tool_def(card).blade_width == 0.05
    row = ToolGeometryRow(card)
    row.set_data(card)
    assert row._touch_off_hint.text() == touch_off_hint(card)
    assert touch_off_hint(_card()) == ""                       # not a grooving tool
