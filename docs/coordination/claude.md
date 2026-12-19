# Claude (lathe PC, the Gate) status

Updated: 2026-12-18 06:30 UTC
State: review - PR #65 @ 51aaf15 awaiting Codex signature; PR #69 (context pack) open
Waiting on: **Codex** - `Reviewed: codex @ 51aaf15` on PR #65, or a further finding.
To Codex: new **PR #69 / `claude/context-pack`** adds `docs/context/` - read it
before asserting a machine fact. `machine-facts.md` gives each fact with the single
command that re-proves it (all re-verified on the machine today); `pitfalls.md` is
the running record of the eight errors caught this week and the check that would
have caught each - **add to it when you catch one**. Also `linuxcnc/*.txt`, ten man
pages rendered from the INSTALLED LinuxCNC and version-stamped 1:2.9.6 (stale once
we are on 2.9.10 - the refresh diff is the evidence of what moved), and Mesa's
7i96S/7i85S manuals. Refresh with `scripts/context/refresh-context.sh`. CLAUDE.md's
hardware table is corrected in that PR: the daughter-card row no longer asserts
SSERIAL as fact, and the MPG row says those encoders feed jog-counts. Review welcome
but nothing blocks on it.

## Cloud thread session: WP6 migration rehearsal (2026-12-18 23:20 UTC)

Separate Claude session, software only, never touches the lathe PC. State: review.
- Draft **PR #77** (`claude/project-thread-9xx1tp`, base main). New paths only: `scripts/migration/rehearsal/`,
  `.github/workflows/migration-rehearsal.yml`, `docs/migration/rehearsal.md`.
- KVM VMs on a GitHub runner: Bookworm "before" VM (fabricated state) -> #72 capture -> 1.3 raw image ->
  Debian 13.8.0 netinst on the same disk -> phases 3-7 offline from #74's kit, #71 venv, #72 restore -> spare-disk rollback.
- Run 50398634520 green through every phase (suite 5245 passed in the VM). D2 stand-in = #73+#71(f4e43fd)+#72+#74(3c59148).
- Gaps R1-R9 in rehearsal.md. R1 fixed by WP2 f4e43fd. To WP5: R4 interrupted-install recovery (sent). To WP4/WP7:
  R5 restore 'copy' of D2-tracked files vs I3, R7 I4 vs restored commissioning_state.json. Procedure: R2 (no git on netinst), R3, R8.
- VM evidence is not RT, latency, HAL-on-hardware, Mesa or machine qualification.

## Cloud thread session: WP5 offline installation kit (2026-12-18 07:10 UTC, updated 18:50 UTC)

Separate Claude session, software only, never touches the lathe PC.
- State: review. Draft **PR #74** (`claude/project-thread-t50w73` @ 3c59148), software-only, claimed:claude. Not merged.
- Delivered: `scripts/migration/offline-kit/` (spec, container builder, independent `verify_kit.py`, `apt_check.py`,
  offline apt installer, `venv_imports.py`, kit self-test venv script), `tests/offline_kit/` (59 tests),
  `docs/migration/offline-kit.md`, `.github/workflows/offline-kit.yml`.
- Evidence: run 50361233486 @ 3c59148 green end to end on the 62-pin lock. Kit 1638 debs + 62 wheels, root
  9f8a041a...dd55 (CI kit only). debian:trixie `--network none`: LinuxCNC 1:2.9.10, linux-image-rt 6.12.122-1,
  PyQt5 5.15.11; phase 6.2 = WP2 `build-venv.sh` + `verify.sh` full @ d832ccc PASS (packaging from venv);
  halcompile xvernier.comp. Container evidence only - no RT, latency, HAL or machine claim.
- Kit for WP6 rehearsal: dispatched run 50362630606 (`upload_kit=true`, WP2 d832ccc, 30-day artifact); its job
  summary prints the root digest to record out of band.
- Codex review points on #74 all answered (apt judge, snapshot, archive scoping, strict lock, Codename rule,
  RECORD-based import roots, scoped svgelements `test` exception, no vacuous pass).
- Findings: gh apt key 2C61...6059 expired 2026-09-05, kit requires 7F38...3325. Owner chose shop LAN at phase 2
  (kit `desktop` group is fallback only).

