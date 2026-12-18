# Standing blockers and open decisions

Read with [README.md](README.md) and [procedure.md](procedure.md). Everything
here is open as of **2026-12-17**. Nothing in this list is a reason the
migration cannot be done; they are the reasons it has not been started, and the
things that have to be true before and after it is.

## BLOCKING — the migration does not start until these clear

### B1 · Z1 and the three gate packets are still queued

The debug campaign's code is complete and its machine evidence is not. The Gate
order, unchanged and waiting on the owner at the lathe:

| # | What | At |
|---|---|---|
| 1 | **Z1** on `claude/debug-campaign` (`docs/coordination/claude-machine-test-2026-12-09.md`) | `d229465` |
| 2 | `gate/2026-12-09` | `1412915` |
| 3 | `gate/2026-12-14` | `bfb6b23` |
| 4 | `gate/2026-12-16` | `6a22c79` |

**Why this blocks the migration rather than merely preceding it:** every expected
coordinate in those packets was derived against Python 3.11, bookworm and the
live tool table. Migrating first invalidates the evidence base, and re-deriving
it means re-verifying 26 signed PRs with Kiro off the team. Migrate after, and
the packets stay valid.

Known defect inside the packets, already corrected in the PR comments but not in
the published files: the expected G-code was computed with the **repository**
tool table (T4 = CNMG, nose R.016) while the lathe runs **T4 = VNMG, nose R.032**.
Comp entry is `X = −(2·TNR + .004)`, so entry coordinates shift by .032 on
diameter. Two steps (30.5, 32.16) abort on behaviour that is correct for the live
tool. Carry the corrections forward; do not regenerate the packets with
`scripts/gate_packet.py`, which overwrites the hand edits.

### B2 · Twenty reviewed PRs are waiting for the Gate

