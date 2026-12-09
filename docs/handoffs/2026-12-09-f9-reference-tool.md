# Session: 2026-12-09 - F9 reference tool (T99) and the Generate checks

## Workstream

Branch: kiro/f9-t99-reference (base kiro/lathe-twin)
Issue: #17 (feature plan F9)
Author: kiro
Change classification: Motion-affecting by the files touched (`validation/`,
`tools/`). The emitted motion is not changed: the only change to the program
text is a `; NOTE:` comment after `%` when a reference tool is loaded.

## Starting State

- **Observed:** Test Run Program (`reference/CAD Reference/Engine Output/Test
  Run Program.json`) roughs and finishes with T99, the QCTP master tool
  (`T99 ... D0 I0 J0 Q9 ;type=custom|insert=QCTP Master Tool`). Generate refused
  it twice over: campaign D8 (`_check_tool_suits_mode`: no edge angles) and,
  past that, the fail-closed cut-section check (A4c: "T99 has no nose radius
  or edge angles"). The brief named only the second.

## Decision

A reference tool is marked by its **insert**, `models.tool.REFERENCE_INSERT =
"QCTP Master Tool"`, never by its number. That is what T99 already has in the
live `tool.tbl`, so the table needs no change. It is now a choice in the Tools
tab insert list for Custom tools (angles 0/0), so it shows on the card instead
of in the free-text box. `tool_card_to_tool_def` sets `ToolDef.is_reference`.

Not chosen: giving T99 a geometry. It has no cutting edge, so any geometry
would be invented, and the live `tool.tbl` is out of bounds.

## Changes Made

- `models/tool.py`: `ToolDef.is_reference`, `REFERENCE_INSERT`.
- `tools/tool_card_data.py`, `tools/insert_geometry_lookup.py`,
  `gui/components/tool_geometry_row.py`: the insert choice; `is_reference_card`.
- `validation/rapid_collision.py`: `_replay` leaves reference-tool moves out, so
  their feeds remove nothing and every other tool is checked against more
  material, never less. `reference_tool_findings` gives the operator note, and
  refuses a reference tool that has a nose radius or edge angles.
- `validation/cut_regions.py`: reference-tool moves are not shaded. A block cut
  only by reference tools shades nothing. A mixed block still gets the gouge
  check for its real tools, but "left uncut" is not judged. Both cases add a
  note.
- `gui/program_tab.py`: D8/D9 and the side check skip a reference tool. The
  findings run before the checks. A `; NOTE: T99 is a reference tool - its
  moves were NOT gouge/rapid-checked` line goes after `%`.
- `gui/main_window.py`: the startup tool choice skips reference tools by the
  property, no longer by `!= 99`.
- `docs/RISK_REGISTER.md`: R-014.

## Evidence and Measurements

- **Verified (twin):** `tests/integration/test_reference_tool.py` covers these
  cases. The mark is the insert, not the number. A T99 rapid through the bar is
  not reported, while the same T4 rapid is. A T99 "cut" leaves material for T4.
  The T99 entry with insert Custom is still refused by D8. A reference tool with
  a nose radius is refused.
- **Verified (CI, rs274):** The CI-only tests cover two more cases. Test Run
  Program is handed to Edit/Run with the note and the `; NOTE:` line. A T99
  profile plus a T3 groove whose rapid runs into the part is still refused.
- **Inferred:** A program that cuts with a real tool after a T99 block can be
  refused because the check assumes T99 removed nothing. This errs toward
  refusing.

## Machine checks for the Gate

Regenerate Test Run Program and send it to Edit/Run. No motion is needed.
