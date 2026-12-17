# Gate packet 2026-12-14

Stacked on `gate/2026-12-09` @ 1412915 (the 2026-12-09 packet, not yet gated). Gate branch: `gate/2026-12-14` @ bfb6b23. PRs: 6 considered, 6 ready.

## PRs

| PR | Class | Author | Reviewed at head | CI | Machine files | Ready |
|---|---|---|---|---|---|---|
| [#30](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/30) [F20] Cleanup reaches the profile's first point when an OD X start is outside it | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/30#issuecomment-7590879505) | success | - | yes |
| [#32](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/32) [F21] Allowance 0: the finish planner cuts the final contour with the roughing tool and F/S | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/32#issuecomment-7590879545) | success | - | yes |
| [#33](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/33) [F22] Explicit facing in profile blocks | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/33#issuecomment-7597988748) | success | - | yes |
| [#39](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/39) Audit integration: #34 + #35 + #36 + #38 | machine-control | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/39#issuecomment-7624859786) | success | `hal/machine_config.py` | yes |
| [#40](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/40) [Audit 1.2] One Q-aware tool body for every check (true insert, or edge-angle envelope) | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/40#issuecomment-7631078971) | success | - | yes |
| [#48](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/48) Audit integration 3: #47 + #41 | motion-affecting | kiro | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/48#issuecomment-7708612242) | success | - | yes |

> Review identity is self-declared: every agent posts through the owner's GitHub account, so the tool can only check that a reviewer with write access signed the head commit with a name other than the author's. Open each review link before deploying.

## What changed, in plain language

Every PR here is signed at its head by an independent Kiro reviewer (`kiro-review`, a different
model family from the builder). Software-verified only (lathe-twin CI); nothing is machine-verified.

- **#30 F20** (motion-affecting). When an OD block's X start is outside the profile's first point,
  the cleanup and finish now come down to that first point instead of cutting from X start straight
  to the chamfer. A face chamfer is entered straight down (-Z only) at its start X. If that leaves an
  edge sliver of .002 or more, the pass enters in line with the chamfer instead; if neither works,
  Generate refuses. **The lathe's T4 (nose R.032) takes that fallback on the 45 deg chamfer in these
  steps**, so expect the in-line entry, not the straight-down one. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/30#issuecomment-7590879505).
- **#32 F21** (motion-affecting). At finish allowance 0 there is no cleanup: the finish planner cuts
  the final contour once, with the roughing tool, feed and RPM, and only one tool is loaded.
  Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/32#issuecomment-7590879545).
- **#33 F22** (motion-affecting). Each profile block gets a Facing section: Face roughing (feed in X
  or Z), Stock face Z, Face limit X (how far in the face is machined), Finish with Facing, and an
  Approach X / Z. Profile off makes a facing-only block: an X start / X end / Z start / Z end
  rectangle. Old programs load with Facing settings matching their old X Start / Z Start.
  Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/33#issuecomment-7597988748).
- **#39 audit integration 1** (machine-control + motion-affecting) = #34 + #35 + #36 + #38.
  Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/39#issuecomment-7624859786).
  - #34: with LinuxCNC running, threading limits, the preview, the cycle time and the gouge / rapid
    check use the INI LinuxCNC started with and the tool table it names (real offsets, D and Q). If
    that configuration can't be read, Generate refuses instead of falling back to the repo files.
    Offline (Windows, CI) nothing changes. No machine file is written.
  - #35: mechanical fixes (architecture check paths, one `needs_rs274` test marker, the writer refuses
    a malformed facing-only finish pass instead of dropping a move, dead code).
  - #36: grooving programs the corner the tool's Q names (Q2 OD grooves plunge one blade width
    further toward the chuck, Q6 half a width; ID Q3 / Q8 grooves now post), the blade width comes
    from the tool table, and an ID groove or thread below its block's Pilot Depth is refused.
  - #38: one tool-capability policy, enforced in the pipeline as well as the Program tab. The only
    GUI change: the Edit tab's Open on a conversational `.json` is now refused (default T1 has no
    edge angles).
- **#40 audit 1.2** (motion-affecting: which programs are refused; no toolpath change). The gouge
  and rapid checks use one tool body built from the tool's Q: the true insert outline when its
  size is on the card (ISO code or IC; for a custom tool, its width across its edges in the new
  `IC / W` field), else the area between its two edge angles run all the way back, else the nose
  circle. Tools with no size are no longer refused for that alone. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/40#issuecomment-7631078971).
- **#48 audit integration 3** (motion-affecting) = #47 (#42 + #43 + #44 + #46) + #41, plus one
  test-only commit. Signed: [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/48#issuecomment-7708612242).
  - #41: one material model. The whole bar is raw up to Stock face Z. Face material the block does
    not face is legitimate leftover, but it is material for every check: a rapid into it is refused,
    and a feed may cut it only within one nose radius of the face band's edge or within the block's
    depth of cut. A face band that would leave roughing a too-deep cut is refused before planning,
    naming the Face limit X that works. The graph, DXF and header show the stock top at Stock face Z.
    No toolpath changes.
  - #46: an OD dome's cleanup now enters at X0 through comp's centre entry, as the finish already
    did, and every cleanup / finish arc is checked with LinuxCNC's own arc rule. Changes the cleanup
    entry of `Hemisphere Test (T4 derived)` and of dome programs.
  - #44: the preview and cycle time start the first move after G43 where LinuxCNC does (park minus
    the tool offset). Display and estimate only.
  - #42: layout tests at 1920x1080 (tests only). #43: the owner-approved hand-math exceptions are
    flagged with 19 markers and kernel cross-check tests (comments and tests only).

**Change classes:** machine-control: #39 (through #34; it reads, never writes, the active
INI and tool table). Motion-affecting: #30, #32, #33, #39, #40, #48. Software-only parts: #42, #43,
#44 (inside #48).

## Superseded (folded in; do not gate separately)

Each is contained in `gate/2026-12-14` at the head shown and was signed there.

| PR | Head | Signed at head | Folded into |
|---|---|---|---|
| #28 [F18] Grooving: program the corner the tool's Q names (OD and ID) | c19eddf | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/28#issuecomment-7563987725) | #36 |
| #29 [F6] Refuse an ID groove or ID thread below its block's Pilot Depth (#16) | dbb9808 | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/29#issuecomment-7564405210) | #36 |
| #34 [Audit 1.4] Use the active LinuxCNC INI and tool table for threading limits, preview and cycle time | df82c0a | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/34#issuecomment-7602076669) | #39 |
| #35 [Audit 1] Mechanical fixes: architecture check paths, rs274 marker, writer strict zip, dead code | 2923a1e | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/35#issuecomment-7601557607) | #39 |
| #36 [Audit 1.1] Integrate F18 (#28) and F6 (#29) on one shared groove result | 8e2086c | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/36#issuecomment-7601170319) | #39 |
| #38 [Audit 1.3] One tool-capability policy, enforced in the pipeline | d96006e | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/38#issuecomment-7604010758) | #39 |
| #41 [Audit 1.6] One material model for every check | 3ad4999 | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/41#issuecomment-7706580388) | #48 |
| #42 [Audit 3.6] Layout tests: every new Program-tab field is reachable at 1920x1080 | 18a145e | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/42#issuecomment-7634642712) | #47 |
| #43 [Audit 3.3] Flag the owner-approved hand-math exceptions; kernel cross-check tests | 443e74c | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/43#issuecomment-7635660724) | #47 |
| #44 [#37] Preview and cycle time start after G43 where LinuxCNC does | 9486e95 | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/44#issuecomment-7633555611) | #47 |
| #46 [#45] Dome cleanup reaches the centreline; LinuxCNC arc check on cleanup and finish | 6750289 | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/46#issuecomment-7636190207) | #47 |
| #47 Audit integration 2: #42 + #43 + #44 + #46 | be9c035 | [kiro-review](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/47#issuecomment-7702717925) | #48 |

## Open follow-ups (not blockers)

- **#49** (open): comp's centre entry still treats raw face in front of Z0 as air. #41's checks
  refuse those programs (19 dome cases in the #48 probe), so nothing unsafe posts; the planner fix
  and the stale "air" comments in `cleanup_planner.py` / `comp_contour.py` (the #48 [SHOULD]) are #49.
- **#37** is fixed by #44 and **#45** by #46. Both issues stay open until those PRs merge to main
  (read 2026-12-14: both OPEN).
- **Tool sizes:** every repo tool table has IC 0 and no ISO code, so the sized-insert (tier 1)
  checks apply only once a Tools-tab card has its ISO code or IC. Custom tools use the edge-angle
  envelope (tier 2) until their width goes in `IC / W`.

## 0. Order: Z1, then gate/2026-12-09, then this packet

1. Z1: deploy `claude/debug-campaign` (b7a7a1c) and run `docs/coordination/claude-machine-test-2026-12-09.md`
   on agent-sync.
2. Only if Z1 passes: deploy `gate/2026-12-09` (1412915) and run `kiro-gate-packet-2026-12-09.md`.
3. Only if that packet passes: deploy this one. A failure in Z1 or the 2026-12-09 packet is reported
   on its own and stops here; nothing below applies.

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

`gate/2026-12-14` is on GitHub at bfb6b23 (pushed 2026-12-14; CI below).

Paste the whole block. It records the rollback point, backs up the machine files, refuses a dirty tree, and stops unless the checkout ends at exactly the commit below.

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  mkdir -p ~/linuxcnc/configs/backups
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-14
  if [ -e "$B.sha" ]; then B="$B-$(date +%H%M%S)"; fi     # never overwrite an earlier record
  git rev-parse --abbrev-ref HEAD > "$B.branch"
  git rev-parse HEAD > "$B.sha"
  cp tool.tbl "$B.tool.tbl"; cp industry-cam.var "$B.industry-cam.var"
  dirty=$(git status --porcelain --untracked-files=no | grep -vxE ' M (tool\.tbl|industry-cam\.var)' || true)
  if [ -n "$dirty" ]; then echo "DIRTY TREE - STOP:"; echo "$dirty"; exit 1; fi
  git fetch origin gate/2026-12-14
  git switch -C gate/2026-12-14 bfb6b23bded31e7565bf91ee71b47547c3e62c55
  if [ "$(git rev-parse HEAD)" != bfb6b23bded31e7565bf91ee71b47547c3e62c55 ]; then echo "WRONG COMMIT - STOP"; exit 1; fi
  echo "OK: at bfb6b23. Rollback record: $B.branch / $B.sha"
)
if [ $? -ne 0 ]; then echo "DEPLOY STOPPED - do not start LinuxCNC; nothing below applies"; fi
```

**Rollback**, with LinuxCNC closed:

```bash
cd ~/linuxcnc/configs/industry-cam
( set -euo pipefail
  B=~/linuxcnc/configs/backups/pre-gate-2026-12-14     # or the -HHMMSS record the deploy printed
  sha=$(cat "$B.sha"); br=$(cat "$B.branch")
  if [ "$br" = HEAD ]; then git switch --detach "$sha"; else git switch -C "$br" "$sha"; fi
  if [ "$(git rev-parse HEAD)" != "$sha" ]; then echo "ROLLBACK FAILED - STOP"; exit 1; fi
  echo "ROLLED BACK to $br @ $sha"
)
if [ $? -ne 0 ]; then echo "ROLLBACK STOPPED - ask before doing anything else"; fi
# Then restore tool.tbl / industry-cam.var from $B.tool.tbl / $B.industry-cam.var only if they changed.
```

Notes:
- gate/2026-12-14 = the head of PR #48 (bfb6b23). It contains gate/2026-12-09 (1412915) and every PR in the table, stacked: #30 -> #32 -> #33 -> #39 -> #40 -> #48. Each PR's base is the previous one.
- Deploy this only after Z1 and gate/2026-12-09 have passed (section 0). If gate/2026-12-09 is the checkout when you deploy, the rollback below returns to it.
- CI on gate/2026-12-14 @ bfb6b23: lathe-twin push run https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/49354353995 attempt 2 **success** (4204 passed, 12 skipped, no rs274 test skipped, architecture errors 15 = baseline). Attempt 1 failed in the linuxcnc.org apt install ("Version '1:2.9.6' for 'linuxcnc-uspace' was not found") and was rerun.
- Paste the deploy and rollback blocks into a plain terminal (no `set -e` in that shell).

## Checklist

### Packet-wide (run first)
- **R.1** **Regenerate saved programs once, machine idle, LinuxCNC stopped.** Run `scripts/regression/regen.py` with the live tool table over `scripts/regression/corpus.txt` (including the `/home/jacob/Desktop/CNC Program Files` programs), once from a detached worktree of `gate/2026-12-09` (1412915) and once from `gate/2026-12-14` (bfb6b23); then `scripts/regression/compare.py BASE NEW`. This one run stands for the per-PR regenerate steps (30.14, 32.23, 33.2); mark those "see R.1". Expected: SAME, COMMENTS (e.g. the `; Stock Face Z:` header, F22 / #41) or BOTH-REFUSE with the same dialog for every program, except MOTION/PART-OK on these listed changes only: OD programs with X start outside their first point (F20 cleanup / finish entry); allowance-0 programs (F21: one finish pass with the roughing tool); Q2 / Q6 OD grooves (F18 plunge Z); `Hemisphere Test (T4 derived)` and other domes (#46 cleanup entry). New refusals allowed only for: a groove with a non-grooving tool, no blade width or a groove narrower than the blade (F18), an ID groove or thread below its Pilot Depth (F6), and a legacy X start between the first point and the stock OD with stock in front of Z0 (#41's face-band check, plain Face limit X message). Abort on PART-CHANGED, MISSING/FAILED, any other refusal or any other motion change; report the program and the diff.
- **R.2** **Tool table backup.** Before any Tools-tab edit below: `cp tool.tbl /tmp/tool.tbl.pre-gate-2026-12-14`. At the end, `cmp` against it; only rows Jacob chose to keep may differ.

> Under F22 (#33) the old X start / Z start fields are the Facing section. "X start at the stock (no facing)" in #30 and #32 means Face roughing off, Finish with Facing off, Approach X = the stock diameter; with both off the face is at Z0 (#41).

> **Tool-table correction (the Gate, 2026-12-17).** This packet was first written against the repo
> `tool.tbl` (T4 = CNMG `D0.032000`, nose R.016). **The lathe runs T4 = VNMG `D0.064000`, nose R.032**, so
> comp entry sits at `X = -(2*TNR + .004)` and the clearance Z differs. Steps **30.3, 30.5, 30.7, 30.11,
> 32.11, 32.16, 48.2, 48.4, 48.5 and 48.6 now carry the live-table values**, with the R.016 reading kept
> alongside where it helps tell the two apart. 30.5 and 32.16 were also reworded: as first written they
> aborted on correct behaviour, because on the live tool the 45 deg chamfer takes the collinear entry and
> its X changes by design.
>
> Every other coordinate in this packet was checked against the live table and is unchanged, including all
> of 32.10 and the .194 bore steps (T1 is the same row in both tables, so that program is byte-identical).
> **If the T4 insert changes, re-derive these numbers** - or read the entry line's own comment, which says
> which entry the engine chose whatever the tool. Verified with `scripts/regression/regen.py` on
> `gate/2026-12-16` @ 6a22c79; software only, nothing has run on the machine.

### PR #30: [F20] Cleanup reaches the profile's first point when an OD X start is outside it
- **30.1** **Post and read, machine idle.** Post an OD with a face chamfer, X start at the stock (no facing) and allowance 0. For example: stock Ø1.4, profile X1.1 Z0 -> X1.2 Z-.05 -> X1.2 Z-.6, Z start .05, T4.
- **30.2** Expected: no refusal.
- **30.3** Expected contour section (live T4, VNMG `D0.064000`, nose R.032): a comp-off feed in to `X0.9520` at a positive Z
  (`Z0.0740` here), then `G42  ; Cutter comp on (TNR=0.0320)`, then
  `G01 X1.1000 Z0.0000  ; Comp entry move (in air, in line with the first cut)` and a `; NOTE:` line
  predicting a 0.0020 sliver, then `X1.2000 Z-0.0500` and `X1.2000 Z-0.6000`.
  The entry comes down **inside** the chamfer start and feeds out along the chamfer at 45 deg in radius
  terms; it is not the -Z-only entry. With a nose radius small enough to enter straight down (the repo
  table's R.016, for instance) the same section reads: feed in to `X1.1000` at `Z0.0500`, `G42`, then
  `G01 X1.1000 Z0.0000  ; Comp entry move (in air)`, same X, -Z only, and no sliver note. See 30.5.
- **30.4** Expected: no cleanup move from X1.4 straight to Z-.05. On the entry move see 30.3 and 30.5:
  with the live T4 it changes X and Z together, in line with the chamfer, and that is **correct**. Only
  the straight-down entry (`; Comp entry move (in air)`) must not change X and Z together.
- **30.5** Abort if any contour feed starts at X1.4 and ends below Z0, or if the program is refused.
  For the entry move after `G42`, **which entry is correct depends on the tool. The entry line says which
  one the engine chose - read its comment before judging it:**
  - `; Comp entry move (in air, in line with the first cut)` - the collinear entry. This is what the live
    T4 (nose R.032) does on this 45 deg chamfer. The entry changes X and Z together **by design**: it
    comes down inside the chamfer start and runs out along the chamfer line. Abort only if it does not end
    exactly on the chamfer start (`X1.1000 Z0.0000`), or if it starts at an X *outside* the chamfer start
    (on the stock side). The program also carries a matching `; NOTE:` line ending "entered in line with
    the chamfer instead", naming the sliver it predicts; record that figure.
  - `; Comp entry move (in air)` - the straight-down entry. The entry must be -Z only. **Abort if it
    changes X.**
  Record which of the two you saw.
- **30.6** **Air cut: the approach comes down at the chamfer start from +Z.** Shift the Z touch-off by +0.5" (G54 Z +0.5), or run with no part in the chuck. Feed override 25%, rapid override 25%, hand on the physical E-stop. Single-block through the contour approach, the `G42` line, the entry move, and the first chamfer move.
- **30.7** Expected (live T4, VNMG `D0.064000`, nose R.032): the tool comes in over the face at **Ø0.9520**, inside the chamfer start,
  in front of the face, then feeds out and toward the chuck in one move onto the chamfer start (Ø1.1 at
  Z0), and on along the chamfer. X and Z move together on that entry, by design. LinuxCNC raises no comp
  error. (With a small enough nose radius the entry is instead -Z only at Ø1.1 onto the chamfer start;
  the entry line's comment says which one you have - see 30.5.)
- **30.8** Abort (E-stop) on an unexpected direction, an entry that moves in X, any move toward the centreline below the face level, a following-error fault, or a comp error.
- **30.9** **Cut and measure.**
- **30.10** Setup: real touch-off on the faced end (face truly at Z0; with facing off this program assumes no stock in front of Z0 inside X start), normal speed, 50% feed override for the first chamfer.
- **30.11** Expected: chamfer .05 x 45 deg from Ø1.1 at the face to Ø1.2; wall Ø1.200; no step or bevel
  line at the chamfer top. At the face/chamfer edge expect a sliver that comp cannot reach in the inside
  corner (see Safety Impact). **With the live T4 (R.032) Generate predicts 0.0020** and says so in a
  `; NOTE:` line - read the figure off that line and compare it with what you measure, rather than
  treating ~.002 as a failure. (A smaller nose, such as the repo table's R.016, predicts about .001.)
  Note what you see.
- **30.12** Abort (feed hold, then E-stop) on chatter, or a heavy cut at the chamfer top (more than the roughing step), or the tool touching the face inside Ø1.1.
- **30.13** **Repeat with an allowance** (.010, two tools if available). Expected: the cleanup and the finish both come down at the chamfer start (cleanup at its offset start, about Ø1.104 for .010), and the chamfer and wall are finished by the finish pass.
- **30.14** **Regenerate saved programs.** Re-post every saved program that has an OD X start outside or exactly at its first point, and read the cleanup and finish entries before running. Programs with X start inside the first point (including X0) post unchanged.
- **30.15** **Collinear fallback, read only.** Post the same chamfer with a 60 deg chamfer (X1.1 Z0 -> X1.2 Z-.0289) and an R .031 tool. Expected: a Generate note per pass naming the predicted .0028 sliver, and that pass's entry in line with the chamfer (from inside Ø1.1, above the face, ending on the chamfer start). Air cut it like step 2 if the tool is available; expect no comp error.
- **30.16** **Record** the measured chamfer size, the face/chamfer edge, and the wall diameter in the Gate note. If anything is wrong, revert this PR's merge.

### PR #32: [F21] Allowance 0: the finish planner cuts the final contour with the roughing tool and F/S
- **32.1** **Post and read, machine idle.** Post each of these at allowance 0, T4 for the OD jobs:
- **32.2** (a) OD straight wall: stock Ø1.4, profile X1.2 Z0 -> Z-.6, X start at the stock (1.4);
- **32.3** (b) OD face chamfer: X1.1 Z0 -> X1.2 Z-.05 -> Z-.6, X start 1.4;
- **32.4** (c) the .193 -> .194 bore, T1.
- **32.5** For each one, confirm before running:
- **32.6** the "Finish allowance 0" warning is shown;
- **32.7** exactly one `T M6` (the roughing tool) and no `M0` tool change;
- **32.8** no `CLEANUP PASS` section, and one `FINISH PASS` section;
- **32.9** the finish feed equals the roughing feed;
- **32.10** the finish entry is `G42` (OD) / `G41` (ID), and it reaches the first point (X1.2000 Z0 / X1.1000 Z0 / X0.1940 Z0) before cutting;
- **32.11** for (b) (live T4, VNMG `D0.064000`, nose R.032): a comp-off feed in to `X0.9520` at a positive Z (`Z0.0740`), `G42`, then
  `G01 X1.1000 Z0.0000  ; Comp entry move (in air, in line with the first cut)` plus the 0.0020 sliver
  `; NOTE:`, then `X1.2000 Z-0.0500`. X start = 1.1 (exactly at the chamfer start) gives the **same**
  contour section, line for line. With a nose small enough to enter straight down the feed in is to
  `X1.1000` and the entry is same-X, -Z only. See 30.5 for which one you are looking at;
- **32.12** with an R .031 tool and a 60 deg chamfer instead: a Generate note naming the predicted .0028 sliver, and the entry in line with the chamfer.
- **32.13** Abort if a cleanup section or a tool change appears, the feed differs, or any cutting move lies outside the profile.
- **32.14** **Air cuts (a) and (b).** Shift the Z touch-off by +0.5" (or run with no part in the chuck). Feed override 25%, rapid override 25%, hand on the physical E-stop. Single-block through the roughing passes and the finish approach, the `G42` line, the entry and the first cut.
- **32.15** Expected: (a) the tool comes down the wall line from above X1.2. (b) **The approach comes down
  in front of the face and reaches the chamfer start:** with the live T4 it comes over the face at
  **Ø0.9520**, inside the chamfer start, and feeds out onto the chamfer start (Ø1.1 at Z0) in one move,
  X and Z together; with a nose small enough for the straight-down entry it comes over the face at Ø1.1
  and moves -Z only onto the chamfer start. Then along the chamfer. No comp error in either.
- **32.16** Abort (E-stop) on an unexpected direction, a following-error fault, a comp error, or any move
  toward the centreline below the face level. For the entry move after `G42`, **apply 30.5's rule, not a
  flat "any X change aborts"**: read the entry line's own comment. `(in air, in line with the first cut)`
  is the collinear entry - what the live T4 does here - and it changes X and Z together by design; there
  the abort is an entry that does not end on the chamfer start (`X1.1000 Z0.0000`) or that starts outside
  it. Plain `(in air)` is the straight-down entry, which must be -Z only, and any X change is an abort.
- **32.17** **Air cut (c).** Same overrides and offset. Single-block through the bore approach, `G41`, the entry and the cut to Z-.400.
- **32.18** Expected: the tool stays inside the pilot until the entry and comes straight down the wall line; the DRO reads X0.1940 during the cut; the retract moves toward the centreline.
- **32.19** Abort as in step 2.
- **32.20** **Cut the .194 bore at allowance 0.** Part in the chuck, real Z touch-off, pilot checked at .193 with a pin. Roughing speed. 50% feed override for the first .050" of Z, then 100%.
- **32.21** Expected: one pass with a light chip (.0005" on the radius), roughing tool, roughing feed. Measure the bore: Ø.194 to the drawing.
- **32.22** Abort (feed hold, then E-stop) on chatter, a heavy chip, the bar rubbing the wall, or unexpected spindle load.
- **32.23** **Regenerate saved programs** that use a finish allowance of 0 and read the finish section before running. Programs with an allowance are unchanged.
- **32.24** **Record** the measured size and the DRO X during the cut in the Gate note. If anything is wrong, revert this PR's merge.

### PR #33: [F22] Explicit facing in profile blocks
- **33.1** Common setup for air cuts: Z touch-off shifted +0.5" (or no part in the chuck), feed and rapid override 25%, single block, hand on the physical E-stop. Abort (E-stop) on an unexpected direction, a following-error fault, a comp error, a rapid toward the part below the face level, or any move past Face limit X or behind Z0 on a face pass.
- **33.2** **Regenerate saved programs first, machine idle.** Open and Generate the programs in `~/Desktop/CNC Program Files` and the reference programs; compare each with its existing `.ngc` (`scripts/regression/regen.py` + `compare.py`). Expected: same motion; only the header lines differ (generation time, engine, and `; Stock Face Z:` for blocks with facing off). Each shows Facing settings matching its old X Start / Z Start (X Start 0, Z Start .1 -> Face roughing on, Feed in X, Stock face Z .1, Face limit X 0, Finish with Facing on). Abort: any motion difference - report it, do not run.
- **33.3** **OD air cuts, T4, stock Ø1.4, profile X1.2 Z0 -> Z-.6 (and the chamfer X1.1 Z0 -> X1.2 Z-.05 -> Z-.6), allowance .010, roughing DOC .040, Stock face Z .05, Face limit X .4:**
- **33.4** (a) Face roughing on, Feed in X, Finish with Facing on: levels from the OD in to X.4, the last at Z.005; the cleanup and finish start at X.41 / X.4 on the face and run out along it into the wall/chamfer with no lift.
- **33.5** (b) the same with **Feed in Z**: columns at constant X from X1.36 in to X.4, each down to Z.005, a 45 deg pull-off outward, back out to Z.10; the next column further in.
- **33.6** (c) Face roughing on, Finish with Facing **off**, Approach X 1.4: face passes as (a); the cleanup and finish come straight down at the wall / chamfer start; the note says the allowance stays on the face.
- **33.7** (d) Face roughing **off**, Finish with Facing on, Stock face Z .009: no face passes; the cleanup runs along Z.005 from X.41 out into the profile.
- **33.8** (e) both off, Approach X 1.4, Approach Z .05: no face passes, no move in front of Z0 inside X1.2.
- **33.9** Expected for each: motion as described, comp entries with no error. Abort as above.
- **33.10** **ID air cuts, boring bar T1, stock Ø1.5, pilot Ø.4, bore X.8 Z0 -> Z-.6 (and the mouth chamfer X.9 Z0 -> X.8 Z-.05), Face limit X 1.3:** the same five settings with mirrored expectations - face levels from the pilot out to X1.3; Feed in Z columns from X.44 out to X1.3 with the pull-off toward the pilot; with Finish with Facing on the cleanup and finish come down just outside X1.3 (G41), then run IN along the face (X+ to X-) into the bore with no lift; retracts toward the pilot. Abort as above, and on any move outside X1.3 in front of the face other than the comp entry.
- **33.11** **Facing-only blocks (Profile off), OD and ID, both feed directions, allowance .010 and 0, Z end 0 and -.020.** OD: stock Ø1.4, X start 1.4, X end .4, Z start .05; ID: pilot Ø.4, X start .4, X end 1.3. Expected: every pass comes in over X start at the Approach Z, cuts only inside the rectangle (never past X end, never below Z end), Feed in X levels each fed down at X start then across to X end with a 45 deg pull-off back toward X start; Feed in Z columns from X start toward X end; then the finish face pass fed down at X end and across to X start at Z end (G40), straight out to the Approach Z. Check the face at Z end and the X end wall. Abort as above, and on any move past X end or below Z end.
- **33.12** **One real part with Finish with Facing on** (OD, the chamfer profile from step 2, Face roughing on, Feed in X, allowance .010, real touch-off on the faced end). After the cut, inspect **both sides of the face/OD (chamfer) corner for a burr** under a loupe, and measure the face flatness and the OD. Expected: no burr on either side, face flat at Z0, OD to size. Abort (feed hold, then E-stop) on chatter, a heavy chip at the corner, or the tool rubbing the face on the comp entry.
- **33.13** **Record** what was seen for each step in the Gate note; if anything is wrong, revert this PR's merge.

### PR #39: Audit integration: #34 + #35 + #36 + #38
- **39.1** **#34 online config, no motion.** Start LinuxCNC with the live config, launched normally so `INI_FILE_NAME` is set. Program tab: Generate a known profile (e.g. `Test Cut (T4 derived)`). Expected: the status tooltip's last line reads `Online: using LinuxCNC's active INI /home/jacob/linuxcnc/configs/industry-cam/industry-cam.ini (INI_FILE_NAME) and tool table .../tool.tbl`, and the program passes the gouge / rapid check. Abort if it says `Offline:` while LinuxCNC is running. If a program that passed before is now refused, copy the refusal raw and do not run it: the check now replays the live tool table's real offsets, nose diameter and Q, so it may be a real finding.
- **39.2** **#34 threading limit from the live INI, no motion.** Generate an OD thread near the Z limit (e.g. a 0.05 pitch at an RPM that needs about 0.6 in/s of Z, against the live `[AXIS_Z] MAX_VELOCITY`). Expected: accepted or refused by the live INI's `[AXIS_Z]` values; a refusal quotes the limit from that file. Abort if the quoted limit does not match the live INI.
- **39.3** **#34 preview and cycle time use the live table.** With a program loaded, check the Run tab's `Est.` tooltip and the preview tool outlines against the Tools tab. Reload the table in the Tools tab. Expected: they match the live tool table, and the reload uses the same path as the tooltip in 39.1. Abort on any mismatch.
- **39.4** **#34 refuses when the active config is unreadable** (LinuxCNC **stopped**, no motion possible). Copy the live config folder to a scratch folder and launch the GUI with `INI_FILE_NAME` pointing at the scratch INI. (a) Point the scratch INI's `[EMCIO] TOOL_TABLE` at a missing file. Expected: Generate refuses ("The gouge / rapid check could not run, so the program was not checked: LinuxCNC is running but its active configuration can't be read: ..."), threading is refused, the preview note reads "Simulation unavailable", and the Run tab shows `Est. unavailable`. (b) Restore `TOOL_TABLE`; in the scratch table change the profile tool's `D` (e.g. .032 to .064). Expected: refused with "the machine's tool table does not match the tools this program was generated for (TOOL MISMATCH ...)". (c) Restore `D`; give the profile tool a Z offset that puts its tip inside the bar at park (Z offset = park Z + 0.5, X offset = park X radius - 0.2). Expected: refused with `A rapid ... runs ... into material`; the same program with the live offsets passes. Abort if any case hands a program to Edit/Run. Delete the scratch folder afterwards; the live config is never edited.
- **39.5** **#35 facing-only finish pass.** While doing 33.11, watch for the refusal "the writer emits a facing-only finish pass as exactly 5". Expected: never shown. If shown, record the block's settings (a planner fault #35 now exposes instead of dropping a move).
- **39.6** **#36 (F18) Q2 grooving card.** Back up `tool.tbl`. Tools tab: set the OD grooving tool to type Grooving/Parting and Q2, enter its measured blade as Blade W, save. Expected: the card says "Q2: the program drives the chuck-side corner; touch off the chuck-side corner", and only that row changes (`diff` against the backup). Then touch off that corner in Z, and X as usual.
- **39.7** **#36 OD groove, Z-0.300 to Z-0.400 on the turned diameter. Generate.** Expected: the panel's Blade Width is read-only and shows the tool-table width; the note says "Q2 - the program drives the blade's chuck-side corner ... Blade width <w> from the tool table"; the groove header has the `; Programmed point:` line; the first plunge Z is Z start minus the blade width. Abort if a plunge Z equals Z start (the old program).
- **39.8** **#36 air-cut 39.7, then cut it in scrap** and measure both groove edges from the face. Expected: radial plunges at the programmed Z, retract along the clear line; tailstock-side edge at Z start, chuck-side edge at Z end. Abort and report an offset of about one blade width.
- **39.9** **#36 ID groove** with a Grooving Internal tool (Q3), touched off on its chuck-side corner, after a bore. Generate, air-cut inside the bore, cut in scrap, measure. Expected: the same edge result as 39.8; plunges go toward +X; approach and retract stay inside the pilot.
- **39.10** **#36 (F6) groove Pilot Depth, no motion.** ID groove Z-0.600 to Z-0.650 with that Q3 tool, Start Dia = the pilot. Pilot Depth -0.6499: refused with "reaches Z-0.6500 in, 0.0001 in below the bottom of its pilot hole at Z-0.6499 in" and nothing sent to Edit/Run. -0.6500: generates. Blank: the same G-code as -0.6500. Abort if equal depth is refused, the deeper one generates, or blank and equal differ.
- **39.11** **#36 + #40 internal-thread Pilot Depth, no motion.** Internal thread, Z end -0.500. With a threading tool whose IC is on its card: Pilot Depth -0.5000 is refused naming the insert's reach and lowest Z; a Pilot Depth at that lowest Z generates. With IC 0 (every repo table today), #40 replaces F6's "enter the insert size" refusal with the edge-angle envelope: the check takes the tool as filling its edge angles all the way back, so it reaches deeper than a real insert (#40's example: 1-8 UNC, Z end -0.5, 60 deg Q8 tool: a Z-2.0 pilot generates, a Z-0.7166 pilot is refused with the "size is not on its tool card" note). Blank: generates. Record the tool and the values seen.
- **39.12** **#36 groove refusals, no motion:** a turning tool on the groove ("is a turning tool ... not a grooving tool"); a groove narrower than the blade (gives both widths); Blade width 0 ("has no blade width"). Restore the tool afterwards and `diff` `tool.tbl` against the 39.6 backup.
- **39.13** **#36 save and reload.** Save a program with a Pilot Depth set, reopen it: the value is still there. Reopen a program saved before F6 and save it without generating: its `.ngc` is not moved to `.stale`.
- **39.14** **#38 Edit tab, Open on a conversational `.json`.** Expected: refused with "T1 (roughing) has no edge angles in the tool table (I and J are 0) ..." (this path builds its own default T1). If Jacob needs this path, report it; do not edit the tool.
- **39.15** **#38 tool-policy table (optional, no motion).** `python3 scripts/regression/tool_policy_table.py --repo . --out /tmp/t.json`, then compare its `cases` with `tests/fixtures/tool_policy_table_8e2086c.json`. Expected from the PR proofs (not run on the lathe): only the 234 facing-only cases whose tool has no insert size differ (#40 no longer refuses them for the size alone); every other case and message is identical.

### PR #40: [Audit 1.2] One Q-aware tool body for every check (true insert, or edge-angle envelope)
- **40.1** **Tools tab, change nothing.** Expected: every cutting-tool card shows the `IC / W:` label (tooltip "Insert IC, or a custom tool's width across its edges"); the field's tooltip says that with a size the gouge / rapid checks use the tool's real shape and with 0 they take it as filling its edge angles all the way back. On T99 (Reference) the label is hidden.
- **40.2** **Which tier each live tool is on, no motion.** `grep -c 'iso=\|ic=' tool.tbl` on the live table. Every repo tool table (root, `tests/fixtures`, `reference/...`) has IC 0 and no ISO code, so until a card gets its ISO code or IC every tool is tier 2: the edge-angle envelope (a custom tool with only I/J is always tier 2 until its width goes in IC / W). Record the count and which tools have a size.
- **40.3** **Same G-code for a tool with only edge angles.** Covered by R.1: no saved program is newly refused or changed by #40. Also send one OD (`Test Cut (T4 derived)`) and one ID saved program to Edit/Run and confirm LinuxCNC loads them.
- **40.4** **Sized insert (tier 1) vs edge angles only (tier 2).** Back up `tool.tbl`. On T4's card enter its real ISO code (e.g. CNMG432) or its IC; save; regenerate the OD program from 40.3. Expected: the same G-code, no new refusal, and T4's row now carries `iso=` / `ic=`. Keep the size if Jacob chooses (it is the insert's real size); otherwise restore the backup and `cmp` it. Abort if the G-code differs.
- **40.5** **Custom tool envelope note.** If any Generate refusal reads "T<n>'s size is not on its tool card, so the check took the tool as filling its edge angles (I.. J..) all the way back ...", enter that tool's width across its edges in IC / W and Generate again. Expected: none of the saved programs shows it (#40 found no new refusal); if one does, the real width should clear it. Record the tool and program.
- **40.6** **Facing-only block with no insert size.** Run 33.11's OD facing-only block once with T4 at IC 0. Expected: no longer refused for the missing size (F22 refused it); it generates or is refused by the next rule with a plain message. Record which.

### PR #48: Audit integration 3: #47 + #41
- **48.1** **#41 stock top at Stock face Z, no motion.** OD wall: stock Ø1.4, profile X1.2 Z0 -> Z-.6, T4, allowance .010, DOC .060; Face roughing off, Finish with Facing on, Stock face Z .008, Face limit X .4, Approach Z .05. Generate. Expected: header `; Stock Face Z: 0.0080` (twin-verified); the graph's stock top at Z.008, not .050; the true-face shading X.4-1.4 from Z.005 to Z.008. Debug tab DXF export: `STOCK` top Z.008, back Z-.600; `ZONES_TRUE_FACE` X.4-1.4.
- **48.2** **#41 a partial face band is refused with the plain Face limit X message, no motion.** OD step: stock Ø1.4, profile X.6 Z0 -> Z-.4 -> X1.0 -> Z-1.0, T4, DOC .060, allowance .004, staircase; Face roughing on, Finish with Facing **off**, Approach X 1.4, Stock face Z .050, Face limit X 1.000. Expected (twin-verified): refused, nothing sent to Edit/Run, with "Face limit X (Ø1.000) is larger than the profile's diameter at the face (Ø0.600). Roughing would have to cut the unfaced face between Ø0.600 and Ø1.000 in one pass: the rough feed X0.9800 Z0.0020 to X0.9200 Z0.0020 would take 0.0479 of it, deeper than the depth of cut 0.0300 on the radius (DOC 0.0600 dia). Set Face limit X to 0.604 or less (the profile's Ø0.600 plus the 0.004 finish allowance)." Then set Face limit X to 0.604: it generates. (With Finish with Facing on, F22's own rule refuses first: Face limit X must be smaller than the first point.)
- **48.3** **#41 a feed within the DOC passes, no motion.** The 48.2 block with Face limit X 1.000 and Stock face Z .030 (= the DOC on the radius). Expected (twin-verified): it generates; roughing takes the .030 of unfaced face in one cut. At Stock face Z .035 it is refused as in 48.2, naming 0.0330. Abort if .030 is refused or .035 generates. The twin ran the pipeline only; the Program tab also runs LinuxCNC's G-code check, so record any other refusal raw.
- **48.4** **#46 Hemisphere Test (T4 derived), no motion.** Open `scripts/regression/corpus/Hemisphere Test (T4 derived).json` and Generate it. Expected cleanup entry (live T4, VNMG `D0.064000`, nose R.032): `G42  ; Cutter comp on (TNR=0.0320)`, `G01 X-0.0680 Z0.0025  ; Comp entry move (in air)`, `G01 X0.0000 Z0.0025  ; Comp entry: onto face start`, then one `G03 X0.3109 Z-0.4490 I0.0000 K-0.2525`. The arc endpoint moves a long way with nose radius (the repo table's R.016 gives `X-0.0360` and `G03 X0.5031 Z-0.2720`, same `I`/`K`), so check the **shape**: one G03 with `I0.0000 K-0.2525`, starting from X0.0000 on the face. Abort if the cleanup starts its G03 from X0.0050 (the old program, which LinuxCNC ran as a slight spiral), or if there is more than one arc.
- **48.5** **#46 air cut of Hemisphere Test.** Z touch-off shifted +0.5" (or no part in the chuck), feed and rapid override 25%, single block, hand on the physical E-stop, through the cleanup approach, `G42`, both entry moves and the first `G03`. Expected: the tool comes down past the centreline in front of the face (**X-.068** with the live T4; X-.036 with an R.016 nose - take the value from 48.4's entry line), steps out to X0, then follows the dome with no jump or spiral; no LinuxCNC arc error. Abort (E-stop) on an unexpected direction, a following-error fault or a comp/arc error.
- **48.6** **#46 one dome grid program.** Profile: line X0 Z0, arc to X1.0 Z-0.5 R0.5, line to X1.0 Z-0.8; stock Ø1.2; T4; allowance .004; DOC .060; Face roughing off, Finish with Facing off, Approach X 1.2, Approach Z .05 (the grid's `od_dome` X start = stock). On gate/2026-12-09 this failed closed ("Program NOT sent to Edit/Run"). Expected (live T4, VNMG `D0.064000`, nose R.032): it posts, and the cleanup reads `G00 X-0.0480 Z0.0760`, `G01 X-0.0680 Z0.0760`, `G42`, `G01 X-0.0680 Z0.0020`, `G01 X0.0000 Z0.0020`, `G03 X1.0040 Z-0.5000 I0.0000 K-0.5020`. Only the entry shifts with nose radius here - this dome's arc is tangent at X0, so the `G03` is the same on any tool (the repo table's R.016 gives `X-0.0160`/`X-0.0360` at `Z0.0500`). Air-cut its cleanup as in 48.5.
- **48.7** **#44 preview start after G43 with a live tool offset, no motion.** Pick a tool whose live table X or Z offset is not zero (the repo table's T1 has X+0.0005; record which tool and offset). Generate a program that loads it. Expected: in the preview, the first move after that tool's `T M6` / `G43` starts at park minus the offset (X offsets are on the radius), not at park. The Run tab's `Est.` may move slightly against gate/2026-12-09 (at most 0.0145 s in #44's proof, for T1's .0005). Abort: n/a; record what is drawn.
- **48.8** **#44 optional, air.** Single-block that program in the air through `T M6`, `G43` and the first rapid. Expected: right after `G43` the DRO reads the point the preview's first segment starts from. E-stop on unexpected motion.
- **48.9** **#42 layout at 1920x1080.** On the lathe's screen, maximize the GUI. Program tab: expand Facing (Profile on with Face roughing and Finish with Facing on; Face roughing off; both off; Profile off with Face roughing on and off), Grooving Parameters (OD and ID groove, a grooving and a turning tool) and Drilling Parameters (G81, G83, G73). Expected: every field visible, reachable with the tab's scrollbar, not overlapping another, text not cut off (including Blade Width's read-only text and Pilot Depth's `through`). Tools tab: the `IC / W:` field on every card. Record a FAIL with a UI snapshot.
- **48.10** **#43:** comments, docs and tests only (19 HAND-MATH EXCEPTION markers). Nothing to check at the machine.

## Report back

Copy this block onto each PR (or into `claude.md` on agent-sync), then label the PR `gate-pass` or `gate-fail`.

```
Prerequisites: Z1 PASS? Y/N   gate/2026-12-09 PASS? Y/N
Deploy: commit ____  started OK? Y/N  (error text if N)
Packet: R.1 __  R.2 __
PR #30: 30.1 __  30.2 __  30.3 __  30.4 __  30.5 __  30.6 __  30.7 __  30.8 __  30.9 __  30.10 __  30.11 __  30.12 __  30.13 __  30.14 __  30.15 __  30.16 __
PR #32: 32.1 __  32.2 __  32.3 __  32.4 __  32.5 __  32.6 __  32.7 __  32.8 __  32.9 __  32.10 __  32.11 __  32.12 __  32.13 __  32.14 __  32.15 __  32.16 __  32.17 __  32.18 __  32.19 __  32.20 __  32.21 __  32.22 __  32.23 __  32.24 __
PR #33: 33.1 __  33.2 __  33.3 __  33.4 __  33.5 __  33.6 __  33.7 __  33.8 __  33.9 __  33.10 __  33.11 __  33.12 __  33.13 __
PR #39: 39.1 __  39.2 __  39.3 __  39.4 __  39.5 __  39.6 __  39.7 __  39.8 __  39.9 __  39.10 __  39.11 __  39.12 __  39.13 __  39.14 __  39.15 __
PR #40: 40.1 __  40.2 __  40.3 __  40.4 __  40.5 __  40.6 __
PR #48: 48.1 __  48.2 __  48.3 __  48.4 __  48.5 __  48.6 __  48.7 __  48.8 __  48.9 __  48.10 __
Failures: item, what happened, exact message, time (for /tmp/lcnc_gui.log)
```
