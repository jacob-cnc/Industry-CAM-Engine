"""Grooving tools on OD and ID grooves (F5 #15, F18 #22).

F18 (owner ruling 2026-12-09, LinuxCNC convention): the tool's orientation Q
names the controlled corner and the program drives that corner. The planner
places each plunge so that corner lands on the matching groove edge, using the
tool table's blade width. Checked here from the EMITTED G-code: the blade's Z
footprint (drawn by geometry/tool_outline, the same graphic as the Tools tab,
independent of the planner) at every programmed plunge Z must cover exactly the
block's Z start to Z end, with no gap, for every offered Q. CI also runs each
program to M2 in LinuxCNC's rs274.

The tool goes through the real tool-table path (ToolCardData -> .tbl line ->
load -> ToolDef), as the Tools tab saves and the Program tab resolves it.
"""
import copy
import re

import pytest

import tests.integration.test_multiblock_program as mb
from tools.tool_card_data import (TYPE_ORIENTATIONS, ToolCardData, tool_card_to_tool_def)
from tools.tool_table_io import deserialize_tool, load_tool_table, serialize_tool

GROOVE_T = 7          # the fixture table already has T5 / T6 grooving tools
BLADE = 0.04          # tool-table blade width; the groove panel says .050 (must not be used)


def _groove_card(tool_type, q, blade=BLADE):
    return ToolCardData(tool_number=GROOVE_T, tool_type=tool_type, insert_code="Grooving",
                        orientation=q, description="", nose_radius=0.008,
                        front_angle=0.0, back_angle=0.0, x_offset=0.0, z_offset=0.0,
                        x_wear=0.0, z_wear=0.0, blade_width=blade)


def _with_groove_tool(monkeypatch, tmp_path, card, *more):
    """Fixture table + the grooving tool (and any `more` cards), for the
    Program tab and for rs274."""
    # In tool-number order: rs274's CHANGE_TOOL(n) reports the table row
    # (T5 after T99 would read back as 6), and the checks compare numbers.
    rows = [ln for ln in open(mb.TEST_TOOL_TABLE).read().splitlines() if ln.strip()]
    rows.extend(serialize_tool(c) for c in (card, *more))
    rows.sort(key=lambda ln: int(ln.split()[0][1:]))
    table = tmp_path / "with_groove.tbl"
    table.write_text("\n".join(rows) + "\n")
    cards = {c.tool_number: c for c in load_tool_table(str(table))}
    monkeypatch.setattr(mb, "_resolver", lambda: (
        lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None))
    real = mb.machine_file
    monkeypatch.setattr(mb, "machine_file",
                        lambda name, *a: str(table) if name == "tool.tbl" else real(name, *a))


# (z_start, z_end): one plunge (groove = blade), two (exact fill), three with overlap
GROOVES = [(-0.30, -0.34), (-0.30, -0.38), (-0.30, -0.41)]


def _id_program(z_start, z_end):
    return [mb._profile(1, mb.ID_SEGS, tool=1, stock=mb.ID_STOCK, mode="id"),
            mb._groove(2, tool=GROOVE_T, internal=True, start_dia=0.4,
                       z_start=z_start, z_end=z_end, depth=0.04)]


def _od_program(z_start, z_end):
    return [mb._profile(1, mb.OD_SEGS),
            mb._groove(2, tool=GROOVE_T, start_dia=0.9, z_start=z_start, z_end=z_end,
                       depth=0.05)]


def _generate(blocks):
    """(G-code, Generate notes) through the real Program tab."""
    from gui.components.sim_viewer import wait_for_material_workers
    from gui.program_tab import ProgramState, ProgramTab
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(mb._resolver())
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        tab.set_state(ProgramState.READY)
        tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", "") or ""
        notes = list(getattr(tab, "_generate_notes", []))
        status = tab._status_label.text()
        errors = list(getattr(tab, "_program_errors", []))
    finally:
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        mb._app.processEvents()
    assert code, f"Generate produced no program: {status}\n" + "\n".join(errors)
    return code, notes


def _plunges(code, header):
    """(X, Z) of every feed in the groove section that starts with `header`."""
    section = code.split(header, 1)[1].split("; === BLOCK", 1)[0]
    return [(float(x), float(z)) for x, z in
            re.findall(r"^N\d+\s+G0?1\s+X(-?[\d.]+)\s+Z(-?[\d.]+)", section, flags=re.M)]


