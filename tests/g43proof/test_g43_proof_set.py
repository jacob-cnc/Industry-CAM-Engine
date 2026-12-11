"""ONE-OFF PROOF for PR #37 (scratch branch kiro/g43-proof-scratch, never merged).

Every program of the proof set (settings grid 810, groove grid 72, facing
grid 432, 21 saved programs, 3 thread / multi-block programs; the posted ones,
from programs.zip) goes through LinuxCNC's rs274 with three tool tables built
from tests/fixtures/tool.tbl (D, I, J, Q kept):

  zero  every offset 0          new == base (305d90b) for preview, cycle time
                                and the rapid replay, exactly
  repo  the fixture table as is new replay == base replay; preview / estimate
                                changes counted (T1 has X+.0005)
  live  T<n> at (.01n, -.02n)   replay, preview and cycle time start every
                                move at the same point; new replay == base

The summary goes to $GITHUB_STEP_SUMMARY and to the junit properties."""
import io
import json
import math
import os
import re
import sys
import zipfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import old_cut_regions  # noqa: E402
import old_cycle_time  # noqa: E402
import old_sim_path  # noqa: E402

import validation.cycle_time as ct  # noqa: E402
from hal.machine_config import REPO_INI  # noqa: E402
from tests.fixture_paths import TEST_TOOL_TABLE  # noqa: E402
from validation.cut_regions import parse_canon  # noqa: E402
from validation.sim_path import number_lines, parse_sim_canon  # noqa: E402

_ROW = re.compile(r"^T(\d+)\s+P\d+\s+X\S+\s+Z\S+\s+(.*)$")
_TOOL = re.compile(r"\bT(\d+)\b")


def _rows():
    rows = {}
    for ln in open(TEST_TOOL_TABLE, encoding="utf-8"):
        m = _ROW.match(ln.strip())
        if m:
            rows[int(m.group(1))] = m.group(2)
    return rows


ROWS = _rows()
RS274 = ct._canon                      # the real interpreter call (_est patches ct._canon)
FIXTURE = open(TEST_TOOL_TABLE, encoding="utf-8").read()


def _table(path, gcode, kind):
    if kind == "repo":
        extra = sorted({int(n) for n in _TOOL.findall(gcode)} - set(ROWS))
        text = FIXTURE + "".join(f"T{n} P{n} X+0.000000 Z+0.000000 D0.016000 I0.0 J0.0 Q2 ;\n" for n in extra)
    else:
        tools = sorted(set(ROWS) | {int(n) for n in _TOOL.findall(gcode)})
        text = ""
        for n in tools:
            x, z = (0.0, 0.0) if kind == "zero" else (0.01 * n, -0.02 * n)
            rest = ROWS.get(n, "D0.016000 I0.0 J0.0 Q2 ;")
            text += f"T{n} P{n} X{x:+.6f} Z{z:+.6f} {rest}\n"
    with open(path, "w") as fh:
        fh.write(text)
    return path


def _est(mod, monkeypatch, canon, gcode):
    monkeypatch.setattr(mod, "_canon", lambda *a: (canon, ""))
    return mod.estimate(gcode, REPO_INI, TEST_TOOL_TABLE)


def _replay_rapid_s(moves):
    lim = ct._limits(REPO_INI)
    s = 0.0
    for mv in moves:
        if not mv.rapid:
            continue
        (r0, z0), (r1, z1) = mv.pts[0], mv.pts[-1]
        dr, dz = r1 - r0, z1 - z0
        if math.hypot(dr, dz) > 1e-9:
            s += ct._trapezoid(math.hypot(dr, dz), ct._cap(dr, dz, lim.traj_v, lim.vx, lim.vz),
                               ct._cap(dr, dz, lim.traj_a, lim.ax, lim.az))
    return s


def _seg_key(segs):
    return [(s.kind, s.tool, s.tool_offset, s.line_idx, s.pts) for s in segs]


def _progs():
    with zipfile.ZipFile(os.path.join(HERE, "programs.zip")) as z:
        return [(n, z.read(n).decode("utf-8")) for n in sorted(z.namelist())]


