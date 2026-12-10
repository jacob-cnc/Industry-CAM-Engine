# Current Project State

**Last consolidated:** 2026-06-11 (debug-campaign addendum 2026-12-09 below)
**Repository baseline:** `main` through the reference-governance handoff
**Source:** Checked-in configuration and session notes through 2026-05-26, plus
reference-governance work through 2026-06-11

This document is the concise cross-machine status summary. Update it after
meaningful commissioning, deployment, or architecture changes.

## Status Vocabulary

- **Software-verified:** Confirmed by automated or offline testing.
- **Machine-verified:** Confirmed on the physical lathe.
- **Observed:** Seen or measured once; may need repeatable verification.
- **Unverified:** Designed or implemented but not sufficiently tested.

## System Summary

Industry CAM Engine is a conversational CAM system and LinuxCNC GUI for a
two-axis CNC lathe. It supports offline Windows development and online LinuxCNC
machine control.

The software is organized around:

- Kernel-driven geometry with Build123d/OCCT
- Shapely runtime safety validation
- OD and ID lathe toolpath planning
- G-code generation and visualization
- PyQt5 operator GUI
- Live and mock LinuxCNC backends

## Software Status

| Area | Status | Notes |
|---|---|---|
| OD staircase roughing | Software-verified | Compared against NX ground truth |
| OD contour roughing | Software-verified | Compared against NX ground truth |
| ID staircase roughing | Software-verified | Compared against NX ground truth |
| ID contour roughing | Unverified | Architecture exists; needs ground truth |
| Cleanup and finish passes | Software-verified | OD and ID ground-truth comparisons exist |
| Three validation gates | Implemented | Does not yet model remaining uncut material |
| G-code visualization/playback | Implemented | Material removal visualization disabled |
| Program arc preview | Known defect | Can render the wrong sweep/full circle |
| Manual/Run/Tools/Setup/Help GUI | Implemented | Some documentation still calls Run/Help future |
| Material removal simulation | Shelved | Data exists; GUI rendering was misleading |
| Automated tests | Previously reported passing | Not independently run during this consolidation |
| CI | Not configured | No `.github` workflow currently exists |

## Machine-Verified State

Based on the latest commissioning notes:

- Both axes move under LinuxCNC control.
- X and Z linear encoders provide feedback in the correct direction.
- X and Z MPG handwheels work.
- Spindle encoder reads.
- Physical E-stop input is connected.
- Manual operation is stable with the settled May 26 tuning values.
- 2026-11-08: Tools-tab Set X/Set Z set the G54 origin (`G10 L20 P1`) and MPG
  jogging continues immediately afterward. Ribbon shows LinuxCNC task mode.
  MPG jog-counts are routed directly in `industry-cam.hal`; `postgui.hal` is not
  loaded by this config. See `session-notes/2026-11-08-touchoff-mode-indicator-gui-fit.md`.
- 2026-11-08: Compound slide (linear + arc) routes through an s32 mux in
  `industry-cam.hal` with a jump-free inhibit gate; machine-verified. Controller
  starts `G7 G18`; DRO X displays diameter; Set X and wear `G10 L1` are sent in G7.
  See `session-notes/2026-11-08-compound-slide-routing.md`.
- 2026-11-08 (lathe-tested-2026-11-08c): controller starts G7 G18, keeps the
  commanded spindle on through M6, spindle at-speed uses a 0.5x-2x rev/s window
  (gearbox "64" = 80 RPM measured); soft limits X -0.05..4.25 r, Z +/-5 around the
  power-up/home-in-place reference; program load no longer forces AUTO; GUI
  returns to MANUAL (and G7 G18) when no program work remains (program_busy);
  ID passes use G41, OD G42; roughing G40 with per-pass compensated contours;
  tool orientation Q per LinuxCNC Fig 2.16 (T1 boring bar Q3); green button =
  start/resume, red = pause. GCH bore program ran cleanly (air).
  Software-verified only: tool-offset persistence (radius in tool.tbl), the
  runtime tool-check pause on the lathe, G7 G18 restore after M2.
  Session notes 2026-11-08-*.md.

## Debug Campaign 2026-12-08 / 09 (branch `claude/debug-campaign`)

Plan and progress: `docs/debug-campaign/DEBUG_PLAN.pdf` on branch
`docs/debug-campaign`. Rollback tag: `lathe-milestone-2026-12-08`. Software-
verified (suite 1650+ green, LinuxCNC stock lathe sim where noted); machine
checks pending, listed in the plan.

- Arrow-key jogging removed; compound slide runs in Medium (`COMPOUND_JOG_MODE_INDEX`).
- Multi-block programs: one writer, one program end, tool changes from the tool
  actually loaded, groove/thread approach along a clear line.
