#!/usr/bin/env python3
"""Build DEBUG_PLAN.pdf - the living plan for the 2026-12-08 debug campaign.

Edit the data below (status / note / log), then run:
    /usr/bin/python3 docs/debug-campaign/build_plan.py
It writes plan.html and DEBUG_PLAN.pdf next to this file (headless Chrome).

Status values:
    open     not started
    active   being worked on now
    review   implemented on a branch, awaiting suite / owner / machine check
    done     verified and merged (drawn crossed out)
    revised  scope changed by an owner decision (note says how)
    dropped  no longer needed (drawn crossed out, note says why)
"""

import html
import os
import subprocess
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

TITLE = "Industry-CAM Debug Campaign - Plan & Progress"
STARTED = "2026-12-08"
REVISION = 14  # bump on every rebuild that changes content

BASELINE = [
    ("Milestone (roll back here)",
     "tag lathe-milestone-2026-12-08 = code cca4831 + live tool.tbl + xvernier programs; "
     "lathe-milestone-2026-12-08-main = main ff97050; tarball "
     "~/linuxcnc/configs/backups/2026-12-08-milestone-industry-cam.tar.gz"),
    ("Test suite", "1544 passed / 2 failed (known: T4 VNMG R.032 vs R.025/R.03 arcs)"),
    ("Architecture check", "15 errors (= recorded baseline)"),
    ("GitHub sync", "local == GitHub; claude/zero-finish-allowance pushed 2026-12-08"),
    ("Campaign branch", "claude/debug-campaign = red-button cca4831 + remove-arrow-jog; all campaign work "
     "lands here, NOT on main (owner 2026-12-08). Worktree ~/linuxcnc/worktrees/debug-campaign"),
]

RULES = [
    "Reproduce first: every fix starts as a failing test or a saved probe.",
    "One claude/* branch per phase; claim paths on agent-sync before editing.",
    "Done = on claude/debug-campaign with suite green with LinuxCNC down + architecture check not worse + rs274 runs the generated programs.",
    "Machine checks only with the owner present; one-shot halcmd reads, never pollers; low speed.",
    "Anything outside this list goes to the Parking Lot, not into the current branch.",
]

