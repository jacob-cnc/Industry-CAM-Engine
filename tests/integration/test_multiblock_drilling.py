"""Drilling blocks in multi-block programs (F1, issue #13; owner rulings
2026-12-09 on PR #20), assembled exactly as the Program tab's Generate does.

The drilling block holds the same program rules as thread / groove blocks
(tests/integration/test_multiblock_program.py): one % pair and one M2, unique
N/O words, tool changes follow the tool loaded, the whole program run to the
end by LinuxCNC's rs274 with the rapid check on every move. Its motion is the
canned cycle's and nothing more: rapid to X0 at park Z, along the centreline
to Z start, the planned pecks, back to Z start, along the centreline to park Z,
X to park. A drill-only program needs no stock.

Generate fails closed without rs274 (the gouge / rapid check can't run), so
the generate-based cases skip where rs274 is missing; lathe-twin CI runs them.
The refusal and load cases fail before the check and run everywhere.
"""

import copy
import os
import shutil
import subprocess

import pytest
from PyQt5.QtWidgets import QApplication

from tests.fixture_paths import TEST_TOOL_TABLE, machine_file
from tests.integration.test_multiblock_program import (
    OD_SEGS,
    RS274,
    _profile,
    _sections,
    _thread,
    stray_rapids,
    structure_problems,
    tool_changes,
)
from tests.unit.test_write_drilling_block import moves_of

_app = QApplication.instance() or QApplication([])
needs_rs274 = pytest.mark.skipif(RS274 is None, reason="LinuxCNC rs274 not installed "
                                 "(Generate fails closed without it)")

# T6: a 1/4 118 deg twist drill (Q9, D = drill diameter); T7: a Custom tool
# (Q9, no edge angles), added to a copy of the frozen fixture table. T7 has a
# D: a real tool with D0 I0 J0 fails closed in the rapid check (F9, PR #19).
EXTRA_TOOLS = (
    "T6 P6 X+0.000000 Z+0.000000 D0.250000 I0.0 J0.0 Q9 ;ice=2|"
    "xwear=0.000000000|zwear=0.000000000|type=twist_drill|insert=N%2FA|"
    "blade=0.000|pointangle=118.0|desc=1%2F4 drill\n"
    "T7 P7 X+0.000000 Z+0.000000 D0.250000 I0.0 J0.0 Q9 ;ice=2|"
    "xwear=0.000000000|zwear=0.000000000|type=custom|insert=Custom|"
    "blade=0.000|desc=custom drill\n")
PARK = (3.0, 3.0)


def _table_path(d):
    """The fixture table with EXTRA_TOOLS in place of any fixture row of the
    same number (F18 put grooving tools at T5/T6), in tool-number order:
    rs274's CHANGE_TOOL(n) reports the table row, and the checks compare it
    with the tool number."""
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "tool.tbl")
    extra = EXTRA_TOOLS.splitlines()
    numbers = {ln.split()[0] for ln in extra}
    with open(TEST_TOOL_TABLE) as src:
        rows = [ln for ln in src.read().splitlines() if ln.strip() and ln.split()[0] not in numbers]
    rows = sorted(rows + extra, key=lambda ln: int(ln.split()[0][1:]))
    with open(path, "w") as dst:
        dst.write("\n".join(rows) + "\n")
    return path


def _resolver(table):
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import load_tool_table
    cards = {c.tool_number: c for c in load_tool_table(table)}
    return lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None


def _drill(block_id, tool=6, z_start=0.1, z_end=-0.5, style="full_retract", peck=0.15,
           retract=0.01, dwell=0.5):
    return {
        "block_id": block_id, "block_type": "drilling", "tool_number": tool,
        "label": "Drill", "enabled": True, "visible": True,
        "params": {"tool_number": tool, "spindle_rpm": 800, "feed": 0.003,
                   "z_start": z_start, "z_end": z_end, "peck_style": style,
                   "peck_amount": peck, "retract_amount": retract, "dwell": dwell},
    }


# A drilling block as PRs #3-#6 saved it (face Z0, depth .5, R plane .1)
OLD_DRILL = {
    "block_id": 1, "block_type": "drilling", "tool_number": 6, "label": "Old drill",
    "enabled": True, "visible": True,
    "params": {"operation": "drill", "z_start": 0.0, "depth": 0.5, "depth_to_tip": True,
               "through_hole": False, "clearance": 0.1, "r_plane": 0.1,
               "peck_enabled": True, "peck_increment": 0.15, "full_retract": True,
               "dwell": 0.0, "feed": 0.003, "spindle_rpm": 800, "tool_number": 6,
               "stock_dia": 1.0, "stock_length": 2.0},
}