def _blade_z_spans(card, plunge_zs):
    """Z interval the blade occupies at each programmed Z, from the tool graphic
    (geometry/tool_outline.py: the Q corner is the controlled point)."""
    from geometry.tool_outline import tool_outline
    from tools.tool_card_data import insert_spec
    o = tool_outline(insert_spec(card))
    lo, hi = min(p[1] for p in o.outline), max(p[1] for p in o.outline)
    return sorted((z + lo, z + hi) for z in plunge_zs)


def _assert_groove_covered(card, plunge_zs, z_start, z_end):
    spans = _blade_z_spans(card, plunge_zs)
    assert spans[0][0] == pytest.approx(z_end, abs=1e-4)        # chuck-side edge
    assert spans[-1][1] == pytest.approx(z_start, abs=1e-4)     # tailstock-side edge
    for (_a0, b0), (a1, _b1) in zip(spans, spans[1:]):
        assert a1 <= b0 + 1e-4, f"gap between plunges: {spans}"


CASES = ([("Grooving/Parting", q, _od_program, "; === GROOVING (OD", lambda x: x < 0.9)
          for q in TYPE_ORIENTATIONS["Grooving/Parting"]]
         + [("Grooving Internal", q, _id_program, "; === GROOVING (ID", lambda x: x > 0.4)
            for q in TYPE_ORIENTATIONS["Grooving Internal"]])


@pytest.mark.needs_rs274
@pytest.mark.parametrize("tool_type,q,program,header,toward_part", CASES)
@pytest.mark.parametrize("z_start,z_end", GROOVES)
def test_groove_edges_land_on_the_block_z_for_every_offered_q(
        monkeypatch, tmp_path, tool_type, q, program, header, toward_part, z_start, z_end):
    """The corner the Q names lands on its groove edge; the blade covers
    exactly Z start..Z end with the TOOL TABLE's blade width; rs274 runs it to M2."""
    from models.tool import groove_point, groove_touch_off
    card = _groove_card(tool_type, q)
    assert serialize_tool(deserialize_tool(serialize_tool(card))) == serialize_tool(card)
    _with_groove_tool(monkeypatch, tmp_path, card)
    code, notes = _generate(program(z_start, z_end))
    plunges = _plunges(code, header)
    assert plunges and all(toward_part(x) for x, _z in plunges)
    _assert_groove_covered(card, sorted({z for _x, z in plunges}), z_start, z_end)
    # the operator is told which point to touch off and which blade width was used
    assert (f"Programmed point: T{GROOVE_T} Q{q} {groove_point(q)} of the blade - "
            f"{groove_touch_off(q)}") in code
    assert any(f"Q{q} - the program drives the blade's {groove_point(q)}" in n
               and f"{BLADE:.4f} from the tool table" in n for n in notes), notes
    # the old file's own .050 blade width is ignored, and said so once
    assert sum("blade width 0.0500 saved with this groove is ignored" in n
               for n in notes) == 1, notes
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[1 if header.endswith("(ID") else 4, GROOVE_T],
                  pilot_dia=0.25 if header.endswith("(ID") else 0.0)