# (id, priority, title, detail, status, note)
ITEMS = [
    # ---------------- Phase 0 ----------------
    ("PHASE", "0", "Hazards + stable baseline", "", "", ""),
    ("M0", "P0", "Mark pre-campaign state as a major milestone",
     "Annotated tags + config tarball before any change.", "done",
     "lathe-milestone-2026-12-08 pushed 2026-12-08"),
    ("A6a", "P0", "package_for_linux.py can rmtree the repo root",
     "R-003 still true. Guard or retire the script.", "done",
     "Retired: script + Kiro auto-run hook removed, docs point to Git deploy, R-003 closed (ec9e394)"),
    ("A6b", "P0", "Commissioning INI = Z runaway",
     "industry-cam-commissioning.ini uses the live HAL with +27093 / +5080 Z signs. Quarantine.", "done",
     "Moved to archive/commissioning-2026-05/*.DO-NOT-RUN with README (0ce0237)"),
    ("A6c", "P0", "Tuning tab writes stale defaults",
     "Never loads the INI at construction (step 8000, P 1000). Load on open; refuse save without it.", "done",
     "INI loaded at construction; fields start empty; Save/Apply disabled + refused until loaded; 4 tests (92abe91)"),
    ("E1", "P3", "Tests pinned to the live tool.tbl",
     "Use a fixture table so results don't depend on the machine's table (fixes the 2 known failures).", "done",
     "tests/fixtures/tool.tbl + tests/fixture_paths.py; suite with live VNMG table: 1564 passed / 0 failed (a6403a6)"),

    # ---------------- Phase 1 ----------------
    ("PHASE", "1", "Multi-block program assembly", "", "", ""),
    ("A1a", "P0", "2nd profile block's % ends the program",
     "LinuxCNC stops at the embedded %; preview still draws the rest. Confirmed with rs274.", "done", "One writer per program; % / M2 only at the file ends (11c7e4e)"),
    ("A1b", "P0", "End retract computed from block 1's position",
     "Runs after the inserted blocks -> diagonal rapid out through the bore.", "done", "Each block retracts from its own last position; program end belongs to the last block (11c7e4e)"),
    ("A1c", "P0", "Groove/thread/tool-change rapids ignore stock",
     "write_tool_change has no stock boundary (park X3 Z3 direct); groove stock size invented.", "done", "Thread/groove approach + depart along a clear line via park Z; no invented stock size (11c7e4e)"),
    ("A1d", "P1", "Duplicate N numbers across blocks",
     "Run-From N can land in the wrong block.", "done", "Unique N and O numbers. Also fixed: duplicate o9001 made the owner's Cap Screw program stop in LinuxCNC (11c7e4e)"),
    ("A1e", "P2", "Thread/groove-first program has no preamble/M2",
     "Fails safe (rs274 rejects) but unusable.", "done", "write_program_start / write_program_end for thread/groove first or last (11c7e4e)"),
    ("A2a", "P0", "Profile block tool number never synced",
     "Thread on T1 after finish on T4 gets no tool change.", "done", "Tool changes follow writer.loaded_tool; profile block number tracks its roughing tool (11c7e4e)"),
    ("A2b", "P0", "Grooving/parting panel Tool field ignored", "", "done", "Panel Tool field is the block's tool (11c7e4e)"),
    ("E2", "P1", "No test for multi-block assembly",
     "Write first: 2 profiles + groove + thread through rs274, assert PROGRAM_END + every block present.",
     "done", "tests/integration/test_multiblock_program.py: 8 cases via the real Program tab + rs274 (11c7e4e)"),

    # ---------------- Phase 2 ----------------
    ("PHASE", "2", "Safety net: fail closed, check what is emitted", "", "", ""),
    ("A4a", "P0", "Validator skips path at pass-type change",
     "Most roughing cuts / retracts are only end-point checked (post_planning_validator 63-71).", "done", "Every move's path checked from the previous end; rough feeds + pull-offs included (825d292)"),
    ("A4b", "P0", "Validated moves != emitted G-code",
     "Validate the writer output parsed back, incl. the combined program.", "done", "Emitted G-code checked by rs274: per-block gouge + WHOLE-program rapids with carried material (c2019f8). Shapely layer still checks planner moves (pre-check)"),
    ("A4c", "P0", "rs274 gouge/rapid gate fails open",
     "Any exception becomes a note; later blocks skipped.", "done", "CutRegionsUnavailable / any error = program error, not handed on (6c0b8ac)"),
    ("A4d", "P1", "Thread/groove sections + unknown tools never checked", "", "done", "Thread/groove/tool-change/block-to-block rapids checked; every loaded tool modelled (c2019f8)"),
    ("A4e", "P1", "Finish checked vs part.buffer(-.001); small-allowance check skipped",
     "Allows .002 dia gouge; allowance <= .002 not checked.", "done", "Margin .001 -> .0002 radius, overlap check for finish/cleanup; allowance <= .002 now checked (825d292)"),
    ("A4f", "P2", "Silent fallbacks: nose_clearance, zone booleans, finish-arc radius check", "", "done", "nose_clearance + zone_query raise; zone_builder fallbacks kept (err safe); finish-arc pre-check REVISED: reverted (false positives), rs274 covers emitted arcs (825d292)"),

    # ---------------- Phase 3 ----------------
    ("PHASE", "3", "Engine geometry", "", "", ""),
    ("A3", "P0", "Arc dipping below end vertex -> roughing gouge, SUCCESS",
     "Close the part at the deepest Z; assert single-face zones. Probe p7.py reproduces.", "done", "Closure drops to .002 below the deepest Z (kernel); a multi-region part raises (f48e6df)"),
    ("A5a", "P0", "ID with no pilot hole bores from solid", "Block the input.", "done", "ID profile with no pilot hole refused: drill first (b7de4c4)"),
    ("A5b", "P0", "X start > first diameter leaves an uncut lip", "Block or face it.", "dropped", "Owner 2026-12-09: leave it. By the 2026-11-12 convention stock is proud of Z0 only inside the face band; every saved ID program sets X start inside the bore"),
    ("D1", "P2", "Offset-contour roughing drops outer passes on kernel failure", "", "done", "Clip/offset/edge failures raise; split pass refused (was: roughing ended early / implicit feed across a gap) (83b5ab7)"),
    ("D2", "P2", "Contour pass silently truncated on chain gap", "", "done", "Chain by closest end within .0001; a real gap raises. Restored dropped tiny edges in 4 saved programs (83b5ab7)"),
    ("D3", "P2", "Face planner x_level = z_level (fake validated face moves)", "", "open", "Deferred: face motion is checked on the emitted G-code by rs274 (Phase 2); only the Shapely pre-check sees fake face moves"),
    ("D4", "P2", "Single diagonal contour exit blocks ball/convex parts", "", "open", "Deferred (feature): rapid routing around beads = arc strategy Phase 2"),
    ("D5", "P2", "Multi-face zones checked on first face only", "", "open", "Partly: finished part now must be one face (f48e6df). Multi-face roughing zones show as uncut material in the checks - deferred"),
    ("D6", "P2", "Stock-size check uses segment end points only", "", "dropped", "Already covered: arcs are split at their X/Z extremes on entry, so the end-point check sees the apex (tried a kernel check - redundant, reverted)"),
    ("D7", "P2", "Concave arc < nose radius raises instead of BLOCKED", "", "revised", "Fails safe today: ValueError -> Generate error dialog naming the arc and tool. Only message/BLOCKED-status polish left - deferred"),
    ("D8", "P2", "Tool reach check off for I/J 0/0 tools", "", "done", "Profile tool with I/J both 0 refused (tool reach could not be checked) (597667c)"),
    ("D9", "P2", "Custom/grooving card types get no nose comp on contours", "", "done", "Profile tool with no cutting hand (Custom/Grooving/Threading/Knurling type) and a nose radius refused (e0b0eb7)"),
    ("D10", "P3", "Centre overshoot X can exceed X soft limit with big TNR", "", "open", "Deferred: needs a nose R ~.0625+; owner's largest is R.032"),
    ("D11", "P2", "Parser ignores %, G76/G33, G91, G8", "Preview misdraws threading.", "open", "Deferred: preview only (G76/G33 drawn as rapids)"),

    # ---------------- Phase 4 ----------------
    ("PHASE", "4", "Runtime / operator interaction (sim, then machine with owner)", "", "", ""),
    ("B1", "P1", "Z arrow keys send axis 1 (Y)", "", "dropped",
     "Arrow-key jog removed (owner 2026-12-08) - branch claude/remove-arrow-jog dd28c25"),
    ("B2", "P1", "Arrow jog has no stop on focus loss / dialog", "", "dropped",
     "Arrow-key jog removed - dd28c25"),
    ("B3", "P1", "Arrow keys hijacked by focused touch-off widgets", "", "dropped",
     "Arrow-key jog removed - dd28c25"),
    ("B4", "P1", "Compound activation forces velocity mode", "", "review",
     "REVISED: owner accepts velocity mode. Explicit COMPOUND_JOG_MODE_INDEX = 4 (Medium) "
     "in hal/constants.py; activation always selects it; velocity pick no longer exits compound. "
     "on claude/debug-campaign (dd28c25) - suite green; awaiting owner GUI/machine check"),
    ("B5", "P1", "Long MDI (>~6 s) aborted; GUI frozen meanwhile", "", "review", "Sim-verified: old code stopped G1 Z-1 F6 at Z-.604 after 6.2 s; now returns in .3 s and finishes. Status poll returns idle MDI to MANUAL; tool change one block, no 60 s wait; touch-off must finish (d9196e1)"),
    ("B6", "P1", "GUI-thread blocking undermines red pause; resume halui-only", "", "review", "Backend thread watches the red button and pauses on its own channel, AUTO and MDI (sim-verified). Resume stays halui-only ON PURPOSE: a doubled resume could run past the next M0 (d9196e1)"),
    ("B7", "P1", "Tools tab Set X/Z ignores mm mode; raw MDI switch", "", "review", "Touch-off boxes show in/mm and send inches; refused while a program has work; rejection shown; MANUAL restored (d9196e1)"),
    ("B8", "P1", "Touch-off / tool change / MDI failures not shown", "", "review", "Shown in the error area with the reason (machine off, busy, rejected, not finished) - sim-verified (d9196e1)"),
    ("B9", "P1", "LinuxCNC errors drained by other polls, never displayed", "", "review", "Errors queued until the status poll shows them (+N earlier) (d9196e1)"),
    ("B10", "P1", "Mesa watchdog not in E-stop chain; verify E-stop cuts drive power", "", "review", "HAL: watchdog.has_bit OR button -> estop-latch (e92b9cc); after a bite Reset refused until restart. Owner 2026-12-09: E-stop is software-only via the Mesa (no relay on drive power) - RISK_REGISTER R-013, hardware item in the Parking Lot"),
    ("B11", "P2", "Override knobs dead near program end", "", "review", "count-enable also while in AUTO (halui.mode.is-auto; names sim-checked) (e92b9cc)"),
    ("B12", "P1", "Tuning/HAL Monitor halcmd subprocess storm", "Freeze risk.", "review", "Confirmed in sim: 2.9 returns dicts (NAME/VALUE/DIRECTION/TYPE) - every read fell back to halcmd. Now read in-process, 20 ms snapshot, no subprocess (d9196e1)"),
    ("B13", "P2", "HAL component creation failure is silent", "", "review", "Logged + shown (restart LinuxCNC); halcmd net timeout (d9196e1)"),
    ("B14", "P3", "AXIS_X MAX_VELOCITY 1.8 > JOINT_0 1.7", "", "review", "AXIS_X 1.7 (e92b9cc): X rapids ~6% slower"),

    # ---------------- Phase 5 ----------------
    ("PHASE", "5", "File and state integrity", "", "", ""),
    ("C1", "P1", "Program Save writes stale .ngc next to new JSON", "", "review", ".ngc only for a program generated from the saved fields; a changed part with no program moves the old .ngc to .ngc.stale (not deleted); atomic writes (714c4b9)"),
    ("C2", "P1", "Edit Save overwrites previously opened file", "", "review", "Generated program has no path (Save asks); never G-code over a .json - opening a conversational file used to make Save overwrite the .json (714c4b9)"),
    ("C3", "P1", "Run tab / Run-From use stale cached file text", "", "review", "File hash checked at Cycle Start / Run From / tab shown: changed file reloaded + reopened in LinuxCNC, not started (714c4b9)"),
    ("C4", "P2", "Run tab poll only while visible", "", "review", "Polls while hidden until the run ends (714c4b9)"),
    ("C5", "P2", "Run-From doesn't check machine on / busy", "", "review", "Fresh poll; refused unless machine on and stopped (714c4b9)"),
    ("C6", "P2", "Tool card commit on unchanged value -> table rewrite + G43", "", "review", "NumericField emits only real edits; also fixed: in mm an unchanged field re-saved a rounded inch value (714c4b9)"),
    ("C7", "P2", "Tools tab empty if controller table check fails", "", "review", "Still fail-closed; shown in the ribbon + table label: NOT LOADED - press Load (714c4b9)"),

    # ---------------- Phase 6 ----------------
    ("PHASE", "6", "Hygiene", "", "", ""),
    ("E3", "P3", "Unbounded tool.tbl.bak.N (210); backups/ + reference/ tracked", "", "review", "50 kept beside the table, older MOVED to backups/tool-table/ (never deleted). backups/ + reference/ stay tracked: reference/ holds owner docs and untracking deletes both from the live folder at checkout (b7a7a1c)"),
    ("E4", "P3", "Stale scripts/_*.py", "", "review", "Moved to archive/scripts-2026-05 with DO-NOT-RUN README (b7a7a1c)"),
    ("E5", "P3", "hal/constants.py stale values still used", "", "review", "Reads the INI (hal/ini_values.py); encoder map fixed; graph envelope uses the real Z span. Live motion never used them (b7a7a1c)"),
    ("E6", "P3", "Stale docs (R-002, CLAUDE.md gpio table, CURRENT_STATE)", "", "review", "R-002 closed/R-013 (714c4b9); CLAUDE.md, CURRENT_STATE; Help tables from the INI and the unsafe \"negate ENCODER_SCALE\" advice removed (b7a7a1c)"),
    ("E7", "P3", "Misc: SUBROUTINE_PATH, atomic INI writes, encoder DPLL, G-code header version", "", "review", "SUBROUTINE_PATH off; atomic INI; Z FERROR graph limits; engine commit in header; G21 w/o N; one state-chip producer; dead G10 L1 path removed. Encoder DPLL -> machine A/B test (Parking Lot) (b7a7a1c)"),

    # ---------------- Phase 7 ----------------
    ("PHASE", "7", "Conclusion: deploy to the live lathe (owner)", "", "", ""),
    ("Z1", "--", "Owner checks out claude/debug-campaign on the live checkout",
     "Claude prompts at campaign end with: pre-flight (tool.tbl + xvernier .ngc carried, commissioning "
     "files move to archive/), restart steps, machine-check list, rollback tag lathe-milestone-2026-12-08.",
     "open", "Owner decision 2026-12-08: live checkout moves only after the campaign"),
]

