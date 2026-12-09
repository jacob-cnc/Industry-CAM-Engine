# Gate packet 2026-12-09

Integration branch: `kiro/lathe-twin`. PRs: 5 considered, 5 ready.

## PRs

| PR | Class | Author | Reviewed at head | CI | Machine files | Ready |
|---|---|---|---|---|---|---|
| [#19](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/19) [F9] Reference tool type (T99 QCTP master): left out of the Generate checks explicitly; Test Run Program reaches Edit/Run | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/19#issuecomment-7562142072) | success | - | yes |
| [#21](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/21) [F2] One-pass programs: finish allowance 0 or = the whole removal | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/21#issuecomment-7561244757) | success | - | yes |
| [#18](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/18) [F5][F6] Refuse an OD tool on an ID groove/thread (F5); F6 pilot depth awaits owner decision | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/18#issuecomment-7562046044) | success | - | yes |
| [#20](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/20) [F1] Drilling cycles: integrate PRs #3-#6 onto the campaign base | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/20#issuecomment-7562162859) | success | - | yes |
| [#27](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/27) [F19] Face passes only where they remove material | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/27#issuecomment-7563382667) | success | - | yes |

> Review identity is self-declared: every agent posts through the owner's GitHub account, so the tool can only check that a reviewer with write access signed the head commit with a name other than the author's. Open each review link before deploying.

## 0. Z1 first (Claude's debug-campaign test)

Deploy `claude/debug-campaign` (b7a7a1c) and run `docs/coordination/claude-machine-test-2026-12-09.md`
on agent-sync. **Only if Z1 passes**, continue with this packet. A Z1 failure is reported on its own,
not mixed with the Wave 1 changes below.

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

`gate/2026-12-09` must be on GitHub (built with `--push`).

Paste the whole block. It records the rollback point, backs up the machine files, refuses a dirty tree, and stops unless the checkout ends at exactly the commit below.

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  mkdir -p ~/linuxcnc/configs/backups
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-09
  if [ -e "$B.sha" ]; then B="$B-$(date +%H%M%S)"; fi     # never overwrite an earlier record
  git rev-parse --abbrev-ref HEAD > "$B.branch"
  git rev-parse HEAD > "$B.sha"
  cp tool.tbl "$B.tool.tbl"; cp industry-cam.var "$B.industry-cam.var"
  dirty=$(git status --porcelain --untracked-files=no | grep -vxE ' M (tool\.tbl|industry-cam\.var)' || true)
  if [ -n "$dirty" ]; then echo "DIRTY TREE - STOP:"; echo "$dirty"; exit 1; fi
  git fetch origin gate/2026-12-09
  git switch -C gate/2026-12-09 1412915ba7cc354e3bd2786e59f619dc969a0a4e
  if [ "$(git rev-parse HEAD)" != 1412915ba7cc354e3bd2786e59f619dc969a0a4e ]; then echo "WRONG COMMIT - STOP"; exit 1; fi
  echo "OK: at 1412915. Rollback record: $B.branch / $B.sha"
)
if [ $? -ne 0 ]; then echo "DEPLOY STOPPED - do not start LinuxCNC; nothing below applies"; fi
```

**Rollback**, with LinuxCNC closed:

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-09     # or the -HHMMSS record the deploy printed
  sha=$(cat "$B.sha"); br=$(cat "$B.branch")
  if [ "$br" = HEAD ]; then git switch --detach "$sha"; else git switch -C "$br" "$sha"; fi
  if [ "$(git rev-parse HEAD)" != "$sha" ]; then echo "ROLLBACK FAILED - STOP"; exit 1; fi
  echo "ROLLED BACK to $br @ $sha"
)
if [ $? -ne 0 ]; then echo "ROLLBACK STOPPED - ask before doing anything else"; fi
# Then restore tool.tbl / industry-cam.var from $B.tool.tbl / $B.industry-cam.var only if they changed.
```

Notes:
- gate/2026-12-09 = kiro/lathe-twin + PRs #19, #21, #18, #20, #27 at their reviewed heads, plus three integration fixes; CI green at 1412915 (2079 passed, 12 skipped, architecture 15). Integration review: https://github.com/jacob-cnc/Industry-CAM-Engine/pull/20#issuecomment-7563883909
- Paste the deploy and rollback blocks into a plain terminal (no `set -e` in that shell).
- Known follow-up, not a blocker: the D/I/J refusal hint mentions a drill's point angle; a drill needs its diameter in D.

## Checklist

### Integration additions (on the gate branch, not in any single PR)
- **I.1** A Reference tool (T99) in a drilling block is refused before planning ("can't drill on center").
- **I.2** T99 on an OD/ID groove or OD/ID thread block is refused: "T99 is a reference tool; reference tools are only allowed in profile blocks ...". Test Run Program (T99 profile) still reaches Edit/Run.
- **I.3** Tool type vs block (refused before planning, message names the tool, its type and what the block needs):
  thread blocks refuse drill types, Grooving/Parting, Grooving Internal; OD groove refuses drill types and Grooving Internal;
  ID groove refuses drill types and Grooving/Parting. Custom and turning-type tools still pass on groove and thread blocks.
  Expected: none of your existing groove or thread programs is newly refused by this rule. Abort: one is; report which.

### PR #19: [F9] Reference tool type (T99 QCTP master): left out of the Generate checks explicitly; Test Run Program reaches Edit/Run
- **19.1** Before deploying, check every real tool in the lathe's `tool.tbl`: each cutting tool needs a nose radius (D) or edge angles (I/J). Blade width alone is not enough, so a parting or drilling tool stored as D0 I0 J0 is refused by Generate until it gets one. Today's live table is fine (T1, T2 and T4 have D and I/J; T3 has D0.032; T99 is Reference). An old table such as `reference/Hardware Integration Resources/tool.tbl` (T1-T6 all D0 I0 J0, including T5 Parting and T6 Center drill) would be refused. Expected: no real tool with D0 I0 J0. Abort: one exists; enter its real nose/corner radius or angles first.
- **19.2** Copy `tool.tbl` aside (`cp tool.tbl /tmp/tool.tbl.pre-f9`). Deploy the branch to the lathe PC; there is no HAL/INI/tool.tbl change. Start the GUI. Do not home or move the machine.
- **19.3** Expected: the GUI starts. Abort: any startup error.
- **19.4** Open the Tools tab. Do not edit any card.
- **19.5** Expected: T99 shows type **Reference**, with no insert, Q, nose radius or angle fields. Its X/Z offsets and wear are the same as before. Every other card looks as before. Abort: T99 shows another type, or any offset differs.
- **19.6** **Do not save the table unless Jacob chooses.** Any card edit autosaves every row. Close the GUI, then run `cmp tool.tbl /tmp/tool.tbl.pre-f9`.
- **19.7** Expected: identical. If Jacob chose to edit and save a card, only that card's row differs, and T99's row is still identical. Abort: any other difference; restore the copy.
- **19.8** Load `reference/CAD Reference/Engine Output/Test Run Program.json` and press Generate.
- **19.9** Expected: "Program ready ... 1 note". The hover note says T99 is a reference tool and its moves were not checked. Nothing is hatched red. Abort: "Program NOT sent to Edit/Run".
- **19.10** Send it to Edit/Run.
- **19.11** Expected: the program opens. Line 2 is `; NOTE: T99 is a reference tool - its moves were NOT gouge/rapid-checked`. LinuxCNC loads it without error. Abort: a load error.
- **19.12** No motion is needed. If Jacob chooses to run it, run it in the air with the tool clear of any stock. T99's moves are not checked (R-014).

### PR #21: [F2] One-pass programs: finish allowance 0 or = the whole removal
- **21.1** **Post and read, machine idle.** Post the .194 bore (ID, pilot .193, profile X.194 Z0 -> Z-.400) twice: allowance .001, then allowance 0.
- **21.2** Expected, allowance .001: the "One-pass program: ... nothing to rough" warning; only the finish tool is loaded (one `T M6`); one `FINISH PASS`; no ROUGHING or CLEANUP section.
- **21.3** Expected, allowance 0: the "finish allowance is 0" warning; only the roughing tool is loaded; one `CLEANUP PASS`; no FINISH PASS.
- **21.4** Both: the cut line reads `G01 X0.1940 Z-0.4000`.
- **21.5** Abort if any cutting move has X above 0.1940, a second tool change appears, or either warning is missing.
- **21.6** **Re-post one known job.** Post an ordinary rough-then-finish job you have run before.
- **21.7** Expected: motion identical to the last run.
- **21.8** Abort if any motion line differs.
- **21.9** **Air cut.** Touch off Z with the tool clear of the face by at least 0.5" (G54 Z shifted +0.5, or no part in the chuck). Load the allowance .001 program. Set feed override 25% and rapid override 25%, and keep a hand on the physical E-stop. Single-block through:
- **21.10** approach `G00 X0.1740 Z0.0500` (inside the pilot), then `G01 X0.1940 Z0.0500`, then `G41`;
- **21.11** the comp entry to Z0, then the cut to Z-0.400;
- **21.12** the retract `G00 X0.1830 Z0.0010`, then park.
- **21.13** Expected: the DRO reads X0.1940 through the cut, the retract moves toward the centreline before it leaves in Z, and LinuxCNC raises no comp error.
- **21.14** Abort (E-stop) on any move toward a larger diameter during the retract, a following-error fault, an unexpected direction, or a comp error at G41.
- **21.15** **Cut the .194 bore with the allowance .001 form.** Part in the chuck, real Z touch-off, pilot checked at .193 with a pin gauge. Normal finish spindle speed. Start at 50% feed override, then go to 100% once the first .050" of Z looks right.
- **21.16** Expected: one pass with a light, continuous chip (.0005" on the radius); the bore gauges .194 to the drawing.
- **21.17** Abort (feed hold, then E-stop if needed) on chatter, a heavy chip, the bar rubbing the bore wall, or spindle load you do not expect.
- **21.18** **Record and roll back if needed.** Write the gauged size and the DRO X during the cut in the Gate note. If anything is wrong, revert this PR's merge; nothing else on the machine changes.

### PR #18: [F5][F6] Refuse an OD tool on an ID groove/thread (F5); F6 pilot depth awaits owner decision
- **18.1** On the lathe PC, back up `tool.tbl` (the Tools tab also keeps `.bak` copies). Open every saved program in the Program tab and press Generate. No motion is needed.
- **18.2** Expected: the only programs newly refused have an ID groove or ID thread whose tool is Q1, Q2 or Q6, or an ID groove whose grooving tool is not Q4. They get a dialog naming the tool and its Q. Every other program generates as before.
- **18.3** Abort and report if a program without an ID groove or ID thread is newly refused.
- **18.4** Tools tab: open each existing tool, change nothing and save.
- **18.5** Expected: `tool.tbl` is unchanged, which you can check with `diff` against the backup. Existing "Grooving/Parting" tools still show their saved Q.
- **18.6** Abort if any existing row changed.
- **18.7** Tools tab: define an ID grooving tool on a spare tool number. Set the type to "Grooving Internal", the insert to "Grooving", and the real blade width and nose radius. Touch off its bore-wall, tailstock-side (+Z) corner.
- **18.8** Expected: only Q4 is offered, and Blade Width is shown.
- **18.9** Check its graphic.
- **18.10** Expected: the blade body runs from the tip toward the centreline, and the blade extends from the tip toward the chuck.
- **18.11** Abort if the drawing points at the OD side.
- **18.12** Program tab: build a bore (ID profile) and then an ID groove with that tool. Generate, then run it as an **air cut** with Z clear of the part: single block, feed override low, hand on the E-stop.
- **18.13** Expected: Generate accepts the program and the checks pass. The approach and retract stay inside the pilot on the clear line. Each plunge moves toward +X (the bore wall) at the plunge Z shown in the program.
- **18.14** Abort on any motion toward the centreline while plunging, any rapid outside the bore, or an unexpected Z.
- **18.15** On the same ID groove, select an OD "Grooving/Parting" tool. Then, separately, set the ID grooving tool to Q3: choose the Custom insert, which offers Q1-Q9.
- **18.16** Expected: Generate refuses both. The first gets the F5 OD-tool message; the second gets "... programs the blade's tailstock-side corner ... Q4".
- **18.17** Abort if either program is generated. Set the tool back to Q4 afterwards.
- **18.18** Measure where the step 5 groove lands against the block's Z start and Z end, with an indicator or a test cut in scrap.
- **18.19** Expected: the blade's tailstock-side edge is at Z start and its chuck-side edge at Z end.
- **18.20** Abort and report any offset of about one blade width (R-015).

### PR #20: [F1] Drilling cycles: integrate PRs #3-#6 onto the campaign base
- **20.1** Setup: a 1/4" twist drill in the QCTP drill holder, entered in the Tools tab as a Twist Drill (D .2500, point 118, Q9). Touch it off on center (X0) and on the face (Z). Feed hold and the physical E-stop must be in reach. Run tab Optional Stop ON. Feed override at 25% for the first run.
- **20.2** Air cut, full retract. Set the Z work offset 1.500" in front of the real face (touch off the face as Z-1.500), so every Z below is in air. Drill-only program: T(drill), RPM = the gearbox speed, Feed .003, Z start .100, Z end -.500, Full retract, Peck .150, Dwell .5. Generate, then Edit/Run. Expected:
- **20.3** `M1` stop, then X moves to X0 at Z3, then Z moves straight to Z.100;
- **20.4** pecks feed to Z-.050 / -.200 / -.350 / -.500;
- **20.5** after each peck except the last: a rapid to Z.100, then a rapid to .010 above the last depth (Z-.040 / -.190 / -.340);
- **20.6** .5 s dwell at Z-.500, rapid to Z.100, Z to Z3 on X0, then X to X3;
- **20.7** DRO X reads 0.0000 for the whole cycle.
- **20.8** Abort (feed hold / E-stop) on any X motion between the move to X0 and the final move to X3, on any rapid that goes deeper than the previous peck, if the drill heads for the real face (the work offset is wrong), or if the first feed never starts (S far from the real speed: at-speed waits).
- **20.9** Air cut, chip break. Same offset and block with Chip break, Retract .010, Dwell 0. Expected: after each peck the drill backs off .010 (to Z-.040, -.190, -.340) and feeds on. It returns to Z.100 only at the end. Abort as in step 1.
- **20.10** Air cut, no peck. Same block with No peck. Expected: one feed from Z.100 to Z-.500, then a rapid to Z.100. Abort as in step 1.
- **20.11** Air cut, multi-block. Same 1.500" offset. Program: OD profile (Z end no deeper than -1.000), then the drilling block of step 1. Expected: the profile block ends at park, then `M5`/`M0`, the operator loads the drill, `T M6` and `G43` run, the tool check passes (no MISMATCH message), and the drill motion is as in step 1. If the tool check reports MISMATCH, stop and fix the tool table. Abort on any diagonal rapid between park and the centreline. Restore the real Z work offset afterwards.
- **20.12** Soft material (aluminium or delrin), drill-only, real face: Z start .100, Z end -.250, Full retract, Peck .100, Feed .002, low RPM, feed override 25-50%. Expected: the hole is on center and .250 deep to the tip (measure). Chips clear at each retract. Abort on chatter, a squealing drill, a drill that walks off center, or any unexpected motion.
- **20.13** Record the observations in a session note: depth measured, DRO X during the cycle, retract heights seen, whether the first feed waited for at-speed.
- **20.14** Rollback: delete the drilling block from the program. No machine files change.

### PR #27: [F19] Face passes only where they remove material
- **27.1** **Regenerate saved programs, machine idle.** Run `scripts/regression/regen.py` on base `kiro/lathe-twin` and on this branch over `scripts/regression/corpus.txt`, which includes the Desktop programs that are not on the Windows PC. Then run `compare.py BASE NEW`.
- **27.2** Expected: every program whose Z start is above its allowance, and whose X start is inside the stock OD (OD) or outside the pilot (ID), is SAME. Any program that changes loses only its `FACE PASSES` section; for ID offset-contour it may also lose the cleanup's first `G00 ... rise to clearance Z`.
- **27.3** Abort if any other program changes, or a changed program shows PART-CHANGED, a gouge, or material left.
- **27.4** List the changed programs in the Gate note.
- **27.5** **Post one face-at-Z0 job and read it.** OD 1.4 bar, profile X.6 Z0 -> Z-.4 -> X1.0 -> Z-1.0, X start 0, Z start 0, allowance .020, DOC .080, staircase, an 80 deg RH turning tool.
- **27.6** Expected: no `FACE PASSES` section. The first cutting motion is `Rough pass 1: approach` `G00 X1.4050 Z0.1100`, then `G00 X1.4050 Z0.0100`, then `G01 X1.3200 Z0.0100`. The header reads `; Stock Face Z: 0.0000`.
- **27.7** Abort if a face pass appears, or if any rapid below Z.010 has X inside the stock OD before that pass has cut it.
- **27.8** **Air cut that job.** Touch off Z with the tool clear of the face by at least 0.5" (G54 Z shifted +0.5, or no part in the chuck). Set feed override 25% and rapid override 25%, and keep a hand on the physical E-stop. Single-block from the start through the first two roughing passes, then run to the end.
- **27.9** Expected: the tool goes from park straight to the first roughing approach with no facing moves, and LinuxCNC raises no error.
- **27.10** Abort (E-stop) on any unexpected direction, a rapid toward the part below the approach Z, a following-error fault, or a comp error.
- **27.11** **Re-post one job that faces real stock.** Use a job you have run before with Z start above the allowance and X start 0 (for example Test Cut (T4 derived), Z start .1).
- **27.12** Expected: the face passes and the rest of the motion are identical to the last run.
- **27.13** Abort if any motion line differs.
- **27.14** **Rollback** if anything is wrong: revert this PR's merge. Nothing on the machine changes.

## Report back

Copy this block onto each PR (or into `claude.md` on agent-sync), then label the PR `gate-pass` or `gate-fail`.

```
Deploy: commit ____  started OK? Y/N  (error text if N)
PR #19: 19.1 __  19.2 __  19.3 __  19.4 __  19.5 __  19.6 __  19.7 __  19.8 __  19.9 __  19.10 __  19.11 __  19.12 __
PR #21: 21.1 __  21.2 __  21.3 __  21.4 __  21.5 __  21.6 __  21.7 __  21.8 __  21.9 __  21.10 __  21.11 __  21.12 __  21.13 __  21.14 __  21.15 __  21.16 __  21.17 __  21.18 __
PR #18: 18.1 __  18.2 __  18.3 __  18.4 __  18.5 __  18.6 __  18.7 __  18.8 __  18.9 __  18.10 __  18.11 __  18.12 __  18.13 __  18.14 __  18.15 __  18.16 __  18.17 __  18.18 __  18.19 __  18.20 __
PR #20: 20.1 __  20.2 __  20.3 __  20.4 __  20.5 __  20.6 __  20.7 __  20.8 __  20.9 __  20.10 __  20.11 __  20.12 __  20.13 __  20.14 __
PR #27: 27.1 __  27.2 __  27.3 __  27.4 __  27.5 __  27.6 __  27.7 __  27.8 __  27.9 __  27.10 __  27.11 __  27.12 __  27.13 __  27.14 __
Failures: item, what happened, exact message, time (for /tmp/lcnc_gui.log)
```
