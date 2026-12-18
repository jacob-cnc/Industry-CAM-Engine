# Combined Trixie integration candidate (WP1)

**Branch:** `claude/project-thread-7dvkmj`. **Code commit:** `0ac4c9b` (`508600e`, the tests Codex asked for on
PR #73, plus a pinned header clock in the two identity tests; this note follows it). Built 2026-12-18, software only. Nothing here was run on
the lathe.

**What it is:** the codebase the lathe would most likely run after the
migration - the whole commissioning queue plus the build123d 0.11 geometry
fixes - built so it can be tested on Debian 13 before anyone is at the machine.

**What it is not:** not D2 (the deployment commit, still deferred until the
queue clears), not a replacement for the signed gate packets, not authorization
to deploy, and not for merge. No source branch was modified, rebased or pushed.

Rebuild and verify from pinned commits:
`scripts/migration/build-integration-candidate.sh` (prints `OK` only when the
rebuilt tree equals `0ac4c9b`).

## 1. Ancestry (verified 2026-12-18 06:25 UTC)

| Ref | Head | Relation |
|---|---|---|
| `main` | `b8b5381` | unchanged since the last sync. 15 commits after `ff97050`: #65 migration plan, #69 context pack, #68 Acme. |
| `claude/debug-campaign` (Z1) | `d229465` | base `ff97050` (+49). |
| `gate/2026-12-09` | `1412915` | forks Z1 at `d5a39cf`; **lacks Z1's last 20 commits** (#10-#12 tooling, r2.3 docs). |
| `gate/2026-12-14` | `bfb6b23` | strict descendant of 12-09. |
| `gate/2026-12-16` | `6a22c79` | strict descendant of 12-14. Contains **all 29 open `needs-gate` PR heads** (#18-#21, #27 in 12-09; #28-#48 in 12-14; #50-#55 in 12-16). |
| `cca4831` red button | - | already in Z1 and all three gate branches. |
| #58 <- #60 <- #62 <- #63 | `fb77df6` <- `df01007` <- `a6f4898` <- `956cd8a` | one commit each, linear, based on `ff97050`. |
| `claude/debian13-codex-venv` | `2049d5e` | #63 + 4 CI/venv commits (WP2/WP3 material, not in this candidate). |

So the dependency order is: `gate/2026-12-16` (contains 12-09, 12-14, the red
button) + the 20 Z1-only commits + main + the geometry stack.

Left out on purpose: `claude/trixie-twin`, `debian13-*` probe/verify/venv
branches (CI and venv infrastructure: WP2/WP3), `claude/ocp8-rename` (OCCT 8,
deferred), `docs/debug-campaign` and `docs/feature-plan` (unmerged docs-only).

## 2. Conflict inventory

| Merge | Result |
|---|---|
| gate/2026-12-16 + Z1 `d229465` | clean |
| + main `b8b5381` | `docs/DEPLOYMENT.md` - doc only. Kept main's scope paragraph, then the gate stack's "Packager retired". |
| + geometry stack `956cd8a` | `planners/comp_contour.py` - substantive, section 3. |

Textually clean but **semantically broken** after the merge (found by the
suite, not by git):

| Finding | Kernel | Class | Commit |
|---|---|---|---|
| Roughing feeds .013 into a tool-reach-bridged dip, status SUCCESS_WITH_WARNINGS | 0.10 **and** 0.11 | motion-affecting, safety | `e1e5c74` |
| `tool_reach` asks a 6e-8 corner-break sliver for its tangent: `Standard_NullObject` | 0.11 | migration compat | `141321d` |
| #62's tests call `build_from_fields(finish_doc_dia=)`, removed by the gate stack | both | test API drift | `50e5792` |
| Groove blade outline 1.7e-8 wider (OCCT 7.9 2D fillet ends) vs 1e-9 test tolerance | 0.11 | test tolerance | `32751af` - **Codex question** |

## 3. The comp_contour.py conflict

Both sides change `plan_comp_contour` at the line that builds the contour.

* **Commissioning (#24/#31, owner 2026-12-10):** an OD face chamfer is entered
  straight down onto its start; if that would leave a face-edge sliver >=
  `EDGE_SLIVER_LIMIT` (.002) the collinear entry is used with a note; steeper
  than 75 deg with neither, it is refused. A chamfer arriving in two collinear
  pieces is cut as one line (`_collinear_on`), because the short first piece
  is shorter than LinuxCNC's R*tan(turn/2) clip and would run backwards.
* **Migration (#63):** `drop_zero_length_straight_moves` removes FEED/RAPID
  moves that go nowhere (build123d 0.11 duplicates tangent points ~3e-10 long),
  before arc merging and the comp rules. Arcs are never dropped.

**Resolution:** head skip -> entry decision -> drop -> arc merge -> chamfer
one-line merge -> sharpen -> concave check.

* The entry decision never sees a zero-length move: the head-of-pass skip
  already drops them, so straight-down / fallback / refusal are unaffected.
* The drop must precede the chamfer merge: `_collinear_on` returns False for a
  zero-length piece, so a duplicate between the chamfer's pieces would stop the
  merge and bring back the backwards-run case. Measured: drop after the merge
  fails 67 of the interaction cases; no drop fails 288.
* With no zero-length move present both changes are the identity on each
  other, so every existing decision stands.

**Regressions added:** `tests/unit/test_comp_chamfer_entry_zero_length.py`
(487 cases, invariant "a move that goes nowhere changes no decision", plus
byte-identical pipeline G-code with duplicates injected into every contour
pass) and `tests/integration/test_live_t4_chamfer_zero_length.py` (packet 30.1
and 30.13 on the live T4 VNMG R.032, collinear fallback, with duplicates;
rs274 + cut-section runs in CI). A regression there would show at the lathe in
packet steps 30.3, 30.5/30.7 and 30.11.

## 4. The bridged-dip gouge (motion-affecting)

`test_arc_dip_closure::test_roughing_never_feeds_into_the_dip` passes on
`gate/2026-12-16` with build123d 0.10 and fails on the merge with either
kernel. The tool cannot reach the A3 dip, so `tool_reach.make_reachable`
bridges it (owner 2026-11-11: left uncut). The bridged contour ends at Z-1.0,
but the operation depth stays the dip's (-1.0292), and the stock behind the
operation is protected only from there back. The band between was unprotected.
On the gate stack it was covered by accident: the bridged ring doubled back on
itself and build123d 0.10 built a face anyway; #62 correctly removes that
doubled span (0.11 refuses it) and exposed the gap.

Fix: the part closure never stops above `stock.z_end`. Restores the gate
branch's roughing (to Z-0.995) on both kernels. `test_reach_bridge_closure`
fails without it on both.

Why only a bridged contour is affected (Codex review, PR #73): the only
production `StockDef` comes from `pipeline/model_builder.py`, which sets
`stock.z_end = contour_z_end(profile)` for the profile it returns (the Z End
field is a legacy argument and is ignored; a facing-only rectangle ends at
`stock.z_end` by construction). The A3 rule then closes at the end vertex when
it is the deepest point (equal to `stock.z_end`) or at `contour_z_end - .002`
when it is not, so the new clause cannot fire. Only `make_reachable` hands
`build_zones` a different profile, and a bridge can raise the contour's depth,
never lower it. `test_reach_bridge_closure` holds this for OD and ID contours
that end deepest, above a deeper vertex and above an arc dip, with Z End -99,
-0.1, -0.6 and -5, on both kernels.

## 5. Verification (this container, not CI, not the machine)

Full suite at `32751af`, offscreen Qt, no rs274 here (686 skips, mostly `needs_rs274`):

| Environment | Result |
|---|---|
| Python 3.13, `requirements-lathe-trixie.txt` (build123d 0.11.1, OCP 7.9.3.1.1, NumPy 2.5.5), PyQt5 from pip | 4226 passed, **30 failed - all `tests/test_runtime_env.py`**, which pins the Bookworm interpreter/packages/fonts (WP2's file) |
| Python 3.11, `requirements-lathe.txt` (build123d 0.10.0, OCP 7.8.1.1.post1) | 4254 passed, **2 failed - both `tests/test_runtime_env.py`** (PyQt5 from pip instead of Debian; this container's fonts) |
| `gate/2026-12-16` alone on the Trixie lock, for contrast | 146 failed (115 outside runtime-env) |

Regression corpus (`scripts/regression/regen.py`, the 14 repository programs;
repository `tool.tbl`; programs taken pre-check because rs274 is absent here):
against `gate/2026-12-16` on build123d 0.10, the candidate on **both** kernels
generates the same executable G-code for all 10 programs that generate
(only the engine-version and timing comments differ) and the same 4 T1
boring-bar refusals word for word. `gate/2026-12-16` on 0.11 without the
geometry stack differs on Corner Break Test, as expected.

Not established here: rs274 / cut-section evidence (needs LinuxCNC: the
draft PR's `lathe-twin` run supplies Bookworm 2.9.6; a Trixie 2.9.10 run needs
WP3's workflow), the 9 Desktop corpus programs, the live tool table, anything
about realtime, HAL or motion.

## 7. Architecture findings: one finding moved, not added

lathe-twin on `4bc6765` reports 15 architecture errors, the same count as
main's baseline. Codex compared the identities (category, file, message,
multiplicity) against #75's `ci/architecture-findings.json` for `b8b5381`.
Fourteen are identical. One finding has moved, and the total is unchanged:

| | main `b8b5381` | candidate |
|---|---|---|
| Shapely import outside `validation/` (`validation/architecture_check.py:77`) | `gui/program_tab.py:1150` | `pipeline/program.py:650` (`check_program`: `from shapely.ops import unary_union`) |

The one-for-one claim covers **errors only**. The warning identities also
changed (10 leave and 8 enter), and some of them are order-sensitive
dual-implementation reports. Codex has not given a one-for-one reading of the
warnings. WP3's candidate baseline (`d2413cf`) records this delta, and Codex
reviewed it on PR #73.

The move comes from `7106a62` ([Audit 3.1 step 1] `generate_program()`),
which is already on `gate/2026-12-16` and so is inherited from the signed
stack. This candidate adds no new finding.

Handling: main's baseline stays as it is. When the combined CI compares
findings by identity, it gets an explicit, reviewed candidate delta that names
exactly this one-for-one move. The CI must not accept both locations, and must
not suppress the identity check. Moving the import into `validation/` is a
cleanup for a separately reviewed PR. It must not be done by changing a signed
branch.

## 6. Open questions

* **CODEX REVIEW REQUEST** - the comp_contour resolution order (section 3) and
  the closure fix (section 4, motion-affecting).
* ~~CODEX ARCHITECTURE QUESTION~~ answered on PR #73: keep `bd.fillet`, compare
  kernel outline output at 1e-7. The planner's plunge positions are held at
  1e-9 against nominal Q offsets with no kernel output (`508600e`).
* **OWNER DECISION REQUIRED** - none yet. Section 4 changes roughing on
  bridged-dip profiles relative to the merged stack but restores exactly what
  `gate/2026-12-16` does on the lathe today; it should ride with the geometry
  stack into whatever packet carries the migration.

## Open items found after `5f2fc68` (2026-12-18)

- **Rapid gate depth verdict (BLOCKER, Codex).** `rapid_collision._depth` takes
  GEOS's 1e-5 inscribed-circle search as the depth, a lower bound: a hit
  .0030017 deep read .0029951 on GEOS 3.13.1 and passed as "harmless". Present
  on `main` and the signed gates too. The fix is a separate draft PR
  (`claude/wp1-depth-verdict`), not part of this candidate; software sign-off
  is held until it is resolved.
- **`; Engine: <branch>@<sha>, generated <minute>` header.** From `b7a7a1c`
  (Phase 6 E3-E7 hygiene, debug campaign E7 / audit F19), on the gate and Z1
  branches, not `main`. It makes every recorded program differ per commit and
  per minute; whether the regression spec admits it is a Codex / WP7 decision.
