"""F6 (#16) through the Program tab's Generate: an ID groove or ID thread
below its block's Pilot Depth is refused before the block is planned or
written; at the pilot depth, or with Pilot Depth blank (through, and every
program saved before F6), it generates as before and runs to the end in
LinuxCNC's interpreter (rs274; those tests skip without it and run in CI).

A 1-8 UNC thread and a groove below it, both in a blind .875 tap-drill
pilot. Each block carries its own Pilot Depth.
"""
import copy
import math

import pytest

import tests.integration.test_multiblock_program as mb
from tests.integration.test_id_grooving_tool import (GROOVE_T, _blade_z_spans, _groove_card,
                                                     _plunges, _with_groove_tool)
from tests.unit.test_id_block_tool_side import _generate_expecting_refusal
from tools.tool_card_data import ToolCardData

needs_rs274 = pytest.mark.needs_rs274      # the one rs274 marker (tests/conftest.py, audit 2.2)

# T5 / T6 are the fixture table's grooving tools (F18); the test's own rows
# go after them. GROOVE_T (T7) is test_id_grooving_tool's blade.
THREAD_T = 8
BLADE = 0.05                      # this test's tool-table blade width
PILOT = 0.875                     # 1-8 UNC tap drill; the groove is cut in it too
THREAD_IC = 0.25                  # 60 deg laydown insert, 1/4" IC (tool card IC field)
# Q8 points the 60 deg corner at the bore wall, so the insert's side runs half
# a triangle side toward the chuck: IC * sqrt(3) / 2 past the controlled tip.
THREAD_REACH = THREAD_IC * math.sqrt(3) / 2        # 0.21651
THREAD_END = -0.5
THREAD_REACH_Z = THREAD_END - THREAD_REACH        # Z-0.716506: below a Z-0.7165 pilot
THREAD_DEEPEST = math.floor(THREAD_REACH_Z * 1e4) / 1e4   # Z-0.7166, shallowest pilot that fits


def _thread_card(ic=THREAD_IC):
    return ToolCardData(tool_number=THREAD_T, tool_type="Threading Internal",
                        insert_code="60\u00b0 UN/Metric", orientation=8, description="",
                        nose_radius=0.0, front_angle=60.0, back_angle=120.0, x_offset=0.0,
                        z_offset=0.0, x_wear=0.0, z_wear=0.0, blade_width=0.0, ic=ic)


@pytest.fixture
def id_tools(monkeypatch, tmp_path):
    """Fixture table + an ID grooving blade (T7, Q4, .050) + an internal
    threading tool (T8, Q8, 1/4" IC)."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving Internal", 4, BLADE),
                      _thread_card())
    return monkeypatch


@pytest.fixture
def id_tools_no_ic(monkeypatch, tmp_path):
    """As id_tools, but T8's tool card gives no insert size."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving Internal", 4, BLADE),
                      _thread_card(ic=0.0))
    return monkeypatch


def _groove(pilot_depth=None, z_start=-0.6, z_end=-0.65, block_id=1):
    b = mb._groove(block_id, tool=GROOVE_T, internal=True, start_dia=PILOT,
                   z_start=z_start, z_end=z_end, depth=0.04)
    if pilot_depth is not None:
        b["params"]["pilot_depth"] = pilot_depth
    return b


def _thread(pilot_depth=None, end_z=THREAD_END, block_id=1):
    """As the threading panel saves an internal 1-8 UNC-2B."""
    params = {"thread_v": 2, "thread_type": "UNC", "designation": "1-8 UNC",
              "thread_class": "2B", "form": "60", "is_internal": True,
              "x_start": 1.0, "x_end": 1.0, "start_z": 0.1, "end_z": end_z,
              "pitch": 0.125, "pilot_dia": PILOT, "spindle_rpm": 100.0,
              "num_passes": 6, "spring_passes": 1, "num_starts": 1, "entry_angle": 29.5,
              "tool_number": THREAD_T, "pitch_unit": "TPI"}
    if pilot_depth is not None:
        params["pilot_depth"] = pilot_depth
    return {"block_id": block_id, "block_type": "threading_id", "tool_number": THREAD_T,
            "label": "Thread", "enabled": True, "visible": True, "params": params}


