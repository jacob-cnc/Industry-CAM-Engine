"""Issue #37: after G43 / G49 the next move starts where LinuxCNC puts the
controlled point (interp_convert.cc convert_tool_length_offset: the slides stay,
the point moves by old - new offset). One helper,
cut_regions.apply_tool_length_offset, serves the three consumers: the gouge /
rapid replay (parse_canon), the preview (sim_path) and the cycle time."""
import math
import os
import re

import pytest

import validation.cycle_time as ct
from hal.machine_config import REPO_INI
from validation.cut_regions import apply_tool_length_offset, parse_canon
from validation.sim_path import number_lines, parse_sim_canon

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PARK = (1.5, 3.0)                       # r, z
RS274 = ct._canon                       # the interpreter call (_estimate patches ct._canon)


def _off(x, z):
    return f"USE_TOOL_LENGTH_OFFSET({x:.4f} 0.0000 {z:.4f}, 0.0000 0.0000 0.0000, 0.0000 0.0000 0.0000)"


def _tr(r, z, feed=False):
    return f"{'STRAIGHT_FEED' if feed else 'STRAIGHT_TRAVERSE'}({r:.4f}, 0.0000, {z:.4f}, 0.0000, 0.0000, 0.0000)"


def _canon_tools(offsets):
    """rs274's format: for each (tool, (x, z)) in offsets a T M6 G43, a rapid in,
    a feed, a rapid to park; then G49 and a rapid off park. The first offset comes
    before any move (no shift, as on the machine)."""
    calls = ["USE_LENGTH_UNITS(CANON_UNITS_INCHES)", "SET_FEED_MODE(0, 0)", "SET_FEED_RATE(5.0000)"]
    for k, (tool, (ox, oz)) in enumerate(offsets):
        calls += [f"SELECT_TOOL({tool})", f"CHANGE_TOOL({tool})", _off(ox, oz),
                  _tr(0.6 - 0.05 * k, 0.1), _tr(0.6 - 0.05 * k, -0.5, feed=True), _tr(*PARK)]
    calls += [_off(0.0, 0.0), _tr(1.6, 3.1), "PROGRAM_END()"]
    return "\n".join(f"{i + 1:5d} N{i + 2:05d} {c}" for i, c in enumerate(calls))


def _estimate(monkeypatch, canon, gcode="M2\n"):
    """The cycle-time estimate of this canonical output."""
    monkeypatch.setattr(ct, "_canon", lambda *a: (canon, ""))
    return ct.estimate(gcode, REPO_INI, os.path.join(REPO, "tool.tbl"))


def _times(moves, feed_ipm=5.0):
    """(rapid s, cutting s) of the replay's straight moves, timed as cycle_time
    does (cutting: units/min feed_ipm)."""
    lim = ct._limits(REPO_INI)
    rapid = cut = 0.0
    for mv in moves:
        (r0, z0), (r1, z1) = mv.pts[0], mv.pts[-1]
        dr, dz = r1 - r0, z1 - z0
        v = ct._cap(dr, dz, lim.traj_v, lim.vx, lim.vz)
        if mv.rapid:
            rapid += ct._trapezoid(math.hypot(dr, dz), v, ct._cap(dr, dz, lim.traj_a, lim.ax, lim.az))
        else:
            cut += math.hypot(dr, dz) / min(feed_ipm / 60.0, v)
    return rapid, cut


def _starts_agree(canon, program=""):
    """Every move starts at the same point in the replay and the preview, and
    the cycle time is the replay's moves timed: one start rule for all three."""
    replay = parse_canon(canon)
    sim = parse_sim_canon(canon, program)
    assert [s.pts[0] for s in sim] == [mv.pts[0] for mv in replay]
    assert [s.pts[-1] for s in sim] == [mv.pts[-1] for mv in replay]
    return replay, sim


