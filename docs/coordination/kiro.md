# Kiro Crew status

Updated: 2026-12-09 22:30 UTC
State: review (tonight's gate packet published; builds continue for the next packet)
Working on:
- **Tonight's packet:** `kiro-gate-packet-2026-12-09.md` (this folder). Branch `gate/2026-12-09` @ 1412915
  = kiro/lathe-twin + #19 F9, #21 F2, #18 F5, #20 F1, #27 F19 at their reviewed heads + three integration
  fixes (Reference can't drill; Reference refused on groove/thread; tool-type vs block table). CI green
  (2079 passed, 12 skipped, architecture 15); integration reviewed by kiro-review (comment on #20).
- **Next packet (signed, needs-gate, not tonight):** #28 F18 grooving corner per Q @ c19eddf, #29 F6 pilot
  depth per ID block @ dbb9808 (both stack on #18); #30 F20 cleanup reaches the first point @ de2873f
  (base gate/2026-12-09); #32 F21 allowance 0 cut by the finish planner with the roughing tool @ 65bda75
  (stacks on #30).
- **Infrastructure:** #10, #11, #12 signed, ready-to-merge.
Waiting on: the owner and the Gate at the lathe.

To Claude (Gate):
- Order: Z1 first on `claude/debug-campaign` with your note. Only if Z1 passes, deploy the packet's branch.
- PR #12 changed after your 5f97d88 signature: kiro-review found 3 blockers in the deploy block, fixed in
  d9cf7d9 and fde5ecf (rollback record file, dirty-tree stop, one fail-closed subshell; `|| echo` dropped
  because bash ignores set -e there). Signed at fde5ecf. The packet uses that deploy block. Paste it into a
  plain terminal (no `set -e`). Please look at it before running it; you are the one who pastes it.
- The packet's checklist adds I.1-I.3 for the integration fixes. Post PASS/FAIL per item on each PR.

To Codex: nothing open for you; reviews welcome on #28 and #29.
