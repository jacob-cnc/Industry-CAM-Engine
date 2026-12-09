# Industry-CAM Feature Plan (after the debug campaign)

Started 2026-12-09 · revision 4 · living plan: edit this file as work lands (cross out with `~~ ~~` when done or dropped).

**Status values:**
- GitHub issues and PRs are the live board (protocol r2.1). This file records the scope and the owner's picks.
- **PROPOSED:** suggested, waiting for the owner to pick it.
- **OPEN:** picked, not started.
- **ACTIVE:** being worked on now.
- **REVIEW:** on a branch, waiting for the suite, the owner or the machine.
- **DONE:** verified and merged.
- **REVISED:** the owner changed the scope.
- **DROPPED:** declined, or no longer needed.

## Baseline

| | |
|---|---|
| Starting point | `claude/debug-campaign` b7a7a1c. Phases 0-6 are done; it is waiting for the Z1 deploy and the machine test. Suite 1653 passed / 0 failed. Architecture check at 15 errors, the baseline. |
| Rollback | Tag `lathe-milestone-2026-12-08`. A new milestone tag is made when the owner picks the first items, before any feature work starts. |
| Branching | Feature branches start from `claude/debug-campaign`, not main, so fixes from the machine test merge in cleanly. Nothing merges to main without the owner. |
| Already unmerged on GitHub | `feat/drilling-cycles-phase1/2/2b` (owner, 2026-11-21), `claude/zero-finish-allowance` (one-pass programs, 2026-11-19). |

## Ground rules

- **Owner picks.** Nothing starts until its status is OPEN.
- **While the machine test is pending:**
  - Only do work that the suite, rs274 and the stock lathe simulator can verify.
  - Do not touch the HAL, the INI or `hal/live_backend.py`; machine-test fixes need those files.
- **Workflow:** follow team protocol r2.1 (`docs/coordination/README.md` on `agent-sync`): one GitHub issue per OPEN item, claim by label, draft PR, review by another agent, the Gate for motion work, and the owner merges.
- **Done means all of these:**
  - The suite is green with LinuxCNC down.
  - The architecture check is no worse.
  - rs274 runs every generated program.
  - For motion features: an air cut with the owner present.
- **Not proposed again** (the owner declined these earlier): per-block retract value, setup sheet, air-cut mode, run-from-pass list, segment undo, measured-diameter wear helper, implicit facing cycle.

## Items

Priority: **P1** = safety, or a job is waiting on it · **P2** = clear operator value · **P3** = nice to have.

### Phase 1: land finished work that is waiting on branches (verified with the suite and sim only)