MACHINE_TESTS = [
    "Jog: no arrow-key jogging; handwheels jog in every mode; Manual tab has no Speed row.",
    "Compound slide: activating it selects Medium; a taper and an arc in Medium look right; picking another mode keeps compound on.",
    "Tuning tab (commissioning): opens with the INI's values (not 8000 / P 1000); Save/Apply disabled until loaded. Do NOT press Save unless intended.",
    "Red cycle-pause button (cca4831, never machine-run): pause/resume during a program, incl. while Generate is busy.",
    "Multi-block program (e.g. Cap Screw: profile T4 + thread T2): air-cut above the part - block-end retract to park, M0 tool change, thread approach along X1.05/clear line, single M2 at the end.",
    "Any saved program: regenerate and compare with the old .ngc before cutting (corpus shows identical motion except tiny restored edges in offset-roughing programs).",
    "Hemisphere Test with the VNMG T4 now generates (a562ebe): air cut first - 36 rapids brush <= .0020 of material (limit .003); roughing relies on the nose clearing a sloped surface the imaginary tip dips into.",
    "Programs with GROOVE / THREAD blocks: approach and departure along the clear line (X = largest stock dia + .050, or inside the pilot) - watch the first one.",
    "LinuxCNC starts with the Phase 4 HAL (e92b9cc). One-shot: halcmd show pin hm2_7i96s.0.watchdog.has_bit (FALSE). E-stop press/Reset still work.",
    "E-stop wiring (owner): with the button pressed, do the drives lose power, or is the stop software-only?",
    "Long MDI: G1 Z-.5 F3 (10 s, air) runs to the end; GUI stays live; handwheels jog again right after.",
    "Red button: pauses an MDI move and a program, also while Generate is busy; green resumes.",
    "Override knobs (X MPG feed, Z MPG rapid) still respond on the last moves of a short program.",
    "Manual tab: touch-off with machine off -> error shown; tool change T n -> T and G43 applied. Tools tab Set X in MM mode: 25.4 mm = 1.000 in.",
    "Tuning tab graph is live; one-shot pgrep -c halcmd = 0 with the tab open. X rapid now 1.7 in/s.",
    "Files: save a program, edit a field, save again -> the old .ngc becomes .ngc.stale with a message; Generate + Save writes a new .ngc. Load a program in Run, re-save it from Program/Edit, press Cycle Start -> 'changed on disk, reloaded'; press again to run.",
    "Tools tab: clicking in and out of a wear field (no change) does not rewrite tool.tbl (no new tool.tbl.bak.N).",
    "First tool edit after deploy: ~160 old tool.tbl.bak.N move into backups/tool-table/ (50 newest stay).",
    "Help tab: Axis Limits / PID pages show the INI values. G-code header has an '; Engine: claude/debug-campaign@...' line.",
]