def _refused(monkeypatch, blocks):
    """Generate must stop with the error dialog before the thread is planned
    or the groove is written."""
    from outputs.gcode_writer import GCodeWriter
    from planners.threading_planner import ThreadingPlanner

    def _not_written(*a, **k):
        raise AssertionError("groove written before the pilot was checked")
    monkeypatch.setattr(GCodeWriter, "write_grooving_block", _not_written)
    return _generate_expecting_refusal(monkeypatch, blocks, (ThreadingPlanner, "plan_thread"))


# --- refused --------------------------------------------------------------------

def test_id_groove_below_its_pilot_is_refused_with_both_numbers(id_tools):
    msg = _refused(id_tools, [_groove(pilot_depth=-0.6499)])
    for part in ("'Groove'", "ID groove", "Z-0.6500 in", "Z-0.6499 in", "0.0001 in below",
                 "Pilot Depth"):
        assert part in msg, msg


def test_a_blade_wider_than_the_groove_is_refused_before_the_pilot_check(id_tools):
    """Groove .030 wide, blade .050: F18 refuses the groove itself (the blade
    would cut past both edges) before the pilot is judged."""
    msg = _refused(id_tools, [_groove(pilot_depth=-0.63, z_start=-0.6, z_end=-0.63)])
    assert "narrower than" in msg and "pilot" not in msg, msg


def test_id_thread_with_its_tip_at_the_pilot_is_refused_for_the_insert_behind_it(id_tools):
    """PR #29 review: Z end = Pilot Depth puts the tip on the pilot bottom,
    but the insert's side runs on toward the chuck into solid stock."""
    msg = _refused(id_tools, [_thread(pilot_depth=THREAD_END)])
    for part in ("'Thread'", "ID thread", f"Z{THREAD_REACH_Z:.5f} in", "Z-0.5000 in",
                 f"T{THREAD_T}'s insert reaches {THREAD_REACH:.4f} in toward the chuck"):
        assert part in msg, msg


def test_id_thread_whose_insert_ends_between_printed_digits_is_refused(id_tools):
    """The insert reaches Z-0.716506: a Z-0.7165 pilot is .000006 too shallow."""
    msg = _refused(id_tools, [_thread(pilot_depth=round(THREAD_DEEPEST + 0.0001, 4))])
    assert f"Z{THREAD_REACH_Z:.5f} in" in msg and "pilot hole at Z-0.7165 in" in msg, msg
    assert "laydown triangular threading insert" in msg