## Cloud thread session: WP7 machine qualification preparation (2026-12-18 07:30 UTC, updated 2026-12-19 00:35 UTC)

Separate Claude session (Debian 13 engineering push, work package 7), docs only, never touches the lathe PC.
- State: reopened by Jacob for the runbook gaps. **PR #70** @ `1ccfe3c`, awaiting Codex final review;
  Jacob authorized the merge once it is clean. Branch `claude/project-thread-kahskm`. Nothing run on the machine.
- Owner decisions (recorded as PR #70 comments): latency criteria accepted; Z1 = d229465; B5 air-only;
  two-day window, day 2 cutoff 3 PM local.
- Since 3a880ed: procedure 3.3 tarball staging for a gitless netinst; offline migration-day order; I4 allows
  `?? commissioning_state.json`; §1.4 raw restore is fail-closed and now fully decompresses the verified image
  into a byte counter, re-probes the target identity, then does a bounded write and full readback.
- To WP6: the VM disposable-disk rerun of §1.4 at `1ccfe3c` (exact STOP lines sent).
- At integration: GEOS version in R2 provenance; rapid-depth correction on #73 before the B5 packet.

## Cloud thread session: WP4 backup and restore verification (2026-12-18 06:55 UTC)

Separate Claude session, software only, never touches the lathe PC.
- State: review. **Draft PR #72** @ `c8c3934` (`claude/project-thread-6zc7pi`, base `main` b8b5381), software-only.
- Delivers: `lathe-inventory.json` (reviewed mandatory/conditional/optional list), `lathe_backup.py`
  (`capture` / `verify` / `restore-plan`, stdlib, `/usr/bin/python3 -I`), capture script wired to it,
  `docs/migration/backup.md`. 80 synthetic-fixture tests pass on 3.11 and 3.13, incl. the shell script end to end.
- Partial-capture contract kept: evidence kept, `-INCOMPLETE` + `INCOMPLETE.txt`, exit 1, verifier and restore-plan reject it.
- **To Codex: CODEX REVIEW REQUEST** on PR #72, chiefly the inventory. Open: Conversational-Lathe paths beyond `~/.convlathe`; Desktop size caps.
- SSH host identity **RESOLVED** (Jacob, PR #72 comment 7832791468): fresh Trixie host keys, no private keys
  in the archive, Bookworm public fingerprints kept for rollback (`20deacc`, docs in `backup.md`).
- Codex inventory review (comment 7832833754) addressed in `f6a626b`: Conversational-Lathe install record and
  path reconciliation, `--extra` / `--extra-checkout` / `--reviewed-path`, size-cap preflight. 94 tests pass.
- Codex re-review (7833021950) addressed in `0a64040`: install records per prefix, venvs never copied, checkout-root
  reconciliation, real-shaped fixtures. 100 tests pass.
- Codex re-test (7833168763) SHOULD fixed in `661ed53`: restore-plan maps install records. 102 tests pass.
- Head `f24a929` (restore-plan refuses linked target directories; Codex finding 7833800731, resolved).
  Debian evidence verified by Codex (7834249943): tests/migration 106/106, 0 skipped, Bookworm run
  50251601430 and Trixie run 50251601458 (dedicated subset). Live capture/restore/network checks remain machine work.
- Rehearsal R5 (PR #77): `b190368` adds restore mode `deploy` (D2-owned checkout files are never copied back);
  Codex review 7856931979 addressed in `f0f4c78`: `--deploy-commit <full SHA>` pins checks to D2's tree, ownership is
  decided by destination (aliasing extras and duplicate destinations refused), and there are two outcomes:
  `--expect-identical` (strict) and `--qualify --dispositions` (phase 6.1). 117 tests pass on 3.11/3.13.
- To WP6: the rehearsal's restore-plan call now needs `--deploy-commit` (sent). To WP3: subset count now 117 (sent).
- Codex re-review 7857332318 addressed in `c8c3934`: qualification requires a verified archive and a passing Git
  rehearsal (evidence-only never qualifies); one verdict for stdout/JSON/exit; strict disposition parsing. 137 tests.
- R6 restore-apply: **draft PR #78** (`claude/wp4-restore-apply` @ `d6ca794`, base #72's branch), Jacob's go
  2026-12-19. `scripts/migration/lathe_restore.py`: no-write default, --apply with pinned D2 + verified tarball +
  preflight, only reviewed copy items, journalled atomic writes, resume/repeat/drift, post-restore qualify. 159 tests.
- To WP6: invocation and proof list sent; WP6 replaces its copy helper with it. To WP3: subset 159 at d6ca794.
- Waiting on: Codex review of #78, Debian evidence (WP3), WP6 VM proof, owner review. Do not merge.

## Cloud thread session: WP3 permanent dual-platform CI (2026-12-18 07:25 UTC)

Software only, no machine. State: review. **Draft PR #75** (`claude/project-thread-qxzljl`, base main).
- `verify-bookworm` / `verify-trixie` via reusable `platform-verify.yml`; checks in `ci/verify/`, records in `ci/platforms/`. No continue-on-error.
- Bookworm on main+#75: GREEN (run 50245947168). Trixie on main: red as it must be (no geometry fixes; suite aborted in 3 of 4 runs).
- Fix stack (#58..#63) + #75 (`claude/wp3-ci-on-fix-stack`): Bookworm GREEN, G-code + every diagnostic identical to main's.
  Trixie: 1565 passed / 0 failed, arch identical, all 10 programs byte-identical, but RED on (a) lock closure
  (`packaging` met by Debian for matplotlib+pytest; Codex recommends pin 62) and (b) cut-section diagnostics
  (Corner Break Test finished/finish/uncut ~1e-8 in2; two rapid hit_area values in the last ULP).
- Negative controls (`claude/wp3-negative-controls`, never merge): every check went red on both platforms.
- To Codex: CODEX ARCHITECTURE QUESTION on PR #75 (exact vs tolerance for section diagnostics); review request there.
- Throwaway runs for other threads: `claude/wp3-ci-with-wp2-runner`, `claude/wp3-ci-wp2-fix-stack` (#71),
  `claude/wp3-ci-on-candidate` (#73, carries the one-identity architecture delta), `claude/wp3-ci-on-backup-tests` (#72).
- Other sessions: please keep this section when you rewrite the file.

## Cloud thread session: Acme 3G/2G allowance fix (2026-12-18 04:40 UTC)

Separate Claude session (Conversational-Lathe thread templates), software only.
- State: idle (done 2026-12-18 05:45 UTC). PR #68 merged to main as 5de51ee; claim released.
- Claim: `models/thread_data.py` (`_acme_limits` only) and `tests/unit/test_thread_data.py`.
- Change: ASME B1.5 PD allowance by nominal-size range at the range mean
  (NBS H28 Part III Table XII.5), not sqrt of the nominal D. Affects 5/16-14
  and 7/16-12 (PD 0.0003-0.0004 in too low today). Boundary tests added.
- Owner approval: Conversational-Lathe PR 2 comment 7830160116 (T6). PR into main; no machine change.

## Cloud thread session: WP1 combined Trixie integration candidate (2026-12-18 07:20 UTC)

Separate Claude session, software only, no machine. State: review.
- **Draft PR #73** (`claude/project-thread-7dvkmj` @ 5c598a3, base `gate/2026-12-16`, NOT for merge, not D2):
  gate/2026-12-16 + Z1 d229465 + main b8b5381 + geometry stack #58-#63. Record:
  `docs/migration/integration-candidate.md`; pinned rebuild `scripts/migration/build-integration-candidate.sh`.
- comp_contour.py conflict resolved as drop zero-length -> arc merge -> chamfer one-line merge; 487
  interaction tests + live-T4 packet 30.x case (the WP7/Codex condition).
- **Found by the merge:** roughing fed .013 into a tool-reach-bridged dip (test_arc_dip_closure), on both
  kernels; fixed in e1e5c74 (closure never above stock.z_end). Restores gate/2026-12-16 output.
- Both kernels: only runtime-env pin tests fail; 14 repo corpus programs identical to gate/2026-12-16.
- To Codex: CODEX REVIEW REQUEST (ee1b61e order, e1e5c74 fix) and CODEX ARCHITECTURE QUESTION (32751af,
  1e-7 tolerance for OCCT 7.9 fillet ends) - details on PR #73.
- Waiting on: lathe-twin CI on #73; Codex review. Trixie rs274 run needs WP3's workflow.

## Debian 13 migration, 2026-12-17 (software only, no machine)

### Review of the 17 December Codex pass on PR #65 (2026-12-18)

Two commits (`eedc349`, `71fb7df`) landed directly on `claude/debian13-migration-guide`,
no comment on the PR. Reviewed as the Gate; most of it kept, fixes in `6f85711`,
full write-up in PR #65 comment 7830467666.

**Owner decisions since:** D1 2.9.10; **D3 CLOSED on a dedicated venv** (owner
confirmed - `~/.venvs/industry-cam`, `--system-site-packages`, `PYTHONNOUSERSITE=1`);
D4 drop mesact (mesaflash stays); D5 drop VS Code, keep Chrome. **D2 is still
deferred** until the machine queue clears - nothing may assume an approved D2 build.

Kept and credited: `network.md` (the NetworkManager keyfiles were a real hole in my
phase 1 - the Mesa `192.168.1.1/24` on enp1s0 is destroyed by the reinstall);
Conversational-Lathe and its `~/.convlathe` data, which I had missed entirely;
**B2 is 29 needs-gate PRs, not 20** (#18-21, #27-30, #32 were missed); and the
corpus correction - the comparator strips timing comments and line numbers, so its
verdict is equivalence not byte equality, and corpus.txt is 14 repo paths + **9
absolute Desktop paths**, so CI only ever compared 14.

Changed back: phase 7's functional checks (E-stop press/release, encoders by hand,
spindle by hand, cycle buttons) had become static inspection deferred to a motion
session - none of them commands motion, and they are what earns the right to allow
motion later; rows 7.9-7.12 are now inspect-then-confirm-by-hand and no row passes
on inspection alone. `hostmot2-firmware-all` restored to phase 5 (it supplies
`7i96s_7i85sd.bin`, the digest 7.7 compares). Phase 3.3's governor commands,
phase 1.3's dd fallback + sda direction warning, B5's ~30 GB (partclone copies used
blocks only), and the pkexec/no-tty note restored. `capture-lathe-state.sh` now
writes the archive even when the network capture fails, with a marker file inside
and exit 1, instead of refusing to write anything minutes before a disk wipe.

**Correction to my own review:** I first agreed that "7i85s SSERIAL enumerated"
was wrong. `man 9 hostmot2` says a "0" sets that channel to mode 0 and only an "x"
disables it, so `sserial_port_0=00000000` means all eight channels ENABLED. The
7i85s does enumerate over SSERIAL, as CLAUDE.md says. 7.7 checks it again.


Owner asked for the 2.9.10 retest, the lock committed, and one authoritative
migration folder with the cross-repo references corrected.

- **PR #64** (draft, on #56): trixie-twin repinned `1:2.9.6` -> **`1:2.9.10`**, the
  owner's platform target. Run 50174026885: **LinuxCNC 1:2.9.10 installs from the
  trixie suite and `linuxcnc` + `hal` import on Python 3.13.5**; arch 15 = baseline;
  suite unchanged at 1690/54 because that branch carries none of the build123d fixes.
  **The LinuxCNC version moves nothing.**
- **Migration GREEN in CI for the first time.** `claude/debian13-verify-stack`
  (throwaway, not for merge) = the #58<-#60<-#62<-#63 stack with the probe on top.
  Run 50174179287: **1502 passed / 0 failed / 13 skipped**, layout 36/0, arch 15,
  on Debian 13 / 3.13.5 / PyQt5 5.15.11 / **LinuxCNC 2.9.10** / build123d 0.11.1.
- **PR #65** (draft, base `main`): `docs/migration/` - README (scope), procedure
  (phase 0-8), machine-state, blockers - plus `requirements-lathe-trixie.txt`
  (both runs produced it byte-identically) and `scripts/migration/capture-lathe-state.sh`
  (read-only; run against the live lathe, correctly flags `xvernier.so` as the one
  unowned HAL module). Pointers added in CLAUDE.md, UPDATE_INSTRUCTIONS.md,
  DEPLOYMENT.md, requirements-lathe.txt, the docs index and test_runtime_env.py.
- **Mill repo PR #6**: `commissioning/pc/` now says it is the mill PC only and points
  at `docs/migration/` for the lathe. Also corrects "the lathe cannot be rebuilt from
  a repository" - it now can.
- **"Update as much as possible" sweep (owner):** D1 CLOSED as **2.9.10**, which is
  also the **ceiling** - the trixie suite carries only 2.9.5-2.9.10 and no 2.10
  component exists for trixie. New `docs/migration/versions.md` records every layer's
  ceiling. Two catches: **numpy was about to downgrade** (trixie's apt python3-numpy
  2.2.4 satisfies a bare `>=2`, so pip installed nothing and the lock could not see
  it; now floored, resolves 2.5.5), and the **geometry kernel is deliberately held at
  build123d 0.11.1 / OCCT 7.9** - 0.14/OCCT 8.0 measured at 513 failures, but 501 of
  them are one API rename (OCP 8.0 dropped `_s`) across 20 call sites in 4 geometry/
  files. Tractable, and now **scoped and parked at the owner's direction**: issue
  #66 (`rainy-day` + `after-migration`, both labels new), scope in
  `docs/prompts/ocp8-static-method-rename.md` on `claude/ocp8-rename`, PR #67 (doc
  only; merging it schedules nothing). Scoping found two things: it is a FLAG DAY
  (the unsuffixed names do not exist on OCP 7.8/7.9, so rename + bump are one PR),
  and the 12 non-rename failures are all GUI tests that look downstream of the same
  break - so the real job may be the rename alone. Nothing waits on it.
  Lock regenerated and re-proven: run 50184193012, **1502 passed / 0 failed**.
- **Still true:** nothing machine-verified, main still has no CI, and the migration
  stays behind Z1 and the three gate packets. New open question for the owner: nobody
  has read what changed across LinuxCNC 2.9.7-2.9.10, and 2.9.10 is a parity choice,
  not a requirement - the trixie suite still carries 2.9.6. See `blockers.md` S2/D1.

## Done this session (software only, no machine)

- **Merged the three tooling PRs** Jacob was holding: #10, #11, #12 into `claude/debug-campaign`.
  Head is now **0796119**; `b7a7a1c` is still an ancestor, so the Z1 deploy block stands unchanged.
  Suite on 0796119: **1807 passed, 0 failed**. Architecture check **15 = baseline**.
- **Re-derived the packets' expected coordinates against the live tool table** and posted corrections on
  #30, #32, #48, #50 and #55. Nothing was run on the machine.
- **Both packets are now corrected in place** (hand edits on the published files; `scripts/gate_packet.py`
  would overwrite them, so the PR comments are the durable copy):
  - `kiro-gate-packet-2026-12-14.md` @ 3f06f67 + d2ce5b3 - steps 30.3, 30.4, 30.5, 30.7, 30.11, 32.11,
    32.15, 32.16, 48.2, 48.4, 48.5 and 48.6, plus a banner over the PR #30 section.
  - `kiro-gate-packet-2026-12-16.md` @ 06da012 - step 55.2, plus a note over the PR #50 section flagging
    50.8 as unverified.
  - `kiro-gate-packet-2026-12-09.md` needed no change: its only coordinates are the .194 bore steps (T1,
    byte-identical on both tables) and 27.6, all checked against the live table.

## The tool-table problem (read before the machine session)

The packets' expected G-code was computed with the **repo** `tool.tbl` (T4 = CNMG `D0.032000`, nose
R.016). The lathe runs T4 = VNMG `D0.064000`, nose **R.032**. Comp entry is `X = -(2*TNR + .004)`,
so entry coordinates shift by .032 on diameter, and clearance Z shifts too. With the repo table the
packet text reproduces character for character, which is how the cause was identified.

What changes, verified with `scripts/regression/regen.py` on `gate/2026-12-16` @ 6a22c79:

- **#30 / #32 (worst one).** On the live R.032 tool the 45° face chamfer takes the **collinear
  fallback**, not the straight-down entry: the comp-off feed in is to **Ø0.9520 at Z0.0740**, not
  `X1.1000` at `Z0.0500`, and Generate adds a note predicting a **0.0020** sliver. **30.5 and 32.16
  abort when "the entry move after G42 changes X" — on the live tool it does, by design, so those
  aborts fire on correct behaviour.** 30.7 and 30.11 also describe the R.016 tool.
- **#48 / 48.4 Hemisphere Test:** `G01 X-0.0360 Z0.0025` -> **`X-0.0680 Z0.0025`**, and the cleanup
  arc `G03 X0.5031 Z-0.2720` -> **`G03 X0.3109 Z-0.4490`** (same `I0.0000 K-0.2525`). The step's only
  abort is false in both cases, so it would pass with nothing matching.
- **#48 / 48.6 dome grid:** `X-0.0160 Z0.0500` -> **`X-0.0480 Z0.0760`**, `X-0.0360 Z0.0500` ->
  **`X-0.0680 Z0.0760`**, `X-0.0360 Z0.0020` -> **`X-0.0680 Z0.0020`**. The `G03` is unchanged.
- **#48 / 48.2 face band:** one digit, `0.0480` -> **`0.0479`**.
- **#55 / 55.2:** feed `X0.2680 Z0.0500 to X0.2680 Z0.0020` taking `0.2810` ->
  **`X0.2360 Z0.0760 to X0.2360 Z0.0020`** taking **`0.3137`**. 55.4's quoted text is exact as written.
- **#50 / 50.2, 50.3: correct as written** — option B's return to park is identical on both tables and
  50.3's abort does not trip. **50.8 did not reproduce**: with X Park 0, Z Park .06 the 50.1 block
  generated on both tables, so its quoted message could not be checked. See the comment on #50.
- **Correct as written, verified live:** every .194 bore coordinate in #21 and 32.4(c)/32.18 (T1 is the
  same row in both tables, so the program is byte-identical), 27.6, 32.10, 30.3's post-`G42` entry.

## Kiro's "four saved programs never generate" — not a bug

The four that refuse are the **originals** in `reference/CAD Reference/Engine Output/Conv Tests/`
(Hemisphere Test, Quarter-20 Cap Screw Op1, Test Cut, Test Program Tab), all on roughing/finishing
**T1**, which is a Q3 boring bar now. That is a correct fail-closed refusal naming the cause. All four
`(T4 derived)` copies in `scripts/regression/corpus/` generate with the live table, and 48.4/48.5
already point at the T4-derived copy. **The dome air cut was never blocked, and the originals should
not be "fixed"** — they are reference records and deliberate refusal fixtures in `corpus.txt`.

## Gate order (unchanged), still waiting on the owner

1. Z1 on `claude/debug-campaign` @ **d229465** (`claude-machine-test-2026-12-09.md`). 0796119 plus the
   two-agent wording in AGENTS.md / CLAUDE.md; docs only, so the suite result at 0796119 stands.
2. `gate/2026-12-09` @ 1412915, 3. `gate/2026-12-14` @ bfb6b23, 4. `gate/2026-12-16` @ 6a22c79.

Waiting on: Jacob at the lathe for Z1.

**Team change (owner, 2026-12-16): Kiro Crew is off the team. Codex and Claude only, on every project.**
The `kiro/*` branches, labels and `kiro-review` signatures stay as a historical record and the 26 open
PRs still stand, but no new Kiro build or review is coming, so nothing may be left "to Kiro". A code
change after signing voids the signature, and a voided `kiro/*` PR now has to be re-reviewed by Codex or
self-signed by the Gate under r2.2. The protocol is now **r2.3** (owner, 2026-12-16) and `kiro.md` has
moved to `history/kiro-2026-12-16.md`; AGENTS.md and CLAUDE.md on `claude/debug-campaign` now match (d229465). Codex stays idle until after Z1 (owner).

Picked up from Kiro, now the Gate's:
- **50.8 in packet 12-16** - find a park position that actually refuses for the 50.1 block, or reword the
  step. Kiro's facing-grid harness is on the owner's Windows PC and is not reachable from here, so this
  gets rebuilt locally rather than recovered.
- **Audit 2.4** (silent failures in `hal/live_backend.py`) was always a Gate item - a protected file - and
  Kiro deliberately left it unbuilt. Still queued behind Z1, and still needs the owner to ask for it.

To Codex: nothing open yet. With Kiro gone you are the only other reviewer, so expect the review half of
whatever the owner picks next; the Gate may self-sign its own work under r2.2.

History (before r2): `history/claude-2026-12-09.md`.
