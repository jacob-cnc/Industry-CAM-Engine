"""F5 follow-up (owner ruling on PR #18, 2026-12-09): an ID grooving tool
takes the inside orientation that fits it, is accepted on an ID groove, and
the program runs to the end in LinuxCNC's interpreter (rs274, CI). An OD
grooving tool on an ID groove is still refused before planning.

The tool goes through the real tool-table path (ToolCardData -> .tbl line ->
load -> ToolDef), as the Tools tab saves and the Program tab resolves it.
"""
import re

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


def _plunges(code, header):
    """(X, Z) of every feed in the groove section that starts with `header`."""
    section = code.split(header, 1)[1].split("; === BLOCK", 1)[0]
    return [(float(x), float(z)) for x, z in
            re.findall(r"^N\d+\s+G0?1\s+X(-?[\d.]+)\s+Z(-?[\d.]+)", section, flags=re.M)]


def _blade_z_spans(card, plunge_zs):
    """Z interval the blade occupies at each programmed Z, from the same tool
    graphic the Tools tab draws (geometry/tool_outline.py, Q corner = the
    controlled point)."""
    from geometry.tool_outline import tool_outline
    from tools.tool_card_data import insert_spec
    o = tool_outline(insert_spec(card))
    lo, hi = min(p[1] for p in o.outline), max(p[1] for p in o.outline)
    return [(z + lo, z + hi) for z in plunge_zs]


@pytest.mark.needs_rs274
@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving Internal"])
def test_id_grooving_tool_cuts_the_requested_groove_with_each_offered_q(monkeypatch, tmp_path, q):
    """Every offered Q generates, runs to M2 in rs274, and the blade covers
    exactly the block's Z range - never beside it (PR #18 review blocker)."""
    card = _groove_card("Grooving Internal", q)
    assert deserialize_tool(serialize_tool(card)) == card      # the table keeps it as typed
    _with_groove_tool(monkeypatch, tmp_path, card)
    blocks = _bore_then_groove()
    code = mb.generate(blocks)                                 # asserts a program came out
    plunges = _plunges(code, "; === GROOVING (ID")
    assert plunges and all(x > 0.4 for x, _z in plunges)       # toward the bore wall
    spans = _blade_z_spans(card, sorted({z for _x, z in plunges}))
    g = blocks[1]["params"]
    assert min(a for a, _b in spans) == pytest.approx(g["z_end"], abs=1e-4)
    assert max(b for _a, b in spans) == pytest.approx(g["z_start"], abs=1e-4)
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[1, GROOVE_T], pilot_dia=0.25)


@pytest.mark.parametrize("q", [3, 5, 7, 8, 9])
def test_saved_grooving_internal_row_with_another_q_loads_unchanged_and_is_refused(
        monkeypatch, tmp_path, q):
    """A row saved before Q4-only (or typed with a Custom insert) keeps its Q
    byte for byte, and an ID groove with it stops before planning."""
    from planners.grooving_planner import GroovingPlanner
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    card = _groove_card("Grooving Internal", q)
    line = serialize_tool(card)
    assert serialize_tool(deserialize_tool(line)) == line
    assert deserialize_tool(line).orientation == q
    _with_groove_tool(monkeypatch, tmp_path, card)
    msg = _generate_expecting_refusal(monkeypatch, _bore_then_groove(),
                                      (GroovingPlanner, "compute_plunge_positions"))
    assert f"T{GROOVE_T} (grooving) has orientation Q{q}" in msg
    assert "programs the blade's tailstock-side corner" in msg and "Q4" in msg


@pytest.mark.needs_rs274
@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving/Parting"])
def test_od_grooving_motion_is_unchanged_for_every_od_q(monkeypatch, tmp_path, q):
    """The corner check is ID-only: an OD groove with each OD grooving Q still
    generates, plunging at the block's Z start as before (Q-independent)."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving/Parting", q))
    code = mb.generate([mb._profile(1, mb.OD_SEGS),
                        mb._groove(2, tool=GROOVE_T, start_dia=0.9, z_start=-0.3,
                                   z_end=-0.4, depth=0.05)])
    plunges = _plunges(code, "; === GROOVING (OD")
    assert sorted({z for _x, z in plunges}) == pytest.approx([-0.35, -0.3])
    assert all(x == pytest.approx(0.85) for x, _z in plunges)


@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving/Parting"])
def test_od_grooving_tool_on_an_id_groove_is_still_refused(monkeypatch, tmp_path, q):
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    from planners.grooving_planner import GroovingPlanner
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving/Parting", q))
    msg = _generate_expecting_refusal(monkeypatch, _bore_then_groove(),
                                      (GroovingPlanner, "compute_plunge_positions"))
    # gate 2026-12-09: the Tools-tab type check runs first (its message is the
    # clearer one); F5's orientation check still backs it (test_id_block_tool_side).
    assert msg == (f"T{GROOVE_T} is a Grooving/Parting tool; an ID groove block needs an "
                   f"ID grooving tool.")
