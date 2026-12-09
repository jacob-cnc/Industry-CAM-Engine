# F2 (issue #14): one-pass programs on the debug-campaign branch

**Branch** `kiro/f2-one-pass`, base `kiro/lathe-twin` (5601ea1 = `claude/debug-campaign`
b7a7a1c + the lathe-twin CI). **Author:** kiro. **Class:** motion-affecting.
**Software-verified only. NOT machine-tested.**

## What this branch does

1. Merges `claude/zero-finish-allowance` (68b1b3d, 28fb225; see
   `session-notes/2026-11-19-one-pass-program-zero-finish-allowance.md`) with
   `--no-ff`. The merge was textually clean. The campaign changes that touch the
   same files (A4f: `ZoneQueryAPI.boundary_at_x` raises on kernel failure;
   the post-planning validator taking `rough_tool` / `finish_tool`) do not
   interact with the one-pass code: the new `zone_is_empty` and
   `contains_any_region` still raise on a missing face, and the one-pass
   programs go through the campaign's `validate_all_moves` unchanged.
2. Fixes one defect found while re-checking the merge against the campaign:
   **a one-pass program loaded a tool that never cut** (`outputs/gcode_writer.py`).
   - allowance = the whole removal (finish-only): the program loaded the
     roughing tool, ran its tool check, then stopped (M5/M0) for a change to the
     finish tool. The operator had to mount a tool only to take it off again.
   - allowance 0 (rough-only) with a separate finish tool: after the contour
     pass it stopped for a change to the finish tool and then ended.
   Rule now: the program starts on the first tool that cuts, and changes tools
   only to a tool that cuts. Programs with an allowance > 0 are unchanged.
3. Tests (`tests/integration/test_one_pass_program.py`, 14 new cases):
   invariants for the .193 -> .194 bore, a .5 -> .6 bore and a 1.0 -> .9 OD,
   both forms (allowance 0 and allowance = removal), with separate roughing and
   finish tools: exactly one pass on the finished profile, of the form's pass
   type and feed, every move of it on the finished diameter, full depth,
   nothing beyond the profile, exactly one tool loaded (the one that cuts).
   rs274 cases (skip without LinuxCNC, run in lathe-twin CI): the program runs
   to PROGRAM_END, LinuxCNC selects only the cutting tool, the single-block
   rapid check finds no rapid into material, the cut-region check finds no
   gouge and nothing left to remove. One case generates the .194 bore
   (allowance .001, fixture T1) through the Program tab, so the whole-program
   rapid check and the cut-region check run exactly as Generate runs them.

## Motion compared with before

- **Allowance > 0: unchanged** (Verified). 144 cases (OD stepped profile with
  a chamfer and arc, ID stepped bore; staircase and offset-contour; allowance
  .002 / .010 / .030; one tool and two tools; 1 or 2 finish passes or a spring
  pass; Z start .05 and 0) generated on `kiro/lathe-twin` and on this branch
  and compared on emitted G-code with comments stripped: 0 differ.
- **Allowance 0:** used to cut the profile two or three times, or be blocked
  by a gouge flag on an OD; now roughing + one contour pass at roughing feed,
  roughing tool only (the 2026-11-19 change, plus the tool-change fix).
- **Allowance = the whole removal:** used to crash; now one finish pass at the
  finish feed with the finish tool only.

The .194 bore, finish-only form, as posted (T5 finish tool, .004 nose):

```
N50 T5 M6 / G43 / tool check
N100 G00 X0.1740 Z0.0500     inside the .193 pilot, in front of the face
N110 G01 X0.1940 Z0.0500 F0.0030
N120 G41
N130 G01 X0.1940 Z0.0000     comp entry, in air
N140 G01 X0.1940 Z-0.4000    the one cut
N150 G40
N160 G00 X0.1830 Z0.0010     retract inside the bore
then park: X0.1430, Z3.0, X3.0; M5; M2
```

## Findings left open (not changed here)

- **ID offset-contour roughing plans no passes at all** (Observed, pre-existing,
  allowance > 0 too). A .5 -> .6 bore with offset-contour and allowance .010
  posts no roughing; the cleanup pass takes .045 on the radius in one cut
  against a .010 radial DOC. With allowance 0 the contour pass takes the whole
  .050. Staircase is not affected. The campaign's D1 ("offset-contour roughing
  fails closed") does not catch it because the planner returns an empty list
  rather than failing. Needs its own issue.
- The finish-only warning says "finish feed and speed". The S word is always
  the roughing RPM in this writer; the spindle is manual, so the operator sets
  speed anyway.
- In a finish-only program the comment on N70 still reads "roughing is
  uncompensated" and two optional stops (M1) follow each other. Cosmetic.

## Verification

- Windows twin, whole suite: 19 failed / 19 expected on this twin / 0 new
  (1523 passed, 144 skipped). The 7 rs274 cases skip there.
- Architecture check: 15 errors (baseline 15).
- lathe-twin CI (Debian 12, LinuxCNC 2.9.6 rs274): see the PR.
- Ruff was not available in this worktree; not run.

## Rollback

Revert the PR's merge into `kiro/lathe-twin`. No HAL, INI, tool table or
offset changes.
