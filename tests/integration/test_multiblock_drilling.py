"""Drilling blocks in multi-block programs (F1, issue #13), assembled exactly
as the Program tab's Generate does.

The owner's drilling branches (PRs #3-#6) predate the debug campaign's Phase 1
program assembly. These cases hold the drilling block to the same rules as the
thread / groove blocks (tests/integration/test_multiblock_program.py): one %
pair and one M2, unique N/O words, tool changes follow the tool loaded, the
approach and departure along a clear line (for a hole on center: the
centreline, via park Z), and the whole program run to the end by LinuxCNC's
rs274 with the rapid check on every move. Plus drilling invariants: every peck
returns along Z on center, no rapid below the clearance plane except into the
hole already cut, the dwell where configured.

Generate fails closed without rs274 (the gouge / rapid check can't run), so
the generate-based cases skip where rs274 is missing; lathe-twin CI runs them.
The refusal cases fail before the check and run everywhere.
"""

import copy
import os
import re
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

_app = QApplication.instance() or QApplication([])
needs_rs274 = pytest.mark.skipif(RS274 is None, reason="LinuxCNC rs274 not installed "
                                 "(Generate fails closed without it)")

# T6: a 1/4 118 deg twist drill (Q9, D = drill diameter), added to a copy of
# the frozen fixture table so the shared fixture stays as it is.
DRILL_LINE = ("T6 P6 X+0.000000 Z+0.000000 D0.250000 I0.0 J0.0 Q9 ;ice=2|"
              "xwear=0.000000000|zwear=0.000000000|type=twist_drill|insert=N%2FA|"
              "blade=0.000|pointangle=118.0|desc=1%2F4 drill")


def _table_path(d):
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "tool.tbl")
    with open(TEST_TOOL_TABLE) as src, open(path, "w") as dst:
        dst.write(src.read().rstrip("\n") + "\n" + DRILL_LINE + "\n")
    return path


def _resolver(table):
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import load_tool_table
    cards = {c.tool_number: c for c in load_tool_table(table)}
    return lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None


def _drill(block_id, tool=6, block_tool=None, z_start=0.0, depth=0.5, clearance=0.1,
           peck=True, inc=0.15, full_retract=True, dwell=0.5):
    return {
        "block_id": block_id, "block_type": "drilling",
        "tool_number": tool if block_tool is None else block_tool,
        "label": "Drill", "enabled": True, "visible": True,
        "params": {"operation": "drill", "z_start": z_start, "depth": depth,
                   "depth_to_tip": True, "through_hole": False, "clearance": clearance,
                   "r_plane": z_start + clearance, "peck_enabled": peck,
                   "peck_increment": inc, "full_retract": full_retract, "dwell": dwell,
                   "feed": 0.003, "spindle_rpm": 800, "tool_number": tool,
                   "stock_dia": 1.0, "stock_length": 2.0},
    }