@pytest.mark.needs_rs274
def test_q2_od_groove_now_programs_the_chuck_side_corner(monkeypatch, tmp_path):
    """The OD motion change (R-015 closed): a Q2 groove from Z-.30 to Z-.34 with
    a .040 blade was plunged at Z-.3000 (the +Z edge); it is now Z-.3400, the
    chuck-side edge, where the Q2 corner is touched off."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving/Parting", 2))
    code, _ = _generate(_od_program(-0.30, -0.34))
    assert {z for _x, z in _plunges(code, "; === GROOVING (OD")} == {-0.34}


@pytest.mark.parametrize("q,internal", [(5, False), (7, True), (9, False), (9, True),
                                        (3, False), (4, False), (8, False)])
def test_grooving_tool_with_a_q_that_names_no_corner_on_this_side_is_refused(
        monkeypatch, tmp_path, q, internal):
    """Rows keep their Q byte for byte (Custom insert offers Q1-Q9); a groove
    with a Q that is not a corner of a blade on that side stops before planning."""
    from planners.grooving_planner import GroovingPlanner
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    card = _groove_card("Grooving Internal" if internal else "Grooving/Parting", q)
    line = serialize_tool(card)
    assert serialize_tool(deserialize_tool(line)) == line
    assert deserialize_tool(line).orientation == q
    _with_groove_tool(monkeypatch, tmp_path, card)
    blocks = (_id_program if internal else _od_program)(-0.30, -0.38)
    msg = _generate_expecting_refusal(
        monkeypatch, blocks, (GroovingPlanner, "corner_plunge_positions"),
        stage_suffix="_id" if internal else "_od")
    assert f"T{GROOVE_T} (grooving) has orientation Q{q}" in msg
    assert ("ID" if internal else "OD") + " groove" in msg


@pytest.mark.parametrize("internal", [False, True])
def test_grooving_tool_without_a_blade_width_is_refused(monkeypatch, tmp_path, internal):
    from planners.grooving_planner import GroovingPlanner
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    q = 3 if internal else 2
    card = _groove_card("Grooving Internal" if internal else "Grooving/Parting", q, blade=0.0)
    _with_groove_tool(monkeypatch, tmp_path, card)
    blocks = (_id_program if internal else _od_program)(-0.30, -0.38)
    msg = _generate_expecting_refusal(
        monkeypatch, blocks, (GroovingPlanner, "corner_plunge_positions"),
        stage_suffix="_id" if internal else "_od")
    assert f"T{GROOVE_T} (grooving) has no blade width in the tool table" in msg
    assert "Blade W" in msg


@pytest.mark.parametrize("q", TYPE_ORIENTATIONS["Grooving/Parting"])
def test_od_grooving_tool_on_an_id_groove_is_still_refused(monkeypatch, tmp_path, q):
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    from planners.grooving_planner import GroovingPlanner
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving/Parting", q))
    msg = _generate_expecting_refusal(monkeypatch, _id_program(-0.30, -0.34),
                                      (GroovingPlanner, "corner_plunge_positions"))
    # gate 2026-12-09: the Tools-tab type check runs first (its message is the
    # clearer one); F5's orientation check still backs it (test_id_block_tool_side).
    assert msg == (f"T{GROOVE_T} is a Grooving/Parting tool; an ID groove block needs an "
                   f"ID grooving tool.")


@pytest.mark.parametrize("tool_type,q,internal", [("Grooving/Parting", 2, False),
                                                  ("Grooving/Parting", 6, False),
                                                  ("Grooving Internal", 3, True),
                                                  ("Grooving Internal", 8, True)])
@pytest.mark.parametrize("width", [0.010, BLADE - 0.001])
def test_groove_narrower_than_the_blade_is_refused(monkeypatch, tmp_path, tool_type, q,
                                                   internal, width):
    """PR #28 review: a groove narrower than the blade would be cut past both
    edges. Refused before planning with both widths and what to change."""
    from planners.grooving_planner import GroovingPlanner
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    _with_groove_tool(monkeypatch, tmp_path, _groove_card(tool_type, q))
    blocks = (_id_program if internal else _od_program)(-0.30, -0.30 - width)
    msg = _generate_expecting_refusal(
        monkeypatch, blocks, (GroovingPlanner, "corner_plunge_positions"),
        stage_suffix="_id" if internal else "_od")
    assert f"is {width:.4f} wide" in msg and f"narrower than T{GROOVE_T}'s {BLADE:.4f} blade" in msg
    assert f"Widen the groove to at least {BLADE:.4f}" in msg and "narrower" in msg


@pytest.mark.parametrize("tool,internal,kind", [(4, False, "turning"), (3, False, "turning"),
                                                (2, False, "threading"), (1, True, "boring")])
def test_non_grooving_tool_on_a_groove_block_is_refused(monkeypatch, tool, internal, kind):
    """PR #28 review: a non-grooving tool says neither which point of a blade
    it drives nor how wide the blade is, so a groove block refuses it."""
    from planners.grooving_planner import GroovingPlanner
    from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
    blocks = (_id_program if internal else _od_program)(-0.30, -0.38)
    blocks[1]["tool_number"] = blocks[1]["params"]["tool_number"] = tool
    msg = _generate_expecting_refusal(
        monkeypatch, blocks, (GroovingPlanner, "corner_plunge_positions"),
        stage_suffix="_id" if internal else "_od")
    groover = "Grooving Internal" if internal else "Grooving/Parting"
    assert f"T{tool} is a {kind} tool (its Tools-tab type), not a grooving tool" in msg
    assert f"needs a {groover} tool with a measured blade width" in msg
    assert f"Choose a {groover} tool" in msg