@pytest.mark.needs_rs274
def test_g43_proof_set(tmp_path, monkeypatch, record_property):
    progs = _progs()
    stats = {"programs": len(progs), "rs274_complete": 0, "rs274_stopped_early": 0}
    fails = []
    changed_repo = []
    stopped = []
    for name, gcode in progs:
        program = ct.prepare(gcode)[0]
        numbered = number_lines(program)
        for kind in ("zero", "repo", "live"):
            tbl = _table(str(tmp_path / f"{kind}.tbl"), gcode, kind)
            canon, problem = RS274(numbered, REPO_INI, tbl)
            if kind == "zero":
                stats["rs274_complete" if not problem else "rs274_stopped_early"] += 1
                if problem:
                    stopped.append(f"{name}: {problem[:120]}")
            new_r, old_r = parse_canon(canon), old_cut_regions.parse_canon(canon)
            if [(m.section, m.tool, m.rapid, m.pts, m.block) for m in new_r] != \
                    [(m.section, m.tool, m.rapid, m.pts, m.block) for m in old_r]:
                fails.append(f"{name} {kind}: replay differs from base")
            new_s = parse_sim_canon(canon, program)
            old_s = old_sim_path.parse_sim_canon(canon, program)
            new_e = _est(ct, monkeypatch, canon, gcode)
            old_e = _est(old_cycle_time, monkeypatch, canon, gcode)
            if kind == "zero":
                if _seg_key(new_s) != _seg_key(old_s):
                    fails.append(f"{name} zero: preview differs from base")
                if new_e.__dict__ != old_e.__dict__:
                    fails.append(f"{name} zero: cycle time differs from base")
            else:
                # the preview converts G21 output to inches; the replay keeps program units
                units = re.findall(r"USE_LENGTH_UNITS\((\w+)\)", canon)   # rs274 starts in MM, then G20 / G21
                k = 1 / 25.4 if units and units[-1] == "CANON_UNITS_MM" else 1.0
                ends = [((m.pts[0][0] * k, m.pts[0][1] * k), (m.pts[-1][0] * k, m.pts[-1][1] * k))
                        for m in new_r]
                if len(ends) != len(new_s) or any(
                        math.dist(s.pts[0], a) > 1e-9 or math.dist(s.pts[-1], b) > 1e-9
                        for s, (a, b) in zip(new_s, ends)):
                    fails.append(f"{name} {kind}: preview starts differ from the replay")
                if k != 1.0:
                    stats["metric_checks"] = stats.get("metric_checks", 0) + 1
                if abs(new_e.rapid_s - _replay_rapid_s(new_r)) > 1e-9 * max(1.0, new_e.rapid_s):
                    fails.append(f"{name} {kind}: cycle-time rapids are not the replay's "
                                 f"({new_e.rapid_s} vs {_replay_rapid_s(new_r)})")
                if kind == "repo" and (_seg_key(new_s) != _seg_key(old_s)
                                       or new_e.total_s != old_e.total_s):
                    d = max((math.dist(a.pts[0], b.pts[0]) for a, b in zip(new_s, old_s)), default=0.0)
                    changed_repo.append((name, round(d, 6), round(new_e.total_s - old_e.total_s, 6)))
    stats["fails"] = len(fails)
    stats["repo_table_preview_or_estimate_changed"] = len(changed_repo)
    stats["repo_table_max_start_shift_in"] = max((c[1] for c in changed_repo), default=0.0)
    stats["repo_table_max_estimate_change_s"] = max((abs(c[2]) for c in changed_repo), default=0.0)
    report = json.dumps(stats) + "\n" + "\n".join(fails[:50]) + "\nstopped early: " + json.dumps(stopped[:40]) + "\nrepo-table changes (first 40): " + \
        json.dumps(changed_repo[:40])
    record_property("g43_proof", report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(f"**g43 proof:** `{json.dumps(stats)}`\n\n")
    print(report)
    assert not fails, report
