# Machine-test guidance: debug campaign deploy (Z1), 2026-12-09

Owner: Claude (lathe PC session). This file is Claude's handoff note, linked from
`claude.md`. Codex or any other agent: read it, but record your results and
questions in your own status file.

- **What is being tested:** branch `claude/debug-campaign` at `b7a7a1c`. It is
  the red-button work (cca4831) plus debug-campaign Phases 0-6.
- **Living plan:** `docs/debug-campaign/DEBUG_PLAN.pdf` on branch
  `docs/debug-campaign`, revision 14. The "Needs testing at the machine" list in
  the plan is the master checklist. This note puts that list in order and adds
  the steps.
- **Software status:** suite 1653 passed, 0 failed. Architecture check at 15,
  the baseline.
- **Simulator coverage:** where marked "sim", the stock LinuxCNC lathe simulator
  has already confirmed the behaviour. Nothing on this branch has run on the
  machine yet.

---

## 0. Rules for anyone assisting at the machine

1. **The owner must be present and in control of the machine.** Agents never
   start motion on their own.
2. **Use one-shot reads only.** Run `halcmd show pin X` or `pgrep -c halcmd`
   once per check. Never run a `watch`, a loop, a background poller or an
   orphaned capture: two machine freezes came from exactly that (2026-11-08 and
   2026-11-11). Kill any background job when the check is done.
3. **Do not run the test suite while LinuxCNC is up.** `scripts/run_tests.sh`
   refuses anyway.
4. **Keep it low and away from the part.** Use low speed and air cuts above or
   in front of the part. Keep the feed override low on the first run of
   anything new.
5. **Do not edit the live checkout during testing.**
   - The live checkout is `~/linuxcnc/configs/industry-cam`.
   - Fixes go on `claude/debug-campaign` in a worktree, then the owner pulls.
   - The only exception is rollback (section 1).
6. **Record everything.** For each item, write down PASS, FAIL or SKIP, with the
   exact error text, copied raw. On a failure, also note the time, so the
   `/tmp/lcnc_gui.log` lines can be found.

---

## 1. Deploy (the Gate, with the owner present), with LinuxCNC closed

The deploy was pre-checked on 2026-12-09:
- The live folder is on `claude/red-button-via-gui` at cca4831, which is an
  ancestor of the branch.
- The live `tool.tbl` edits are untouched by the branch and carry over.
- The untracked `scripts/xvernier/*.ngc` and `.claude/` files do not collide
  with anything on the branch.
- `industry-cam-commissioning.{ini,hal}` move to `archive/`.

```bash
cd ~/linuxcnc/configs/industry-cam
cp tool.tbl ~/linuxcnc/configs/backups/tool.tbl.pre-campaign-2026-12-09
git fetch origin
git switch claude/debug-campaign
git log --oneline -1      # b7a7a1c (or later, if fixes were pushed)
git status                # expect only: M tool.tbl, untracked xvernier .ngc, .claude/
```

**Rollback**, at any point, with LinuxCNC closed:
- `git switch claude/red-button-via-gui` puts you back exactly where you were.
  `tool.tbl` carries along.
- Full pre-campaign state: tag `lathe-milestone-2026-12-08`, or the tarball
  `~/linuxcnc/configs/backups/2026-12-08-milestone-industry-cam.tar.gz`.

---

## 2. Test order

Run the steps in order. Stop at the first FAIL that affects safety and report
it; do not work around it.

### A. Startup and E-stop (HAL changed: e92b9cc)

1. **Start LinuxCNC.**
   - If it does not start, the likely cause is the new watchdog net
     `hm2_7i96s.0.watchdog.has_bit`. That pin name could not be checked in the
     sim.
   - Capture `/tmp/linuxcnc.debug*` or the terminal text, then roll back.
2. **Read the watchdog pin once:** `halcmd show pin hm2_7i96s.0.watchdog.has_bit`.
   It should read FALSE.
3. **E-stop:**
   - Press the button: ESTOP latches.
   - Release it: ESTOP stays latched.
   - Press Reset, then Machine On: the machine comes on.
4. **Owner check (R-013):** the E-stop is software-only, with no drive-power
   relay. Nothing to test here. It stays an open hardware item.

### B. Jogging and the compound slide (dd28c25 / 07cfc0e)

5. **Jogging:**
   - Arrow keys do nothing.
   - The handwheels jog in every MPG mode.
   - The Manual tab has no Speed row.
6. **Compound slide:**
   - Activating it switches the MPG mode to Medium.
   - Do a taper and an arc in the air: the path should look right.
   - Picking another mode keeps compound on.
   - Medium is a velocity mode, so watch for path bending if the handwheel is
     spun fast. The constant is `COMPOUND_JOG_MODE_INDEX` in `hal/constants.py`.

### C. Runtime: MDI, buttons and messages (d9196e1; mostly sim-verified)

7. **Long MDI (sim):**
   - Send `G1 Z-.5 F3` in the air. It takes about 10 s.
   - It should run to the end; the old code aborted it at about 6 s.
   - The GUI stays responsive during the move.
   - The handwheels jog again within about half a second after the move ends.
     The mode chip goes MDI, then MANUAL.
