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