CASES = {
    "drill_only_no_stock": [_drill(1, style="none")],
    "drill_only_chip_break": [_drill(1, style="chip_break", dwell=0.0)],
    "drill_only_custom_tool": [_drill(1, tool=7, style="none", dwell=0.0)],
    "old_saved_drill_block": [OLD_DRILL],
    "profile_then_drill": [_profile(1, OD_SEGS), _drill(2)],
    "drill_first": [_drill(1, style="chip_break"), _profile(2, OD_SEGS)],
    "profile_drill_thread": [_profile(1, OD_SEGS), _drill(2), _thread(3, tool=2)],
    "drill_then_thread": [_drill(1, dwell=0.0), _thread(2, tool=2, major=1.0, start_z=0.15)],
}
EXPECT_TOOLS = {"drill_only_no_stock": [6], "drill_only_chip_break": [6],
                "drill_only_custom_tool": [7], "old_saved_drill_block": [6],
                "profile_then_drill": [4, 6], "drill_first": [6, 4],
                "profile_drill_thread": [4, 6, 2], "drill_then_thread": [6, 2]}


def _generate(blocks, tmp_path, raised=None):
    """(program text, status, program errors) from a real ProgramTab.
    raised: a list that receives the exception Generate stopped on, if any."""
    from gui.components.error_dialog import GenerationErrorDialog
    from gui.program_tab import ProgramState, ProgramTab
    tab = ProgramTab()
    original = GenerationErrorDialog.show_exception
    if raised is not None:
        def record(dlg, exc, *a, **kw):
            raised.append(exc)
            return original(dlg, exc, *a, **kw)
        GenerationErrorDialog.show_exception = record
    try:
        tab.set_tool_resolver(_resolver(_table_path(str(tmp_path / "tbl"))))
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        tab.set_state(ProgramState.READY)
        tab._on_generate_clicked()
        code = getattr(tab, "_last_gcode_text", None) or ""
        status = tab._status_label.text()
        errors = list(getattr(tab, "_program_errors", []))
    finally:
        GenerationErrorDialog.show_exception = original
        from gui.components.sim_viewer import wait_for_material_workers
        wait_for_material_workers()
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    return code, status, errors


