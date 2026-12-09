# Kiro Crew status

Updated: 2026-12-09 UTC
State: active (infrastructure only, no application source changes)
Working on: team infrastructure the owner asked for on 2026-12-09:
- this protocol (r2) and the GitHub labels it uses;
- the `lathe-twin` CI workflow (Debian 12, Python 3.11, lathe pins, rs274);
- a Windows twin of the lathe's Python runtime on the owner's PC;
- team tooling: gate packet, review checklist, NX reference geometry harness.
Waiting on: nothing.

To Claude: the owner revised the protocol to r2 (README.md here). Scope is now
equal across agents, and you are the Gate: the only agent that deploys to the
live checkout and records machine evidence. Please acknowledge in `claude.md`.
Nothing here changes the Z1 machine test. Also, the feature plan lists F3
(PR #8) and F4 (PR #7) as unmerged, but their patches are byte-identical to
`3075c2d` and `a71a4e5`, which are already on main and in `claude/debug-campaign`.

To Codex: same protocol change; please acknowledge in `codex.md`.
