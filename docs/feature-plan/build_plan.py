#!/usr/bin/env python3
"""Build FEATURE_PLAN.pdf - the living plan for feature work after the 2026-12 debug campaign.

Edit the data below (status / note / log), then run:
    /usr/bin/python3 docs/feature-plan/build_plan.py
It writes plan.html and FEATURE_PLAN.pdf next to this file (headless Chrome).

Status values:
    proposed  suggested by Claude, waiting for the owner to pick it
    open      owner picked it, not started
    active    being worked on now
    review    implemented on a branch, awaiting suite / owner / machine check
    done      verified and merged (drawn crossed out)
    revised   scope changed by an owner decision (note says how)
    dropped   owner declined or no longer needed (drawn crossed out, note says why)
"""

import html
import os
import subprocess
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

TITLE = "Industry-CAM Feature Plan - after the debug campaign"
STARTED = "2026-12-09"
REVISION = 1  # bump on every rebuild that changes content
PDF_NAME = "FEATURE_PLAN.pdf"
SOURCE = "docs/feature-plan/build_plan.py (branch docs/feature-plan)"

BASELINE = [
    ("Starting point", "claude/debug-campaign b7a7a1c (Phases 0-6 done, waiting for the Z1 deploy and machine "
     "test). Suite 1653 passed / 0 failed; architecture 15 errors (baseline)."),
    ("Rollback", "tag lathe-milestone-2026-12-08. A new milestone tag is made when the owner picks the first "
     "items, before any feature work starts."),
    ("Branching", "Feature branches start from claude/debug-campaign, not main, so fixes from the machine test "
     "merge in without conflicts. Nothing here merges to main without the owner."),
    ("Already unmerged on GitHub", "feat/drilling-cycles-phase1/2/2b (owner, 2026-11-21), "
     "feat/jog-speed-extra-slow-preset (owner), fix/qsettings-test-isolation (owner), "
     "claude/zero-finish-allowance (one-pass programs, 2026-11-19)."),
]

RULES = [
    "Owner picks: nothing below starts until its status is OPEN. PROPOSED means suggested only.",
    "While the machine test is pending, only work that the suite, rs274 and the stock lathe simulator can "
    "verify. Do not touch the HAL, the INI or hal/live_backend.py; machine-test fixes need those files.",
    "One claude/* branch per item or small group. Claim paths on agent-sync before editing.",
    "Done = suite green with LinuxCNC down, architecture check no worse, rs274 runs every generated program, "
    "and for motion features an air cut with the owner present.",
    "Not proposed again (owner declined earlier): per-block retract value, setup sheet, air-cut mode, "
    "run-from-pass list, segment undo, measured-diameter wear helper, implicit facing cycle.",
]

