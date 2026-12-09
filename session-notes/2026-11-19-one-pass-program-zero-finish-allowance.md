# One-pass programs: finish allowance 0 (and allowance = the whole removal)

**Branch** `claude/zero-finish-allowance`, base `cd2f3a3` (current main).
**Owner request, 2026-11-19:** "cam engine needs to be able to accept a 1 pass
program… a finish allowance of 0 needs to be a valid input. For example, I'm
making a boring program that needs to just remove .001" so I only need 1 pass."

**Software only.** No HAL, INI, offsets or tool-table changes.
**Suite run with LinuxCNC down: 1556 passed, 2 failed** — both failures
pre-existing and caused by the owner's uncommitted `tool.tbl`, not by this
branch (see *The two suite failures* below).
**NOT machine-tested.** Do not run the generated G-code without reading the
posted program first.

---

## What the owner chose

Both ends of the allowance range are valid inputs, and each gives exactly one
surface-making pass:

| input | program | the single cut runs at |
|---|---|---|
| `fin_allowance == 0` | roughing + the contour (cleanup) pass. No finish pass. | **roughing** feed / RPM, roughing tool |
| `fin_allowance >= the whole removal` | the finish pass alone. No roughing, no cleanup. | **finish** feed / RPM, finish tool |

The owner also authorised fixing the cutter-comp concave-corner refusal that
blocked the actual .194 bore (defect C below).

## What was broken

Reproduced on `cd2f3a3` with the lathe runtime, LinuxCNC down, no machine run.

**A. `allowance >= removal` crashed.** When the allowance covers everything to
remove, the kernel's `material_to_rough` boolean leaves an empty face.
`pipeline._extract_zone_boundary` treats "no edges" as a kernel failure and
raised `RuntimeError: boundary_wire_extraction('material_to_rough') returned no
edges`. A finish-only program could not be generated at all.

**B. `allowance == 0` double-cut, and BLOCKED on an OD.** The cleanup pass
traces the finish-allowance boundary; with no allowance that boundary IS the
profile, so cleanup and finish emitted the identical path. On an OD it was
worse: `1.000 - 5 × .020 = .900` exactly, so a *roughing* level landed on the
finished diameter too and it was cut three times (rough, cleanup, finish).
The approach to that duplicate roughing pass was then flagged
`Move 22 (TRANSITION FEED) … CROSSES the Finished Part zone. GOUGE DETECTED`
and the whole program came back `BLOCKED_BY_ERROR`. Whether a level landed
there at all was pure floating point — the matching ID bore missed it, which is
why the ID "worked" and the OD did not.