def test_helper_shifts_by_old_minus_new_and_keeps_none():
    pos, new = apply_tool_length_offset((1.5, 3.0), (0.0, 0.0), "0.1500 0.0000 0.4000, 0 0 0, 0 0 0")
    assert pos == pytest.approx((1.35, 2.6)) and new == pytest.approx((0.15, 0.4))
    assert apply_tool_length_offset((1.35, 2.6), (0.15, 0.4), "0 0 0, 0 0 0, 0 0 0")[0] \
        == pytest.approx((1.5, 3.0))                             # G49 gives it back
    assert apply_tool_length_offset(None, (0.0, 0.0), "1 0 2, 0 0 0, 0 0 0") == (None, (1.0, 2.0))
    assert apply_tool_length_offset((1.0, 1.0), (0.0, 0.0), "25.4 0 0, 0 0 0, 0 0 0",
                                    1 / 25.4)[0] == pytest.approx((0.0, 1.0))


@pytest.mark.parametrize("ox,oz", [(0.0, 0.0), (0.15, 0.4), (-0.05, -0.3)])
def test_first_move_after_g43_starts_at_park_minus_the_offset_in_all_three(monkeypatch, ox, oz):
    """T4 at zero offset, then T1 with (ox, oz): the first rapid after the
    change starts at park - (ox, oz) in the replay, the preview and the cycle
    time; programmed endpoints never move."""
    canon = _canon_tools([(4, (0.0, 0.0)), (1, (ox, oz))])
    replay, sim = _starts_agree(canon)
    first = next(s for s in sim if s.tool == 1)
    assert first.pts[0] == pytest.approx((PARK[0] - ox, PARK[1] - oz))
    assert first.tool_offset == pytest.approx((ox, oz))
    zero = parse_sim_canon(_canon_tools([(4, (0.0, 0.0)), (1, (0.0, 0.0))]))
    assert [s.pts[-1] for s in sim] == [s.pts[-1] for s in zero]
    est = _estimate(monkeypatch, canon)
    assert (est.rapid_s, est.cutting_s) == pytest.approx(_times(replay), rel=1e-12)


def test_multi_tool_different_offsets_per_tool(monkeypatch):
    """Three tools, each with its own offset, then G49: every first move after
    an offset change starts at the previous end + (old - new)."""
    offs = [(4, (0.15, 0.4)), (1, (-0.05, 0.2)), (2, (0.1, -0.3))]
    canon = _canon_tools(offs)
    replay, sim = _starts_agree(canon)
    olds = [o for _, o in offs] + [(0.0, 0.0)]
    news = olds[1:]
    starts = [sim[i].pts[0] for i in range(1, len(sim)) if sim[i].tool_offset != sim[i - 1].tool_offset]
    assert len(starts) == 3
    for start, old, new in zip(starts, olds, news):
        assert start == pytest.approx((PARK[0] + old[0] - new[0], PARK[1] + old[1] - new[1]))
    assert sim[0].pts[0] == pytest.approx((0.6, 0.1))            # T4's offset came before any move
    est = _estimate(monkeypatch, canon)
    assert (est.rapid_s, est.cutting_s) == pytest.approx(_times(replay), rel=1e-12)
    flat = _estimate(monkeypatch, _canon_tools([(t, (0.0, 0.0)) for t, _ in offs]))
    assert est.rapid_s != pytest.approx(flat.rapid_s)            # the estimate sees the shift


def _strip_offsets(canon):
    """The offset calls made unknown to every parser (pre-#37 positions). The
    lines stay, so the cycle time still books their N word's time."""
    return canon.replace("USE_TOOL_LENGTH_OFFSET(", "IGNORED_TOOL_LENGTH_OFFSET(")


def _zero_offsets_change_nothing(monkeypatch, canon, program="", gcode="M2\n"):
    """With zero offsets the preview path and the cycle time are what they were
    before issue #37 (the offset lines ignored for positions): the plain
    endpoint chain, timed the same."""
    sim = parse_sim_canon(canon, program)
    before = parse_sim_canon(_strip_offsets(canon), program)
    assert [(s.kind, s.tool, s.line_idx, s.pts) for s in sim] \
        == [(s.kind, s.tool, s.line_idx, s.pts) for s in before]
    assert all(a.pts[-1] == b.pts[0] for a, b in zip(sim, sim[1:]))
    assert _estimate(monkeypatch, canon, gcode) == _estimate(monkeypatch, _strip_offsets(canon), gcode)


