# F6: ID groove or thread deeper than its pilot is refused (2026-12-09)

Branch `kiro/f6-pilot-depth`, stacked on PR #18 (F5) at `c4bfa15`. Issue #16.
Author: kiro. Classification: motion-affecting (a validation gate that refuses
programs). Software-verified only; nothing here is machine-verified.

## Ruling followed

Owner, issue #16, 2026-12-09: option A, with the pilot depth set per ID block.
Blank means through to the stock back face. Programs saved before F6 load as
through and stay valid.

## Which block owns the Pilot Depth

Each ID groove and each ID thread block carries its own Pilot Depth and is
checked against it. ID profile blocks get no field.

Evidence for this choice (Observed in the code at `c4bfa15`):
- Every block is self-contained. A profile block stores its own `stock`
  (diameter, pilot hole). An ID thread block already describes its own pilot:
  the threading panel's "Pilot Ø" is the bore the thread is cut in, and the
  planner retracts to it. Pilot Depth sits next to it.
- Thread-only and groove-only programs are common (`_program_envelope` and
  `program_material` both handle them). With the depth on ID profile blocks
  only, those programs would have no pilot depth, and F6 would catch nothing
  for a tap-drilled hole that is then threaded.
- Checking a later block "against the pilot that exists at its position" would
  need new rules nothing in the model gives: which profile block counts when
  there are several, what a block before any profile uses, and what happens
  when the thread's Pilot Ø differs from the profile's Pilot Hole.

## The check

`validation/pre_planning_validator.validate_id_pilot_depth`, called from the
Program tab before the block is planned (thread) or written (groove):

- Pilot Depth is the Z of the pilot's bottom (field range Z-12 to Z0). Blank
  means through, so nothing is refused. The key is written only when it is
  set, so a pre-F6 program saves back without a new key.
- Deepest Z: for a groove, the blade's chuck-side edge at the deepest plunge,
  `min(plunges) - blade width` from `GroovingPlanner.compute_plunge_positions`.
  This is deeper than Z end when the blade is wider than the groove. For a
  thread, the programmed Z end.
- Comparison: both Z values are formatted as the G-code prints them (4 places
  in inch, 3 in mm). The block is refused when the printed deepest Z is less
  than the printed pilot depth. Equal passes. In inch mode, one printed digit
  (.0001) deeper is refused. No other tolerance applies.
- The refusal names the block and gives both Z values and the difference.
- On load, a `pilot_depth` that is not a number at or behind Z0, or that sits
  on a block other than an ID groove or thread, is refused (a hand-edited
  file). It is never clamped or blanked.

## Verification

- New tests: `tests/unit/test_id_pilot_depth.py` (the check, a property test
  over Z0 to Z-12 in both units, the fields) and
  `tests/integration/test_id_pilot_depth_generate.py` (refusals through
  Generate, load checks, a pre-F6 save round-trip, and rs274 run-to-end for
  the accepted cases, which skip without rs274 and run in CI).
- Observed (Windows, rs274 check stubbed): two pre-F6 programs (bore + ID
  groove) produce G-code identical to `c4bfa15` apart from the Engine and
  Generation-time header lines.
- lathe-twin CI is the evidence of record (PR text).

## Open (R-017)

- ID profile (bore) blocks have no Pilot Depth. A bore deeper than a blind
  pilot is not refused.
- The rapid check's material still treats the pilot as through. Every accepted
  groove or thread stays above its own pilot bottom, so it is unaffected.
- A thread is judged at its programmed Z end (the insert tip). The insert's
  half-width toward the chuck is not added.