**C. the owner's .194 bore was refused whatever the allowance.** At a .008
nose, comp planning raised: the pass leads .0005 out and .001 down across the
bore mouth (.0011" long) but comp needs .0019" before the corner at the wall,
so LinuxCNC would abort with *straight feed in concave corner cannot be
reached*. Independent of the allowance work.

## The fix

**`geometry/zone_query.py`**

* `zone_is_empty(zone)` — new. Does the kernel report this zone as having no
  area? An empty zone is a legitimate state, not a failure: `material_to_rough`
  empty = nothing to rough, `finish_allowance` empty = nothing to finish. A
  *missing* face still raises, so a real construction failure can never read as
  "empty". `ZONE_EMPTY_AREA = 1e-9` only absorbs round-off around the kernel's
  exact 0.0 — the thinnest band this engine plans is ~1e-5 sq in.
* `contains_any_region()` — new. Same strict `IN` classification as `contains`,
  but over every face of the zone. Zones that come out of a boolean op are
  compounds; `_get_ocp_face` hands the raw compound to
  `BRepClass_FaceClassifier`, which rejects it outright (`TypeError`), so
  `contains("material_to_rough", …)` cannot be called at all. A zone can also
  hold disjoint regions either side of a shoulder, where the first face answers
  for the wrong one.
* `contains()` itself is **deliberately left alone** at first-face-only. Widening
  it was tried and reverted: it feeds the cutter-comp lead-out through
  `part_contains` / `stock_contains`, and changing comp plans with no test
  asking for it is not worth the risk. Only the new code uses the any-region
  form.

**`pipeline/pipeline.py`**

* `_pass_schedule()` — new, decides the stages from the kernel's zone areas, so
  the schedule and the planned geometry cannot disagree. Emits one WARNING
  naming which one-pass mode is active **and which feed cuts the surface** —
  the operator has to know a zero allowance means the finished size comes
  straight off the roughing pass.
* Both zones empty → `BLOCKED_BY_ERROR`, "This operation removes no material",
  instead of posting an empty file.
* `material_to_rough` is only *required* to extract when there is roughing.
* `_without_contour_duplicates()` — new. With a zero allowance, drops a
  roughing pass that runs along the material-to-rough boundary, because the
  contour pass already traces that exact line. Uses the kernel's strict `IN`
  classification on leg midpoints, not a coordinate comparison against the
  profile. This is what removes defect B's duplicate and its gouge.
* The cleanup pass is **kept** when the allowance is 0 — it is the single
  surface pass. Roughing could not do that job: its levels are straight Z
  passes, it stops a DOC short of the part line on an ID, and under
  offset-contour it plans no passes at all (suppressing cleanup there posted an
  *empty program* in a first attempt at this change).

**`planners/comp_contour.py`** — defect C. The head-of-pass loop already
recognises an ID mouth lead as air, but only when it is 5× more radial than
axial (2026-11-11). On a nearly-closed bore the lead is steeper than that
(.0005 out, .001 down) so it read as a cut. A lead shorter than the nose radius
cannot be resolved by that nose in any case — the nose sweeps all of it
entering down the wall — while comp *will* abort on the corner at its end. So a
lead below the nose radius, at or in front of the face, is now treated as the
same air lead. The owner's bore then enters straight down the wall line:
`(0.194, 0.05) → (0.194, 0.0) → (0.194, -0.4)`, no concave corner.

## The owner's job, after the fix

`.193` pilot → `.194` bore, `.400` deep, .008 nose. Both inputs post:

```
allowance 0      : rough 0, cleanup 1, finish 0   X0.1940 Z0 -> Z-0.400  @ .006 ipr (roughing feed)
allowance .001   : rough 0, cleanup 0, finish 1   X0.1940 Z0 -> Z-0.400  @ .003 ipr (finish feed)
```

For a .001" bore cut the **allowance .001** form is the one to want: it is the
finish tool at finish feed and RPM. Allowance 0 gives the same geometry at the
roughing feed.

## Verification

Run on the lathe runtime (`/usr/bin/python3` + `~/.local`), LinuxCNC **down**.

* **Full suite: 1556 passed, 2 failed.** The 2 failures are **pre-existing and
  not from this branch** — see *The two suite failures* below. The arithmetic:
  1539 baseline + 19 new − 2 now-failing = 1556.
* **Architecture check: 15 errors / 130 warnings, findings byte-identical to
  `cd2f3a3`** (compared against a `git archive` of the base; the only textual
  difference is set-iteration order inside two "dual implementation" function
  lists). No new hand-math or layering violation.
* **No allowance>0 program changed.** 76 cases — staircase and offset-contour ×
  allowance .002/.005/.010/.030 × 1/2/3 finish passes and spring pass, plus the
  `stepped_id`, `stepped_od` and `arc_od` ground-truth fixtures — generated on
  both trees and compared on **emitted motion** (comments stripped; the header
  carries a timestamp). Byte-identical, same pass and move counts.
* One-pass cases now pass end to end: ID and OD, both strategies, allowance 0
  and allowance ≥ removal, and the owner's .194 bore.
* `tests/integration/test_one_pass_program.py` — new, **19 cases, all
  passing**: one pass on the profile and no duplicate, final size still
  reached, the feed of the surviving pass, no gouge on the OD, finish-only
  scheduling, the owner's bore posting, the two refusals, and a guard that
  allowance .010 still roughs → cleans → finishes.

## The two suite failures — NOT from this branch

```
FAILED test_arc_gcode_linuxcnc.py::test_linuxcnc_runs_concave_fillet_around_nose_radius[0.03]
FAILED test_cut_regions.py::test_owner_reference_programs_check_clean[Hemisphere Test.json]
```

Both come from the owner's **uncommitted `tool.tbl`**, specifically T4 changing
from a CNMG nose Ø.032 (R.016) to a **VNMG nose Ø.064 (R.032)**:

```
-T4 ... D0.032000 I95.0 J175.0 ... insert=CNMG
+T4 ... D0.064000 I93.0 J128.0 ... insert=VNMG
```

T4 is the OD turning tool both tests use. rs274 rejects the program with
*"Tool radius not less than arc radius with comp"* on
`G02 X0.5600 Z-0.4950 I0.0250 ; Cleanup move 4` — a R.032 nose cannot cut a
R.025 concave arc under comp.

Proven not to be this branch's doing, two ways:

1. The emitted G-code for the failing fillet case is **byte-identical** between
   `cd2f3a3` and this branch (only the `; Generation time:` comment differs).
2. Both tests **fail on a clean `git archive` of `cd2f3a3`** — none of this
   branch's changes present — as soon as the owner's current `tool.tbl` is
   dropped in.

**This is a real machining finding, not just a test artefact:** with the new
VNMG insert on T4, the saved *Hemisphere Test* program and any R.03 concave
fillet no longer post under cutter comp. Those jobs need a smaller-nose tool, a
fillet larger than the nose radius, or comp off. Owner's call; nothing changed
here, and `tool.tbl` was left exactly as the owner has it.

## Owner checks at the machine

1. Post the .194 bore both ways (allowance 0, allowance .001) and read the
   G-code before pressing anything. Confirm one pass down the bore, correct
   diameter, and the feed you expect for each.
2. Confirm the one-pass WARNING is visible in the GUI — that warning is the only
   thing telling you a zero allowance cuts final size at the roughing feed.
3. Re-post one ordinary rough-then-finish job you have run before and confirm
   the program is unchanged.

## Rollback

`git checkout main` — nothing on main changed. The branch is not merged and the
live checkout was left on its own commit with the owner's `M tool.tbl` intact.
