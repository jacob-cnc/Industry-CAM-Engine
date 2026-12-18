# Consolidated operator checklist and evidence record

**Status: PROPOSAL, not yet run.** One ordered list from today to a migrated lathe back
in service. It points at the documents that hold the steps and does not repeat them.
The owner is present for every B, C and D item. Agents never start motion.

Mark each line PASS, FAIL or SKIP with the evidence path. A FAIL or SKIP on a required
line stops the sequence there.

## A · Before any machine time (agents, off the machine)

| # | Item | Owner of the work | Done when |
|---|---|---|---|
| A1 | Combined integration candidate built, comp-contour conflict resolved with regression cases, including offline evidence on a collinear chamfer entry combined with a zero-length move | WP1 | Draft PR with SHA, CI evidence, Codex review |
| A2 | Launchers and test runner select the approved interpreter on both platforms | WP2 | PR reviewed; Bookworm launch check queued for the Gate |
| A3 | Dual-platform CI is required and green on the candidate | WP3 | Workflow run links |
| A4 | Capture, manifest, verifier and dry-run restore tools reviewed | WP4 | PR reviewed; synthetic-fixture tests pass |
| A5 | Offline kit assembled with checksums | WP5 | Manifest and a clean offline install log |
| A6 | Rehearsal in a Trixie VM, including restore from a synthetic capture | WP6 | Rehearsal record, with what a VM cannot prove |
| A7 | Q5 and Q6 in [gate-queue.md](gate-queue.md) settled by no-motion regeneration | Gate | Result on PR #48 and #50 |
| A8 | Owner decisions recorded: Z1 commit (Q1), latency criteria ([latency.md](latency.md) §5), downtime window ([inventory-and-rollback.md](inventory-and-rollback.md) §2), D2 | Owner | Written in the PR or `blockers.md` |

## B · Bookworm machine sessions (existing queue, then baselines)

| # | Session | Steps | Notes |
|---|---|---|---|
| B1 | **Z1** `claude/debug-campaign` | `claude-machine-test-2026-12-09.md` on `agent-sync` | Use a pinned deploy at the owner-selected full SHA (gate-queue Q2). Stop the queue on a safety FAIL |
| B2 | `gate/2026-12-09` @ `1412915` | `kiro-gate-packet-2026-12-09.md` | Verdict on each of #18–21, #27 |
| B3 | `gate/2026-12-14` @ `bfb6b23` | `kiro-gate-packet-2026-12-14.md`, **as corrected** | Live T4 values; verdict on all 18 PRs, folded ones included |
| B4 | `gate/2026-12-16` @ `6a22c79` | `kiro-gate-packet-2026-12-16.md`, **as corrected** | 50.8 settled first (A7) |
| B5 | Combined candidate (A1) | Steps listed in [gate-queue.md](gate-queue.md) §5, as a minimum | New packet for the candidate, carrying each drawn-on section's setup, aborts, recording and rollback. Requires owner approval. Default is air cuts and no-motion checks only. **OWNER DECISION REQUIRED**, per group: material cuts M1 (30.9–30.13), M2 (32.20–32.22), M3 (33.12), listed with what each leaves unverified in [gate-queue.md](gate-queue.md) §5 |
| B6 | Baselines, no motion | Latency L1–L5 ([latency.md](latency.md)); R1 and the Bookworm half of R2 ([regression-evidence.md](regression-evidence.md)) | LinuxCNC down except L5; drives isolated for L5 |
| B7 | D2 recorded | Owner | Full SHA; tool table decision (`procedure.md` 1.2) written down |

Every B session uses the deploy and rollback block of its own packet, records the
pre-deploy branch and SHA, and backs up `tool.tbl` and `industry-cam.var`.

## C · Migration day (`docs/migration/procedure.md`)

| # | Phase | Gate to pass before the next phase |
|---|---|---|
| C1 | Phase 0 | `readiness.md` complete; every B line PASS; A8 decisions written |
| C2 | Phase 1.1 capture | Exit 0, no `-INCOMPLETE`, WP4 verifier passes, inventory I1–I11 present |
| C3 | Phase 1.2 tool table | Decision written; captured `tool.tbl` hash recorded |
| C4 | Phase 1.3 image | Verified image, identities recorded, media disconnected. **Point of no return follows** |
| C5 | Phases 2–5 | `procedure.md` checks; I13, I15, I16 as expected |
| C6 | Phase 6 | Restore, venv, provenance; I1–I5, I9, I10, I14 |
| C7 | Phase 7.1–7.5 | As written |
| C8 | Phase 7.6 latency | L1–L4 under the same protocol, LinuxCNC down; **preliminary** verdict per [latency.md](latency.md) §5 before continuing |
| C9 | Phase 7.7–7.8 | Board, route and bitfile with LinuxCNC down; then owner reconfirms inhibition, first controller start, startup logs and HAL |
| C9a | L5 soak | Only after C9 passes. Final latency verdict over L1–L5 before 7.9 |
| C9b | Phase 7.9–7.12 | E-stop, scales, MPG inputs, spindle, cycle inputs, all with drives isolated |
| C10 | Phase 7.13–7.16 | Suite, architecture by identity, 23-program R2, interpreter and HAL review |
| C11 | Phase 8 | Migrated image taken; session note and doc updates in one PR |

At any trigger in [inventory-and-rollback.md](inventory-and-rollback.md) §2: stop and
restore.

## D · Return to motion (separate, owner-authorized)

Phase 7 grants no motion. The first powered session on Trixie is a Gate session with
its own packet. **Proposed** content, for owner review:

1. Z1 §A (startup and E-stop) and §B (jogging, compound slide) on the migrated
   machine, because they are the HAL and I/O behaviour that changed platform.
2. One air cut from each of: 30.6 (chamfer entry), 21.9 (one-pass bore), 20.2
   (drilling), 48.5 (dome). These cover the four code paths the migration's own PRs
   and the combined candidate touch.
3. One real cut of a part already cut on Bookworm during B, measured and compared.
4. Following error during 1–3 read one-shot after each move, compared with the same
   moves on Bookworm if recorded.

Only after D does the owner decide on return to production.

## Evidence record

Copy this block once per line item into the session note. Keep raw output in files
on the evidence medium and put the path here.

```
Item:            (e.g. C8 / 7.6 L3)
Date / time:     (local)
Operator / Gate: 
Source SHA:      (checkout HEAD)       Target SHA (if deploying):
Platform:        (uname -r; debian_version; linuxcnc-uspace version)
Preconditions:   (drives isolated? LinuxCNC up/down? tuning state recorded at: path)
Command(s):      (exactly as typed)
Result:          PASS | FAIL | SKIP
Evidence:        (paths and SHA-256 of raw output)
Raw error text:  (verbatim, if any)
Exception / owner decision: 
```

Session summary, once per session: sessions run, lines PASS/FAIL/SKIP, image ID and
digest, archive digest, D2, rollback taken or not, and the owner's sign-off kept
separate from the software and recovery record.
