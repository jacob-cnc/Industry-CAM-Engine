"""Multi-block programs, assembled exactly as the Program tab's Generate does
(debug campaign Phase 1: A1a-e, A2a-b, E2).

Each program is loaded into a real ProgramTab (Qt offscreen) with the frozen
fixture tool table, generated with pipeline.program.generate_program (what
Generate runs), and the combined
G-code is then:
  * checked structurally (one % pair, one M2 at the end, unique N and O words),
  * run through LinuxCNC's own interpreter (rs274) to the end,
  * checked for the tool changes LinuxCNC actually performs, and
  * checked for diagonal rapids through the stock outside the profile blocks
    (tool changes, thread/groove approaches and departures, program end).

Defects these reproduce on the 2026-12-08 milestone (lathe-milestone-2026-12-08):
  - a 2nd profile block's leading % ended the program (rest never ran);
  - both blocks' tool checks were labelled o9001 -> "duplicate O-word label";
  - N numbers restarted at N10 in every section;
  - block 1's program-end retract ran after later blocks, from the wrong place;
  - thread/groove/tool-change rapids ran straight at the work;
  - the profile block's tool number (default T1) decided the next tool change,
    not the tool actually loaded; the grooving panel's Tool field was ignored;
  - a program whose first block is a thread/groove had no preamble or M2.
"""

import copy
import os
import re
import shutil
import subprocess

import pytest
from PyQt5.QtWidgets import QApplication

from tests.fixture_paths import TEST_TOOL_TABLE, machine_file, RS274

_app = QApplication.instance() or QApplication([])

# --------------------------------------------------------------------------
# Block builders (the saved-program JSON format, version 2)
# --------------------------------------------------------------------------

STOCK = {"diameter": 1.0, "x_start": 0.0, "z_start": 0.05, "z_end": -1.0,
         "x_park": 3.0, "z_park": 3.0, "pilot_hole_dia": 0.0, "mode": "od"}


def _profile(block_id, segments, tool=4, block_tool=None, stock=None, mode="od",
             finish_tool=None):
    st = dict(STOCK if stock is None else stock)
    st["mode"] = mode
    return {
        "block_id": block_id,
        "block_type": "id_profile" if mode == "id" else "od_profile",
        "tool_number": tool if block_tool is None else block_tool,
        "label": f"{mode.upper()} profile {block_id}",
        "enabled": True, "visible": True,
        "params": {
            "stock": st,
            "roughing": {"tool_number": tool, "doc_dia": 0.04, "feed": 0.006,
                         "strategy": "staircase", "fin_allowance": 0.004,
                         "peck_enabled": False, "peck_length": None, "spindle_rpm": 1200.0},
            "finishing": {"tool_number": tool if finish_tool is None else finish_tool,
                          "passes": 1, "doc_dia": 0.002, "feed": 0.003,
                          "spindle_rpm": 1200.0, "spring_pass": False},
            "segments": segments,
        },
    }


OD_SEGS = [{"type": "line", "x": 0.9, "z": 0.0, "radius": 0},
           {"type": "line", "x": 0.9, "z": -0.6, "radius": 0},
           {"type": "line", "x": 1.0, "z": -0.6, "radius": 0},
           {"type": "line", "x": 1.0, "z": -1.0, "radius": 0}]
OD_SEGS_2 = [{"type": "line", "x": 0.8, "z": 0.0, "radius": 0},
             {"type": "line", "x": 0.8, "z": -0.3, "radius": 0},
             {"type": "line", "x": 1.0, "z": -0.3, "radius": 0},
             {"type": "line", "x": 1.0, "z": -1.0, "radius": 0}]
ID_STOCK = dict(STOCK, pilot_hole_dia=0.25)
ID_SEGS = [{"type": "line", "x": 0.4, "z": 0.0, "radius": 0},
           {"type": "line", "x": 0.4, "z": -0.5, "radius": 0},
           {"type": "line", "x": 0.25, "z": -0.5, "radius": 0}]


def _thread(block_id, tool=2, block_tool=None, major=0.9, end_z=-0.5, start_z=0.05):
    return {
        "block_id": block_id, "block_type": "threading_od",
        "tool_number": tool if block_tool is None else block_tool,
        "label": "Thread", "enabled": True, "visible": True,
        "params": {"thread_standard": "UN", "designation": "custom", "major_diameter": major,
                   "pitch": 0.05, "thread_depth": 0.02706, "start_z": start_z, "end_z": end_z,
                   "infeed_method": "modified_flank", "num_passes": 6, "spring_passes": 1,
                   "chamfer_threads": 1.0, "num_starts": 1, "spindle_rpm": 400.0,
                   "tool_number": tool, "is_internal": False, "fit": "mid",
                   "thread_class": "2A"},
    }


