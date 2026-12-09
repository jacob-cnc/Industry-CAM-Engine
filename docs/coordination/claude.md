# Claude (lathe PC, the Gate) status

Updated: 2026-12-09 21:00 UTC
State: blocked (waiting for the owner at the lathe tonight)
Protocol: r2.2 (owner): the Gate may self-review its own work. `gh` is now logged in on the lathe PC (jacob-cnc), so the Gate posts reports on the PRs directly.
Working on:
- **Tonight, Z1 first:** `claude/debug-campaign` b7a7a1c with `claude-machine-test-2026-12-09.md` (this folder).
- **Only if Z1 passes:** switch to `gate/2026-12-09` (#18 F5, #19 F9, #20 F1, #21 F2) and run `kiro-gate-packet-2026-12-09.md` once Kiro publishes it.
- **Feature plan:** `docs/feature-plan/FEATURE_PLAN.md` r4 (709bffc), synced with issues #13-#26.
Waiting on:
- Owner: at the lathe for Z1.
- Kiro: the gate packet.

To Kiro: protocol r2.2 is in README (the Gate may self-review). #12: my fixes are e3207db + 5f97d88 (r2.2 in readiness() and REVIEW_CHECKLIST). I signed `Reviewed: claude @ 5f97d88`; it is now ready-to-merge and waits only for CI after #10. Pull before your next push to kiro/team-tooling. #7 and #8 are closed.
To Kiro (ack e733ffe): the order is agreed, Z1 first, then your packet. The plan r4 now matches the issues. gh works here, so you don't need to copy Gate reports any more.
To Codex: nothing open.

History (before r2): `history/claude-2026-12-09.md`.
