# Risk Register

Update this file when a risk is discovered, materially changed, mitigated, or
closed. Evidence and mitigation status should link to commits or session notes.

| ID | Risk | Severity | Status | Current Mitigation / Next Action |
|---|---|---|---|---|
| R-001 | Rapids can pass through remaining uncut material because validation checks finished-part and finish-allowance zones, not sequential remaining stock | High | Open | Design and implement remaining-material validator before trusting complex transitions |
| R-002 | Hardware E-stop input is connected but not included in the active HAL estop net | Critical | Closed 2026-11-10 | Button on gpio.004 feeds the estop_latch chain (`industry-cam.hal` section 8); Mesa watchdog added to the same latch 2026-12-09 (debug campaign B10). See R-013 for what the E-stop does NOT do |
| R-003 | `package_for_linux.py` could clean the flattened repository root | High | Closed 2026-12-08 | Script and its Kiro auto-run hook removed (branch claude/debug-campaign); deployment is Git-based (`docs/DEPLOYMENT.md`) |
| R-004 | Threading has not been validated on the physical machine | High | Open | Perform conservative spindle-synchronized test and record results |
| R-005 | Home/limit switches are not commissioned and `NO_FORCE_HOMING=1` is active | High | Accepted temporarily | Maintain conservative manual operation; wire and commission switches |
| R-006 | Z `MIN_FERROR` and `FERROR` are intentionally loose because backlash is unmeasured | Medium | Open | Measure backlash with indicator and tighten limits |
| R-007 | X stepgen velocity headroom is constrained by hardware step-rate ceiling | Medium | Monitored | Do not raise X stepgen max velocity; lower joint max if clipping appears |
| R-008 | Program-tab arc preview can display an incorrect long arc/full circle | Medium | Open | Fix preview and add regression tests; do not use preview alone as motion proof |
| R-009 | Machine, README, architecture, and steering documents contain stale/conflicting values | Medium | Open | Reconcile documents against current configuration and dated observations |
| R-010 | No CI currently runs the automated suite on shared changes | Medium | Open | Define reproducible environment and add CI |
| R-011 | Material-removal simulation can visually misrepresent cutting | Medium | Mitigated | Feature remains disabled until renderer is proven accurate |
| R-012 | Compound-slide MPG routing: switching joint jog-counts between sources can cause an uncommanded jump; old postgui.hal design (mux2) could not load; arc logic could run a full quadrant in one click | High | Closed 2026-11-08 | s32 mux + jog-enable inhibit in `industry-cam.hal`; arc angle tracked directly; engine jump guard. Machine-verified (jump test, linear 45 deg, arc all quadrants/starts) — `session-notes/2026-11-08-compound-slide-routing.md` |
| R-013 | E-stop is software-only: the button is read by the Mesa card and stops motion through LinuxCNC; no relay/contactor removes drive power (owner, 2026-12-09). A hung PC, a stalled Ethernet link that the watchdog does not catch, or a drive fault cannot be stopped from the button | High | Open | Add a hardware E-stop chain: button (2nd NC contact) or a safety relay that drops the 48 V drive supply/enable, independent of the PC; keep the Mesa input for LinuxCNC's state |
| R-015 | Grooving control point vs orientation: the grooving planner programs the blade's +Z (tailstock-side) edge for every Q, but the Q the tool table carries says which corner is touched off. OD default Q2 (and Q3) are chuck-side corners, so an OD groove with a Q2 tool touched off on that corner lands one blade width toward +Z; Q6/Q8 (centre) half a width. Verified by the PR #18 review (2026-12-09); not machine-verified | High | Open | ID grooves: "Grooving Internal" offers only Q4 (the programmed corner) and an ID groove with a grooving tool on any other corner is refused before planning (F5, `validate_id_groove_corner`). OD grooving unchanged, awaiting the owner's ruling on how grooving tools are touched off: then either default OD to Q1 or offset plunge Z per corner. Gate: air-cut a groove and measure its Z position. `session-notes/2026-12-09-f5-id-grooving.md` |
| R-016 | The rapid check models a grooving tool as its nose circle only: the Grooving insert has I/J = 0 (`tools/insert_geometry_lookup.py`), so `validation/cut_regions._wedge` returns no insert outline and the blade width along Z is never swept. A groove/parting rapid whose blade body (not nose) passes through material is not detected (OD and ID) | Medium | Open | Grooving approaches use the clear line and radial plunges only, which keep the blade's Z footprint on the plunge Z. Next: sweep the blade outline (`geometry/tool_outline._groove`) in the rapid check. `session-notes/2026-12-09-f5-id-grooving.md` |
| R-017 | Blind pilot, partly modelled: only ID groove and ID thread blocks carry a Pilot Depth (F6). An ID profile (bore) block has none, so a bore deeper than a blind pilot is not refused, and the whole-program rapid check (`validation/rapid_collision.program_material`) still removes the pilot through the stock. An ID thread's insert reach is modelled only for a laydown triangular threading insert (the tool card's IC); an on-edge insert is a different body and is not modelled (PR #29 re-review). | Medium | Open | ID grooves (blade at the plunges the writer emits) and ID threads (Z end minus the insert's reach toward the chuck, from the tool table's IC; unknown size refused when a Pilot Depth is set) below their own Pilot Depth are refused before planning, measured from the Z the G-code prints (`models/gcode_format.printed`, the writer's own rule) (`validate_id_pilot_depth`, `validate_id_thread_pilot_depth`). Next, if the owner wants it: a Pilot Depth on ID profile blocks and a blind pilot in the rapid check's material. `session-notes/2026-12-09-f6-pilot-depth.md` |

## Severity Guide

- **Critical:** Could directly defeat a primary safety function or cause
  uncontrolled hazardous motion.
- **High:** Could cause collision, machine damage, unsafe motion, or loss of
  important machine state.
- **Medium:** Could mislead the operator, create incorrect output, or significantly
  slow safe development.
- **Low:** Limited operational impact with straightforward recovery.