PARKING_LOT = [
    "Encoder DPLL timer (hm2 encoder.timer-number 1): A/B test with halscope on pid.x.error before changing - affects loop timing.",
    "Deferred perf: live material removal runs Shapely on the GUI thread (G16); superseded material workers not cancelled (G18).",
    "HARDWARE (owner): E-stop is software-only through the Mesa card - add a safety relay / 2nd NC contact that drops the 48 V drive supply or enables, independent of the PC (RISK_REGISTER R-013).",
    "Drilling-cycle branches (feat/drilling-cycles-phase1/2/2b) on GitHub, unmerged.",
    "Live checkout still on claude/red-button-via-gui; moving it to claude/debug-campaign is the owner's call.",
    "PR #7/#8 superseded (close); PR #9 docs open.",
    "Multi-block: thread/groove blocks use the FIRST profile block's park; profile blocks use their own. Different parks per block are not reconciled.",
    "Multi-block: ID clear line assumes the pilot hole runs at least as deep as the ID groove/thread.",
    "Nothing refuses an OD-orientation tool (Q1/Q2/Q6) for an ID groove or ID thread (the rapid check catches the collision, but late and cryptically).",
    "Hemisphere Test with the VNMG T4: roughing pass ends inside the finished part (already blocked) - engine issue for Phase 3.",
    "Test Run Program (reference, T99 QCTP master) can no longer be sent to Edit/Run: the check needs tool geometry.",
]

