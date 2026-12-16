# Current Project State

**Last consolidated:** 2026-12-14 (audit item 2.3)
**Written against:** `gate/2026-12-14` @ bfb6b23 (the whole signed stack)
**Sources:** the code on that branch, the PRs and issues on GitHub (read
2026-12-14), the session notes, and CI run
[49354353995](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/49354353995).

This is the short cross-machine summary. Update it after a Gate run, a
deployment, a merge to `main`, or an architecture change.

## Status Vocabulary

- **Software-verified:** confirmed by automated or offline tests (lathe-twin CI).
- **Machine-verified:** confirmed on the physical lathe.
- **Observed:** seen or measured once; may need repeatable verification.
- **Unverified:** designed or built but not tested enough.

## Where Things Stand

- `main` is at ff97050 (2026-11-22). Nothing since then is on `main`.
- Everything since is on stacked branches waiting for the Gate (Claude on the
  lathe PC, with Jacob present). Gate order, each step only if the one before
  passes:
  1. **Z1:** `claude/debug-campaign` @ b7a7a1c, test
     `docs/coordination/claude-machine-test-2026-12-09.md` (agent-sync).
  2. **Packet 2026-12-09:** `gate/2026-12-09` @ 1412915 (PRs #18, #19, #20, #21,
     #27), `docs/coordination/kiro-gate-packet-2026-12-09.md`.
  3. **Packet 2026-12-14:** `gate/2026-12-14` @ bfb6b23 (PRs #30, #32, #33, #39,
     #40, #48), `docs/coordination/kiro-gate-packet-2026-12-14.md`.
- **Nothing from 2026-12-08 on is machine-verified.** No Z1 or packet result
  has been posted (agent-sync read 2026-12-14). Every feature and check below
  is software-verified only.
- The feature issues (#13-#17, #22-#24, #26, #31) and the fixed bugs (#37,
  #45) stay open until their PRs merge to `main`.
- `lathe-twin.yml` (CI) lives on `kiro/lathe-twin` (PR #10) and the branches
  above it. `main` and `claude/debug-campaign` have no workflow until #10
  merges.

## Machine-Verified State

From the commissioning notes (unchanged since 2026-11-08):

- Both axes move under LinuxCNC control.
- X and Z linear encoders give feedback in the correct direction.
- X and Z MPG handwheels work. Spindle encoder reads.
- Physical E-stop input is connected (software-only stop, R-013).
- Manual operation is stable with the May 26 tuning values.
- 2026-11-08: Set X / Set Z set the G54 origin (`G10 L20 P1`) and MPG jogging
  continues right after. The ribbon shows LinuxCNC's task mode. MPG
  jog-counts are routed in `industry-cam.hal`; `postgui.hal` is not loaded.
  `session-notes/2026-11-08-touchoff-mode-indicator-gui-fit.md`.
- 2026-11-08: compound slide (linear + arc) through an s32 mux with a
  jump-free inhibit gate. Controller starts `G7 G18`; DRO X shows diameter;
  Set X and wear `G10 L1` are sent in G7.
  `session-notes/2026-11-08-compound-slide-routing.md`.
- 2026-11-08 (lathe-tested-2026-11-08c): spindle stays on through M6; at-speed
  window 0.5x-2x rev/s; soft limits X -0.05..4.25 (radius), Z +/-5 around the
  power-up reference; program load no longer forces AUTO; the GUI returns to
  MANUAL (and G7 G18) when no program work remains; ID passes G41, OD G42;
  roughing G40 with per-pass compensated contours; Q per LinuxCNC Fig 2.16
  (T1 boring bar Q3); green button start/resume, red pause. GCH bore program
  ran cleanly in air. Software-verified only from that session: tool-offset
  persistence, the runtime tool-check pause, G7 G18 restore after M2.

## Software Status

| Area | Status | Notes |
|---|---|---|
| OD staircase and contour roughing | Software-verified | Compared against NX ground truth |
| ID staircase roughing | Software-verified | Compared against NX ground truth |
| ID contour roughing | Unverified | Needs ground truth; contour overhaul is issue #25 (after the campaign) |
| Cleanup and finish passes | Software-verified | OD and ID ground truth; F20, F21, #45 on the stack |
| Facing (Facing section, facing-only blocks) | Software-verified | F19, F22 on the stack |
| Grooving, threading, drilling blocks | Software-verified | F1, F5, F6, F18 on the stack; threading not run under load (R-004) |
| Generate checks | Software-verified | See "The Checks"; fail closed |
| Program-tab preview | Software-verified | Draws the engine's own outline since 63dea5f (R-008 closed) |
| G-code playback | Implemented | Material-removal playback stays disabled (R-011) |
| Manual / Run / Tools / Setup / Help tabs | Implemented | |
| CI | Software-verified | `lathe-twin.yml` on the stack (R-010); not on `main` yet |

## Debug Campaign 2026-12-08 / 09 (`claude/debug-campaign`, Z1)

The base of the stack. Plan: `docs/debug-campaign/DEBUG_PLAN.pdf` on branch
`docs/debug-campaign`. Rollback tag: `lathe-milestone-2026-12-08`.
Software-verified (LinuxCNC stock lathe sim where noted); Z1 is its machine
test.

- Arrow-key jogging removed; the compound slide runs in Medium.
- Multi-block programs: one writer, one program end, tool changes from the
  tool actually loaded, groove / thread approach along a clear line.
- Generate checks fail closed; whole-program rapid check with material
  carried block to block.
- Arc-dip gouge, ID without pilot, and tools with no hand or no edge angles
  refused (D8, D9).
- Runtime: non-blocking MDI, red-button watcher thread, failures and LinuxCNC
  errors shown, Tuning tab reads HAL pins in-process, Mesa watchdog in the
  E-stop latch, override knobs live in AUTO, AXIS_X MAX_VELOCITY 1.7.
- Files: no stale `.ngc` on save, the Edit tab never saves over the opened
  file or a `.json`, the Run tab reloads a changed file before starting.
- Hygiene: bounded `tool.tbl` backups, old scripts in `archive/`,
  `hal/constants.py` and the Help tables read the INI, engine commit in the
  G-code header.

## Features on the Stack (rulings in plain words)

Session notes hold the detail. "Owner" is Jacob.

- **F1 drilling** (#13, PR #20). On-centre drilling block: tool, RPM, feed per
  rev, Z start (where feeding begins and pecks return to), Z end (drill tip),
  peck style (none, full retract, chip break) and an optional dwell. Written as
  plain G0/G1/G4, because LinuxCNC's canned cycles drill along Y in G18. Old
  saved drilling blocks convert on load, with a note.
  `session-notes/2026-12-09-f1-drilling-integration.md`.
- **F2 one-pass programs** (#14, PR #21). Allowance equal to the whole removal:
  the finish pass alone. A program starts on the first tool that cuts and only
  changes to a tool that cuts. "Removes no material" is refused.
  `session-notes/2026-12-09-f2-one-pass-on-the-campaign.md`.
- **F21 allowance 0** (#31, PR #32). Owner ruling 2026-12-10: no cleanup; the
  finish planner cuts the final contour once with the roughing tool, feed and
  RPM. One tool loaded. `session-notes/2026-12-09-f21-zero-allowance-finish.md`.
- **F5 tool side** (#15, PR #18). An OD-orientation tool (Q1/Q2/Q6) on an ID
  profile, groove or thread is refused before planning. Tool types
  "Grooving/Parting" (OD: Q2, Q1, Q6) and "Grooving Internal" (ID: Q3, Q4, Q8).
  `session-notes/2026-12-09-f5-id-grooving.md`.
- **F6 pilot depth** (#16, PR #29, integrated in #36). ID groove and ID thread
  blocks have a Pilot Depth. Blank means drilled through (every program saved
  before F6). A block that reaches below it, as the G-code prints it, is
  refused before planning. ID profile blocks have no Pilot Depth (R-017).
  `session-notes/2026-12-09-f6-pilot-depth.md`.
- **F9 reference tool** (#17, PR #19). A "Reference" tool type (T99, the QCTP
  master). Its moves are not gouge- or rapid-checked; Generate says so in a
  note and a `; NOTE:` line. Only profile blocks may use one. A reference tool
  with a nose radius or edge angles is refused (R-014).
  `docs/handoffs/2026-12-09-f9-reference-tool.md`.
- **F18 groove corner** (#22, PR #28, integrated in #36). Owner ruling
  2026-12-09: touch off the corner the Q names (LinuxCNC convention). The
  program drives that corner on the matching groove edge with the tool table's
  blade width: chuck side Q2/Q3, tailstock side Q1/Q4, centre Q6/Q8. OD grooves
  cut with Q2 move one blade width toward the chuck compared with before; Q6
  half a width. The groove panel shows the blade width read-only (R-015).
  `session-notes/2026-12-09-f18-groove-corner.md`.
- **F19 face passes** (#23, PR #27). A face pass is planned only where it
  removes material. `session-notes/2026-12-09-f19-face-pass-material.md`.
- **F20 cleanup first point** (#24, PR #30). When an OD block's X start is
  outside the profile's first point, cleanup and finish come down to that
  point. Owner rule 2026-12-10: a face chamfer is entered straight down (-Z
  only) at its start X; if that leaves a sliver of .002 or more, the pass
  enters in line with the chamfer; if neither works, Generate refuses. Slivers
  under .002 are accepted. `session-notes/2026-12-09-f20-cleanup-first-point.md`.
- **F22 explicit facing** (#26, PR #33). Each profile block has a Facing
  section: Face roughing (feed in X or Z), Stock face Z, Face limit X (how far
  in the face is machined), Finish with Facing, Approach X / Z (the old X Start
  / Z Start). Profile off makes a facing-only block: an X start / X end /
  Z start / Z end rectangle, planned on the nose, uncompensated, OD Q2/Q6/Q7
  or ID Q3/Q7/Q8. Old programs load with Facing set from their old X Start /
  Z Start. Owner: the operator decides how much of the face to machine.
  `session-notes/2026-12-10-f22-facing.md`.
- **#45 dome cleanup** (PR #46). An OD dome's cleanup enters at X0 through
  comp's centre entry, as the finish already did. Changes the cleanup entry of
  `Hemisphere Test (T4 derived)` and dome programs.
  `session-notes/2026-12-11-issue45-dome-cleanup-centre.md`.
- **#37 G43 start** (PR #44). The preview and cycle time start the first move
  after G43 where LinuxCNC does (park minus the tool offset). Display and
  estimate only. `session-notes/2026-12-11-issue-37-g43-preview-start.md`.

## The Checks

All live on the stack, software-verified. Generate refuses (fails closed) when
a check fails or cannot run.

- **Tool policy** (audit 1.3, PR #38; `models/tool_policy.py`). One function
  per block kind (profile, facing-only, groove, thread, drill, every loaded
  tool), called by the pipeline and the planners as well as the Program tab.
  It holds F5, F9, F18, F22 and the campaign D8 (no edge angles) and D9 (no
  cutting hand) rules. The Edit tab's Open on a conversational `.json` is now
  refused (default T1 has no edge angles).
- **Tool body** (audit 1.2, PR #40; `validation/tool_body.py`). Owner ruling
  2026-12-11: custom tools without an insert size are not refused for that.
  Every tool is swept in its own Q frame, in three tiers:
  1. the true outline when the card gives the size (ISO code or IC; a custom
     tool's width across its edges in the `IC / W` field; a blade's length);
  2. with no size, the area between the two edge angles run past all the
     material (more than the real tool; a refusal says so and that entering
     the size gives the real shape);
  3. with no edge angles and no blade, the nose circle only. A profile block
     refuses such a tool (D8).
- **Material model** (audit 1.6, PR #41 in #48; `models/stock.py`). Owner
  ruling 2026-12-11: the whole bar is raw up to Stock face Z. Face material the
  block does not face is legitimate leftover, but it is material for every
  check. The graph, DXF and header show the stock top at Stock face Z.
- **DOC backstop** (owner ruling 2026-12-14;
  `validation/rapid_collision.leftover_feed_refused`). A feed may cut leftover
  face material only within one nose radius of the face band's edge, or when
  its cut is no thicker than the roughing DOC on the radius. A rapid into
  leftover is refused past .003.
- **Face-band check** (owner ruling 2026-12-14;
  `validation/pre_planning_validator.validate_face_band_reaches_profile`).
  Replays the planned face and roughing moves against the bar. If roughing
  would cut the unfaced ring too deep, Generate refuses and names the Face
  limit X that works.
- **Cut regions and whole-program rapid check** (`validation/cut_regions.py`,
  `validation/rapid_collision.check_program_rapids`). The program goes through
  LinuxCNC's own `rs274`. Feeds remove material in order; a rapid that hits
  what is left is refused. Material is carried from block to block (debug
  campaign A4b/A4d). These run from Generate in the Program tab
  (`gui/program_tab.py`).
- **LinuxCNC arc check** (PR #46; `validation/pre_output_validator.
  linuxcnc_arc_refusal`). Every roughing, cleanup and finish arc is checked
  with LinuxCNC 2.9.6's IJK rule, for an inch and a metric program.
- **Active machine configuration** (audit 1.4, PR #34 in #39). With LinuxCNC
  running, threading limits, the preview, the cycle time and the gouge / rapid
  check use the INI LinuxCNC started with and the tool table it names. If that
  cannot be read, Generate refuses. Offline nothing changes. It reads, never
  writes, machine files.
- **G43 start** (PR #44): see #37 above.
- **Hand-math exceptions** (audit 3.3, PR #43). The owner-approved formulas
  stay, each flagged with a `HAND-MATH EXCEPTION` marker (19) and checked
  against the kernel by tests.
- **One print rule** for coordinates: `models/gcode_format` (the writer, the
  F2 start check, the F6 pilot-depth check, the arc check).

## Tool Tables

- No tool table in the repo (`tool.tbl`, `tests/fixtures/tool.tbl`) has an IC
  or ISO code. Every repo tool is checked as tier 2 (edge-angle envelope) or
  tier 3. The true-outline checks apply only once a Tools-tab card has its ISO
  code, IC, or `IC / W` width.
- The lathe's own `tool.tbl` was not read for this summary.

## CI and the Twin

- **CI:** `.github/workflows/lathe-twin.yml` (PR #10). Runs on every PR and on
  pushes to `main`, `claude/debug-campaign`, `kiro/**` and `gate/**`. Debian
  12 (bookworm) container, Debian's Python 3.11 and PyQt5, the pinned packages
  in `requirements-lathe.txt`, and LinuxCNC 2.9.6's `rs274` (uspace, no
  realtime, no HAL). It fails if any test that needs `rs274` skips, or if the
  architecture check reports more than 15 errors.
- **Latest run on `gate/2026-12-14` @ bfb6b23:** run 49354353995, attempt 2,
  2026-12-14, success. 4216 tests: 4204 passed, 0 failed, 12 skipped (all
  "needs gcc"; no `rs274` test skipped), 7 min 28 s. Architecture check: 15
  errors (baseline 15). Attempt 1 failed while installing LinuxCNC from
  linuxcnc.org; the suite did not run.
- **Windows twin:** `scripts/twin.ps1`. A quick local check, not the evidence
  of record. No `rs274` there, so those tests skip. Its venv and failure
  baseline live outside the repo (`$env:LATHE_TWIN_HOME`).
- Tests marked `needs_rs274` share one marker (`tests/conftest.py`, audit 2.2).

## Open Follow-ups

- **PR #50** (audit 1.5 step 2, in review): facing-only blocks on the common
  move checks, one contact threshold.
- **#49:** comp's centre entry still treats raw face in front of Z0 as air.
  The DOC backstop refuses those programs, so nothing unsafe posts, but valid
  programs are refused (22 OD face-segment cases in the #41 review set; 19
  dome cases in the #48 probe).
- **Audit 3.1, step one only** (owner ruling 2026-12-14): extract one
  `generate_program` function that `scripts/regression/regen.py` and the
  tests call, instead of building a `ProgramTab()`. No further restructuring
  of `gui/program_tab.py`.
- **Audit 3.4 dropped** (owner ruling 2026-12-14): Generate stays on the GUI
  thread.
- **Audit 2.4:** make `hal/live_backend.py` HAL read/write failures visible.
  Machine-control; only after Z1, through the Gate.
- **#25:** contour toolpaths overhaul, after the campaign.
- **Tool sizes:** enter ISO code / IC / width on the cards (owner).

## Current Machine Configuration

### Mapping

| Function | HAL Mapping |
|---|---|
| Z motor | `stepgen.00`, Joint 1 |
| X motor | `stepgen.01`, Joint 0 |
| Z linear encoder | `encoder.00` |
| X linear encoder | `encoder.01` |
| Z MPG | `encoder.02` |
| X MPG | `encoder.03` |
| Spindle encoder | `encoder.04` |

### Motion Values (checked-in `industry-cam.ini`)

| Setting | X / Joint 0 | Z / Joint 1 |
|---|---:|---:|
| Joint max velocity | 1.7 in/s | 1.5 in/s |
| Axis max velocity | 1.7 in/s | 0.75 in/s |
| Stepgen max velocity | 1.8 in/s | 2.0 in/s |
| P | 125 | 60 |
| I | 0 | 0 |
| D | 0.002 | 0.005 |
| FF1 | 1.0 | 1.0 |
| DEADBAND | 0.00025 in | 0.0002 in |
| FERROR | 0.100 in | 0.200 in |
| MIN_FERROR | 0.050 in | 0.100 in |

The checked-in `industry-cam.ini` is the authoritative configuration. The
lathe's live copy may differ until the Gate reconciles it.

## Not Yet Commissioned

- Home switches, limit switches
- Physical jog buttons, Cycle Start/Stop buttons
- A hardware E-stop chain that drops drive power (R-013)
- Threading under load (R-004)
- Tight Z backlash / FERROR values (R-006)

## Next Machine Milestones

1. Z1, then the 2026-12-09 packet, then the 2026-12-14 packet (order above).
2. Spindle-synchronized threading, conservative first test: clear setup,
   light cut, 200-300 RPM, 16 TPI or finer, confirm index, sync, direction
   and following error, and record program, material, tool, RPM, result and
   error.

## Reference and Environment

- Evidence policy: `docs/decisions/ADR-002-evidence-reference-and-change-discipline.md`.
- `reference/INDEX.md` maps reference authority, scope and gaps. Mesa
  7i96S/7i85S manuals, NISTIR 6556 and a LinuxCNC `v2.9.6` source snapshot are
  checked in. The broader LinuxCNC snapshot reports `2.10.0~pre1` and is not
  authority for the 2.9.6 runtime on its own.
- The exact Linux runtime, Mesa firmware, motor, scale, spindle-encoder and
  tooling identities stay queued for the Linux/Claude acquisition session
  (`docs/prompts/linux-claude-reference-gap-acquisition.md`).
- Windows PC: the project `.venv` (Python 3.12, dev tools) and the twin venv
  (Python 3.11, the lathe's packages) exist. System Python is 3.15 and is not
  used for this project.
