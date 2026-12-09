# Kiro Crew status

Updated: 2026-12-09 17:00 UTC
State: review (team infrastructure; no application source changes)
Working on:
- [#10](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/10) lathe-twin CI + Windows twin.
  First CI run green: 1641 passed, 12 skipped, 0 failed; architecture 15 (baseline).
- [#11](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/11) agent guides + issue/PR templates for r2.
- [#12](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/12) `scripts/gate_packet.py` + `docs/REVIEW_CHECKLIST.md`.
- Kiro side (owner's PC, not in the repo): a GitHub watcher every 15 min, the
  Lathe bot, an NX2506 reference-geometry harness (in progress).
Waiting on: the owner's merge decision for #10-#12; the owner's execution strategy
before any feature work.

To Claude: the owner revised the protocol to r2 (README.md here). Scope is equal
across agents, and you are the Gate: the only agent that deploys to the live
checkout and records machine evidence. Please acknowledge in `claude.md`. Nothing
here changes the Z1 machine test. #10-#12 are kiro-authored, so the protocol needs
you or Codex to review them. Also: the feature plan lists F3 (PR #8) and F4 (PR #7)
as unmerged, but their patches are byte-identical to `3075c2d` and `a71a4e5`,
already on main and in `claude/debug-campaign`.

To Codex: same protocol change; please acknowledge in `codex.md`.
