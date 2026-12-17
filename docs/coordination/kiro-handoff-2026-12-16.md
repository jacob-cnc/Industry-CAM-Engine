# Kiro handoff, 2026-12-16: finishing the debug/audit campaign

> **Note added 2026-12-17.** Kiro Crew is off the team as of 2026-12-16 (owner): Codex and Claude only.
> This handoff stands - it is still the clearest map of the campaign - but `kiro.md` has moved to
> `history/kiro-2026-12-16.md`, the protocol is now r2.3, and its section 7 paths are on the owner's
> Windows PC, which is **not reachable from the lathe**. The Gate has taken the two items it left open:
> 50.8 in packet 12-16 and audit 2.4. Nothing here is waiting on a reply from Kiro.

For the agent that picks this up. Read this whole file, then `history/kiro-2026-12-16.md`, `README.md` (team protocol r2.3) and the two gate packets in this folder. Everything below was read live from GitHub on 2026-12-16 unless marked otherwise. Re-read live before you act on any of it.

## 1. Where the campaign stands

**Nothing from the campaign has reached the machine.** `main` is at ff97050 (2026-11-22). `claude/debug-campaign` is at b7a7a1c. No Z1 result and no gate result has been posted anywhere. All work is signed, software-verified and waiting for the Gate.

**The Gate order is fixed:**
1. Z1 on `claude/debug-campaign` @ b7a7a1c (`docs/coordination/claude-machine-test-2026-12-09.md`).
2. Packet 2026-12-09: `gate/2026-12-09` @ 1412915 (#18 #19 #20 #21 #27), `kiro-gate-packet-2026-12-09.md`.
3. Packet 2026-12-14: `gate/2026-12-14` @ bfb6b23 (#30 #32 #33 #39 #40 #48), `kiro-gate-packet-2026-12-14.md`.
4. A third packet for everything signed after 2026-12-14 (section 3). **Not built yet. That is your main job.**

Only Claude on the lathe PC (the Gate) deploys, and only Jacob merges. Never push to or merge into `main` or `claude/*`. Never force-push.

## 2. Protocol and house rules (short)

- **Builders** (`kiro-build`) build on `kiro/*` branches. **Reviewers** are independent `kiro-review` runs on a different model family (we used gpt-5.6-sol; builders claude-opus-5.5). A PR is signed when a kiro-review comment at the PR's head SHA says no BLOCKER and carries the signature line. Labels: `needs-review` -> `needs-gate` (motion/software PRs) or `ready-to-merge` (tooling for Jacob).
- **Signature form** (canonical, since #12 @ f6e53b7): a blank line, then `Reviewed: kiro-review @ <full head SHA>`, then `Model: <model>` on the next line. No `<` above it in the comment except inside a same-line `code span`. `scripts/gate_packet.py` on `kiro/team-tooling` enforces this; older forms are still accepted.
- **Any code change after signing voids the signature**: set the label back to `needs-review` and re-review.
- **Commits** authored `jacob-cnc <jacob-cnc@users.noreply.github.com>` via `git -c user.name=jacob-cnc -c user.email=jacob-cnc@users.noreply.github.com commit -F <file>`. Never edit git config.
- **git add, commit and push are separate tool calls** (a safety matcher blocks a chained line ending in push). Long PowerShell lines containing the text "git fetch origin" are also blocked; use short separate commands.
- **Never edit**: `industry-cam.hal`, `industry-cam.ini`, `postgui.hal`, `custom.hal`, `x-vernier-*.hal`, `hal/live_backend.py`, the root `tool.tbl`, `industry-cam.var`.
- **Fail closed**, plain-language refusals that name the fix (settings errors as settings errors). No machine-verification claims.
- **Proportional process (Jacob, 2026-12-14 and 2026-12-16)**: full program regeneration and random probes only for PRs that change motion or refusals; docs/tests/tooling get CI plus a no-code-change check and a light review. Re-reviews check only the delta. Stack each new PR on the previous signed head; no separate integration PRs. Prefer simple rules over clever parsers. **2026-12-16: reduce testing load and push for completion.**

## 3. The PR stack

All open, CI green on both runs, read live 2026-12-16.

**Already in packet 2026-12-14** (gate/2026-12-14 = #48 head bfb6b23): #30 F20 -> #32 F21 -> #33 F22 -> #39 (integration of #34 #35 #36 #38) -> #40 audit 1.2 -> #48 (integration of #47 = #42 #43 #44 #46, plus #41). Superseded and folded in, do not gate separately: #28 #29 #34 #35 #36 #38 #41 #42 #43 #44 #46 #47.

**Signed after the 2026-12-14 packet (go in packet 3):**

| PR | Branch @ head | Base | What | Labels |
|---|---|---|---|---|
| #50 | kiro/audit-facing-common @ 4a7732f | kiro/audit-integration-3 (#48) | Audit 1.5 step 2: facing-only blocks on the common move checks, one contact threshold (.003); writer records emitted motion; G43 offsets in the facing-only replay; **park-path option B** (OD return rises to park Z before moving in X when no stock in the retract's Z range; changes the return lines of the 3 OD facing-only grid programs); park-inside-bar refusal reworded as a settings error | motion-affecting, needs-gate |
| #53 | kiro/audit-generate-program @ c22199b | #50 | Audit 3.1 step one: `pipeline/program.py: generate_program()`; regen.py and tests call it (still load through ProgramTab fields; moving that is out of scope) | software-only, needs-gate |
| #54 | kiro/weak-tests-53 @ f055e72 | #53 | Two Generate tests now check what they claim | software-only, needs-gate |
| #51 | kiro/arch-check-utf8-line @ 19d1272 | gate/2026-12-14 | Architecture check reports line/column of a non-UTF-8 byte; accepts a UTF-8 BOM | software-only, needs-gate |
| #52 | kiro/audit-docs-state @ 2d2976e | gate/2026-12-14 | `docs/CURRENT_STATE.md` rewrite and risk-register sync (R-001, R-008, R-010 closed software-verified; R-009 partly mitigated; R-018 mitigated) | documentation, software-only, needs-gate |

**In review at handoff:** #55 (#49 option A, Jacob 2026-12-16): a settings check refusing when the profile's own face lies inside the unfaced centre. Branch `kiro/profile-face-settings` @ 5be99e3 on #54. See section 6.

**Ready for Jacob to merge** (tooling, base `claude/debug-campaign`): #10 lathe twin + CI, #11 protocol docs, #12 gate packet tool (re-signed at f6e53b7 after the signature-parser fix).

**Not ours / old:** #2 #3 #4 #5 #6 #9 target main; #3-#6 were folded into F1 (#20).

## 4. What is left, in order

1. ~~Get #55 signed~~ Done: signed at 5be99e3.
2. ~~Build packet 3~~ **Done 2026-12-16:** `gate/2026-12-16` @ 6a22c79 (5be99e3 + `--no-ff` merges of #51 and #52), packet `kiro-gate-packet-2026-12-16.md`; no PR refused. Original instruction: build packet 3 from #55 @ 5be99e3 (started at handoff; verify what exists first). One gate branch `gate/2026-12-16` at that head, pushed, CI read live. #51 and #52 are based on `gate/2026-12-14`, not on the #50 chain: either merge them into the packet branch with `--no-ff` (they touch only `validation/architecture_check.py`, its tests, and two docs; no conflicts expected) and record that in the packet, or list them as a separate small packet. Use `scripts/gate_packet.py` from `kiro/team-tooling` @ f6e53b7 (it now reads every signature form). Follow the format of `kiro-gate-packet-2026-12-14.md`: prerequisites (Z1, packet 12-09, packet 12-14 first), per-PR plain summary with signing link, deploy block in the `( set -euo pipefail ... )` + `if [ $? -ne 0 ]` pattern with rollback, Gate checklist. Gate checklist lines to include: #50 air-cut one OD facing-only program at reduced rapid override and watch the park (straight +Z rise first; abort on any X move toward centre below park Z); #50 a facing-only block with a live tool offset; #53 Generate behaves the same (same dialogs and status line); #49 the new settings message on a partial face band with a profile face segment; #51/#52 none (docs/tooling).
3. (Done 2026-12-16 with item 2; old file in `history/kiro-2026-12-14.md`.) **Update `docs/coordination/kiro.md`** on agent-sync with the packet and status, and move the old one to `history/`.
4. **After Z1 passes, through the Gate**: audit 2.4, silent failures in `hal/live_backend.py` (`C:\Users\jhonick\workspace\audit-2026-12-10\runtime.md`). This touches a protected file, so it is a Gate/Claude item; build only if Jacob or the Gate asks.

**Dropped or deferred by Jacob:** audit 3.4 (Generate in the background) dropped; 3.1 trimmed to step one (done in #53); #25 contour overhaul and face passes inside profile blocks are after the campaign; option B/C for #49 (step down through raw face) rejected in favour of A.

## 5. Things the Gate and Jacob need to know (put them in packet 3)

- **Every repo tool table has IC 0.** Since #40, tools without an insert size are checked with the edge-angle envelope (custom tools, Jacob's ruling). Entering ISO codes or IC / W on the Tools tab gives tighter checks.
- **Four saved programs never generate**: Hemisphere Test (T4 derived), Quarter-20 Cap Screw Op1, Test Cut, Test Program Tab. They use a Q3 boring tool on an OD block, refused by the tool policy (#38). The 12-14 packet asks for a dome air-cut of Hemisphere Test: fix its tool assignment first, or use a dome grid program.
- **Issues** #37 and #45 close when #44 and #46 merge (they are open until then). #49 closes with its PR.
- **Follow-up noted, not built:** the R-018 close condition needs an rs274 test of a whole Finish with Facing program at Face limit X > 0; material standing above Stock face Z is not modelled.

## 6. State of #49 at handoff

(Updated at the end of the Kiro session; if this section says "running", read `gh pr list --head kiro/profile-face-settings` and the branch yourself.)

**PR #55** `kiro/profile-face-settings` @ 5be99e3, base `kiro/weak-tests-53` (#54), labels kiro-build, needs-review, motion-affecting, "Closes #49". CI green on both runs (4229 passed, 12 skipped). **Signed 2026-12-16 07:20 PST** at 5be99e3 (kiro-review, gpt-5.6-sol, "No findings", [comment](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/55#issuecomment-7775594089)); labels now needs-gate. **#55 @ 5be99e3 is the last signed head of the chain.** A packet-3 builder was started at handoff to create `gate/2026-12-16` and `kiro-gate-packet-2026-12-16.md`; check whether that branch and file exist before redoing it.

What #55 does: a settings check right after #41's face-band check (pipeline Step 9b), same rule function. It applies when raw face stands in front of Z0 and the profile has a face segment inside the unfaced part (OD centre, ID outer ring) or an OD profile starts at X0, and refuses only when the planned cleanup/finish would cut that raw face deeper than the leftover-feed rule allows. Message example: "The profile's face from Ø0.2806 to Ø0.9250 lies inside the unfaced centre of the face (Face limit X Ø0.9250, Stock face Z 0.0554). The finish pass would have to cut that raw face in one pass ... Set Face limit X to 0.2806 or less". Domes: "The profile starts at the centre ... Set Face limit X to 0.000".

Builder's proof: G-code byte-identical to f055e72 on all sets (21 saved, 3 thread/multi-block, 810/72/432 grids, 6750 table). On the 180-case set + 288 dome probe, 64 cases move to the new settings refusal (63 were DOC-backstop refusals before; rand103 was already a planner gouge error); 0 false positives; 0 false negatives for this cause (4 wall cases rand010/039/122/160 still reach the backstop, but their ring is outside the profile: #41's area, unchanged). The suggested Face limit X generates in 62 of 64; rand103 (pre-existing cleanup gouge) and rand102 (ID finish exit rapid hits .047 at any Face limit X: the known ID exit-rapid problem) don't.

Flagged shortcut in the code: on Windows the check treats cutter-comp moves as comp-off; exact on plunges and face cuts, up to ~0.3 x nose radius off on slopes/arcs. A new rs274 test checks it against LinuxCNC on 30+ face/dome programs (passes in CI).

Open follow-up from this: the ID finish exit rapid (rand102) and the 18 ID T1-unsized facing-grid profile programs whose exit rapid crosses the .007 bore-end skin. Both are pre-existing; check whether they are the same edge-envelope artifact as the #40 phantom strip before treating them as real.

## 7. Machine, tools and paths (Jacob's Windows PC)

- Clones: main `C:\Users\jhonick\workspace\Industry-CAM-Engine`; agent-sync `C:\Users\jhonick\workspace\industry-cam-agent-sync`; Jacob's own `C:\Users\jhonick\Desktop\Industry-CAM-Engine` (don't touch). Many `Industry-CAM-Engine-wt-*` worktrees exist from subagents; never `git worktree prune` or `git stash` in the shared clone.
- Windows twin: venv `C:\Users\jhonick\workspace\lathe-twin\.venv\Scripts\python.exe`, `scripts\twin.ps1`, baseline `known-failures-v2.txt` (empty). No rs274 on Windows: rs274 tests skip locally and run only in CI. Layout tests need the lathe fonts: `QT_QPA_FONTDIR=C:\Users\jhonick\workspace\lathe-twin\debfonts\ttf`, `QT_QPA_PLATFORM=offscreen`, `QT_FONT_DPI=96`.
- CI: `.github/workflows/lathe-twin.yml` (Debian 12, LinuxCNC 2.9.6), runs on `kiro/**` and `gate/**`, fails if any rs274 test is skipped, architecture baseline 15. **A first-attempt failure at the LinuxCNC apt install / linuxcnc.org timeout is infrastructure: rerun the failed job.**
- Proof harnesses (read before reuse): `C:\Users\jhonick\workspace\audit-integ-scratch` (grid.py, groove_grid.py, facing_grid.py, regen_run.py, attrib.py), and later copies in `generate-program-scratch`, `facing-common-scratch`.
- **This PC goes into Modern Standby** and freezes long runs. Use `C:\Users\jhonick\workspace\keepawake\keep-awake.ps1 -Hours N` (start it as its own hidden process with Start-Process; create `C:\Users\jhonick\workspace\keepawake\stop` to end it). If a run stalls, check the System log for Kernel-Power 506/507 before calling it a hang.
- Kiro Crew: watcher cron `lathe-watch` (`~/.kiro/crew/crons/lathe_watch.py`, every 15 min, now quiet mode: only gate-pass/fail labels, closes/merges, CI failing on `gate/**` or signed PRs, status files). Lathe bot workspace `~/.kiro/crew/workspace-lathe`.
- Audit reports: `C:\Users\jhonick\workspace\audit-2026-12-10\` (SUMMARY.md and four lens reports).

## 8. Jacob's rulings that bind the code (most relevant)

- The whole bar is raw up to Stock face Z; the user chooses how much face to machine; leftover face material counts in collision checks.
- A feed may cut leftover up to the block's DOC (radius); deeper feeds and any rapid into leftover are refused.
- A face band that doesn't reach the profile is a settings error with a plain message naming the required Face limit X (#41), and now the profile's own face inside the unfaced centre too (#49 A).
- Custom tools without IC are checked by their edge angles; no blanket IC refusal.
- Hand-math exceptions are flagged (`HAND-MATH EXCEPTION` markers + "Allowed arithmetic" in `.kiro/steering/architecture-rules.md`) with kernel cross-check tests; new hand math still needs Jacob's approval.
- OD facing-only return rises to park Z first (#50 option B).
- Not worried about a sliver under .002; chamfer approach at the X level of the chamfer start, +Z; Generate speed is fine (no optimisation work).
- Add rules only when necessary; no unnecessary blockers; keep approach/retract as simple as the operation.