LOG = [
    ("2026-12-08", "Audit complete; plan created. Milestone tags pushed."),
    ("2026-12-08", "Owner: remove arrow-key jogging; velocity (Medium) OK for compound, make it explicit. "
                   "Plan to be hosted on GitHub (branch docs/debug-campaign)."),
    ("2026-12-08", "claude/remove-arrow-jog dd28c25: arrow jog + dead Speed row removed; "
                   "COMPOUND_JOG_MODE_INDEX added. B1-B3 dropped, B4 revised -> review."),
    ("2026-12-08", "Full suite on claude/remove-arrow-jog: 1553 passed / 0 failed (committed tool.tbl). "
                   "Fixed a test-isolation issue in the new compound tests."),
    ("2026-12-08", "Owner: combine red-button + remove-arrow-jog on one branch (claude/debug-campaign), not main; "
                   "continue Phase 0 there."),
    ("2026-12-08", "Phase 0 complete: A6a ec9e394, A6b 0ce0237, A6c 92abe91, E1 a6403a6. Suite (live VNMG table) "
                   "1564/0; architecture 15 errors (baseline)."),
    ("2026-12-08", "Owner: live checkout moves to claude/debug-campaign only at campaign end (Z1). Phase 1 started."),
    ("2026-12-08", "Phase 1 complete (11c7e4e). Found: the owner's real 2-block Cap Screw program never ran past its tool "
                   "change in LinuxCNC (duplicate O-word o9001) - now runs to M2. Suite 1572/0; corpus: single-block "
                   "motion identical to the milestone. Architecture 15 (baseline)."),
    ("2026-12-08", "Phase 2 complete (6c0b8ac, c2019f8, 825d292). 26 corpus/owner programs (live table): only change = "
                   "Test Run Program (T99, no tool geometry) now blocked; no motion change anywhere. Suite 1586/0. "
                   "Also fixed: material worker QThread destroyed while running (aborted the process)."),
    ("2026-12-08", "Phase 3 in progress: A3 f48e6df, A5a b7de4c4, D1/D2 83b5ab7. A5b left for owner (convention). Owner away "
                   "from the machine: continue offline, machine checks collected in 'Needs testing at the machine'."),
    ("2026-12-08", "a562ebe: validator waives a comp-off roughing 'gouge' when the real nose is clear - unblocks Hemisphere "
                   "+ VNMG (imaginary-tip false positives). e0b0eb7 D9, 597667c D8. D6 dropped (already covered). D3/D4/D5/"
                   "D7/D10/D11 deferred: none can cut wrong today. Suite 1596/0; 26 programs: only Hemisphere changed (now generates)."),
    ("2026-12-08", "Note: plan revisions 5, 6 and the first r10 commit (98cc5e5) carried no content change (script edit failed, "
                   "commit ran anyway). Fixed by gating the commit on the edit."),
    ("2026-12-09", "Owner: A5b leave it. Phase 4 started (offline-first; sim/machine checks go to the machine list)."),
    ("2026-12-09", "Phase 4 (d9196e1, e92b9cc): B5-B14 implemented. Stock lathe sim (headless, timeout-bounded) confirmed the B5 abort "
                   "and the fix, the red-button watcher in MDI/AUTO, B8 messages, B12 dict pins, halui pin names. Suite 1624/0; "
                   "architecture 15 (baseline). Machine checks added."),
    ("2026-12-09", "Owner: E-stop wired through the Mesa only (no drive-power relay) -> R-013 + Parking Lot. Phase 5 (714c4b9): C1-C7; "
                   "also found: Edit-tab Save could write G-code over a conversational .json; metric display re-saved rounded "
                   "tool values. Suite 1643/0; architecture 15."),
    ("2026-12-09", "Phase 6 (b7a7a1c): E3-E7. Suite 1653/0; architecture 15. Campaign code complete - Z1 (owner deploy) prompted."),
]

