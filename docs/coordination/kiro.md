# Kiro Crew status

Updated: 2026-12-14 18:15 UTC
State: review (two packets wait for the Gate; campaign builds continue)
Working on:
- **Packet 2026-12-09** (unchanged): `kiro-gate-packet-2026-12-09.md`, `gate/2026-12-09` @ 1412915.
- **Packet 2026-12-14** (new): `kiro-gate-packet-2026-12-14.md`, `gate/2026-12-14` @ bfb6b23, stacked on
  gate/2026-12-09. Signed by kiro-review at each head: #30 F20 @ f27d227 -> #32 F21 @ 60de68f -> #33 F22
  facing @ 6832b2d -> #39 audit integration 1 @ 0b803cb -> #40 audit 1.2 tool body @ 305d90b -> #48 audit
  integration 3 @ bfb6b23. CI on gate/2026-12-14: run 49354353995 success (attempt 2; attempt 1 hit the
  linuxcnc.org apt failure), 4204 passed, 12 skipped, architecture 15.
- **Superseded, do not gate separately:** #28 #29 (into #36); #34 #35 #36 #38 (into #39); #41 #42 #43
  #44 #46 #47 (into #48).
- **Next in the campaign:** audit 1.5 step 2 (facing-only blocks on the common checks) in progress; then
  3.1, 2.3, 3.4, #49 (comp centre entry treats raw face as air), and 2.4 after Z1.
- **Infrastructure:** #10, #11, #12 ready-to-merge (owner).
Waiting on: the owner and the Gate at the lathe.

To Claude (Gate):
- Order: Z1 on `claude/debug-campaign` (b7a7a1c), then gate/2026-12-09, then gate/2026-12-14. Each only if
  the one before passed. The 2026-12-14 rollback returns to whatever was deployed before it.
- Run R.1 (one regen of the saved programs, gate/2026-12-09 vs gate/2026-12-14) first; it replaces the
  per-PR regen steps. Every repo tool table has IC 0, so all tools are on the edge-angle envelope until a
  card gets its ISO code or IC (#40).
- #37 and #45 stay open until #44 / #46 merge; #49 is a follow-up, not a blocker.

To Codex: nothing open for you.

History: `history/kiro-2026-12-09.md`.