def test_zero_offsets_change_nothing_canned(monkeypatch):
    _zero_offsets_change_nothing(monkeypatch, _canon_tools([(4, (0.0, 0.0)), (1, (0.0, 0.0)),
                                                            (2, (0.0, 0.0))]))


# ----------------------------- LinuxCNC's own interpreter

_TOOL = re.compile(r"\bT(\d+)\b")


def _table(path, gcode, offset, rows=None):
    """A tool table with every tool the program names; offset(n) -> (x, z).
    rows: {tool: "D.. I.. J.. Q.. ;"} (default a Q2 CNMG-like tool)."""
    rows = rows or {}
    tools = sorted({int(n) for n in _TOOL.findall(gcode)} | set(rows))
    path.write_text("".join(f"T{n} P{n} X{offset(n)[0]:+.6f} Z{offset(n)[1]:+.6f} "
                            f"{rows.get(n, 'D0.031250 I95.0 J175.0 Q2 ;')}\n" for n in tools))
    return str(path)


def _rs274_canon(gcode, table):
    program = ct.prepare(gcode)[0]
    canon, problem = RS274(number_lines(program), REPO_INI, table)
    assert "PROGRAM_END" in canon, problem
    return canon, program


def live_offset(n):
    """Every tool its own offset: T<n> at (.01n, -.02n)."""
    return (0.01 * n, -0.02 * n)


def check_program(tmp_path, monkeypatch, gcode, rows=None):
    """A program through rs274. Zero offsets: preview and cycle time as before
    #37. Different offsets per tool: replay, preview and cycle time start every
    move at the same point, and each move whose offset changed starts at the
    previous end + (old - new). Returns the live-table preview segments."""
    canon, program = _rs274_canon(gcode, _table(tmp_path / "zero.tbl", gcode, lambda n: (0.0, 0.0), rows))
    _zero_offsets_change_nothing(monkeypatch, canon, program, gcode)
    canon, program = _rs274_canon(gcode, _table(tmp_path / "live.tbl", gcode, live_offset, rows))
    replay, sim = _starts_agree(canon, program)
    est = _estimate(monkeypatch, canon, gcode)
    assert est.rapid_s == pytest.approx(_times(replay)[0], rel=1e-9)
    changes = [i for i in range(1, len(sim)) if sim[i].tool_offset != sim[i - 1].tool_offset]
    for i in changes:
        old, new = sim[i - 1].tool_offset or (0.0, 0.0), sim[i].tool_offset or (0.0, 0.0)
        prev = sim[i - 1].pts[-1]
        assert sim[i].pts[0] == pytest.approx((prev[0] + old[0] - new[0], prev[1] + old[1] - new[1]))
    return sim, changes


_MULTI = ("%\nG18 G20 G7 G90 G49\nG0 X3.0 Z3.0\nT4 M6\nG43\nG0 X1.0 Z0.1\nG1 Z-0.5 F5\n"
          "G0 X3.0 Z3.0\nT1 M6\nG43\nG0 X0.8 Z0.1\nG1 Z-0.3 F5\nG0 X3.0 Z3.0\nT2 M6\nG43\n"
          "G0 X0.6 Z0.1\nG0 X3.0 Z3.0\nG49\nG0 X3.0 Z3.0\nM2\n%\n")


@pytest.mark.needs_rs274
def test_rs274_multi_tool_program_with_its_own_offset_per_tool(tmp_path, monkeypatch):
    """Three tools with different table offsets, then G49: rs274 prints each
    offset, and each first move after it starts at park + (old - new)."""
    sim, changes = check_program(tmp_path, monkeypatch, _MULTI)
    assert [sim[i].tool for i in changes] == [1, 2, 2]
    for i, old, new in zip(changes, [live_offset(4), live_offset(1), live_offset(2)],
                           [live_offset(1), live_offset(2), (0.0, 0.0)]):
        assert sim[i - 1].pts[-1] == pytest.approx(PARK)
        assert sim[i].tool_offset == pytest.approx(new)
        assert sim[i].pts[0] == pytest.approx((PARK[0] + old[0] - new[0], PARK[1] + old[1] - new[1]))
