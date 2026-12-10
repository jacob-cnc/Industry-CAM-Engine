# F21 (issue #31): allowance 0, the finish planner cuts the final contour

**Branch:** `kiro/f21-zero-allowance-finish`, base `kiro/f20-cleanup-first-point` (de2873f).
**Author:** kiro. **Class:** motion-affecting. **Software-verified only; NOT machine-tested.**

## Owner ruling (2026-12-09)

With a finish allowance of 0, roughing runs if it is needed. The finish planner then cuts the final contour with the roughing tool at the roughing feed and RPM, and no finish feed or speed is entered. When one pass removes everything, that finish pass is the whole cut. Allowance > 0 and allowance = the whole removal stay as they are.

## Feasibility (checked before building)

- **Selection.** `pipeline._execute` chooses stages from `_pass_schedule`, using the kernel's zone areas. Allowance 0 makes it `rough_only`. Until now that meant cleanup plus no finish pass.
- **FinishPlanner** already takes a tool and `FinishingParams` (passes, feed, spring). The writer always prints S from the roughing RPM, and `FinishingParams` has no RPM field. So the roughing tool plus `FinishingParams(passes=1, feed=roughing feed, spring off)` gives the ruled program, with no new model or writer field.
- **Tools.** `finish_tool=None` means the writer, the comp planning, the validator and the Program tab's tool list all use the roughing tool. There is no tool change.
- **Passes and spring.** `FinishingParams.doc_from_allowance` already refuses more than one cutting pass at allowance 0 ("...the finish allowance is zero. Set an allowance, or use 1 pass."). A spring pass is ignored, and the note says so.
- **One-pass jobs.** When roughing DOC >= the removal, the staircase and offset-contour planners plan no roughing levels. A level that lands on the profile is dropped as a duplicate of the final contour (`_without_contour_duplicates`). So the finish pass is the whole cut with no extra code. There is no "roughing passes" field.
- **Dead code.** The cleanup's allowance-0 route is now unreachable, and `CleanupPlanner.plan` raises if it is asked for one. `_contour_start_missed` now runs on the allowance-0 finish pass. It stays as a safety net: the finish planner always leads to the first point.
- No design call was needed, and nothing outside planners/pipeline changed.

## The change

1. `pipeline/pipeline.py`:
   - At allowance 0, set `finish_tool = None` and `finishing_params = FinishingParams(1, 0, roughing feed, spring off)`.
   - Do not run the cleanup. Always run the finish planner.
   - Apply the start check to the finish pass.
   - The schedule's allowance-0 WARNING now names the roughing tool, feed and speed, and says the finish panel's tool, passes, spring pass, feed and speed are not used.
   - The pipeline raises loudly if the kernel schedule ever disagrees with `fin_allowance == 0`.
2. `planners/cleanup_planner.py`: raises if it is asked for a cleanup with an allowance <= 0.
3. `planners/finish_planner.py`: at allowance 0, the lead from an X start that is not at the first point runs at Z0 instead of Z0+.001. This matches the faced level Z0+fin with fin = 0, which is the level the cleanup used. At Z0+.001, an OD X start only a few tenths outside the first point (the PR #21 review case X .90099) gave a .0011 lead that comp cannot take before the corner at the wall. That program was refused, and it posts again. Allowance > 0 is unchanged.

## Motion compared with de2873f (Verified: emitted G-code, comments stripped)

- **Allowance > 0: all identical.** This covers:
  - the 360-case grid;
  - the 36 allowance > 0 cases of the 54-case first-point set;
  - the reference corpus (Bearing Sleeves, Corner Break Test, GUI Conv Test, Hemisphere Test, Test Cut, Test Program Tab, Test Run Program, X0 flat face, dome, X start 0 at X.4, facing-off).
- **Allowance = the whole removal: identical.** This covers the .194 bore and the .5->.6 / 1.0->.9 cases, with one and two tools and both strategies.
- **Allowance 0: 30 programs compared.**
  - **28 have the same motion.** These are the 18 first-point cases (straight / chamfer / arc × inside / at / outside × 2 strategies), excluding arc-at, plus the .193->.194 bore, .5->.6 and 1.0->.9 cases with one and two tools and both strategies. The only change in these is an `M1` optional stop ("before the finish pass - measure, adjust wear") before the final pass, and the N numbers after it. The pass is labelled FINISH PASS instead of CLEANUP PASS, the header says `Finish Feed: <roughing feed>`, and the warning text changed.
  - **2 newly post: arc start with X start exactly at it** (both strategies). These were refused on de2873f as a gouge, because the transition approached the arc's end. The finish planner leads to the first point.

## Open

- **Stock proud of Z0 with facing off** (item 3): this is unchanged from F20.
- The allowance-0 program now has an `M1` before the final pass, the same as every finish pass. It only stops when Optional Stop is on.

## Rollback

Revert the PR's merge into its base. There are no HAL, INI, tool table or offset changes.

## 2026-12-10: F20's chamfer entry ruling merged in

Merged `kiro/f20-cleanup-first-point` @ 66a5ac4 (owner ruling 2026-12-10,
details in `session-notes/2026-12-09-f20-cleanup-first-point.md`): an OD face
chamfer approached from an X start outside it is entered straight down from +Z
at the chamfer start's X, then along the chamfer. The rule is in
`planners/comp_contour.py`, which plans the allowance-0 finish pass too, so no
F21 code changed. Verified on the twin, 45 deg example at allowance 0 (stock
1.4, X start 1.4, T4 .016):

- before (65bda75): `G00 X1.0160 Z.042`, G42, `G01 X1.1000 Z0` (collinear);
- after: `G01 X1.1000 Z.05` (comp off), G42, `G01 X1.1000 Z0`, `X1.2000 Z-.05`.

`tests/integration/test_chamfer_drop_entry.py` reads the final contour pass
(the finish pass at allowance 0). Motion vs 65bda75 (emitted G-code, comments
stripped): the same 200 of 576 sampled programs change as on F20 (OD face
chamfer with X start outside it, and the allowance > 0 cleanup with X start
exactly at it); the other 376 and the 21 saved programs in the repo are
identical.

## 2026-12-10 (second ruling): sliver limit merged from F20 @ e8a33ab

The allowance-0 finish pass follows the same rules (planned in
`planners/comp_contour.py`): straight down onto an OD face chamfer whenever X
start >= the chamfer start X, including X start exactly at it; the collinear
entry plus a Generate note where the predicted face-edge sliver is .002 or
more (R .031 at 45.5-83 deg, e.g. 60 deg .0028). Details in the F20 note. The
merge's only conflict was the X-start-at-the-chamfer test, now F20's
`test_x_start_at_the_chamfer_start_comes_straight_down`, which reads the final
contour pass (the finish pass here at allowance 0).
