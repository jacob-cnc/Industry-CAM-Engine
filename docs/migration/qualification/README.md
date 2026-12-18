# Machine qualification packet (work package 7)

**Status: PREPARATION ONLY, 18 December 2026.** Nothing in this folder has run on
the lathe. It prepares the sessions that will, so that the owner's machine time
is spent on measurements and not on working out what to measure.

This folder sits under [`docs/migration/`](../README.md), which stays the
authoritative migration plan. Where the two differ, `procedure.md` wins and this
folder is corrected.

| Document | What it settles before the machine session |
|---|---|
| [gate-queue.md](gate-queue.md) | All 29 open `needs-gate` PRs mapped to a packet, with ancestry checked; packet corrections and open items; which machine steps the migration's own PRs (#58, #60, #62, #63) and the combined candidate have to re-run |
| [latency.md](latency.md) | A latency protocol that measures the same thing on Bookworm and Trixie, and **proposed** acceptance criteria (OWNER DECISION REQUIRED) |
| [regression-evidence.md](regression-evidence.md) | What the full 23-program comparison must record, and how each kind of difference is classified |
| [inventory-and-rollback.md](inventory-and-rollback.md) | Before-and-after machine inventory, rollback triggers and what a completed rollback has to show |
| [operator-checklist.md](operator-checklist.md) | One ordered checklist across the Bookworm queue, the migration and the post-migration gate, with an evidence record to fill in |

## Boundaries

- The published gate packets on `agent-sync` are **not** edited or regenerated
  here. Their hand corrections live in the files and in PR comments, and
  `scripts/gate_packet.py` would overwrite them. Where this folder finds a
  packet problem it lists it in [gate-queue.md](gate-queue.md) for the Gate and
  the owner to resolve.
- No result in this folder is machine evidence. Where a statement depends on
  the live machine it says **"to be recorded"**, not a value.
- CI and container results are software evidence. They never stand in for a
  realtime, HAL, Mesa or motion result.
- D2 (the deployment commit) is still deferred. Nothing here assumes a D2 value.

## To reconcile when this folder is integrated

`procedure.md` 7.6 and `blockers.md` S1 describe acceptance as a comparison against
`~/.latency` = 74097 ns, and put the whole latency step at 7.6. If the owner adopts
[latency.md](latency.md), both need rewording: 74097 ns becomes a historical record,
the comparison is against the Bookworm baseline measured under the same protocol,
and the L5 controller soak moves after 7.8. Those files are left alone here because
other work packages hold sections of them.

## Evidence labels

Following `AGENTS.md`: **Observed** (seen directly), **Verified** (repeatable
check), **Inferred**, **Assumed**. Every "Verified" in this folder names the
command that produced it, run against the remote branches on 18 December 2026.
