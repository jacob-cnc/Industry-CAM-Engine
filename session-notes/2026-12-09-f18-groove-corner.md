# F18: grooving programs the corner the tool's Q names (2026-12-09)

Branch `kiro/f18-groove-corner`, stacked on PR #18 (`c4bfa15`). Issue #22.
Author: kiro. Classification: motion-affecting. Software-verified only; the
Gate has not run it.

## Ruling and decision

- **Owner, 2026-12-09:** OD groove tools are touched off on the chuck-side
  corner. A machinist can measure the blade width, so either backend is fine as
  long as the prompts are right.
- **Decision:** follow LinuxCNC's convention. The orientation Q names the
  controlled point, and the programmed point is that corner.

## What changed

- `models/tool.py`: `groove_corner(q)` and `groove_corner_z(q, w)`, both from
  the Z sign of `Q_TIP_DIRECTION`.
  - Q1/Q4 are the tailstock-side corner (shift 0).
  - Q2/Q3 are the chuck-side corner (shift −w).
  - Q6/Q8 are the blade centre (shift −w/2).
  - Q5/Q7/Q9 have no radial tip and are not grooving orientations.
  - `ToolDef.blade_width` now carries the tool table's `blade=`, which was
    already saved in the row comment.
- `planners/grooving_planner.corner_plunge_positions` shifts the existing +Z
  edge positions by that amount. The first plunge's +Z edge is at Z start and
  the last plunge's −Z edge is at Z end, for every corner.
- `validation/pre_planning_validator.validate_grooving_tool` checks a grooving
  tool (ToolType GROOVING) before planning:
  - It needs a blade width.
  - It needs a Q that is a corner on the side being grooved: OD Q1/Q2/Q6,
    ID Q3/Q4/Q8.
  - This replaces the Q4-only `validate_id_groove_corner` from PR #18.
- Tools tab:
  - "Grooving Internal" offers Q3 (default), Q4 and Q8 again. Q3 is listed
    first because it is the chuck-side corner, matching OD's Q2.
  - The card shows "Qn: the program drives the <chuck-side corner |
    tailstock-side corner | blade centreline>; <how to touch it off>". For
    Q6/Q8: touch off one side edge, then shift Z by half the measured blade
    width. It asks for the blade width when it is 0.
- Generate:
  - A note names the T/Q, the point driven and the blade width used.
  - An older saved groove that carries its own blade width loads without
    error; the value is ignored and Generate says so once.
- G-code: every groove header carries `; Programmed point: Tn Qn <point> of
  the blade - <how to touch it off>` and a line saying that before
  2026-12-09 every Q was programmed on the +Z edge.

## PR #28 review fixes

- A groove block is refused before planning unless its tool is a grooving
  type (Grooving/Parting for OD, Grooving Internal for ID). Before, a
  non-grooving tool kept the old +Z-edge program with the panel's blade width.
- A groove narrower than the tool-table blade (beyond TOLERANCE 0.0005) is
  refused with both widths: widen the groove or pick a narrower blade. Before,
  it was cut one blade wide, centred, past both edges.
- The groove panel's Blade Width is read-only: it shows the selected tool's
  tool-table width (or why there is none), and the plunge preview uses it.
- Q6/Q8 wording is "blade centreline", not "centre corner".
- Test fixture `tests/fixtures/tool.tbl` gains T5 (Grooving/Parting Q2 .050)
  and T6 (Grooving Internal Q3 .050), so the multi-block tests groove with a
  grooving tool. Repo programs newly refused: none (no saved program in the
  repo has a groove block).

## Motion change (Observed in the emitted G-code; Verified by test)

OD groove from Z-0.3000 to Z-0.3400 with a Q2 tool and a 0.0400 blade:

- Old plunge: `Z-0.3000`. That is the +Z edge, so a Q2 tool touched off on its
  chuck-side corner cut Z-0.3000 to Z-0.2600, one blade width toward the
  tailstock.
- New plunge: `Z-0.3400`. The chuck-side corner sits on the chuck-side edge and
  the blade cuts Z-0.3400 to Z-0.3000.

Q6 tools move by half a blade width. Q1 and Q4 tools are unchanged.

## Verification

- `tests/integration/test_id_grooving_tool.py`, for every offered Q (OD and
  ID) and three groove widths (one plunge, exact fill, overlap):
  - It reads the emitted plunge Z, places the blade with `geometry/tool_outline`
    (independent of the planner), and checks that the blade covers exactly
    Z start to Z end with no gap.
  - It checks that the tool table's blade width is the one used, and that the
    header and the Generate note name the corner.
  - In CI it runs the program to M2 in rs274.
  - Q5/Q7/Q9, and ID Qs on an OD groove, are refused; a blade width of 0 is
    refused; OD tools on an ID groove are still refused.
- `tests/unit/test_id_block_tool_side.py`: a planner property test over
  Q × blade width × groove, and tests for the check and the corner table.
- `tests/unit/test_tool_orientation_lists.py`: the touch-off prompt per Q, and
  the blade width reaching the ToolDef.
- Tool rows still round-trip byte-identical. No `tool.tbl` format change: the
  blade was already in the comment.

## Risks

- **R-015: closed (software).** The Gate measures both groove edges.
- **R-016: still open.** The rapid check sweeps only the nose circle of a
  grooving tool; blade width along Z is not swept.
- Grooves narrower than the blade are refused (review fix).
- The tool table stores the blade width to 4 decimals with one trailing zero
  dropped (PR #28 re-review): a measured 0.0394 blade stays `blade=0.0394`, and
  every value the old 3-decimal format wrote saves byte-identical
  (`blade=0.050`). Before, 0.0396 reloaded as 0.040 and left a 0.0004 uncut
  gap between plunges.
