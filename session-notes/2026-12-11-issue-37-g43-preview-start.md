# Issue #37: preview and cycle time start after G43 where LinuxCNC does (2026-12-11)

Branch `kiro/g43-preview-start`, from `kiro/audit-insert-material` @ `305d90b`
(PR #40). Author: kiro. Classification: **software-only**. Only the preview
path and the cycle-time estimate change. G-code, refusals and the gouge /
rapid check do not. Software-verified only; the Gate has not run it.

## Why

LinuxCNC 2.9.6 `convert_tool_length_offset` (interp_convert.cc) emits
`USE_TOOL_LENGTH_OFFSET(new)` at every G43 / G49 and then moves the
controlled point by (old - new) while the slides stay still. PR #34 applied
this in the gouge / rapid replay (`cut_regions.parse_canon`). The preview
(`validation/sim_path.py`, drawn by `gui/components/sim_viewer.py` on the
Program and Run tabs) and the cycle time (`validation/cycle_time.py`) still
started the first move after a tool change from the old point (PR #34
review NOTE).

## What was done

- `cut_regions.apply_tool_length_offset(pos, old, args, scale=1.0)` holds
  the rule. `parse_canon` now calls it, with the same arithmetic as before.
- `sim_path.parse_sim_canon` calls it with its unit scale. LinuxCNC's
  offset stays in force across T M6 (`active`). `SimSegment.tool_offset`
  (the "G43 applied since the change" field the tool graphic checks) still
  resets at CHANGE_TOOL, as before.
- `cycle_time.estimate` calls it, so the first rapid after G43 is timed
  from the shifted point.
- With zero offsets, (old - new) is 0 and every position is bit-for-bit
  what it was.

Offline, the preview and estimate read the repo `tool.tbl`. Its T1 has
X+0.0005, so the first move after T1's G43 now starts 0.0005 in (radius)
lower, as LinuxCNC runs it. Every other tool in the repo table is at zero.

## Verification

- Twin (Windows, no rs274): G-code is byte-identical against 305d90b, with
  only the Engine / Generation-time header lines dropped. Settings grid
  810/810, groove grid 72/72, facing grid 432/432 (230 posted, 202 refused
  on both), saved programs 21/21 (17 posted, 4 refused on both), thread /
  multi-block 3/3 (2 posted, 1 refused on both for lack of rs274). Harness:
  `audit-integ-scratch` scripts run by `g43-scratch/run_all.py`.
- `tests/unit/test_tool_offset_start.py`:
  - At offsets 0, +, - and for three tools with their own offsets plus
    G49, the replay, preview and cycle time put every move start in the
    same place. Each first move after G43 starts at the previous end
    + (old - new).
  - With zero offsets, preview and estimate equal the run with the offset
    lines ignored.
  - `needs_rs274` cases run a hand-written three-tool program with G49, and
    two posted two-tool programs (an OD turn and an ID bore, rough and finish
    tools, `tests/integration/test_tool_offset_start_programs.py`), through
    rs274. The tracked `reference/.../Engine Output` programs were tried
    first. Most are stale: cp1252 bytes, nested comments, a comp gouge that
    rs274 refuses. They were dropped.
- The full proof set went through rs274 on CI: scratch branch
  `kiro/g43-proof-scratch`, never merged (results in the PR).

No machine verification is claimed.