# ---------------------------------------------------------------------------

STATUS_STYLE = {
    "open":    ("OPEN", "#555", "#eee"),
    "active":  ("ACTIVE", "#fff", "#1f6feb"),
    "review":  ("REVIEW", "#000", "#f2c94c"),
    "done":    ("DONE", "#fff", "#2da44e"),
    "revised": ("REVISED", "#fff", "#8250df"),
    "dropped": ("DROPPED", "#fff", "#888"),
}


def e(s):
    return html.escape(s)


def build_html():
    counts = {}
    for it in ITEMS:
        if it[0] != "PHASE":
            counts[it[4]] = counts.get(it[4], 0) + 1
    summary = " &middot; ".join(f"{STATUS_STYLE[k][0]} {v}" for k, v in counts.items())
    rows = []
    for iid, pri, title, detail, status, note in ITEMS:
        if iid == "PHASE":
            rows.append(f'<tr class="phase"><td colspan="4">Phase {e(pri)} &mdash; {e(title)}</td></tr>')
            continue
        label, fg, bg = STATUS_STYLE[status]
        struck = status in ("done", "dropped")
        cls = ' class="struck"' if struck else ""
        box = "&#9745;" if struck else "&#9744;"
        body = f"<b>{e(title)}</b>"
        if detail:
            body += f"<br><span class=d>{e(detail)}</span>"
        if note:
            body += f'<br><span class=n>&rarr; {e(note)}</span>'
        rows.append(
            f"<tr><td class=id>{box} {e(iid)}</td><td class=p>{e(pri)}</td>"
            f"<td{cls}>{body}</td>"
            f'<td><span class=badge style="color:{fg};background:{bg}">{label}</span></td></tr>')
    base = "".join(f"<tr><td class=k>{e(k)}</td><td>{e(v)}</td></tr>" for k, v in BASELINE)
    rules = "".join(f"<li>{e(r)}</li>" for r in RULES)
    park = "".join(f"<li>{e(p)}</li>" for p in PARKING_LOT)
    mtests = "".join(f"<li>&#9744; {e(t)}</li>" for t in MACHINE_TESTS)
    log = "".join(f"<tr><td class=k>{e(d)}</td><td>{e(t)}</td></tr>" for d, t in LOG)
    built = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(TITLE)}</title>
