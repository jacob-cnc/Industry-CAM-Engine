# 2026-12-09 - F1: drilling cycles integrated onto the debug-campaign base (issue #13)

Author: kiro. Branch `kiro/f1-drilling`, base `kiro/lathe-twin`
(= `claude/debug-campaign` b7a7a1c + lathe-twin CI). Change class:
**motion-affecting**. Status: **software-verified only**; nothing here has run
on the lathe.

## What was done

- Merged the owner's `spec/drilling-cycles` (PR #3) and
  `feat/drilling-cycles-phase2b` (contains phase 1 and 2a; PRs #4-#6) with
  `--no-ff`, keeping the owner's commits. One conflict, `gui/program_tab.py`
  (the Generate loop and the save-block-data branch): resolved keeping every
  campaign fix.
- Drilling blocks now follow the campaign's multi-block rules (Phase 1 A1/A2,
  Phase 2 A4): one writer per Generate, no inner %/M2, unique N/O, program
  start or tool change decided by the loaded tool, approach and departure along
  the centreline via park Z, rapids in the whole-program rapid check.
- The rapid check sweeps a drill as a drill (point cone + body), not as a nose
  circle of radius D/2 about the tip.
- Fail closed: a drilling block with a non-drill tool, no parameters, a
  clearance plane at/below its face, or park Z behind its clearance plane stops
  Generate with the cause.
- Planner fix: the last peck reaches the planned bottom exactly (it stopped up
  to .0005 short when within TOLERANCE); re-entry rapids no longer rise above
  the clearance plane.

## Evidence labels

- **Verified (software):** Windows twin full suite, 0 new failures; lathe-twin
  CI (Debian 12, LinuxCNC 2.9.6 rs274) runs the four multi-block drilling
  programs to PROGRAM_END with the expected tool changes; see the PR.
- **Inferred:** a drill's swept region in the rapid check matches the drill
  (the outline is the screen graphic, geometry/tool_outline `drill`).
- **Assumed:** the drill is set up on center (X0 touch-off) and its length
  offset is right; the program checks D and Q of the loaded tool, not where it
  is mounted.

## Known limits

- A drilling block's feeds are not checked against any profile block's
  finished part (an ID profile's bore wall could be cut by an oversize drill).
  Rapids are checked.
- The drilling panel keeps its own Stock Dia / Stock Length (used by the
  planner's fit checks and the drill-only material model); with a profile
  block in the program the rapid check uses the profile's bar instead.
- Machine Z-travel limits for the hole depth are not checked (as before).