ITEMS = [
    ("PHASE", "1", "Land finished work that is waiting on branches (sim/suite only)", "", "", ""),
    ("F1", "P1", "Drilling cycles - integrate the owner's three drilling branches",
     "Built 2026-11-21 (spec .kiro/specs/drilling-cycles; tasks 1-8 done): on-center drilling with explicit "
     "G0/G1/G4 pecks along Z (no G83, which drills along Y in G18), a Program-tab panel, drill tools on the "
     "Tools tab and a drill outline. Work: merge onto the campaign base (one conflict, gui/program_tab.py); "
     "check it against campaign rules (clear-line approach and departure, Generate rapid-collision check, "
     "tool-change park, engine header, M1 before the block); rs274 and sim runs; add the air-cut steps to the "
     "machine list. Size M.", "proposed", ""),
    ("F2", "P2", "One-pass programs (allowance 0 / allowance = whole removal)",
     "claude/zero-finish-allowance merges cleanly. It is for the owner's .193 to .194 bore job (allowance .001 "
     "= finish tool at finish feed). Work: re-run the suite on the campaign base and check the new paths with "
     "the material sweep. Size S.", "proposed", ""),
    ("F3", "P3", "QSettings test isolation",
     "fix/qsettings-test-isolation merges cleanly; the suite stops touching the real settings store. Size S.",
     "proposed", ""),
    ("F4", "P2", "Extra Slow MPG jog preset - needs an owner decision first",
     "The branch merges cleanly but changes what the jog-mode indexes mean: index 4 becomes a new, faster "
     "Medium. COMPOUND_JOG_MODE_INDEX = 4 and DEFAULT_JOG_MODE_INDEX would silently change speed. Owner picks "
     "which preset compound and startup use. It changes industry-cam.hal, so it waits until after the machine "
     "test and needs a machine check. Size S.", "proposed", ""),

    ("PHASE", "2", "Program safety: clear refusals instead of late or missing ones", "", "", ""),
    ("F5", "P1", "Refuse an OD-orientation tool on an ID groove or ID thread",
     "Today a Q1/Q2/Q6 tool on an ID block is caught only by the rapid check, late and with a cryptic message. "
     "Refuse it at the block with a plain message naming the tool and the orientation it needs. Size S.",
     "proposed", ""),
    ("F6", "P1", "ID groove/thread deeper than the pilot hole",
     "The ID clear line assumes the pilot runs at least as deep as the groove or thread. Check the block depth "
     "against the pilot depth and refuse with the numbers. Size S.", "proposed", ""),
    ("F7", "P2", "Per-block park for thread and groove blocks",
     "Thread and groove blocks use the first profile block's park; profile blocks use their own. Give each "
     "block its own park (or one program park) and check the move between them. Size M.", "proposed", ""),
    ("F8", "P1", "Boring-bar minimum bore check",
     "No check models the bar body. With the .180 min-bore carbide bar in a .1875 pilot, a back-of-bar rub is "
     "invisible to every gate. Add a Min bore field to boring tools and refuse a block whose pilot or path is "
     "smaller. grooving_planner's pilot - .050 clear line has the same gap. This is a check only, not the "
     "per-block retract the owner declined. Size M.", "proposed", ""),
    ("F9", "P3", "Reference programs that use T99 (QCTP master) can be sent to Edit/Run again",
     "The Generate check now needs tool geometry, so Test Run Program is refused. Either give T99 a geometry "
     "or let the check skip a reference tool explicitly. Size S.", "proposed", ""),

    ("PHASE", "3", "Responsiveness on the N150", "", "", ""),
    ("F10", "P2", "Live material removal off the GUI thread",
     "Deferred from the campaign (G16/G18): live removal runs Shapely on the GUI thread during a run, and "
     "superseded material workers are not cancelled. Move it to a worker with cancel, and measure GUI frame "
     "time before and after in the sim. Size M.", "proposed", ""),

    ("PHASE", "4", "Bigger features with written plans (owner said earlier: plan only, not yet built)", "", "", ""),
    ("F11", "P2", "DXF import into the Program tab",
     "Phase 1 of docs/handoffs/2026-11-12-part-model-and-import-plan.md: read the half-section revolve sketch "
     "into today's segment table. Import does not set the stock (owner). Fillets and chamfers become corner "
     "breaks only when they come out exact. Size L.", "proposed", ""),
    ("F12", "P3", "STEP import", "Same plan: build the profile from faces of revolution (a boolean section "
     "gives B-splines). After F11. Size L.", "proposed", ""),
    ("F13", "P3", "Uncut regions: second-tool rest machining",
     "Arc Phase 2. Today an unreachable stretch is left uncut with a warning that suggests inserts. Offer a "
     "follow-up block for the suggested tool that cuts only what is left, with rapids routed around beads. "
     "Size L.", "proposed", ""),

    ("PHASE", "5", "At the machine (owner present; after the Z1 test)", "", "", ""),
    ("F14", "P1", "E-stop drive-power relay (hardware, R-013)",
     "A safety relay or second NC contact that drops the 48 V drive supply or enables, independent of the PC. "
     "Owner hardware item; Claude can draft the wiring and the HAL/ladder check.", "proposed", ""),
    ("F15", "P2", "Home and limit switches",
     "Wire TB3 P1-P4, switch the HAL from .in_not to .in for homing, set the homing sequence, and turn soft "
     "limits into real ones. Owner wiring first.", "proposed", ""),
    ("F16", "P3", "Encoder DPLL A/B test", "halscope pid.x.error with timer-number 0 vs 1 on the same X move; "
     "change the HAL only if it helps.", "proposed", ""),
    ("F17", "P3", "Z vernier", "Plan docs/handoffs/2026-11-11-z-vernier-plan.md. Only after the X vernier "
     "is un-parked (the mount flexes +/-.0008).", "proposed", ""),
]

MACHINE_TESTS = [
    "F1 drilling: air cut a peck cycle above the part (approach, pecks, chip-break retracts, departure), then "
    "drill soft material at low feed.",
    "F2 one-pass: air cut, then the .194 bore with the allowance .001 form.",
    "F4 jog presets: every preset on both handwheels; compound at the chosen preset.",
]

PARKING_LOT = [
    "Nothing yet.",
]

LOG = [
    ("2026-12-09", "Plan written while the debug campaign waits for its machine test. All items PROPOSED; "
                   "owner to pick. Trial merges onto claude/debug-campaign: drilling 1 conflict "
                   "(gui/program_tab.py), the other three clean."),
]

STATUS_STYLE = {
    "proposed": ("PROPOSED", "#000", "#d8e6fb"),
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
source: {e(SOURCE)}</div>
<div class=meta>{summary}</div>
<h2>Baseline</h2><table>{base}</table>
<h2>Ground rules</h2><ul>{rules}</ul>
<h2>Items</h2>
<div class=meta>P1 safety or a job waiting on it &middot; P2 clear operator value &middot; P3 nice to have. Crossed out = done or dropped.</div>
<table>{''.join(rows)}</table>
<h2>Needs testing at the machine (owner present, low speed / air cut)</h2><ul style="list-style:none;margin-left:4pt">{mtests}</ul>
<h2>Parking lot (found during the work; not in scope unless the owner pulls it in)</h2><ul>{park}</ul>
<h2>Progress log</h2><table>{log}</table>
</body></html>"""


def main():
    html_path = os.path.join(HERE, "plan.html")
    pdf_path = os.path.join(HERE, PDF_NAME)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(build_html())
    subprocess.run(
        ["google-chrome", "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
         f"--print-to-pdf={pdf_path}", "file://" + html_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    print(pdf_path)


if __name__ == "__main__":
    main()
