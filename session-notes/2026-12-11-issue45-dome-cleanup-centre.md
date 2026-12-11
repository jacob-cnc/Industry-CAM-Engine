# Issue #45: dome cleanup reaches the centreline; LinuxCNC arc check on cleanup and finish

**Branch** `kiro/dome-cleanup-centre`, base `kiro/audit-insert-material` (PR #40 @ 305d90b).
**Author:** kiro. **Class:** motion-affecting. **Software-verified only. NOT machine-tested.**

## The defect (Verified)

A dome's offset contour starts at X0, Z0 + allowance/2 (the offset arc is
tangent to the face level at the centreline). The cleanup pass starts at X start
+ allowance. F20's inward face leg (issue #24) excluded contours that start at
X0 (`offset_x_dia > TOLERANCE`), on the assumption that comp's centre entry
handles them, but the centre entry only fires when the pass start is at X0. So
the first cleanup move was the dome arc with I0 K-R' measured from X0 while the
tool stood at X start + allowance. LinuxCNC refuses it when |r1 - r2| > .00283
and 0.1 % (36 of the 60 dome grid cases); below that (X start 0, allowance
.004 / .005, e.g. `Hemisphere Test (T4 derived)`) it runs the arc as a slight
spiral. The in-engine arc check skipped cleanup and finish arcs.

## The change

1. `planners/cleanup_planner.py`: the inward face leg now also runs when the
   contour starts at X0 and its first edge leaves the face level at once (a
   dome). Comp already treats that leg as air (F20's inward face-lead rule), so
   the plan starts at X0 and the existing centre entry brings the nose across
   the centreline (nose R + .002), exactly as on the finish pass. A contour that
   starts at X0 ALONG the face (an X0 face line) is left alone: its first line
   cuts outward from X start and is connected. Dropping the exclusion entirely
   (the issue's one-line proposal) also moved the cleanup entry of 7 X0-face
   saved programs (Corner Break Test, GUI Conv Test, Quadrant Arcs Basic x2,
   Test Cut (T4), Test Program Tab (T4), Test Run Program) by .005-.009 on the
   diameter; they were not broken, so they are kept unchanged.
2. `validation/pre_output_validator.py`: `validate_contour_arcs` applies
   LinuxCNC 2.9.6's `arc_data_ijk` rule (refuse if |r1 - r2| > .283, or > .00283
   and > 0.1 % of the radius) to every cleanup / finish arc, measured from the
   planned comp start the writer emits the contour from (`comp_contour.start`)
   and then from each move's end. `pipeline.execute` runs it at step 11 with the
   existing roughing arc check. With change 1 reverted it refused, in the
   engine, every dome test case LinuxCNC would refuse, and `contour_breaks`
   failed the two it accepts (X start 0, allowance .002: error .001).
3. Tests (`tests/integration/test_cleanup_first_point.py`): a dome shape at X
   start 0 / .6 / stock, allowances 0 / .002 / .010, both strategies;
   `contour_breaks`, an exact (1e-6) end-to-end connectivity check of every
   cleanup / finish pass, in the planner's moves and the comp plan, also added to
   the 54 existing first-point cases; under rs274 (CI only) the dome cases'
   cut regions and the 60 dome cases of the settings grid run to the end.

## Comparison vs 305d90b (Verified, Windows twin, no rs274)

Harness: `audit-integ-scratch` grid / groove / facing / regen scripts; outputs
in `C:\Users\jhonick\workspace\dome-fix-scratch\out\{base,new}`.

| Set | Identical | Changed |
|---|---|---|
| Settings grid (810) | 762 | 48: every od_dome case with allowance > 0 |
| Groove grid (72) | 72 | 0 |
| Facing grid (432) | 432 (230 posted, 202 refused) | 0 |
| Saved programs (21) | 20 (16 posted, 4 without G-code) | 1: Hemisphere Test (T4 derived) |
| Thread / multi-block (3) | 3 | 0 |

Every change has the same form: the cleanup's entry moves from X start +
allowance to X-.0360 (nose R .016 + .002 past the centre), plus one line
`G01 X0.0000 Z<allow/2>  ; Comp entry: onto face start`; the arc line itself is
unchanged. Hemisphere Test: its two arc pieces now merge into one
(`G03 X0.5031 Z-0.2720 I0.0000 K-0.2525` from X0 Z.0025).

Every G2/G3 in all 1338 outputs, measured as LinuxCNC does: refused 0 files
(base 36), |r1 - r2| > .0002 in 0 files (base 49: 48 dome + Hemisphere); worst
.000072 (4-place rounding). No program changed status or validation messages,
so the new pre-output check refuses nothing else.

## PR #46 review round 1

- **Blocker, fixed:** the arc check used the rounded .00283 and no zero-radius
  test, so writer-rounded arcs LinuxCNC refuses passed it (`G03 X0.1989
  Z-0.0078 I0 K-1.0` from X0 Z0: error .0028284288 vs LinuxCNC's
  .0028284271; `G02 X0 Z-0.0001 I0 K-0.0001`: r2 = 0).
  `models/constants.py` now holds the source expressions
  (`2 * .001 * sqrt(2)` in, `2 * .01 * sqrt(2)` mm, interp_internal.hh:74/82)
  and `SPIRAL_RELATIVE_TOLERANCE`. `linuxcnc_arc_refusal` mirrors
  `arc_data_ijk` (interp_arc.cc:256-311): zero radius (r < .00005 in / .00127
  mm), then both spiral branches, on the words the writer prints (4 dp in, 3 dp
  mm; X halved, I as written), in the program's unit. Generate doesn't know the
  output unit, so cleanup / finish arcs and (newly) roughing arcs are checked in
  both; a G21 program's tolerance is tighter (.0011 in). The roughing check keeps
  its own stricter |r1 - r2| > tol test. `tests/unit/test_linuxcnc_arc_rule.py`:
  the two probes, and arcs just inside / outside each limit (abs, rel, 100 x
  abs, zero radius) in inch and metric, both arc directions; under rs274 (CI)
  the same verdicts without comp and with G41 / G42.
- **Should, fixed:** "leaves the face" used the general .0005, so a shallow
  tangent arc at X0 (R.5 to X.04 Z-.0004) whose cleanup edge drops only
  .0004435 got no inward leg (and was then refused). Now any first ARC counts,
  and a first line counts when it ends more than .00005 (half the writer's
  .0001) below the face. Test added. The 7 X0-face saved programs stay unchanged.
- **Note (follow-up, no change):** with PR #41's whole-bar stock model the
  centre entry can cross raw face material left by no facing or a partial face
  band, as the base finish pass already does. #41's collision replay is the
  gate for those cases.

Round 1 proof vs 305d90b: same result as above (48 dome grid cases + Hemisphere
Test (T4 derived) change; every other output identical, and identical to the
previous head 0e1b284).

## Not done / risks

- rs274 runs only in CI (lathe-twin workflow); results are in the PR.
- The new cleanup approach traverses at the contour clearance Z to X-.016 and
  feeds to X-.036, the same approach the finish pass already uses on these
  programs. Assumed air in front of Z0 (owner 2026-12-10: Z touched off on the
  faced end). Air-cut one dome program at the Gate.
- `run_rs274` still reports only the echoed block, not LinuxCNC's reason
  (optional item in #45, not done).