CASES = {
    "profile_then_drill": [_profile(1, OD_SEGS), _drill(2)],
    "drill_first": [_drill(1, full_retract=False), _profile(2, OD_SEGS)],
    "profile_drill_thread": [_profile(1, OD_SEGS), _drill(2), _thread(3, tool=2)],
    "drill_then_thread": [_drill(1, dwell=0.0), _thread(2, tool=2, major=1.0, start_z=0.15)],
}
EXPECT_TOOLS = {"profile_then_drill": [4, 6], "drill_first": [6, 4],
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


_MOVE = re.compile(r"^N\d+\s+G0?([014])\b\s*(?:X(-?[\d.]+)\s+Z(-?[\d.]+)|P([\d.]+))?")


def drilling_problems(code, blocks):
    """Invariants of every drilling block's section (between its marker and the
    next block's): on center from the clearance plane in until it leaves, every
    rapid below the clearance plane goes only into the hole already cut, the
    hole reaches the planned bottom, a dwell exactly where configured."""
    probs = []
    drills = [b for b in blocks if b["block_type"] == "drilling"]
    secs = [lines for kind, lines in _sections(code) if kind == "drilling"]
    if len(secs) != len(drills):
        return [f"{len(drills)} drilling blocks but {len(secs)} drilling sections"]
    for b, lines in zip(drills, secs, strict=True):
        p = b["params"]
        r_plane = p["r_plane"]
        mv = []
        for line in lines:
            m = _MOVE.match(line)
            if m:
                mv.append((int(m.group(1)),
                           float(m.group(2)) if m.group(2) else None,
                           float(m.group(3)) if m.group(3) else None))
        feeds = [i for i, m in enumerate(mv) if m[0] == 1]
        if not feeds:
            probs.append("drilling section has no feed")
            continue
        # from the rapid that reaches the clearance plane to the last move at it
        start = next(i for i, m in enumerate(mv) if m[0] == 0 and m[2] == r_plane)
        on_center = [m for m in mv[start:] if m[0] != 4]
        leave = max(i for i, m in enumerate(on_center) if m[2] is not None
                    and abs(m[2] - r_plane) < 1e-9)
        if any(m[1] != 0.0 for m in on_center[:leave + 1]):
            probs.append("a drilling move inside the cycle is off center")
        # before it (tool change at park, X to the centreline): all at park Z,
        # in front of the clearance plane, ending on center
        pre = [m for m in mv[:start] if m[0] != 4]
        if (not pre or pre[-1][1] != 0.0 or pre[0][2] < r_plane
                or any(m[2] != pre[0][2] for m in pre)):
            probs.append(f"approach not along the centreline from park Z: {pre}")
        deepest = r_plane
        for g, _x, z in mv:
            if g == 1:
                deepest = min(deepest, z)
            elif g == 0 and z is not None and z < r_plane - 1e-9 and z <= deepest:
                probs.append(f"rapid to Z{z} below the hole cut so far (Z{deepest})")
        if abs(deepest - (p["z_start"] - p["depth"])) > 1e-4:
            probs.append(f"hole bottom Z{deepest}, planned Z{p['z_start'] - p['depth']}")
        g4 = [i for i, m in enumerate(mv) if m[0] == 4]
        if bool(g4) != (p["dwell"] > 0):
            probs.append(f"dwell {p['dwell']} but {len(g4)} G4 lines")
        elif g4 and g4[0] != feeds[-1] + 1:
            probs.append("dwell is not right after the last feed")
    return probs


@needs_rs274
@pytest.mark.parametrize("case", sorted(CASES))
def test_drilling_multiblock_runs_to_the_end(case, tmp_path):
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
    """The operator sets the drill's face at Z-.2 on a bar faced at Z0: the
    rapid along the centreline to its clearance plane (Z-.1) runs into the bar.
    The whole-program rapid check must refuse the program."""
    code, status, errors = _generate([_profile(1, OD_SEGS), _drill(2, z_start=-0.2)],
                                     tmp_path)
    assert not code, "a program with a rapid into material was handed on"
    assert any("into material" in e for e in errors), "\n".join(errors) or status


def test_a_drilling_block_with_a_turning_tool_is_refused(tmp_path):
    raised = []
    code, status, _errors = _generate([_profile(1, OD_SEGS), _drill(2, tool=4)], tmp_path,
                                      raised)
    assert not code
    assert raised and "is not a drill" in str(raised[0]), (status, raised)


def test_a_park_z_behind_the_clearance_plane_is_refused(tmp_path):
    """Drill first, park (from the profile block) at Z.05: the move to the
    centreline at park Z would be behind the drill's clearance plane (Z.1)."""
    st = dict(_profile(2, OD_SEGS)["params"]["stock"], z_park=0.05)
    raised = []
    code, status, _errors = _generate([_drill(1, clearance=0.1),
                                       _profile(2, OD_SEGS, stock=st)], tmp_path, raised)
    assert not code
    assert raised and "below the drilling clearance plane" in str(raised[0]), (status, raised)
    assert isinstance(raised[0].__cause__, ValueError)      # raw error chained
