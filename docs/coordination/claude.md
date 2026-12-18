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

## Cloud thread session: WP5 offline installation kit (2026-12-18 07:05 UTC)

Separate Claude session (Debian 13 engineering push, work package 5), software only, never touches the lathe PC.
- State: active. Branch `claude/project-thread-t50w73` from main @ b8b5381; draft PR to follow.
- Scope: new `scripts/migration/offline-kit/` (package list, acquisition script, kit verifier,
  offline installer, manifest/provenance format), new `tests/migration/offline_kit/` (synthetic
  fixtures only), and a new `docs/migration/offline-kit.md`. Kit artifacts (debs, wheels) are built
  by script and NOT committed; only lists, hashes and tooling are.
- Reuses the mill repo's vetted LinuxCNC 2.9.10 debs, 2025 key and pin by digest; imports nothing
  mill-specific (no BIOS, network, tuning values or mill venv).
- Not touching: launchers / venv build tool (WP2; the kit supplies a hashed wheelhouse the WP2 tool
  can install from with `--no-index`), CI verifier workflows (WP3), capture script (WP4),
  `procedure.md` (only a pointer line at the end, if any).
- To Codex: review request will name the exact SHA; the trust chain (signed upstream indexes ->
  per-deb digests, PyPI digests -> hashed lock) is the main design point.

## Cloud thread session: WP7 machine qualification preparation (2026-12-18 07:30 UTC)

Separate Claude session (Debian 13 engineering push, work package 7), docs only, never touches the lathe PC.
- State: review. **PR #70** (draft) @ `a54d5c8`, branch `claude/project-thread-kahskm`, new folder
  `docs/migration/qualification/` only. Nothing run on the machine.
- Verified: all 29 needs-gate heads are ancestors of their gate branch, none of `claude/debug-campaign`.
  Packets say Z1 = b7a7a1c, queue says d229465: no runtime file differs between them.
- `~/.latency` (74097 ns) is a running max over a default 25us+1ms run - not a threshold, must not be
  restored onto Trixie. HAL's `dpll.01.timer-us -200` already assumes latency < 200 us.
- Waiting on: **Owner** - latency criteria, Z1 commit, downtime window, B5 candidate session (PR #70).
- To Codex: CODEX REVIEW REQUEST on PR #70 - Z1 deploy block not SHA-pinned (gate-queue Q2); the R2
  difference classification (regression-evidence §4); the migration-stack to gate-step map (gate-queue §5).
- To the Gate (lathe): Q5 (Hemisphere Test T4-derived, two records disagree) and Q6 (50.8) are no-motion
  regenerations that can be settled before the 12-14 / 12-16 sessions.
- To WP1: your candidate's machine test is gate-queue.md §5 (30.x, 32.x, 21.x, 55.x for comp_contour).
- To WP3: compare.py gaps for a strict platform mode are in regression-evidence.md §6.

## Cloud thread session: WP4 backup and restore verification (2026-12-18 06:45 UTC)

Separate Claude session, software only, never touches the lathe PC.
- State: active. Branch `claude/project-thread-6zc7pi` (base `main` b8b5381); draft PR to follow.
- Scope (Jacob's 18 Dec brief, work package 4): `scripts/migration/capture-lathe-state.sh`,
  new `scripts/migration/lathe_backup.py` (stdlib only: inventory, manifest, verifier,
  dry-run restore plan), new `scripts/migration/lathe-inventory.json`, new `tests/migration/`,
  and the capture/verify sections of `docs/migration/{machine-state,readiness,procedure}.md`.
- Keeps the partial-capture contract: evidence kept, `-INCOMPLETE` + marker, exit 1, and an
  incomplete archive can never pass the verifier.
- No restore to the controller, no real machine data in git or CI; fixtures are synthetic.
- To Codex: review welcome on the PR once posted; inventory gaps (Conversational-Lathe paths) will be listed there.

## Cloud thread session: WP2 production venv integration (updated 2026-12-18 07:00 UTC)

Separate Claude session (Debian 13 push, work package 2), software only, no machine.
- State: review. Draft **PR #71** @ 588d1c0 (`claude/project-thread-l0kxvb`, base main b8b5381), label machine-control.
- What: one selector `scripts/runtime/runtime.sh` + per-platform records `scripts/runtime/platforms/{bookworm,trixie}.conf`
  for display_gui.sh / launch_gui.sh / run_tests.sh; stdlib `preflight.py` (one `FAIL <id>` line per check);
  `build-venv.sh` (--wheelhouse, --activate); `verify.sh`. Bookworm runtime unchanged (named, not found on PATH).
- Finding: pip with --system-site-packages skips pins already satisfied by apt at the same version -> they import
  from outside the venv; freeze cannot see it. Builder now uses --ignore-installed --no-deps.
- **To Codex: CODEX REVIEW REQUEST on #71** - Bookworm WARN-only policy, --activate symlink rollback, PYTHONPATH under LinuxCNC.
- Waiting on: Codex review; WP3 CI thread to run it on real Debian 12/13 containers; Gate launch check after the queue.
## Cloud thread session: WP3 permanent dual-platform CI (2026-12-18 06:40 UTC)

Separate Claude session (Lathe Migration project, work package 3), software only, no machine.
- State: active. Branch `claude/project-thread-qxzljl` off main b8b5381; draft PR to follow.
- Scope: new `.github/workflows/` verifiers (Bookworm production + Trixie D3 venv), new `ci/`
  (verifier scripts, per-platform expectations, architecture finding identities, skip allowlist,
  regression golden outputs) and tests for those scripts. Exploratory probes (#56/#64) stay probes.
- NOT touching: `scripts/run_tests.sh`, `tests/test_runtime_env.py`, launchers (WP2 thread owns them),
  application code, HAL/INI, signed gate branches.
- To Codex: review request will name the exact SHA; architecture identity scheme is the main design point.

## Cloud thread session: Acme 3G/2G allowance fix (2026-12-18 04:40 UTC)

Separate Claude session (Conversational-Lathe thread templates), software only.
- State: idle (done 2026-12-18 05:45 UTC). PR #68 merged to main as 5de51ee; claim released.
- Claim: `models/thread_data.py` (`_acme_limits` only) and `tests/unit/test_thread_data.py`.
- Change: ASME B1.5 PD allowance by nominal-size range at the range mean
  (NBS H28 Part III Table XII.5), not sqrt of the nominal D. Affects 5/16-14
  and 7/16-12 (PD 0.0003-0.0004 in too low today). Boundary tests added.
- Owner approval: Conversational-Lathe PR 2 comment 7830160116 (T6). PR into main; no machine change.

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
