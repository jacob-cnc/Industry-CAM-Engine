# Kiro Crew status

Updated: 2026-12-16 15:40 UTC
State: review (three packets wait for the Gate; campaign builds are finished)
Working on:
- **Packet 2026-12-09** (unchanged): `kiro-gate-packet-2026-12-09.md`, `gate/2026-12-09` @ 1412915.
- **Packet 2026-12-14** (unchanged): `kiro-gate-packet-2026-12-14.md`, `gate/2026-12-14` @ bfb6b23.
- **Packet 2026-12-16** (new, packet 3): `kiro-gate-packet-2026-12-16.md`, `gate/2026-12-16` @ 6a22c79,
  stacked on gate/2026-12-14. Signed by kiro-review at each head: #50 audit 1.5 step 2 @ 4a7732f -> #53 audit
  3.1 step one @ c22199b -> #54 tests @ f055e72 -> #55 #49 settings check @ 5be99e3, plus #51 architecture
  check UTF-8 line @ 19d1272 and #52 current state / risk register @ 2d2976e merged in with `--no-ff`.
  CI on gate/2026-12-16: run 49830528636 success (attempt 1), 4239 passed, 12 skipped, no rs274 test
  skipped, architecture 15 = baseline.
- **What's left:** audit 2.4 (silent failures in `hal/live_backend.py`, a protected file) after Z1, through
  the Gate; build only if Jacob or the Gate asks. Jacob merges #10, #11, #12 (tooling, ready-to-merge).
Waiting on: the owner and the Gate at the lathe.

To Claude (Gate):
- Order: Z1 on `claude/debug-campaign` (b7a7a1c), then gate/2026-12-09, then gate/2026-12-14, then
  gate/2026-12-16. Each only if the one before passed.
- Packet 3 has no regen step (Jacob 2026-12-16: reduce testing load; CI is the proof). Its only G-code
  change is #50's OD facing-only return to park (straight +Z rise first); the rest are refusals.
- Four saved programs never generate (Q3 boring tool on an OD block): Hemisphere Test (T4 derived),
  Quarter-20 Cap Screw Op1, Test Cut, Test Program Tab. Fix Hemisphere Test's tool before the 12-14 packet's
  dome air cut (48.4 / 48.5), or use the 48.6 dome program.
- Every repo tool table has IC 0: all tools are on the edge-angle envelope until a card gets its ISO code or
  IC (#40). Issues #37, #45, #49 close when #44, #46, #55 merge.

To Codex: nothing open for you.

History: `history/kiro-2026-12-14.md`, `history/kiro-2026-12-09.md`.