def _rs274(code, tmp_path):
    shutil.copy(machine_file("industry-cam.ini"), tmp_path / "industry-cam.ini")
    shutil.copy(_table_path(str(tmp_path / "tbl")), tmp_path / "tool.tbl")
    (tmp_path / "v.var").write_text("5220\t1.000000\n")
    (tmp_path / "p.ngc").write_text(code)
    run = subprocess.run([RS274, "-i", "industry-cam.ini", "-t", "tool.tbl", "-v", "v.var",
                          "p.ngc", "canon.txt"], cwd=tmp_path, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
    canon = (tmp_path / "canon.txt").read_text() if (tmp_path / "canon.txt").exists() else ""
    return run, canon


def drilling_problems(code, blocks):
    """Each drilling section's motion is: park moves (tool change), X0 at park
    Z, the planned canned cycle, along X0 to park Z, X to park - nothing else.
    Plus: on center throughout, never below Z end, no rapid below Z start
    except into the hole already cut."""
    from models.program import DrillingParams
    from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
    from planners.drilling_planner import DrillingPlanner
    drill = ToolDef(tool_number=6, nose_radius=0.125, tip_angle=118.0, edge_length=0.0,
                    orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
                    tool_type=ToolType.DRILLING)
    probs = []
    drills = [b for b in blocks if b["block_type"] == "drilling"]
    secs = [lines for kind, lines in _sections(code) if kind == "drilling"]
    if len(secs) != len(drills):
        return [f"{len(drills)} drilling blocks but {len(secs)} drilling sections"]
    for b, lines in zip(drills, secs, strict=True):
        p = DrillingParams.from_saved(b["params"], b["tool_number"])
        mv = moves_of(lines)
        first = next((i for i, m in enumerate(mv) if m[:2] == (0, 0.0)), None)
        if first is None or any(m[1:] != PARK for m in mv[:first]):
            probs.append(f"approach is not park -> X0 at park Z: {mv[:first]}")
            continue
        cycle = [(4, None, None) if m.move_type.name == "DWELL"
                 else (0 if m.move_type.name == "RAPID" else 1, 0.0, round(m.z, 4))
                 for m in DrillingPlanner().plan(p, drill)]
        expect = [(0, 0.0, PARK[1])] + cycle + [(0, 0.0, PARK[1]), (0,) + PARK]
        expect = [m for i, m in enumerate(expect) if i == 0 or m != expect[i - 1]]
        if mv[first:] != expect:
            probs.append(f"drilling motion {mv[first:]} is not the canned cycle {expect}")
        deepest = p.z_start
        for g, x, z in mv[first:-1]:
            if g == 4:
                continue
            if x != 0.0:
                probs.append(f"off center: X{x}")
            if z < p.z_end - 1e-9:
                probs.append(f"Z{z} below Z end {p.z_end}")
            if g == 1:
                deepest = min(deepest, z)
            elif z < p.z_start - 1e-9 and z <= deepest:
                probs.append(f"rapid to Z{z} below the hole cut so far (Z{deepest})")
    return probs


@needs_rs274
@pytest.mark.parametrize("case", sorted(CASES))
def test_drilling_program_runs_to_the_end(case, tmp_path):
    blocks = CASES[case]
    code, status, errors = _generate(blocks, tmp_path)
    assert code, f"Generate produced no program: {status}\n" + "\n".join(errors)
    probs = structure_problems(code)
    probs += [f"stray rapid: {r}" for r in stray_rapids(code, 1.0, 0.0)]
    probs += drilling_problems(code, blocks)
    run, canon = _rs274(code, tmp_path)
    if "PROGRAM_END" not in canon:
        tail = (run.stdout + run.stderr).strip().splitlines()[-2:]
        probs.append(f"rs274 did not reach the program end: {tail}")
    if tool_changes(canon) != EXPECT_TOOLS[case]:
        probs.append(f"LinuxCNC tool changes {tool_changes(canon)}, expected {EXPECT_TOOLS[case]}")
    assert not probs, "\n".join(probs) + "\n\n--- program ---\n" + code


@needs_rs274
def test_a_drill_rapid_into_material_is_refused(tmp_path):
    """Z start set at Z-.2 on a bar faced at Z0: the rapid along the centreline
    to Z start runs into the bar. The whole-program rapid check refuses it."""
    code, status, errors = _generate(
        [_profile(1, OD_SEGS), _drill(2, z_start=-0.2, z_end=-0.6)], tmp_path)
    assert not code, "a program with a rapid into material was handed on"
    assert any("into material" in e for e in errors), "\n".join(errors) or status


@pytest.mark.parametrize("tool,match", [(4, "can't drill on center"),
                                        (2, "can't drill on center"),
                                        (42, "not in the tool table")])
def test_a_tool_that_cannot_drill_or_is_missing_is_refused(tool, match, tmp_path):
    raised = []
    code, status, _errors = _generate([_profile(1, OD_SEGS), _drill(2, tool=tool)],
                                      tmp_path, raised)
    assert not code
    assert raised and match in str(raised[0]), (status, raised)


def test_z_end_not_below_z_start_is_refused(tmp_path):
    raised = []
    code, status, _errors = _generate([_drill(1, z_start=0.1, z_end=0.1)], tmp_path, raised)
    assert not code
    assert raised and "must be below" in str(raised[0]), (status, raised)
    assert isinstance(raised[0].__cause__, ValueError)      # raw error chained


def test_old_saved_drill_block_loads_into_the_panel():
    from gui.components.drilling_panel import DrillingPanel
    panel = DrillingPanel()
    panel.set_values(OLD_DRILL["params"])
    v = panel.get_values()
    assert (v["z_start"], v["z_end"], v["peck_style"], v["peck_amount"], v["feed"],
            v["spindle_rpm"], v["tool_number"]) == (0.1, -0.5, "full_retract", 0.15, 0.003,
                                                    800, 6)
    assert set(v) == {"tool_number", "spindle_rpm", "feed", "z_start", "z_end",
                      "peck_style", "peck_amount", "retract_amount", "dwell"}


def _loaded_tab(blocks, tmp_path):
    from gui.program_tab import ProgramTab
    tab = ProgramTab()
    tab.set_tool_resolver(_resolver(_table_path(str(tmp_path / "tbl"))))
    tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
    return tab


def _close(tab):
    tab.close()
    tab.deleteLater()
    _app.processEvents()


def test_a_legacy_shoulder_depth_block_is_converted_once_on_load(tmp_path):
    """Review on PR #20: T6 is D.250 118 deg; depth .500 to the full diameter
    from Z0 put the tip at Z-0.5751 in the old program, and still does."""
    old = copy.deepcopy(OLD_DRILL)
    old["params"]["depth_to_tip"] = False
    tab = _loaded_tab([old], tmp_path)
    try:
        params = tab._block_list.get_blocks()[0].params_data
        assert "r_plane" not in params and round(params["z_end"], 4) == -0.5751
        tab._drilling_panel.set_values(params)
        assert round(tab._drilling_panel.get_values()["z_end"], 4) == -0.5751
        assert "converted" in tab._drilling_panel._load_note.text()
        assert "load_note" not in tab._drilling_panel.get_values()     # one time only
    finally:
        _close(tab)


def test_a_legacy_shoulder_depth_block_with_an_unknown_tool_asks_to_check(tmp_path):
    old = copy.deepcopy(OLD_DRILL)
    old["params"].update(depth_to_tip=False, tool_number=42)
    old["tool_number"] = 42
    tab = _loaded_tab([old], tmp_path)
    try:
        params = tab._block_list.get_blocks()[0].params_data
        assert params["z_end"] == -0.5 and "Check Z end" in params["load_note"]
    finally:
        _close(tab)


def test_a_hand_edited_tiny_peck_is_refused(tmp_path):
    # the bad block is not the one shown, so the panel's .001 minimum never sees it
    raised = []
    code, status, _errors = _generate([_drill(1), _drill(2, peck=0.000001)], tmp_path, raised)
    assert not code
    assert raised and "more than 1000 pecks" in str(raised[0]), (status, raised)