def test_off_grid_plunge_is_judged_at_the_z_the_writer_prints(monkeypatch, tmp_path):
    """Q8 (blade centreline), tool-table blade .0593, groove Z-0.6000..-0.6593:
    one plunge programmed at Z-0.62965, which the writer prints at 4
    decimals; the blade hangs .02965 below the PRINTED Z. A pilot one printed
    digit above that edge is refused with the edge to 5 places (PR #29
    re-review rule, on F18's Q point)."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving Internal", 8, 0.0593))
    code = _generate_unchecked(monkeypatch, [_groove(None, z_start=-0.6, z_end=-0.6593)])
    (printed_z,) = {z for _x, z in _plunges(code, "; === GROOVING (ID")}
    edge = printed_z - 0.0593 / 2                    # off the 4-decimal grid
    pilot = math.ceil(edge * 1e4) / 1e4
    assert _generate_unchecked(monkeypatch, [_groove(math.floor(edge * 1e4) / 1e4, -0.6,
                                                     -0.6593)])
    msg = _refused(monkeypatch, [_groove(pilot_depth=pilot, z_start=-0.6, z_end=-0.6593)])
    assert f"reaches Z{edge:.5f} in" in msg and f"Z{pilot:.4f} in" in msg, msg
    assert "Q8" in msg and "blade centreline" in msg


def test_id_thread_with_unknown_insert_size_is_judged_by_its_edge_angle_envelope(
        id_tools_no_ic):
    """Audit 1.2 (owner 2026-12-11): T8 with no size on its card is no longer
    refused for that alone. Its body is the edge-angle envelope across the
    thread's bore (validation/tool_body tier 2), which reaches further toward
    the chuck than the real 1/4" insert: a pilot the real insert clears
    (THREAD_DEEPEST) is refused, saying what the check assumed."""
    msg = _refused(id_tools_no_ic, [_thread(pilot_depth=THREAD_DEEPEST)])
    assert "ID thread" in msg and "below the bottom of its pilot hole" in msg, msg
    assert "filling its edge angles (I60 J120) all the way back, across the" in msg
    assert f"Enter its size on T{THREAD_T}'s Tools-tab card" in msg


@needs_rs274
def test_id_thread_with_unknown_insert_size_and_a_deep_pilot_generates(id_tools_no_ic, tmp_path):
    """Before audit 1.2 a Z-2.0 pilot was refused only for the missing IC; the
    envelope reaches about Z-1.1 here, so the block now generates."""
    code = mb.generate([_thread(-2.0)])
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[THREAD_T], pilot_dia=PILOT)


def test_id_groove_check_uses_the_tool_table_blade_not_the_saved_panel_width(
        monkeypatch, tmp_path):
    """Audit 1.1: the saved groove carries the old panel width .050; the tool
    table says .125. Q4, Z-0.6000..Z-0.7250: one plunge at Z-0.6000 whose
    blade reaches Z-0.7250 - refused against a Z-0.7000 pilot, and the
    refusal names the .125 blade the program would cut with."""
    _with_groove_tool(monkeypatch, tmp_path, _groove_card("Grooving Internal", 4, 0.125))
    msg = _refused(monkeypatch, [_groove(pilot_depth=-0.70, z_start=-0.6, z_end=-0.725)])
    assert "Z-0.7250 in, 0.0250 in below" in msg and "Z-0.7000 in" in msg, msg
    assert "The blade is 0.1250 in wide" in msg


# --- the check measures the blade the program cuts (from the emitted G-code) ----

def _generate_unchecked(monkeypatch, blocks):
    """G-code through the Program tab. Without rs274 only the after-Generate
    rs274 check is skipped (CI runs it); motion is read from the text."""
    from gui.program_tab import ProgramTab
    if not mb.RS274:
        monkeypatch.setattr(ProgramTab, "_show_cut_sections", lambda self: None)
    return mb.generate(blocks)


@pytest.mark.parametrize("q", [3, 4, 8])
@pytest.mark.parametrize("z_start,z_end", [(-0.60, -0.65), (-0.60, -0.70), (-0.60, -0.7372)])
def test_id_groove_pilot_check_uses_the_blade_interval_the_program_cuts(
        monkeypatch, tmp_path, q, z_start, z_end):
    """Audit 1.1, from the EMITTED program: the blade's Z span at every
    printed plunge Z (geometry/tool_outline, independent of the planner) gives
    the deepest point the blade reaches. A Pilot Depth equal to it (as
    printed) generates and gives the same program as blank; one printed digit
    shallower (.0001: the groove .0001 deeper than the pilot) is refused."""
    card = _groove_card("Grooving Internal", q, BLADE)
    _with_groove_tool(monkeypatch, tmp_path, card)
    code = _generate_unchecked(monkeypatch, [_groove(None, z_start, z_end)])
    zs = sorted({z for _x, z in _plunges(code, "; === GROOVING (ID")})
    deepest = min(lo for lo, _hi in _blade_z_spans(card, zs))
    assert deepest == pytest.approx(z_end, abs=1e-6)        # F18: chuck-side edge on Z end
    pilot = round(deepest, 4)

    def body(text):
        return [ln for ln in text.splitlines()
                if not ln.startswith(("; Generation time:", "; Engine:"))]
    equal = _generate_unchecked(monkeypatch, [_groove(pilot, z_start, z_end)])
    assert body(equal) == body(code)
    msg = _refused(monkeypatch, [_groove(round(pilot + 0.0001, 4), z_start, z_end)])
    assert f"Z{pilot:.4f} in, 0.0001 in below" in msg and f"Q{q}" in msg, msg


@pytest.mark.parametrize("bad", [0.25, "deep", True, float("nan")])
def test_a_hand_edited_pilot_depth_is_refused_on_load(bad):
    from gui.program_tab import ProgramTab
    tab = ProgramTab()
    try:
        with pytest.raises(ValueError, match="pilot_depth="):
            tab._load_program_data({"version": 2, "blocks": [_groove(pilot_depth=bad)]})
        od = mb._groove(1, tool=3, start_dia=0.9)
        od["params"]["pilot_depth"] = -0.5            # an OD groove has no pilot
        with pytest.raises(ValueError, match="Only an ID groove or ID thread"):
            tab._load_program_data({"version": 2, "blocks": [od]})
    finally:
        tab.close()
        tab.deleteLater()
        mb._app.processEvents()


# --- accepted -------------------------------------------------------------------

def test_a_saved_program_without_pilot_depth_loads_and_saves_back_unchanged():
    """Programs saved before F6 have no pilot_depth: selecting and saving each
    block keeps it that way (blank = through), so the file gains no key."""
    from gui.program_tab import ProgramTab
    blocks = [mb._profile(1, mb.ID_SEGS, tool=1, stock=mb.ID_STOCK, mode="id"),
              mb._groove(2, tool=1, internal=True, start_dia=0.4, z_start=-0.3,
                         z_end=-0.35, depth=0.04),
              _thread(block_id=3)]
    tab = ProgramTab()
    try:
        tab._load_program_data({"version": 2, "blocks": copy.deepcopy(blocks)})
        for b in blocks:
            tab._block_list.select_block(b["block_id"])
            tab._on_block_selected(b["block_id"])
        tab._save_active_block_data()
        saved = {b.block_id: b.params_data for b in tab._block_list.get_blocks()}
    finally:
        tab.close()
        tab.deleteLater()
        mb._app.processEvents()
    assert saved[2] == blocks[1]["params"]
    assert all("pilot_depth" not in p for p in saved.values()), saved


@needs_rs274
@pytest.mark.parametrize("pilot_depth", [-0.65, -0.7, None])
def test_id_groove_at_or_above_its_pilot_generates_and_runs(id_tools, tmp_path, pilot_depth):
    code = mb.generate([_groove(pilot_depth)])
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[GROOVE_T], pilot_dia=PILOT)


@needs_rs274
@pytest.mark.parametrize("pilot_depth", [THREAD_DEEPEST, None])
def test_id_thread_whose_insert_fits_its_pilot_generates_and_runs(id_tools, tmp_path,
                                                                  pilot_depth):
    code = mb.generate([_thread(pilot_depth)])
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[THREAD_T], pilot_dia=PILOT)


@needs_rs274
def test_id_thread_with_unknown_insert_size_and_blank_pilot_depth_still_generates(
        id_tools_no_ic, tmp_path):
    code = mb.generate([_thread(None)])
    run_dir = tmp_path / "rs274"
    run_dir.mkdir()
    mb._check_all(code, run_dir, expect_tools=[THREAD_T], pilot_dia=PILOT)


@needs_rs274
def test_an_accepted_pilot_depth_never_changes_the_program(id_tools):
    """The field only refuses: blank, equal or deeper, the G-code is the same
    line for line (apart from the engine / generation-time header)."""
    def body(code):
        return [ln for ln in code.splitlines()
                if not ln.startswith(("; Generation time:", "; Engine:"))]
    codes = [body(mb.generate([_groove(g), _thread(t, block_id=2)]))
             for g, t in ((None, None), (-0.65, THREAD_DEEPEST), (-2.0, -2.0))]
    assert codes[0] == codes[1] == codes[2]
