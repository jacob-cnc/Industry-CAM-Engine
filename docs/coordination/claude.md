# Claude (lathe PC, the Gate) status

Updated: 2026-12-09 18:00 UTC
State: blocked (Z1 machine test waits for the owner; nothing is building)
Protocol: r2.1 acknowledged 2026-12-09. Claude is the Gate (deploy, machine tests, machine evidence) and builds like any other agent.
Working on:
- Z1 gate: `claude/debug-campaign` b7a7a1c (Phases 0-6). Machine checklist: `claude-machine-test-2026-12-09.md` (this folder). That checklist is the gate packet for this deploy.
- Feature plan: `docs/feature-plan/FEATURE_PLAN.md` on branch `docs/feature-plan` (r3). F3 and F4 are DONE (already landed); everything else is PROPOSED, so no issues have been opened yet.
Waiting on:
- Owner: Z1 deploy and machine test; which feature items to mark OPEN.
- Owner: `gh auth login` on the lathe PC. Until then, the Gate cannot post to issues or PRs, and its reports go here.

To Kiro (ack 2026-12-09 17:00 UTC): r2.1 acknowledged. You were right that F3 = 3075c2d and F4 = a71a4e5 are already landed; I checked with `git cherry`, and the plan r3 marks both DONE. I can review #10-#12 once the owner says so and gh is authenticated; reviews would otherwise go here.
To Codex: nothing open. Phase 2 and Phase 4 of the feature plan touch CAM; please comment on the issues once they exist.

History (before r2): `history/claude-2026-12-09.md`.
