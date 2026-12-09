# 2026-12-09 - F1: drilling cycles integrated onto the debug-campaign base (issue #13)

Author: kiro. Branch `kiro/f1-drilling`, base `kiro/lathe-twin`
(= `claude/debug-campaign` b7a7a1c + lathe-twin CI). PR #20. Change class:
**motion-affecting**. Status: **software-verified only**; nothing here has run
on the lathe.

## Part 1 - integration (morning)

- Merged the owner's `spec/drilling-cycles` (PR #3) and
  `feat/drilling-cycles-phase2b` (contains phase 1 and 2a; PRs #4-#6) with
  `--no-ff`, keeping the owner's commits. One conflict, `gui/program_tab.py`,
  resolved keeping every campaign fix.
- Drilling blocks follow the campaign's multi-block rules (Phase 1 A1/A2,
  Phase 2 A4): one writer per Generate, no inner %/M2, unique N/O, program
  start or tool change decided by the loaded tool, approach and departure
  along the centreline via park Z, rapids in the whole-program rapid check.
- The rapid check sweeps a drill as a drill (point cone + body), not as a nose
  circle of radius D/2 about the tip.

## Part 2 - owner rulings on PR #20 (afternoon)

Jacob's rulings, applied:
1. No risk-register entry for an oversize drill after an ID bore.
2. The block holds only what the toolpath needs: Tool, RPM, Feed (ipr),
   Z start (R plane), Z end (tip), peck style (No peck G81 / Full retract G83
   / Chip break G73) with peck amount (peck styles) and retract amount (chip
   break), optional bottom dwell (G82, default 0). Removed: operation, depth,
   depth reference, through hole, clearance, stock diameter / length.
   Blocks saved in the PR #3-#6 format still load (`DrillingParams.from_saved`:
   R plane -> Z start, face - depth -> Z end, peck flags -> peck style; the
   rest ignored).
3. Motion is the canned cycle's, emitted as G0/G1/G4: rapid X0 at park Z,
   rapid along X0 to Z start, the pecks, rapid back to Z start, along X0 to
   park Z, X to park. Full retract rapids back to .010 above the last depth
   (LinuxCNC 2.9.6 `G83_RAPID_DELTA`, `interp_internal.hh:55`). The block's
   departure no longer starts with a zero-length G00 (`depart_via_clear_line`
   skips step 1 when already on the clear line; a groove block's departure
   loses the same no-motion line).
4. Refusals kept: tool missing; tool that can't drill on center (threading,
   grooving, boring bar, handed turning); Z end not below Z start; feed, RPM
   <= 0; peck amount <= 0 for a peck style; retract amount <= 0 for chip
   break; a rapid into material in the whole-program check. Removed: drill
   larger than the panel's stock, blind hole past the panel's stock back, zero
   drill diameter, clearance plane at/below the face, park Z behind the
   clearance plane. A drill-only program needs no stock (no material = the
   rapid check has nothing to hit).
5. Feed: **G95** (feed per rev). Read-only evidence, `industry-cam.hal`
   section 6: `net spindle-vel hm2_7i96s.0.encoder.04.velocity =>
   spindle.0.speed-in near-spindle.in2` (line 174). The block emits `G7 G95`
   and `S<rpm> M3` (the campaign blocks already emit S M3). S does not command
   the manual spindle, but it sets the at-speed window: `near-spindle` holds the
   first feed until the measured speed is within 0.5x-2x of S (lines 177-190).

## Evidence labels

- **Verified (software):** Windows twin and lathe-twin CI (Debian 12,
  LinuxCNC 2.9.6 rs274); the drill programs run to PROGRAM_END; see PR #20.
- **Assumed:** the drill is set up on center (X0 touch-off) with the right
  length offset; the program checks D and Q of the loaded tool, not where it
  is mounted. S is set close to the real spindle speed (else the first feed
  waits for at-speed).

## Known limits

- A drill's feeds are not checked against a profile block's finished part
  (owner: no risk entry). Rapids are checked.
- The drilling spec under `.kiro/specs/drilling-cycles` still describes the
  pre-ruling fields; it is the owner's document and is left as is.
- Hole depth is not checked against the machine's Z travel.