def _groove(block_id, tool=5, block_tool=None, internal=False, start_dia=0.9,
            z_start=-0.3, z_end=-0.4, depth=0.05):
    return {
        "block_id": block_id, "block_type": "grooving_id" if internal else "grooving_od",
        "tool_number": tool if block_tool is None else block_tool,
        "label": "Groove", "enabled": True, "visible": True,
        "params": {"groove_type": "single", "z_start": z_start, "z_end": z_end,
                   "groove_depth": depth, "start_diameter": start_dia,
                   "peck_enabled": False, "peck_depth": 0.03, "peck_retract": 0.01,
                   "feed": 0.002, "spindle_rpm": 600, "tool_number": tool,
                   "blade_width": 0.05},
    }


# --------------------------------------------------------------------------
# Generate through the real Program tab
# --------------------------------------------------------------------------

def _resolver():
    from tools.tool_card_data import tool_card_to_tool_def
    from tools.tool_table_io import load_tool_table
    cards = {c.tool_number: c for c in load_tool_table(TEST_TOOL_TABLE)}
    return lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None


def generate_result(blocks, resolver=None):
    """pipeline.program.generate_program on `blocks` (saved-program JSON)."""
    return generate_saved({"version": 2, "blocks": blocks}, resolver)


def generate_saved(data, resolver=None):
    """pipeline.program.generate_program on a saved program as the Program tab
    holds it: loaded through its fields (ProgramTab.program_inputs), with the
    frozen fixture tool table unless `resolver` is given."""
    from gui.program_tab import ProgramTab
    from pipeline.program import generate_program
    tab = ProgramTab()
    try:
        tab.set_tool_resolver(_resolver() if resolver is None else resolver)
        tab._load_program_data(copy.deepcopy(data))
        inputs = tab.program_inputs()
    finally:
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    return generate_program(**inputs)


def generate(blocks):
    result = generate_result(blocks)
    assert result.ready, (f"Generate produced no program: {result.refusal or result.exception}\n"
                          + "\n".join(result.errors))
    return result.gcode


def rs274(code, tmp_path):
    for name in ("industry-cam.ini", "tool.tbl", "industry-cam.var"):
        src = machine_file(name)
        if os.path.exists(src):
            shutil.copy(src, tmp_path / name)
    if not (tmp_path / "industry-cam.var").exists():
        (tmp_path / "industry-cam.var").write_text("5220\t1.000000\n")
    (tmp_path / "p.ngc").write_text(code)
    run = subprocess.run([RS274, "-i", "industry-cam.ini", "-t", "tool.tbl", "-v",
                          "industry-cam.var", "p.ngc", "canon.txt"],
                         cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, timeout=120)
    canon = (tmp_path / "canon.txt").read_text() if (tmp_path / "canon.txt").exists() else ""
    return run, canon


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def structure_problems(code):
    lines = code.splitlines()
    body = [l.strip() for l in lines if l.strip()]
    probs = []
    pct = [i for i, l in enumerate(body) if l == "%"]
    if pct != [0, len(body) - 1]:
        probs.append(f"% must open and close the file only; found at {pct} of {len(body)}")
    m2 = [i for i, l in enumerate(body) if re.search(r"\bM0?2\b", l.split(";")[0])]
    if len(m2) != 1 or m2[0] < len(body) - 3:
        probs.append(f"exactly one M2, at the end; found at {m2}")
    ns = re.findall(r"^N(\d+)\b", code, flags=re.M)
    dup = sorted({n for n in ns if ns.count(n) > 1}, key=int)
    if dup:
        probs.append(f"duplicate N numbers: {dup[:10]}")
    os_ = re.findall(r"^(o\d+) if\b", code, flags=re.M)
    dup_o = sorted({o for o in os_ if os_.count(o) > 1})
    if dup_o:
        probs.append(f"duplicate O-word labels: {dup_o}")
    return probs


def tool_changes(canon):
    return [int(t) for t in re.findall(r"CHANGE_TOOL\((\d+)\)", canon)]


def _sections(code):
    """[(kind, lines)] split at '; === BLOCK n: ... [type] ===' markers.
    Text before the first marker is 'preamble'."""
    out, kind, cur = [], "preamble", []
    for line in code.splitlines():
        m = re.match(r";\s*=== BLOCK \d+: .*\[(\w+)\] ===", line)
        if m:
            out.append((kind, cur))
            kind, cur = m.group(1), []
        else:
            cur.append(line)
    out.append((kind, cur))
    return out


def stray_rapids(code, stock_dia, pilot_dia, face_z=0.0):
    """Diagonal G00 moves outside profile blocks that pass through the raw stock.

    Profile blocks are validated by the pipeline; everything else (tool changes,
    thread/groove approach and departure, program end) must reach the work
    along a clear line: in front of the face, outside the stock OD, or inside
    the pilot hole. Purely radial or axial rapids are the operation's own
    (plunge clearance, peck retract, thread drive line) and not judged here."""
    bad, x, z = [], None, None
    for kind, lines in _sections(code):
        for line in lines:
            m = re.match(r"N\d+\s+G0?0\s+X(-?[\d.]+)\s+Z(-?[\d.]+)", line)
            m1 = re.match(r"N\d+\s+G0?[123]\s+X(-?[\d.]+)\s+Z(-?[\d.]+)", line)
            if m1 and not m:
                x, z = float(m1.group(1)), float(m1.group(2))
                continue
            if not m:
                continue
            nx, nz = float(m.group(1)), float(m.group(2))
            if x is not None and kind not in ("od_profile", "id_profile"):
                diagonal = abs(nx - x) > 1e-4 and abs(nz - z) > 1e-4
                in_front = min(z, nz) >= face_z - 1e-6
                outside = min(x, nx) >= stock_dia - 1e-6
                inside_pilot = pilot_dia > 0 and max(x, nx) <= pilot_dia + 1e-6
                if diagonal and not (in_front or outside or inside_pilot):
                    bad.append(f"[{kind}] X{x:.4f} Z{z:.4f} -> {line.strip()}")
            x, z = nx, nz
    return bad


