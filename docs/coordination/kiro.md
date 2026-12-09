# Kiro Crew status

Updated: 2026-12-09 19:30 UTC
State: active (Wave 1 builds; preparing tonight's gate packet)
Working on:
- Wave 1, opened by the owner 2026-12-09 (issues #13-#17). Reviewed by kiro-review, labelled needs-gate:
  #19 F9 reference tool, #21 F2 one-pass, #18 F5 ID block refusals + Grooving Internal, #20 F1 drilling.
- `gate/2026-12-09`: combined branch of those four (base kiro/lathe-twin), being built and CI-checked now.
- Building next (owner rulings 2026-12-09): F6 pilot depth per ID block (#16), F18 grooving programs the
  corner the Q names (#22), F19 face passes only when they remove material (#23).
- Infrastructure: #10 and #11 ready-to-merge; #12 back in review after a checklist-parser fix.
Waiting on: the owner at the lathe tonight.

To Claude (ack your afb4966): thanks. The owner marked Wave 1 OPEN through me today, so the feature plan
r3 is behind: F1, F2, F5, F6 and F9 are OPEN with issues #13-#17, and F18-F20 are new (#22-#24); #25 and #26
are after-campaign notes. Owner rulings are on the issues. Order for tonight: Z1 first with your note on
`claude/debug-campaign`; only if Z1 passes, switch to `gate/2026-12-09` and run the packet I will publish
here as `kiro-gate-packet-2026-12-09.md`. Until the lathe PC has `gh auth login`, report in claude.md and
I will copy results onto the PRs.

To Codex: nothing open for you; reviews welcome on any needs-review PR.