<style>
@page {{ size: Letter; margin: 14mm 12mm; }}
body {{ font-family: Inter, "DejaVu Sans", sans-serif; font-size: 9.5pt; color: #1b1b1b; }}
h1 {{ font-size: 16pt; margin: 0 0 2pt; }}
h2 {{ font-size: 11.5pt; margin: 12pt 0 4pt; border-bottom: 1px solid #ccc; }}
.meta {{ color: #666; font-size: 8.5pt; }}
table {{ border-collapse: collapse; width: 100%; }}
td {{ padding: 3pt 4pt; vertical-align: top; border-bottom: 1px solid #e6e6e6; }}
tr {{ page-break-inside: avoid; }}
tr.phase td {{ background: #f3f5f8; font-weight: 700; padding-top: 6pt; border-bottom: 1px solid #bbb; }}
td.id {{ white-space: nowrap; font-family: "JetBrains Mono", monospace; width: 52pt; }}
td.p {{ width: 18pt; font-weight: 600; }}
td.k {{ white-space: nowrap; color: #555; width: 120pt; }}
.d {{ color: #555; }}
.n {{ color: #5a3fc0; }}
.struck b, .struck .d {{ text-decoration: line-through; color: #999; }}
.badge {{ font-size: 7.5pt; font-weight: 700; padding: 1pt 4pt; border-radius: 3pt; white-space: nowrap; }}
ul {{ margin: 2pt 0 0 14pt; padding: 0; }}
</style></head><body>
<h1>{e(TITLE)}</h1>
<div class=meta>Started {STARTED} &middot; revision {REVISION} &middot; built {built} &middot;
source: docs/debug-campaign/build_plan.py (branch docs/debug-campaign)</div>
<div class=meta>{summary}</div>
<h2>Baseline</h2><table>{base}</table>
<h2>Ground rules</h2><ul>{rules}</ul>
<h2>Items</h2>
<div class=meta>P0 silent wrong motion / gouge / crash &middot; P1 runtime &amp; operator &middot;
P2 correctness &middot; P3 hygiene. Crossed out = done or dropped.</div>
<table>{''.join(rows)}</table>
<h2>Needs testing at the machine (owner present, low speed / air cut)</h2><ul style="list-style:none;margin-left:4pt">{mtests}</ul>
<h2>Parking lot (not in scope unless the owner pulls it in)</h2><ul>{park}</ul>
<h2>Progress log</h2><table>{log}</table>
</body></html>"""


def main():
    html_path = os.path.join(HERE, "plan.html")
    pdf_path = os.path.join(HERE, "DEBUG_PLAN.pdf")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(build_html())
    subprocess.run(
        ["google-chrome", "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
         f"--print-to-pdf={pdf_path}", "file://" + html_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    print(pdf_path)


if __name__ == "__main__":
    main()