- Generate checks fail closed; whole-program rapid check with carried material.
- Arc-dip gouge, ID without pilot, handless / angle-less profile tools refused.
- An OD-orientation tool (Q1/Q2/Q6) on an ID profile, ID groove or ID thread is
  refused at the block before planning (F5, `validate_id_block_tool`;
  software-verified only). Tools-tab types "Grooving/Parting" (OD: Q2, Q1, Q6)
  and "Grooving Internal" (ID: Q3, Q4, Q8).
- Grooving (F18, software-verified only): the program drives the corner the
  tool's Q names, placed on the matching groove edge with the tool table's
  blade width (chuck-side Q2/Q3, tailstock-side Q1/Q4, centre Q6/Q8). This
  moved OD grooves cut with Q2/Q6 tools. A groove block is refused unless its
  tool is a grooving type with a blade width no wider than the groove; the
  groove panel shows that tool-table width read-only. R-015 closed; R-016
  (blade width not swept by the rapid check) open.
- ID groove and ID thread blocks have a Pilot Depth (the Z of the pilot's
  bottom; blank = drilled through, as every program saved before F6 loads). A
  block whose deepest Z, as the G-code prints it, is below its Pilot Depth is
  refused before it is planned (F6, `validate_id_pilot_depth`; equal passes;
  software-verified only). An ID groove is measured on the same groove result
  the writer emits (`planners.grooving_planner.groove_plunges`: the blade's
  interval at each plunge for the Q's point; audit 1.1). Open: R-017 (ID
  profiles and the rapid check still treat the pilot as through).
- Runtime: non-blocking MDI (long moves no longer aborted - sim), red-button
  watcher thread, failures and LinuxCNC errors shown, Tuning tab reads HAL pins
  in-process (no halcmd storm), watchdog in the E-stop latch, override knobs live
  in AUTO, AXIS_X MAX_VELOCITY 1.7.
- Files: no stale .ngc on save (.ngc.stale), Edit tab never saves over the
  opened file or a .json, Run tab reloads a changed file before starting.
- Hygiene: tool.tbl backups bounded (50 beside the table, older moved to
  backups/tool-table/), old scripts and commissioning INI in `archive/`,
  hal/constants.py and Help tables read the INI, engine commit in G-code header.
- E-stop is software-only through the Mesa card (RISK_REGISTER R-013).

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

### Settled Motion Values

| Setting | X / Joint 0 | Z / Joint 1 |
|---|---:|---:|
| Joint max velocity | 1.7 in/s | 1.5 in/s |
| Axis jog max velocity | 1.8 in/s | 0.75 in/s |
| Stepgen max velocity | 1.8 in/s | 2.0 in/s |
| P | 125 | 60 |
| I | 0 | 0 |
| D | 0.002 | 0.005 |
| FF1 | 1.0 | 1.0 |
| FERROR | 0.100 in | 0.200 in |
| MIN_FERROR | 0.050 in | 0.100 in |

The checked-in `industry-cam.ini` is the authoritative detailed configuration.

## Not Yet Commissioned

- Home switches
- Limit switches
- Physical jog buttons
- Cycle Start/Stop buttons
- Hardware E-stop participation in the active HAL estop net
- Threading under load
- Tight Z backlash/FERROR values

## Next Machine Milestone

Validate spindle-synchronized threading with a conservative first test:

- Clear setup and light cut
- 200-300 RPM
- 16 TPI or finer initially
- Confirm encoder index, synchronization, direction, and following error
- Record exact program, material, tool, RPM, result, and observed error

## Immediate Project Priorities

1. Establish the Windows Codex PC development environment: Python, project
   dependencies, architecture checks, and full tests.
2. During the next Linux/Claude session, run
   `docs/prompts/linux-claude-reference-gap-acquisition.md`; keep this queued
   across unrelated intervening sessions.
3. Establish safe, repeatable deployment and rollback.
4. Validate threading on the physical lathe.
5. Add remaining-material rapid validation.
6. Fix Program-tab arc preview.
7. Reconcile stale machine and feature documentation.
8. Add automated CI once a reproducible test environment is defined.

## Reference and Environment Status

- Reference/evidence policy is recorded in
  `docs/decisions/ADR-002-evidence-reference-and-change-discipline.md`.
- `reference/INDEX.md` maps reference authority, scope, limitations, and
  unresolved acquisition gaps.
- Official Mesa 7i96S/7i85S manuals, NISTIR 6556, and a targeted LinuxCNC
  `v2.9.6` source snapshot are checked in.
- The existing broader LinuxCNC snapshot reports `2.10.0~pre1` and must not be
  treated alone as authority for the documented `2.9.6` machine runtime.
- Exact Linux runtime/package, Mesa firmware, motor, scale, spindle-encoder, and
  installed-tooling identities remain queued for the Linux/Claude acquisition
  session.
- Python and project development dependencies are not yet installed/on PATH on
  the Windows Codex PC.
