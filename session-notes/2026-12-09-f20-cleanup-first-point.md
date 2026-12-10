# F20 (issue #24): cleanup reaches the profile's first point when an OD X start is outside it

**Branch** `kiro/f20-cleanup-first-point`, base `gate/2026-12-09` (1412915).
**Author:** kiro. **Class:** motion-affecting. **Software-verified only. NOT machine-tested.**

## The defect

When an OD's X start (+fin) is outside the contour's face-level start (no
facing there), the cleanup pass ran from X start straight to the contour's
second point. A face chamfer was cut as a shallower bevel and the finish pass
removed the rest. With allowance 0 the pass was a cone, which PR #21 refused.

The F2 attempt emitted the inward face leg whenever X start + fin was outside
the offset contour start. That also fired for X0 faces and domes (X start 0,
contour start at the centre) and broke 7 rs274 cases. It changed only the
planner, so comp still cut the new leg as a wall.

## The change

1. `planners/cleanup_planner.py`: when the offset contour starts inside X
   start + fin and NOT at the centre, the cleanup feeds inward along the face
   level to the contour start. This covers the plain branch, the
   first-edge-below-face branch, and the face-chamfer `_face_level_extension`
   branch; the extension may now lie inside X start. The outward branch (X start
   inside the first point, X0 faces, domes) is unchanged.
2. `planners/comp_contour.py`: an OD lead moving inward, mostly radial, at or in
   front of Z0, is approach motion in air. This was already the rule when the
   face is at Z0 (`face_at_z0`); it now also applies when it is not. Comp then
   enters at the contour start the existing way: straight down the wall line,
   or collinear with a sloped first cut. It applies to the finish pass as well.
   CI run 48403599684 showed the finish pass had the same defect: its lead from
   X start was comp-cut as a wall, the chamfer top became an inside corner, and
   the nose stopped up to .039 short along the chamfer, leaving the allowance.
