# Gate packet 2026-12-16

Stacked on `gate/2026-12-14` @ bfb6b23 (the 2026-12-14 packet, not yet gated). Gate branch: `gate/2026-12-16` @ 6a22c79. PRs: 6 considered, 6 listed, none refused.

## PRs

| PR | Class | Author | Reviewed at head | CI | Machine files | In packet |
|---|---|---|---|---|---|---|
| [#50](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/50) [Audit 1.5] Facing-only blocks on the common move checks; one contact threshold | motion-affecting | kiro | [kiro-review @ 4a7732f](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/50#issuecomment-7714874307) | success | - | yes |
| [#53](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/53) [Audit 3.1 step 1] generate_program(): the final program outside the Program tab | software-only | kiro | [kiro-review @ c22199b](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/53#issuecomment-7716470614) | success | - | yes |
| [#54](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/54) [tests] Two Generate tests check what they claim | software-only | kiro | [kiro-review @ f055e72](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/54#issuecomment-7717451909) | success | - | yes |
| [#55](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/55) [#49] Settings check: the profile's face inside the unfaced centre | motion-affecting | kiro | [kiro-review @ 5be99e3](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/55#issuecomment-7775594089) | success | - | yes |
| [#51](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/51) [#35 follow-up] Architecture check reports the line of a non-UTF-8 byte | software-only | kiro | [kiro-review @ 19d1272](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/51#issuecomment-7713449003) | success | - | yes (merged in) |
| [#52](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/52) [Audit 2.3] Current state and risk register, synced to the 2026-12-14 stack | software-only (docs) | kiro | [kiro-review @ 2d2976e](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/52#issuecomment-7714144511) | success | - | yes (merged in) |

Read live 2026-12-16 with `gh` and `scripts/gate_packet.py` from `kiro/team-tooling` @ f6e53b7. Every PR is open, labelled `needs-gate`, and its head equals the SHA in its signing comment (`Reviewed: kiro-review @ <head>`, `Model: gpt-5.6-sol`; no BLOCKER in any). The tool marks every row "not ready" only for this campaign's structural reasons, as in the earlier packets: the bases are stacked `kiro/*` or `gate/*` branches rather than `claude/debug-campaign`, #51 to #54 are software-only, and no PR body carries a machine checklist (the checklist is below).

> Review identity is self-declared: every agent posts through the owner's GitHub account, so the tool can only check that a reviewer with write access signed the head commit with a name other than the author's. Open each review link before deploying.

## How the branch is built

`gate/2026-12-16` = #55's head 5be99e3 (which stacks #50 -> #53 -> #54 -> #55 on `gate/2026-12-14` @ bfb6b23), plus two `--no-ff` merges, both clean:

1. 91f5fe1: merge #51 `kiro/arch-check-utf8-line` @ 19d1272 (`validation/architecture_check.py`, its tests).
2. 6a22c79: merge #52 `kiro/audit-docs-state` @ 2d2976e (`docs/CURRENT_STATE.md`, `docs/RISK_REGISTER.md`).

`git diff 5be99e3 6a22c79` touches only those four files. #51 and #52 were based on `gate/2026-12-14`, so their own CI runs did not include the #50 chain; the CI run on this branch (below) is their record together.

## What changed, in plain language

Every PR here is signed at its head by an independent Kiro reviewer (`kiro-review`, a different model family from the builder). Software-verified only (lathe-twin CI); nothing is machine-verified. Per Jacob 2026-12-16 (reduce testing load), no program regeneration was done for this packet: CI on the gate branch is the proof, plus each PR's own proof.

- **#50 audit 1.5 step 2** (motion-affecting). Facing-only blocks (Profile off) now go through the same gouge, rapid and leftover-feed checks as every other block, with one contact threshold (.003). The checks replay the motion the writer actually writes, including the park move, the return to park and the G43 tool-length offsets of the live table. **Motion change (Jacob's park-path option B):** an OD facing-only block's return to park now rises straight in +Z to park Z at the finish's X, then moves in X to park X. Before, it crossed the face toward the centreline (X0.0500) at the clearance Z first. This changes the return lines of the 3 accepted OD facing-only grid programs only; every other program is byte-identical. A park position whose first rapid enters the bar is now a settings refusal that names the fix (for example "Set Park Z to at least 0.2600 or set Park X outside the bar, Ø1.4500 or more"). One facing-grid case (ID Q7, X.4 -> X1.2) that the block passed and the program gate refused is now refused by the block with the same text. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/50#issuecomment-7714874307).
- **#53 audit 3.1 step one** (software-only). The final program (build, gouge / rapid gate, Edit/Run decision) moved out of the Program tab into `pipeline/program.py: generate_program()`. `regen.py` and the tests call it. The reviewer's 24-program check found zero differences in handed-on text, status line, tooltip, notes, errors and dialogs. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/53#issuecomment-7716470614).
- **#54** (software-only, tests only). The two weak Generate tests #53's review noted now check what they claim. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/54#issuecomment-7717451909).
- **#55 issue #49, option A** (motion-affecting: refusals only, no G-code change on anything that plans). A new settings check right after #41's face-band check. When raw face stands in front of Z0 and the profile's own face (OD) lies inside the unfaced centre, or an OD profile starts at X0 (a dome), and the cleanup / finish would have to cut that raw face deeper than the leftover-feed rule allows, Generate refuses with a settings message naming the Face limit X that works. Before, the same programs were refused by the gate's leftover-feed rule with a less direct message. Code shortcut, flagged in the code: on Windows the check treats comp-on moves as the tip path; an rs274 test checks it against LinuxCNC in CI. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/55#issuecomment-7775594089).
- **#51** (software-only, tooling). The architecture check reports the line and column of a non-UTF-8 byte and accepts a UTF-8 BOM. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/51#issuecomment-7713449003).
- **#52** (documentation). `docs/CURRENT_STATE.md` rewritten for the 2026-12-14 stack; risk register synced (R-001, R-008, R-010 closed software-verified; R-009 partly mitigated; R-018 mitigated). Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/52#issuecomment-7714144511).

**Change classes:** motion-affecting: #50 (park path, refusals), #55 (refusals only). Software-only: #51, #53, #54. Documentation: #52. No machine-control change; no machine file is touched.

## Notes for the Gate and Jacob

- **Every repo tool table has IC 0** and no ISO code. Since #40, tools without an insert size are checked with the edge-angle envelope (custom tools, Jacob's ruling). Entering an ISO code or `IC / W` on a Tools-tab card gives the tighter true-insert check.
- **Four saved programs never generate:** `Hemisphere Test (T4 derived)`, `Quarter-20 Cap Screw Op1`, `Test Cut`, `Test Program Tab`. Each uses a Q3 boring tool on an OD block, which the tool policy (#38) refuses. The 2026-12-14 packet's dome steps 48.4 / 48.5 use Hemisphere Test: **fix its tool assignment first** (an OD tool such as T4), or use the dome grid program of 48.6 instead.
- **Issues:** #37 closes when #44 merges, #45 when #46 merges, #49 when #55 merges. Read 2026-12-16: all three OPEN.
- **Known, not built:** the ID finish exit rapid (#55's rand102) and 18 ID T1-unsized facing-grid profile programs whose exit rapid crosses the .007 bore-end skin are refused today (fail closed). Both predate this packet; check whether they are the edge-envelope artifact of #40 before treating them as real. The R-018 close condition still needs an rs274 test of a whole Finish with Facing program at Face limit X > 0.

## 0. Order: Z1, then gate/2026-12-09, then gate/2026-12-14, then this packet

1. Z1: deploy `claude/debug-campaign` (b7a7a1c) and run `docs/coordination/claude-machine-test-2026-12-09.md` on agent-sync.
2. Only if Z1 passes: deploy `gate/2026-12-09` (1412915) and run `kiro-gate-packet-2026-12-09.md`.
3. Only if that passes: deploy `gate/2026-12-14` (bfb6b23) and run `kiro-gate-packet-2026-12-14.md`.
4. Only if that passes: deploy this one. A failure in any earlier step is reported on its own and stops here; nothing below applies.

## Rules at the machine

1. The owner is present and in control of the machine. Agents never start motion.
2. One-shot reads only (`halcmd show pin ...`, `pgrep -c halcmd`). No `watch`, loops,
   background pollers or orphaned captures; kill any background job when a check is done.
3. Do not run the test suite while LinuxCNC is up.
4. Low speed, air cuts above or in front of the part first, feed override low on the
   first run of anything new.
5. No edits on the live checkout (`~/linuxcnc/configs/industry-cam`) except deploy or
   rollback. Fixes go on the PR's branch, then a new packet.
6. Record PASS, FAIL or SKIP for every item, with the exact error text copied raw. On a
   failure note the time, so the `/tmp/lcnc_gui.log` lines can be found.
7. Stop at the first FAIL that affects safety and report it; do not work around it.

## Deploy (the Gate, with the owner present), with LinuxCNC closed

`gate/2026-12-16` is on GitHub at 6a22c79 (pushed 2026-12-16; CI below).

Paste the whole block. It records the rollback point, backs up the machine files, refuses a dirty tree, and stops unless the checkout ends at exactly the commit below.

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  mkdir -p ~/linuxcnc/configs/backups
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-16
  if [ -e "$B.sha" ]; then B="$B-$(date +%H%M%S)"; fi     # never overwrite an earlier record
  git rev-parse --abbrev-ref HEAD > "$B.branch"
  git rev-parse HEAD > "$B.sha"
  cp tool.tbl "$B.tool.tbl"; cp industry-cam.var "$B.industry-cam.var"
  dirty=$(git status --porcelain --untracked-files=no | grep -vxE ' M (tool\.tbl|industry-cam\.var)' || true)
  if [ -n "$dirty" ]; then echo "DIRTY TREE - STOP:"; echo "$dirty"; exit 1; fi
  git fetch origin gate/2026-12-16
  git switch -C gate/2026-12-16 6a22c79b49f5c34012d41b73ba12308e91105ddb
  if [ "$(git rev-parse HEAD)" != 6a22c79b49f5c34012d41b73ba12308e91105ddb ]; then echo "WRONG COMMIT - STOP"; exit 1; fi
  echo "OK: at 6a22c79. Rollback record: $B.branch / $B.sha"
)
if [ $? -ne 0 ]; then echo "DEPLOY STOPPED - do not start LinuxCNC; nothing below applies"; fi
```

**Rollback**, with LinuxCNC closed:

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-16     # or the -HHMMSS record the deploy printed
  sha=$(cat "$B.sha"); br=$(cat "$B.branch")
  if [ "$br" = HEAD ]; then git switch --detach "$sha"; else git switch -C "$br" "$sha"; fi
  if [ "$(git rev-parse HEAD)" != "$sha" ]; then echo "ROLLBACK FAILED - STOP"; exit 1; fi
  echo "ROLLED BACK to $br @ $sha"
)
if [ $? -ne 0 ]; then echo "ROLLBACK STOPPED - ask before doing anything else"; fi
# Then restore tool.tbl / industry-cam.var from $B.tool.tbl / $B.industry-cam.var only if they changed.
```

Notes:
- gate/2026-12-16 contains gate/2026-12-14 (bfb6b23) and every PR in the table. If gate/2026-12-14 is the checkout when you deploy, the rollback returns to it, which also restores the old park path of #50.
- CI on gate/2026-12-16 @ 6a22c79: lathe-twin push run https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/49830528636 attempt 1 **success** (4239 passed, 12 skipped, no rs274 test skipped, architecture errors 15 = baseline). Read live 2026-12-16 15:32 UTC.
- Paste the deploy and rollback blocks into a plain terminal (no `set -e` in that shell).

## Checklist

### Packet-wide (run first)
- **R.1** **Tool table backup.** Before any Tools-tab edit below: `cp tool.tbl /tmp/tool.tbl.pre-gate-2026-12-16`. At the end, `cmp` against it; only rows Jacob chose to keep may differ.
- **R.2** **No regeneration step in this packet.** The 2026-12-14 packet's R.1 regen covers the programs up to bfb6b23. This packet changes G-code only on the OD facing-only return to park (#50) and adds refusals (#50, #55); the per-PR steps below check those directly.

> Facing terms (F22): Face roughing, Finish with Facing, Stock face Z, Face limit X and Approach X / Z are the Program tab's Facing section. Profile off makes a facing-only block (X start / X end / Z start / Z end rectangle). The park position the writer returns to is the Stock section's `X Park` (diameter) and `Z Park` fields; the messages call them Park X / Park Z.

> **Tool-table note (the Gate, 2026-12-17).** This packet's expected coordinates came from the Windows
> twin with the test CNMG tool (nose R.016). **The lathe runs T4 = VNMG `D0.064000`, nose R.032.**
> 55.2 now carries the live-table text. 50.2, 50.3 and 55.4 were checked against the live table and are
> correct as written. **50.8 did not reproduce:** with the park position it names (X Park 0, Z Park .06)
> the 50.1 block generated on both tool tables, so its quoted message could not be checked - either the
> rebuilt block differs from the original facing-grid case or that park position does not refuse for it.
> Treat 50.8 as unverified and find a park position that does refuse before relying on it; see the Gate's
> comment on PR #50. Verified with `scripts/regression/regen.py` on `gate/2026-12-16` @ 6a22c79;
> software only, nothing has run on the machine.

### PR #50: [Audit 1.5] Facing-only blocks on the common move checks
- **50.1** **Post and read, machine idle.** OD facing-only block: Profile off, stock Ø1.4, X start 1.400 (stock OD), X end 0, Z start .004, Z end 0, Face roughing off, allowance .010, the real OD tool (T4) and its live offsets. Generate.
- **50.2** Expected: it generates. In the return-to-park section, after the last finish pass, the first motion is a `G00` straight up in +Z at the finish's X (about `X0.9160` with the grid's CNMG; record the X), to park Z, and only then a `G00` in X to park X. The "(1/3) retract X clear" line is a G00 to where the tool already is.
- **50.3** Abort (do not run) if the return moves X toward the centreline (for example to `X0.0500`) before the line that reaches park Z.
- **50.4** **Air cut 50.1 and watch the park.** Work offset well in front of the bar so the whole program runs in air (Z touch-off shifted +0.5", or no part in the chuck). Rapid override 25%, feed override 25%, single block through the end of the program, hand on the physical E-stop.
- **50.5** Expected: after the last finish pass the tool rises straight in +Z (no X motion) to park Z, then moves in X to park X. No following-error fault.
- **50.6** **Abort (E-stop)** on any X move toward the centreline below park Z, any -Z move during the return, or any other unexpected direction.
- **50.7** **Facing-only block with a live tool offset, no motion.** Use a tool whose live table X or Z offset is not zero (record which tool and offset), in the 50.1 block. Generate. Expected: the block and the program gate agree: it generates, or both refuse with the same text prefixed "Facing block: " on the block's message. Abort if the Program tab hands to Edit/Run a program whose status line or tooltip reports a gate refusal.
- **50.8** **Park position inside the bar gives the settings message, no motion.** In the 50.1 block, set the park position in front of the face but inside the bar's diameter (for example X Park 0, Z Park .06). Generate. Expected: refused, nothing sent to Edit/Run, with a settings message starting "Facing block: the park position (Park X Ø0.0000, Park Z +0.0600) is in front of the face but inside the bar's diameter, so the first rapid ... This is a settings problem." and a recommendation like "Set Park Z to at least 0.2600 or set Park X outside the bar, Ø1.4500 or more." (values depend on the live tool). Set Park Z to the value it names: it generates. Restore the park position afterwards. Abort if it reads "engine fault" or if the named value is still refused.
- **50.9** **Record** the return-to-park lines, what was seen in the air cut, and the messages in the Gate note. If anything is wrong, roll back.

### PR #53: [Audit 3.1 step 1] generate_program()
- **53.1** **Generate behaves the same, no motion.** Generate one OD and one ID saved program that worked on gate/2026-12-14, and one program the 2026-12-14 packet expects to be refused (for example 48.2's block). Expected: the same dialogs, the same status line and tooltip, and the same Edit/Run handoff as on gate/2026-12-14 (a program that passes goes to Edit/Run and LinuxCNC loads it; a refused one is not sent). Abort on any difference; copy both texts raw.

### PR #55: [#49] Settings check: the profile's face inside the unfaced centre
- **55.1** **The new settings message on a partial face band with a profile face segment, no motion.** OD: stock Ø1.4, profile X.3 Z0 -> X1.0 Z0 -> X1.0 Z-.6 (a face segment from Ø.3 to Ø1.0), T4, allowance .004, DOC .080, staircase; Face roughing on, Feed in X, Finish with Facing off, Stock face Z .050, Face limit X .900, Approach X 1.4, Approach Z .050. Generate.
- **55.2** Expected (live T4, VNMG `D0.064000`, nose R.032): refused, nothing sent to Edit/Run, with "The
  profile's face from Ø0.300 to Ø0.900 lies inside the unfaced centre of the face (Face limit X Ø0.900,
  Stock face Z 0.050). The cleanup pass would have to cut that raw face in one pass: its feed **X0.2360
  Z0.0760 to X0.2360 Z0.0020** would take **0.3137** of it, deeper than the depth of cut 0.0400 on the
  radius (DOC 0.0800 dia). Set Face limit X to 0.300 or less, so the face passes take that raw face."
  The two feed coordinates and the depth move with nose radius; the first and last sentences, including
  the suggested Face limit X, do not. (With the test CNMG tool R.016 the feed reads `X0.2680 Z0.0500 to
  X0.2680 Z0.0020` taking `0.2810`.)
- **55.3** **The suggested Face limit X generates.** Set Face limit X to the value the message names (0.300). Expected: it generates (the twin ran the pipeline; the Program tab also runs LinuxCNC's G-code check, so record any other refusal raw). Read the face passes: they reach in to X.300.
- **55.4** **Dome, no motion (optional).** Profile X0 Z0, arc to X1.0 Z-.5 R.5, line to X1.0 Z-.8; stock Ø1.2; T4; allowance .004; DOC .060; offset contour; Face roughing on, Finish with Facing off, Stock face Z .020, Face limit X .100. Expected: refused with a message starting "The profile starts at the centre, inside the unfaced centre of the face (Face limit X Ø0.100, Stock face Z 0.020)." and ending "Set Face limit X to 0.000, so the face passes take that raw face." With Face limit X 0.000 it generates.
- **55.5** Abort if 55.1 generates, if the message names a Face limit X that is then refused by a settings check, or if a program that generated on gate/2026-12-14 is now refused with this message (record its settings).

### PR #51, #52, #54
- **51.1 / 52.1 / 54.1** Nothing to check at the machine (tooling, docs and tests only).

## Report back

Copy this block onto each PR (or into `claude.md` on agent-sync), then label the PR `gate-pass` or `gate-fail`.

```
Prerequisites: Z1 PASS? Y/N   gate/2026-12-09 PASS? Y/N   gate/2026-12-14 PASS? Y/N
Deploy: commit ____  started OK? Y/N  (error text if N)
Packet: R.1 __  R.2 __
PR #50: 50.1 __  50.2 __  50.3 __  50.4 __  50.5 __  50.6 __  50.7 __  50.8 __  50.9 __
PR #53: 53.1 __
PR #55: 55.1 __  55.2 __  55.3 __  55.4 __  55.5 __
PR #51 / #52 / #54: n/a
Failures: item, what happened, exact message, time (for /tmp/lcnc_gui.log)
```