def _check_all(code, tmp_path, expect_tools, stock_dia=1.0, pilot_dia=0.0):
    probs = structure_problems(code)
    probs += [f"stray rapid: {r}" for r in stray_rapids(code, stock_dia, pilot_dia)]
    assert RS274, "_check_all runs the program in rs274: mark the test @pytest.mark.needs_rs274"
    run, canon = rs274(code, tmp_path)
    if "PROGRAM_END" not in canon:
        tail = (run.stdout + run.stderr).strip().splitlines()[-2:]
        probs.append(f"rs274 did not reach the program end: {tail}")
    if tool_changes(canon) != expect_tools:
        probs.append(f"LinuxCNC tool changes {tool_changes(canon)}, expected {expect_tools}")
    assert not probs, "\n".join(probs) + "\n\n--- program ---\n" + code


# --------------------------------------------------------------------------
# Tests (every one generates through the Program tab, which fails closed
# without rs274, and runs the program in rs274)
# --------------------------------------------------------------------------

pytestmark = pytest.mark.needs_rs274


def test_two_profile_blocks_run_to_the_end(tmp_path):
    """A1a/A1d: the 2nd profile's % no longer ends the program; unique N/O."""
    code = generate([_profile(1, OD_SEGS), _profile(2, OD_SEGS_2)])
    _check_all(code, tmp_path, expect_tools=[4])


def test_od_profile_then_bore_with_tool_change(tmp_path):
    """Two tools: T4 OD turn, then T1 bore - one mandatory tool change, runs to M2."""
    code = generate([_profile(1, OD_SEGS, stock=ID_STOCK),
                     _profile(2, ID_SEGS, tool=1, stock=ID_STOCK, mode="id")])
    _check_all(code, tmp_path, expect_tools=[4, 1], pilot_dia=0.25)


def test_bore_then_id_groove_leaves_through_the_bore(tmp_path):
    """A1b/A1c: ID groove after a bore: approach and the program-end retract
    stay inside the bore (old: diagonal rapid out through the bore wall).
    The groove uses the fixture's ID grooving blade (T6, Grooving Internal Q3,
    .050): a groove block needs a grooving tool (F18 review)."""
    code = generate([_profile(1, ID_SEGS, tool=1, stock=ID_STOCK, mode="id"),
                     _groove(2, tool=6, internal=True, start_dia=0.4,
                             z_start=-0.3, z_end=-0.35, depth=0.04)])
    _check_all(code, tmp_path, expect_tools=[1, 6], pilot_dia=0.25)


def test_od_groove_and_thread_after_profile(tmp_path):
    """Profile T4, groove T5, thread T2: three tool changes, every approach
    along a clear line, runs to the end."""
    code = generate([_profile(1, OD_SEGS), _groove(2, tool=5, start_dia=0.9),
                     _thread(3, tool=2)])
    _check_all(code, tmp_path, expect_tools=[4, 5, 2])


def test_thread_block_first(tmp_path):
    """A1e: a program that starts with a thread gets the preamble and its tool.
    Threaded at the bar's own diameter, starting clear of the unfaced bar end
    (threading .9 into unturned 1.0 stock is refused by the rapid check)."""
    code = generate([_thread(1, tool=2, major=1.0, start_z=0.15), _profile(2, OD_SEGS)])
    _check_all(code, tmp_path, expect_tools=[2, 4])


def test_thread_only_program(tmp_path):
    """A1e: thread-only program: preamble, tool, M2 and both %."""
    code = generate([_thread(1, tool=2)])
    _check_all(code, tmp_path, expect_tools=[2])


def test_tool_change_follows_the_loaded_tool_not_the_block_number(tmp_path):
    """A2a: the profile block's own tool number says T2 (stale default) but it
    roughs and finishes with T4, so the T2 thread after it still needs a change."""
    code = generate([_profile(1, OD_SEGS, tool=4, block_tool=2), _thread(2, tool=2)])
    _check_all(code, tmp_path, expect_tools=[4, 2])


def test_grooving_panel_tool_is_the_one_loaded(tmp_path):
    """A2b: the grooving panel says T5; the block's stale number (4) must not win."""
    code = generate([_profile(1, OD_SEGS), _groove(2, tool=5, block_tool=4, start_dia=0.9)])
    _check_all(code, tmp_path, expect_tools=[4, 5])
