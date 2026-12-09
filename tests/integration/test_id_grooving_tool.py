"""F5 follow-up (owner ruling on PR #18, 2026-12-09): an ID grooving tool
takes the inside orientation that fits it, is accepted on an ID groove, and
the program runs to the end in LinuxCNC's interpreter (rs274, CI). An OD
grooving tool on an ID groove is still refused before planning.

The tool goes through the real tool-table path (ToolCardData -> .tbl line ->
load -> ToolDef), as the Tools tab saves and the Program tab resolves it.
"""
import pytest

import tests.integration.test_multiblock_program as mb
from tools.tool_card_data import (TYPE_ORIENTATIONS, ToolCardData, tool_card_to_tool_def)
from tools.tool_table_io import deserialize_tool, load_tool_table, serialize_tool

GROOVE_T = 5


def _groove_card(tool_type, q):
    return ToolCardData(tool_number=GROOVE_T, tool_type=tool_type, insert_code="Grooving",
                        orientation=q, description="", nose_radius=0.008,
                        front_angle=0.0, back_angle=0.0, x_offset=0.0, z_offset=0.0,
                        x_wear=0.0, z_wear=0.0, blade_width=0.05)


def _with_groove_tool(monkeypatch, tmp_path, card):
    """Fixture table + the grooving tool, for the Program tab and for rs274."""
    # In tool-number order: rs274's CHANGE_TOOL(n) reports the table row
    # (T5 after T99 would read back as 6), and the checks compare numbers.
    rows = [ln for ln in open(mb.TEST_TOOL_TABLE).read().splitlines() if ln.strip()]
    rows.append(serialize_tool(card))
    rows.sort(key=lambda ln: int(ln.split()[0][1:]))
    table = tmp_path / "with_groove.tbl"
    table.write_text("\n".join(rows) + "\n")
    cards = {c.tool_number: c for c in load_tool_table(str(table))}
    monkeypatch.setattr(mb, "_resolver", lambda: (
        lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None))
    real = mb.machine_file
    monkeypatch.setattr(mb, "machine_file",
                        lambda name, *a: str(table) if name == "tool.tbl" else real(name, *a))


def _bore_then_groove():
    return [mb._profile(1, mb.ID_SEGS, tool=1, stock=mb.ID_STOCK, mode="id"),
            mb._groove(2, tool=GROOVE_T, internal=True, start_dia=0.4,
                       z_start=-0.3, z_end=-0.35, depth=0.04)]


@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving Internal"])
def test_id_grooving_tool_cuts_an_id_groove_with_each_offered_q(monkeypatch, tmp_path, q):
    card = _groove_card("Grooving Internal", q)
    assert deserialize_tool(serialize_tool(card)) == card      # the table keeps it as typed
    _with_groove_tool(monkeypatch, tmp_path, card)
    code = mb.generate(_bore_then_groove())                    # asserts a program came out
    assert "GROOVING (ID" in code
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[1, GROOVE_T], pilot_dia=0.25)


@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving/Parting"])
def test_od_grooving_tool_on_an_id_groove_is_still_refused(monkeypatch, tmp_path, q):
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    from planners.grooving_planner import GroovingPlanner
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving/Parting", q))
    msg = _generate_expecting_refusal(monkeypatch, _bore_then_groove(),
                                      (GroovingPlanner, "compute_plunge_positions"))
    assert f"T{GROOVE_T} (grooving) is an OD tool" in msg and f"Q{q}" in msg
