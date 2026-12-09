# F5: OD tools refused on ID blocks; ID grooving tool type (2026-12-09)

Branch `kiro/f5-f6-id-block-refusals`, PR #18 (issues #15, #16). Author: kiro.
Classification: motion-affecting. Software-verified only; nothing here is
machine-verified.

## What changed

- **OD tool on an ID block.** An ID profile, ID groove or ID thread with a
  Q1/Q2/Q6 tool is refused at the block before planning
  (`validation/pre_planning_validator.validate_id_block_tool`). The OD/ID split
  is the radial sign of `models/tool.Q_TIP_DIRECTION` (LinuxCNC 2.9 Fig 2.16,
  front-tool lathe): Q1/Q2/Q6 point toward the centreline, Q3/Q4/Q8 toward the
  bore wall, and Q5/Q7/Q9 are neither.
- **ID grooving tool.** This follows the owner's ruling on PR #18: an ID
  grooving tool takes the Q that fits it. There is a new Tools-tab type,
  "Grooving Internal" (file key `grooving_internal`, ToolType GROOVING), which
  offers **Q4 only**. "Grooving/Parting" is unchanged (Q2, Q1, Q6).
- **Corner check.** An ID groove cut with a grooving tool on any corner other
  than Q4 is refused before planning
  (`validate_id_groove_corner`). This catches a row saved as Q3/Q8 before the
  review, or a Q typed in with a Custom insert. Such rows load and save
  byte-identical; the Tools tab shows them as "Qn (non-standard)".

## Evidence: why only Q4 (PR #18 review, verified)

- `planners/grooving_planner.compute_plunge_positions` returns the plunge Z as
  the blade's +Z edge, with the blade extending toward the chuck.
  `outputs/gcode_writer.write_grooving_block` emits that Z unchanged for every
  orientation.
- `geometry/tool_outline._groove` places the blade by the Q corner (the
  controlled point): Q4 spans `[z - w, z]`, Q3 `[z, z + w]`, Q8
  `[z - w/2, z + w/2]`.
- Reviewer probe: a groove from Z-0.3000 to Z-0.3500 with a 0.0500 blade
  emits `G00 X0.3900 Z-0.3000`, `G01 X0.4400 Z-0.3000`, `G00 X0.2000 Z-0.3000`
  for Q3, Q4 and Q8 alike. Only Q4 cuts the requested range. Q3 cuts Z-0.3000
  to Z-0.2500, and Q8 cuts Z-0.3250 to Z-0.2750.
- New invariant test (`tests/integration/test_id_grooving_tool.py`): for each
  offered Q, the blade's Z footprint at the programmed plunges spans exactly the
  block's Z start to Z end.

## Open risks (docs/RISK_REGISTER.md)

- **R-015: OD grooving has the same mismatch.** The OD default Q2 is the
  chuck-side corner, so a Q2 tool touched off on that corner grooves one blade
  width toward +Z. Q6 is off by half a width. OD motion is unchanged on
  purpose, pending the owner's ruling on how grooving tools are touched off.
  After that ruling, either default OD grooving to Q1, or offset plunge Z per
  corner (which would also let ID offer Q3/Q8).
- **R-016: the rapid check sweeps only the nose circle of a grooving tool.**
  The Grooving insert has I/J = 0, so `_wedge` returns None and the blade
  width is not modelled. This applies to OD and ID.

## Verification

- lathe-twin CI (Debian 12, LinuxCNC 2.9.6 rs274) is the evidence of record;
  results are quoted in PR #18.
- Windows twin: no new failures apart from the rs274-only integration tests,
  which fail for the same reason as the 19 known Windows failures.
- Gate (PR #18 checklist):
  - Regenerate every saved program.
  - Open and save each tool, then diff `tool.tbl`.
  - Define a "Grooving Internal" tool and check its graphic.
  - Air-cut an ID groove and measure the groove's Z position.
  - Confirm an OD grooving tool is refused on an ID groove.