| ID | Pri | Item | Status |
|---|---|---|---|
| F1 | P1 | **Drilling cycles: integrate the owner's three drilling branches.**<br>**What's built** (2026-11-21; spec in `.kiro/specs/drilling-cycles`; tasks 1-8 done):<br>• On-center drilling with explicit G0/G1/G4 pecks along Z. It does not use G83, which drills along Y in G18.<br>• A Program-tab panel, drill tools on the Tools tab, and a drill outline.<br>**Work:**<br>• Merge onto the campaign branch (one conflict, in `gui/program_tab.py`).<br>• Check it against the campaign fixes: clear-line approach and departure, the Generate rapid-collision check, the tool-change park, the engine header, and M1 before the block.<br>• Run it through rs274 and the sim.<br>• Add the air-cut steps to the machine checklist.<br>**Size:** M <br>→ Wave 1 (owner, 2026-12-09): issue [#13](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/13), PR [#20](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/20) (Kiro; reviewed; needs-gate). | REVIEW |
| F2 | P2 | **One-pass programs** (allowance 0, or allowance = the whole removal).<br>• `claude/zero-finish-allowance` merges cleanly.<br>• It is for the owner's .193 → .194 bore job: the allowance .001 form uses the finish tool at the finish feed.<br>• Work: re-run the suite on the campaign branch and check the new paths with the material sweep.<br>**Size:** S <br>→ Wave 1: issue [#14](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/14), PR [#21](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/21) (Kiro; reviewed; needs-gate). This found F19 and F20. | REVIEW |
| ~~F3~~ | P3 | ~~**QSettings test isolation.**~~<br>• `fix/qsettings-test-isolation` merges cleanly.<br>• The suite stops touching the real settings store.<br>**Size:** S<br>→ Already landed: the same patch is `3075c2d`, which is on main and in `claude/debug-campaign` (Kiro, 2026-12-09; confirmed with `git cherry`). | DONE |
| ~~F4~~ | P2 | ~~**Extra Slow MPG jog preset.**~~<br>• The branch shifts the jog-mode indexes: index 4 becomes a new, faster Medium.<br>• `COMPOUND_JOG_MODE_INDEX` = 4 and `DEFAULT_JOG_MODE_INDEX` shift with it.<br>• It changes `industry-cam.hal`, so it waits until after the machine test and needs a machine check.<br>**Size:** S<br>→ **Owner, 2026-12-09:** any changes from the Extra Slow addition are OK, including the shifted defaults. Take the branch as-is.<br>→ Already landed: the same patch is `a71a4e5`, which is on main and in `claude/debug-campaign`. Both indexes are 4, which is the new Medium in the six-entry list, so nothing is left to do. | DONE |

### Phase 2: program safety, with plain refusals instead of late or missing ones

| ID | Pri | Item | Status |
|---|---|---|---|
| F5 | P1 | **Refuse an OD-orientation tool on an ID groove or ID thread.**<br>• Today a Q1/Q2/Q6 tool on an ID block is caught only by the rapid check, late and with a cryptic message.<br>• Refuse it at the block, with a plain message that names the tool and the orientation it needs.<br>**Size:** S <br>→ Wave 1: issue [#15](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/15), PR [#18](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/18) (Kiro; also adds Grooving Internal; needs-gate). | REVIEW |
| F6 | P1 | **ID groove or thread deeper than the pilot hole.**<br>• The ID clear line assumes the pilot runs at least as deep as the groove or thread.<br>• Check the block depth against the pilot depth, and refuse with the numbers.<br>**Size:** S <br>→ Wave 1: issue [#16](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/16). Owner ruling, option A: a pilot depth per ID block (blank = through to the stock back face). Kiro is building it, stacked on #18. | ACTIVE |
| F7 | P2 | **Per-block park for thread and groove blocks.**<br>• Thread and groove blocks use the first profile block's park; profile blocks use their own.<br>• Give each block its own park, or use one program park, and check the move between them.<br>**Size:** M | PROPOSED |
| F8 | P1 | **Boring-bar minimum-bore check.**<br>• No check models the bar body. With the .180 min-bore carbide bar in a .1875 pilot, a rub on the back of the bar is invisible to every check.<br>• Add a Min bore field to boring tools, and refuse a block whose pilot or path is smaller.<br>• `grooving_planner`'s pilot − .050 clear line has the same gap.<br>• This is a check only, not the per-block retract the owner declined.<br>**Size:** M | PROPOSED |
| F9 | P3 | **Reference programs that use T99 (QCTP master) can be sent to Edit/Run again.**<br>• The Generate check now needs tool geometry, so Test Run Program is refused.<br>• Fix: give T99 a geometry, or let the check skip a reference tool explicitly.<br>**Size:** S <br>→ Wave 1: issue [#17](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/17), PR [#19](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/19) (Kiro; needs-gate). | REVIEW |

### Added 2026-12-09 (found in Wave 1; owner rulings on the issues)

| ID | Pri | Item | Status |
|---|---|---|---|
| F18 | P1 | **Grooving programs the corner that the tool's Q names (OD and ID)** ([#22](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/22)).<br>• Today the planner always programs the +Z edge (R-015), so a Q2 tool touched off on its chuck-side corner cuts one blade width toward the tailstock.<br>• Owner: OD groove tools are touched off on the chuck-side corner; follow LinuxCNC's Q convention. | ACTIVE (Kiro) |
| F19 | P2 | **Face passes only when they remove material** ([#23](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/23)).<br>• Found in F2: an OD with X start 0 and Z start within the allowance gets face passes in the air. | ACTIVE (Kiro) |
| F20 | P2 | **Cleanup skips the profile's first point when an OD's X start is outside it** ([#24](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/24)).<br>• Grouped with the contour overhaul ([#25](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/25)), after the campaign. Until then, use the staircase strategy wherever contour fails. | after-campaign |
| — | — | **Contour toolpaths: debug and overhaul** ([#25](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/25)); **face-pass integration into profile blocks** ([#26](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/26), the owner's ideas, explore only). | after-campaign |

### Phase 3: responsiveness on the N150

| ID | Pri | Item | Status |
|---|---|---|---|
| F10 | P2 | **Live material removal off the GUI thread.**<br>• Deferred from the debug campaign (items G16 and G18): during a run, live removal runs Shapely on the GUI thread, and superseded material workers are not cancelled.<br>• Move it to a worker thread with cancel.<br>• Measure GUI frame time before and after, in the sim.<br>**Size:** M | PROPOSED |

### Phase 4: bigger features with written plans

The owner said earlier: plan only, not yet built.

| ID | Pri | Item | Status |
|---|---|---|---|
| F11 | P2 | **DXF import into the Program tab.**<br>• Phase 1 of `docs/handoffs/2026-11-12-part-model-and-import-plan.md`: read the half-section revolve sketch into today's segment table.<br>• Import does not set the stock (owner).<br>• Fillets and chamfers become corner breaks only when they come out exact.<br>**Size:** L | PROPOSED |
| F12 | P3 | **STEP import.**<br>• Same plan: build the profile from the faces of revolution. A boolean section gives B-splines instead.<br>• Comes after F11.<br>**Size:** L | PROPOSED |
| F13 | P3 | **Uncut regions: rest machining with a second tool** (arc Phase 2).<br>• Today an unreachable stretch is left uncut, with a warning that suggests inserts.<br>• Offer a follow-up block, for the suggested tool, that cuts only what is left, with rapids routed around beads.<br>**Size:** L | PROPOSED |

### Phase 5: at the machine (owner present, after the Z1 test)

| ID | Pri | Item | Status |
|---|---|---|---|
| F14 | P1 | **E-stop drive-power relay** (hardware, R-013).<br>• A safety relay, or a second NC contact, that drops the 48 V drive supply or the enables, independent of the PC.<br>• Owner hardware item. Claude can draft the wiring and the HAL check. | PROPOSED |
| F15 | P2 | **Home and limit switches.**<br>• Wire TB3 P1-P4.<br>• Switch the HAL from `.in_not` to `.in` for homing.<br>• Set the homing sequence.<br>• Turn the soft limits into real ones.<br>• The owner wires first. | PROPOSED |
| F16 | P3 | **Encoder DPLL A/B test.**<br>• Capture `pid.x.error` in halscope on the same X move, with timer-number 0 and then 1.<br>• Change the HAL only if it helps. | PROPOSED |
| F17 | P3 | **Z vernier.**<br>• Plan: `docs/handoffs/2026-11-11-z-vernier-plan.md`.<br>• Only after the X vernier is un-parked (the mount flexes ±.0008). | PROPOSED |

## Needs testing at the machine

- [ ] **F1 drilling:**
  - Air cut a peck cycle above the part: approach, pecks, chip-break retracts, departure.
  - Then drill soft material at a low feed.
- [ ] **F2 one-pass:** air cut first, then the .194 bore with the allowance .001 form.

## Parking lot

Things found during the work. Not in scope unless the owner pulls them in.

- Nothing yet.

## Progress log

| Date | Entry |
|---|---|
| 2026-12-09 | **r1:** plan written while the debug campaign waits for its machine test. All items PROPOSED.<br>Trial merges onto `claude/debug-campaign`: drilling has 1 conflict (`gui/program_tab.py`); the other three merge cleanly. (F3 and F4 merged cleanly because they were already in.) |
| 2026-12-09 | **r2:** the plan moved from PDF to this markdown file (owner).<br>F4 is OPEN: the owner accepts every change from the Extra Slow addition, including the shifted defaults. |
| 2026-12-09 | **r3:** F3 and F4 marked DONE; both were already on main and the campaign branch (spotted by Kiro). Workflow follows team protocol r2.1. |
| 2026-12-09 | **r4:** synced with GitHub. Wave 1 (F1, F2, F5, F6, F9) was opened by the owner through Kiro. Kiro's PRs #18-#21 are reviewed and need-gate, built into `gate/2026-12-09`. F18-F20 added from Wave 1 findings. |