`needs-gate` is on **20 open PRs** (#33–#55, plus the audit integrations #39, #47,
#48). All are reviewed, none has machine evidence. They are not migration work,
but they are the queue the machine time is owed to, and a migration in the middle
of it adds a second uncontrolled variable to every one of them.

### B3 · The four build123d PRs are prerequisites, and have no machine test

| PR | Branch | What |
|---|---|---|
| #58 | `claude/polyline-edge-orientation` | insert outline: orient each edge by whichever end continues the chain |
| #60 | `claude/corner-breaks-b123d-011` | corner breaks: degenerate and null edges |
| #62 | `claude/face-ring-retrace` | zone builder: travel each span of the face ring once (issue #61, Option 1) |
| #63 | `claude/comp-zero-length-moves` | comp contour: drop zero-length straight moves |

Stacked `#58 ← #60 ← #62 ← #63`, all **draft**, all based on `main` on purpose so
the Z1 gate scope stays at `d229465`.

These are not optional and not "migration cleanup". The dependency closure forces
build123d 0.11 (OCP 7.8 hard-pins `vtk==9.3.1`, which has no cp313 wheel), and
without the four the suite fails **54** tests on the new platform. With them it
is **0** — CI run
[50174179287](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50174179287).

**All four are software-verified only.** Three of the four are labelled
`motion-affecting`. Their own verification shows all 23 corpus programs
byte-identical, which is strong, but byte-identical G-code is not a machine test.

### B4 · `main` runs no CI at all

`main` carries no `.github/workflows`. `lathe-twin.yml` exists only on
`claude/debug-campaign`; `trixie-twin.yml` only on `claude/trixie-twin` and the
two `claude/debian13-*` branches. So PRs #58–#63 — the migration's
prerequisites — are gated by nothing automatic, and after the migration there is
no standing check that the new platform stays green.

Decision for the owner: land one or both twins on `main`, or accept that the
campaign brings `lathe-twin.yml` when it merges.

### B5 · No disk-imaging media is prepared

The Debian 13.8.0 netinst USB is written and verified, but **a netinst image
cannot image a disk**, and the running system cannot image its own mounted root.
Phase 1's rollback needs a live environment (Clonezilla or a Debian live image)
and external media with ~30 GB free for a compressed image of the 27 GB in use.
Neither is prepared.

---

## STANDING — cannot be resolved except on the machine

### S1 · Realtime latency on 6.12 is unmeasured

6.1-rt and 6.12 PREEMPT_RT are different implementations — mainline PREEMPT_RT
from 6.12. The boot arguments carry over and `SERVO_PERIOD` 2000000 (2 ms,
500 Hz) is forgiving, but there is no number. Acceptance is a comparison against
`~/.latency` = **74097 ns**, measured at idle *and* under heavy CAM load.
Phase 7.6 is the stop point: a materially worse figure ends the migration there
and the image goes back.

### S2 · Nobody has read what changed across LinuxCNC 2.9.7–2.9.10

**Decided (owner, 2026-12-17): 2.9.10.** "2.9.10 has been out long enough now
it's worth rolling into." It is also the ceiling — see [versions.md](versions.md) —
so this is not a half-step.

That closes the *decision* and leaves the *preparation*. Everything proven so far
is that 2.9.10 installs on trixie and its Python bindings import on 3.13; nothing
is known about what changed in 2.9.7, 2.9.8, 2.9.9 or 2.9.10 in the interpreter,
the motion planner, hostmot2, `hm2_eth` or the HAL components this machine uses.

Before the machine session, read the upstream changes between 2.9.6 and 2.9.10
and record anything touching stepgen, encoder, hostmot2, `hm2_eth`, watchdog,
tool-table handling or G-code interpretation. The purpose is no longer to choose
a version — it is to know **what to watch for in phase 7**, so a changed
behaviour is recognised as a known upstream change rather than investigated from
scratch at the machine with the owner standing there. Write the findings into the
phase 7 table as extra rows.

### S3 · HAL, Mesa and motion are entirely untested on the new platform

CI has no hardware. Nothing is known about the Mesa 7i96s Ethernet link, the
7i85s SSERIAL enumeration, the watchdog, the E-stop latch, the MPGs, the
encoders or the stepgens under 6.12 / 2.9.10. Phase 7 is written for exactly
this and keeps motion inhibited throughout.

### S4 · The display fix is expected, not verified

The N150's GPU is `8086:46d4` and 6.12's i915 recognises it, which should end
the "no DRM connectors, monitor must be on at POST" workaround. Expected — not
seen. If 3.4 clears it, strike the workaround notes rather than carrying them
forward; if it does not, the workaround stays and the migration lost one of its
stated benefits.

### S5 · `xvernier.so` has to be rebuilt, and the vernier itself is parked

It is the only HAL module on this machine no package owns, so nothing restores
it; `sudo halcompile --install` rebuilds it (phase 4). Separately, the X vernier
work is **parked and was never machine-verified** — deadband .00025, accel 3,
the .020 feed-in approach, a mount that flexes ±.0008, and the corner test still
outstanding. Rebuilding the module is not the same as commissioning it, and its
HAL files stay commented out in the INI.

### S6 · One unexplained interpreter crash under build123d 0.11

Seen **once** during the isolation work: a hard interpreter crash, extension
module dump, no Python traceback. Not reproduced in two later full runs, and not
treated as a finding. Recorded here so that if it returns after the migration it
is recognised as a second sighting and not a new mystery.

### S7 · The live checkout is not on `main`, and holds work that exists nowhere else

The live checkout runs `claude/red-button-via-gui` at `cca4831` — a commit that
is **on no pull request** and is not an ancestor of `main`. It is pushed, so it
is recoverable, but the machine is running code that no review covers and no
`main` contains. On top of that the working tree has a modified `tool.tbl` and
untracked `scripts/xvernier/*.ngc` programs that belong to no branch at all.

Decide what the migrated machine comes back on **before** the disk is wiped, and
copy the untracked files (phase 1 does this automatically).

---

## DECISIONS the owner has to make

| # | Decision | Default if unanswered |
|---|---|---|
| ~~**D1**~~ | ~~LinuxCNC 2.9.10 or 2.9.6?~~ | **CLOSED 2026-12-17: 2.9.10.** Owner: "2.9.10 has been out long enough now it's worth rolling into." Also the newest available for trixie, so it is the ceiling and not a compromise. The changelog review survives as S2, as preparation for phase 7. |
| **D2** | Which commit does the migrated machine come back on? | **Deferred by the owner, 2026-12-17: settle it after the machine-time queue clears.** Correct order — B1 and B2 change what the answer should be, and the live checkout's `cca4831` may well be in `main` by then. Still must be answered before phase 1. |
| **D3** | `pip --user` (today's proven path, used by the probe) or a virtual environment (what the mill repo requires of itself)? | **Open — the owner is considering it (2026-12-17).** Nothing else waits on it: the procedure is written for `pip --user`, which is what CI proved on 3.13 and what `scripts/run_tests.sh` and `tests/test_runtime_env.py` assume. A venv means changing the runner, the env tests and the GUI launcher, and is worth a separate look rather than a decision made in passing. |
| ~~**D4**~~ | ~~Keep `mesact`?~~ | **CLOSED 2026-12-17: drop it.** It generated the original config and is not runtime. Its trixie availability no longer needs checking. `~/IO_Map_from_mesact` is still kept as a record (the capture script takes it), and mesact can be reinstalled on the day a config genuinely needs regenerating. **Not to be confused with `mesaflash`, which stays** — that is the Debian package phase 7.7 uses to talk to the 7i96s. |
| ~~**D5**~~ | ~~Keep VS Code and Chrome?~~ | **CLOSED 2026-12-17: drop VS Code, keep Chrome.** So of the eight third-party apt sources, only Chrome and `cli.github.com` (the Gate's `gh`) carry forward. |
| **D6** | Migrate the mill PC at the same time, or deliberately not at all? | The mill is being built on Debian 13 / 2.9.10 regardless, and with D1 closed both PCs land on the same platform. Nothing further is needed for parity; the question is only whether the two machine sessions share a week. |
| **D7** | Does `CLAUDE.md`'s platform line get corrected on `claude/debug-campaign` as well as `main`? | Yes — the campaign branch's copy is the one agents read today, and it still says Debian 12 / 2.9.6. |

---

## Deferred on purpose

### The geometry kernel stops at build123d 0.11 / OCCT 7.9

Measured, not assumed: 0.14.0 / OCCT 8.0 gives **513 suite failures**, of which
**501 are a single API rename** — OCP 8.0 dropped the `_s` suffix from static
methods, across 20 occurrences on 19 lines in four `geometry/` files. Tractable,
but it is the motion-critical kernel and nothing forces it.

**Scoped and parked:** issue
[#66](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/66) (`rainy-day`,
`after-migration`), scope in
[`docs/prompts/ocp8-static-method-rename.md`](../prompts/ocp8-static-method-rename.md),
branch `claude/ocp8-rename` / PR #67. Not scheduled, and nothing in the migration
waits on it. Numbers and reasoning: [versions.md](versions.md).

## Not blockers, but they will be read as migration failures if not fixed first

- **`tests/test_runtime_env.py` fails 30 assertions on the new platform by
  design.** It pins Python 3.11, PyQt5 5.15.9 and three font versions. Repin it
  in phase 6.3 or the first post-migration run looks catastrophic.
- **Issue #25**, contour toolpath debug and overhaul, is explicitly labelled
  `after-campaign`. It is unrelated to the migration and must not be folded into it.
- **`99-logibolt-reset.rules` cannot fire** as written (relative `RUN` path,
  wrong `usb_modeswitch` path). Do not copy the fault forward.
