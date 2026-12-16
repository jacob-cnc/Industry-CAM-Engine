# 2026-12-16: issue #49, the profile's face inside the unfaced centre (settings check)

Owner ruling 2026-12-16: option A. Refuse with a settings message; no motion
change, no new cuts. Branch `kiro/profile-face-settings` on `kiro/weak-tests-53`
(PR #54 @ f055e72).

## Change (motion-affecting: refusals change, G-code does not)

- `validation/pre_planning_validator.validate_profile_face_is_faced`, run in
  `pipeline.execute` Step 9b after `validate_face_band_reaches_profile` (its
  mirror on the centre side of Face limit X). Applies when raw face stands in
  front of Z0 (`models.stock.face_band`) and the profile has a face segment in
  the unfaced part of the face (OD: inside Face limit X, ID: outside it;
  `profile_face_span`), or (OD) starts at X0. Refuses only when
  `validation/rapid_collision.contour_leftover_refusal` finds a cleanup /
  finish feed the leftover-feed rule refuses. That replay runs the planned
  face and rough moves, then each contour pass from its comp plan (entry,
  contour, lead-out). The fix named is Face limit X at the profile face's
  start (OD: or less; X0: 0.000; ID: or more).
- shortcut (flagged in `contour_leftover_refusal`): comp-on moves are taken as
  the tip path, as with comp off. On the radial / axial face moves that is
  LinuxCNC's nose centre; on slopes and arcs it can differ by about .3 R. The
  rs274 agreement test in `tests/unit/test_profile_face_settings.py` (CI)
  checks it against the real interpreter.
- Comments only: `planners/comp_contour.py` and `planners/cleanup_planner.py`
  no longer call the skipped inward lead "air" in front of Z0 (2026-11-12 rule
  superseded on 2026-12-11). HAND-MATH EXCEPTION markers are unchanged.
- `tests/unit/test_face_band_settings.py`: `_run` returns only that check's
  messages (the new check refuses some of its random face cases).

## Proof (software-verified only; fake rs274 on Windows, CI's rs274 is the record)

Scratch: `C:\Users\jhonick\workspace\profile-face-scratch`.

- G-code byte-identical vs f055e72 (dynamic header lines dropped) for the 21
  saved programs and the 3 thread / multi-block programs, through the Program
  tab and through regen.py, with the gate skipped and with it on fake rs274.
  The 810 / 72 / 432 grids and the 6750 tool-policy table were also identical
  (they ran with the same harness). File: `03-outputs-compare.txt`.
- 180-case + 288-dome probe (`cases_probe.py`, `analyze.py`): 64 cases move to
  the new settings refusal (38 OD face, 19 dome, 7 ID face). 63 were refused
  by the gate's cleanup / finish leftover-feed rule at f055e72, and 1 (rand103)
  by a post-planning gouge error. 238 planned programs: G-code identical.
- False positives (new refusal where the base gate passes): 0.
- False negatives for this cause: 0. Four cases still reach the gate's
  contour leftover-feed refusal (rand010, 039, 122, 160). All are WALL
  profiles with the face-band ring outside the profile (#41's ring), which
  roughing clears but the cleanup / finish does not. That is a different
  cause; their outcome is unchanged.
- The named fix clears the settings checks in all 64 cases and generates in
  62 of them. Two do not: rand103 (the same pre-existing CLEANUP gouge error
  at any Face limit X) and rand102 (ID: the finish's exit rapid from the bore
  bottom to the pilot hits .047 of material at every Face limit X tried,
  1.418-1.498; the known ID exit-rapid family, not this check).

Not run locally (owner 2026-12-16: reduce load): the local twin suite; CI runs it.
`validation.architecture_check` fails with 15 errors at base f055e72 and with
the same 15 here (pre-existing). Ruff is not installed in the lathe-twin venv,
so it was not run.