8. **Red button (sim):**
   - It pauses an MDI move.
   - It pauses a running program.
   - It also pauses a program while Generate is busy on the Program tab.
     Start a program, click Generate on a heavy part, then press red.
   - Green resumes. Resume goes through halui only, on purpose.
9. **Override knobs:**
   - Run a short program with a long final cut.
   - The X MPG (feed) and Z MPG (rapid) still change the overrides during the
     last moves. This is B11: count-enable now also follows `halui.mode.is-auto`.
10. **Manual tab:**
    - Touch-off with the machine off: a red error message appears.
    - Touch-off while an MDI move is running: refused with "still running".
    - Tool change `T n`: the DRO shows the new tool and G43 is applied. This is
      now one line, `Tn M6 G43`.
11. **Tools tab:**
    - In MM mode, Set X with 25.4 sets X1.000.
    - Set X/Z while a program is running is refused with a dialog.
12. **Errors:** provoke one harmless error, for example MDI `G2 X1`. It appears
    in the error area, not only in the log.
13. **Tuning tab:**
    - Values come from the INI. Save and Apply are disabled until the INI is
      loaded. **Do not press Save.**
    - The graph is live.
    - Run `pgrep -c halcmd` once with the tab open. It should print 0; before the
      fix, the tab started about 85 `halcmd` processes a second.
14. **X rapids:** now 1.7 in/s instead of 1.8 (B14). No following errors on a
    Fast X jog.

### D. Programs (Phases 1-3): air cuts first

15. **Regenerate saved programs.**
    - Regenerate every saved program before cutting it, and compare against the
      old `.ngc`.
    - Expected: identical motion, except tiny restored edges (under .001") in
      the two NX corner-break offset programs and the two GUI Conv Test copies.
    - The header now has a line `; Engine: claude/debug-campaign@<commit>, generated ...`.
16. **Cap Screw (profile T4 + thread T2): air cut.**
    - Block-end retract to park.
    - M0 tool change.
    - Thread approach along the clear line (X1.05).
    - A single M2 at the end.
    - This program previously never got past its tool change in LinuxCNC
      (duplicate o9001).
17. **Hemisphere Test with the VNMG T4: air cut before metal.**
    - 36 rapids brush material by up to .0020 (the limit is .003).
    - Roughing relies on the real nose clearing a sloped surface that the
      imaginary tip dips into.
18. **First groove or thread block:** watch the approach and departure along
    the clear line.
    - OD: largest stock diameter + .050.
    - ID: pilot diameter - .050.

### E. Files and state (714c4b9)

19. **Stale `.ngc` on save:**
    - Save a program, edit a field, then save again. The old `.ngc` should become
      `.ngc.stale`, with a message.
    - Generate, then Save: a new `.ngc` is written.
20. **Changed file in the Run tab:**
    - Load a program in Run, then re-save it from the Program or Edit tab.
    - Cycle Start should say "changed on disk, reloaded" and not run.
    - A second Cycle Start runs it.
21. **Edit tab:**
    - Open A.ngc, generate something else, then press Save. Save must ask for a
      file name, and A.ngc must be unchanged.
22. **Tools tab, no-change edits:**
    - Click in and out of a wear field without changing it. No new
      `tool.tbl.bak.N` file should appear.
    - The first real tool edit moves about 160 old backups into
      `backups/tool-table/` and keeps the newest 50 beside the table.

### F. Help tab (b7a7a1c)

23. **Help tab:** the Axis Limits and PID pages show the INI's values:
    - X travel -0.1 to 11.9 diameter, P 125 / 60, FERROR .1 / .2.
    - The Troubleshooting page no longer says "negate ENCODER_SCALE".

---

## 3. Optional: encoder DPLL A/B test (Parking Lot, not on the branch)

Only with time to spare and the owner's agreement:
1. Baseline: capture `pid.x.error` with halscope during a fixed X move.
2. Run `halcmd setp hm2_7i96s.0.encoder.timer-number 1` live. This is not
   persistent.
3. Repeat the same capture and compare.
4. Change nothing in the HAL file until the result has been discussed.

---

## 4. Report back (owner, or the assisting agent)

Copy this block into a message to Claude, or into your own status file:

```
Deploy: commit ____  started OK? Y/N  (error text if N)
A1 __ A2 __ A3 __
B5 __ B6 __
C7 __ C8 __ C9 __ C10 __ C11 __ C12 __ C13 __ C14 __
D15 __ D16 __ D17 __ D18 __
E19 __ E20 __ E21 __ E22 __
F23 __
Failures: item, what happened, exact message, time (for /tmp/lcnc_gui.log)
```

What happens next:
- **Claude:** fixes failures on `claude/debug-campaign`, then marks items done
  in the plan.
- **When everything passes and the owner agrees:** merge to `main` with a new
  milestone tag. That merge is the owner's call; it is not part of this test.