3. `pipeline._contour_start_missed` (PR #21) is kept as a safety net. It no
   longer fires for these programs, and it is tested directly on a pass with
   its leg removed.

## Is the leg air? (Observed / Inferred)

The leg runs at Z0+fin. Inside X start, the stock model used by the rapid
check (`validation/rapid_collision.material_at_start`, owner 2026-11-12: "the
Z0 datum is the true face of the stock") has no stock in front of Z0. Outside
X start, the face passes clear the band down to Z0+fin. So under the model of
record the leg is air, and the whole-program rapid check agrees in CI.

The cut-region display model (`validation/cut_regions.stock_polygon`) draws
the bar up to Z start across its full width when the face is not at Z0. Under
that model the new collinear entry over the face, inside X start, runs through
"stock". That region is in front of Z0 and is not judged. The X-start-at-the-
first-point programs already enter the same way.

If the operator really has unfaced stock proud of Z0 with facing off, both the
old and the new programs cut into it: roughing feeds in at Z0+fin, and the old
cleanup lead ran along the face. Now the entry also passes over the face
inside the first point. This is the open item-3 question ("stock in front of
Z0 with facing off"); it is not decided here.

## Motion compared with 1412915 (Verified, emitted G-code, comments stripped)

- **360-case grid** (OD stepped X start 0, OD straight X start 0 and at the
  stock, OD face chamfer at the stock, ID stepped bore; both strategies;
  allowance .002/.010/.030; 1 and 2 tools; 1/2 finish passes or spring; Z start
  .05 and 0):
  - **216 identical.** Every X start 0 case and every ID case.
  - **144 differ.** All of them have X start at the stock outside the first
    point: OD straight 72, OD face chamfer 72.
  - Changes are in the cleanup and finish comp approach and entry only.
  - Straight wall: the old lead (X1.41 Z.005 -> X1.21 Z0) is replaced by an
    entry straight down the wall from the clearance Z.
  - Face chamfer: the old bevel (X1.402 Z.001 -> X1.202 Z-.0496), or the lead
    cut as a wall, is replaced by a collinear entry onto the chamfer at its
    face-level start, e.g. X1.1041 Z.005 at allowance .010. The approach now
    runs over the face inside X start.
- **rs274 reference cases** that broke under the F2 attempt, all identical:
  Corner Break Test, GUI Conv Test, Hemisphere Test, Test Cut, Test Program
  Tab, Test Run Program, Bearing Sleeves, X0 flat face, dome from X0, X start
  0 at X.4.
- `test_facing_off_leaves_the_face_alone` (X start 1.4, first point X1.0)
  changed as intended and still passes in CI.

## Tests

- `tests/integration/test_cleanup_first_point.py`:
  - Inputs: straight, face-chamfer and arc starts x X start inside/at/outside
    the first point x allowance 0/.002/.010 x both strategies.
  - Invariant: the cleanup tip path passes through the contour start, and from
    there it is the faced case's contour. At allowance 0 that start is the
    profile's first point.
  - rs274 (CI): the program runs to the end, no rapid runs into material, there
    is no gouge, and nothing is left to remove.
  - 26 of these cases fail on 1412915.
- `tests/integration/test_one_pass_program.py`: the PR #21 refusal cases now
  post, and the safety net is tested as printed (.90099 and .90004 are refused
  on a pass with no leg, .90001 is not).

## Open (not changed)

- **Arc start, X start exactly at it, allowance 0.** The program is refused as
  a gouge, on 1412915 too. The cleanup's first move is the arc, and the
  transition planner approaches the arc's END ("first move's X"), so the
  validator sees the arc from the wrong start. This is a strict xfail in the
  new test.
- **Stock proud of Z0 with facing off** (item 3). See above.
- **Twin baseline is stale for the gate branch.** 23 Windows failures, the
  same 23 on 1412915.

## Rollback

Revert the PR's merge into `gate/2026-12-09`. No HAL, INI, tool table or
offset changes.

## 2026-12-10: owner ruling, chamfer entry straight down from +Z

**Ruling (Jacob, 2026-12-10).** Z is always touched off on the faced end, so
the face is at Z0 and nothing stands in front of Z0 inside X start. When X
start is the stock OD and the profile starts with a face chamfer, the approach
comes in at the X of the chamfer's face-side point, in front of the face, then
straight -Z onto the chamfer start, then along the chamfer, whether or not a
facing pass ran before. With comp on the programmed point is the contour point;
with comp off (tip programming) the nose offset applies. This replaces the
collinear entry for that case, for the cleanup and the finish pass.

**Change.** `planners/comp_contour.py`: when an OD inward lead from X start was
skipped as air and the first cut is a chamfer (outward, toward the chuck), the
collinear entry is not used. Comp enters straight down at the contour start X
from `z_clear = max(Z start, start Z + 2R + .010)`. With comp off and a nose
radius (a neutral tool), the tip X puts the nose's lowest X on the chamfer
start's X: `X + 2(R - nose_centre_offset_r)`, which is the chamfer X for every
OD corner (Q1/Q2/Q6). A chamfer the cleanup carries in two collinear pieces
(the face-level extension, then the offset edge) is cut as one line, so
LinuxCNC's inside-corner clip never runs a piece backwards.

**Scope chosen (Inferred, consistent rule).** It keys on "the lead in from X
start was skipped", so it covers X start at the stock and X start anywhere
outside the chamfer start (e.g. X1.3 on a 1.4 bar), and the cleanup of an X
start exactly at the chamfer start when there is an allowance (its offset start
X1.1041 lies inside X start + fin X1.110). X start exactly at the chamfer start
with allowance 0 (no lead) keeps its collinear entry, as on 1412915.

**45 deg example** (stock 1.4, X start 1.4, chamfer X1.1 Z0 -> X1.2 Z-.05,
T4 Q2 .016, allowance .010, Z start .05), Verified on the twin:

| pass | de2873f | this change |
|---|---|---|
| cleanup | `G00 X1.0201 Z.047`, G42, `G01 X1.1041 Z.005`, `X1.1071 Z.0035`, `X1.2100 Z-.0479` | `G01 X1.1041 Z.05` (comp off), G42, `G01 X1.1041 Z.005`, `X1.2100 Z-.0479` |
| finish | `G00 X1.0160 Z.042`, G42, `G01 X1.1000 Z0` | `G01 X1.1000 Z.05` (comp off), G42, `G01 X1.1000 Z0`, `X1.2000 Z-.05` |

**Corner check.** The -Z entry turning onto a chamfer at angle a from the Z axis
is an inside corner for G42. LinuxCNC clips the entry by R*tan(a/2) (its own
test, `interp_queue.cc` move_endpoint_and_flush, mirrored by
`check_concave_corners`); the entry is >= 2R + .010, so it is always reachable up
to a = 90 deg. Planned and posted for a = 30/45/60 deg x R .004/.016/.031 x
allowance 0/.002/.010 x both strategies x X start 1.4 and 1.3 (108 programs);
rs274 runs them in CI (`tests/integration/test_chamfer_drop_entry.py`).

**What the inside corner leaves (Inferred, LinuxCNC comp geometry).** With the
nose tangent to both the entry line and the chamfer, the nose cannot reach the
chamfer's face-side corner itself. The sliver left at that edge is at most
R(1 - sqrt(1 - tan^2(a/2))) cos a thick, normal to the chamfer: about .0005
(30 deg), .0010 (45 deg), .0015 (60 deg) for R .016; about double for R .031. The collinear entry reached
the corner. The cut-region check does not judge within 1.6 TNR of the contour
start (an existing exclusion), so CI cannot see it either way. Measure the edge
at the Gate.

**Arc starts: not changed** (identical to de2873f in every sampled case). With
X start at the stock and an arc first (X1.0 Z0 -> X1.2 Z-.1 R.1, tangent to the
face), the lead is skipped as air and comp already enters straight down at the
arc's face-side X: cleanup `G01 X1.0 Z.05` (comp off), G42, `G01 X1.0 Z.005`,
`G03 X1.21 Z-.1 I0 K-.105`; finish the same at Z0, `G03 X1.2 Z-.1 I0 K-.1`.
That is already the ruling's motion (approach at the start's X from +Z, -Z
onto it, then along the edge), so the same rule fits and nothing needed
changing. The arc leaves the face heading +X, so the -Z entry makes a 90 deg
inside corner there too; by the same comp geometry the nose leaves a sliver
under about .001 at that edge for R .016 (Inferred).

**Motion vs de2873f** (emitted G-code, comments and header lines stripped):

- 360-case grid: 288 identical (every X start 0 case, OD straight at the stock,
  every ID case); 72 changed, exactly the OD face chamfer with X start at the
  stock (both strategies, all allowances, 1/2 tools, 1/2 finish passes or a
  spring pass, Z start .05 and 0). Only the cleanup/finish approach and entry
  change.
- 72 test-file inputs (straight / chamfer / arc x X start inside / at / outside
  x allowance 0/.002/.010 x both strategies x Z start .05/0): 52 identical;
  changed: chamfer outside (12 of 12) and chamfer at with allowance .002/.010
  (8, cleanup only). Refusals identical (arc at, allowance 0: 4).
- Chamfer angle set (108): all changed (all chamfer starts with X start outside).
- Saved programs in the repo (17 that post with `tests/fixtures/tool.tbl`, 4
  refused identically): identical.

## 2026-12-10 (second ruling): sliver limit, and X start at the chamfer start

**Ruling (Jacob, 2026-12-10).** (1) A face-edge sliver under .002 is fine.
Compute it from the comp geometry for the pass's nose radius and chamfer
angle; at .002 or more use the collinear entry (the de2873f path, which
reaches the corner) for that pass and add a one-line Generate note. (2) The
straight-down rule applies whenever X start >= the chamfer start X, for every
allowance, including X start exactly at it with allowance 0.

**Change.** `planners/comp_contour.py`:
- `entry_corner_sliver(r, turn)` = `r (1 - sqrt(1 - tan^2(turn/2))) cos(turn)`
  (derivation in its docstring; `tests/integration/test_chamfer_drop_entry.py`
  checks it against a Shapely sweep of the nose, within 2e-6, for 15-75 deg and
  R .008-.047). `EDGE_SLIVER_LIMIT = .002`.
- Straight-down now also fires with no skipped lead when the pass starts at or
  outside the chamfer start X (`sx >= px`) at or in front of Z0.
- With comp on and a predicted sliver >= .002 the pass takes the collinear
  entry and `CompContour.edge_sliver` carries the value; the writer adds the
  note (e.g. `Finish cutting pass 1: a straight-down entry onto the chamfer at
  X1.1000 Z0.0000 would leave a predicted 0.0028 sliver at the face edge (nose
  R0.0310); entered in line with the chamfer instead.`).

**Which noses and angles fall back (Verified, formula).** None for R <= .020
(the sliver peaks near .098 R, at about 70 deg). R .031: 45.5-83 deg, so 60
deg (.0028) falls back and 45 deg (.00197) stays straight down; 30 deg .0010.
R .047: 35.4-86.2 deg. Above 75 deg the old code has no collinear entry (the
15 deg-off-radial rule), so those near-radial first cuts stay straight down
with no note, as on de2873f: the sliver there can reach .0029 for R .031.

**Arc starts (tangent to the face), Verified by Shapely sweep, no code
change.** The sliver peaks at about .05 R, at an arc radius 1.3-2 R: .0004
(R .008), .0008 (R .016), .00155 (R .031, arc R .04). It reaches .002 only
for noses of about .040 and up: R .047 (1.2 mm) gives .0020-.0023 for arc radii
.02-.10. No fixture nose (largest .031) gets there.

**Motion vs 66a5ac4** (emitted G-code, comments stripped): of 576 sampled,
560 identical. Changed: the 12 R .031 60 deg programs (now the de2873f motion,
identical to it apart from the notes) and the 4 chamfer-at-the-start
allowance-0 programs (collinear `X1.0160 Z.042 -> X1.1 Z0` becomes `G01
X1.1 Z.05`, G42, `G01 X1.1 Z0`). Saved repo programs: 21 of 21 identical.

## 2026-12-10 (review fix): steep first cuts fail closed

Independent review (PR #30 comment 7590500524) found that a first cut steeper
than 75 deg from the Z axis has no collinear entry, so a predicted sliver >=
.002 (e.g. R .031 at 76-83 deg) posted straight down with no note. Decision:
fail closed. `plan_comp_contour` now refuses that pass before output with a
plain message naming the pass, the first cut's angle, the nose radius, the
predicted sliver and the fixes: a nose radius at or below
`.002 / entry_corner_sliver(1, angle)` (e.g. .0251 at 80 deg), or a first cut
no steeper than 75 deg. Boundary (Verified, twin; rs274 in CI): R .031 at 75
deg falls back to collinear with notes; 76/80/83 deg refused; 84 and 86 deg
(prediction .0018 / .0015) straight down, no note; R .016 at 80 deg (.0013)
straight down. Motion vs e8a33ab: 576 of 576 sampled programs identical (none
has a first cut steeper than 75 deg with R .031).
