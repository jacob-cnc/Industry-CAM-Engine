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

Owner ruling on PR #19 (2026-12-09): a standalone **Reference tool type**,
unless that is too complicated with how LinuxCNC manages offsets. It is not:

- The GUI tool type lives only in the tool-table comment metadata
  (`;ice=2|...|type=<key>|insert=...|desc=...`). LinuxCNC 2.9.6 reads the
  T P X Z D I J Q words. It keeps the comment as text and rewrites it unchanged
  on G10 L1, and `deserialize_tool` already loads that reordered form
  (`tests/unit/test_tool_offset_persistence.py`). The serializer's 256-byte row
  budget covers the comment.
- `type=reference` is 4 characters longer than `type=custom`. T99's comment
  stays far below 200 bytes.
- X/Z, D, I/J, Q and P are written exactly as before. The type adds no word
  and changes no number.

A reference tool is marked by its **type**, `models.tool.REFERENCE_TYPE =
"Reference"`, never by its number or insert. `tool_card_to_tool_def` sets
`ToolDef.is_reference` from it. The card shows only number, type, description,
offsets and wear.

Migration without a table edit (narrowed after the PR #19 review): only the
known T99 row loads as a Reference tool. The rule is `tools.tool_table_io.
is_legacy_reference_row`: T99, P99 when P is given, type Custom, insert
`QCTP Master Tool`, and D, I and J all zero. Any other row with that insert
loads as Custom and is checked as a real tool. Its card and Generate say the
insert name suggests a reference tool and how to set the type. A real tool with
no nose radius and no edge angles now also fails closed in the whole-program
rapid replay (it sweeps a hairline that could never collide). An unknown type
key loads as Turning RH, never as Reference.
The matching T99 row
It carries `ToolCardData.legacy_reference` and saves back in the same form. The
Tools tab autosaves every row whenever any card is edited, so this keeps T99's
row byte-identical. Choosing a type on the card writes `type=reference`.

**Inferred:** an older checkout (main, before F9) reads `type=reference` as
Turning RH with I0 J0. Campaign D8 then refuses it for a profile. That build
only meets the new form after a tool is set to Reference in this build.

Not chosen: giving T99 a geometry. It has no cutting edge, so any geometry
would be invented, and the live `tool.tbl` is out of bounds.

## Changes Made

- `models/tool.py`: `ToolDef.is_reference`, `REFERENCE_TYPE`, `REFERENCE_INSERT`.
- `tools/tool_card_data.py`: the Reference type (Q9, insert `QCTP Master Tool`,
  angles 0/0), `legacy_reference`, `is_reference_card` by type.
- `tools/tool_table_io.py`: `type=reference`; old-form rows migrate on load and
  save back unchanged.
- `tools/insert_geometry_lookup.py`: `QCTP Master Tool` angles 0/0.
- `gui/components/tool_geometry_row.py`: a Reference card hides insert, Q, nose
  radius, angles, ISO/IC, blade and graphic. Choosing Reference clears them.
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
  these cases:
  - The mark is the type, not the number or the insert.
  - T99's row from the fixture AND from the live `tool.tbl` (read only) loads
    as Reference. Saved directly or through its card, it is byte-identical, and
    its offsets and wear are unchanged.
  - The whole fixture table round-trips.
  - For any offsets and wear, in the old form, the new form and LinuxCNC's
    rewrite order, the words LinuxCNC reads come back the same.
  - Choosing Reference on a card hides and clears the cutting fields and keeps
    the offsets.
  - A T99 rapid through the bar is not reported, while the same T4 rapid is,
    and a T99 "cut" leaves material for T4.
  - T99 typed Custom is still refused by D8.
  - A Reference tool with a nose radius is refused.
- **Verified (CI, rs274):** The CI-only tests cover two more cases. Test Run
  Program is handed to Edit/Run with the note and the `; NOTE:` line. A T99
  profile plus a T3 groove whose rapid runs into the part is still refused.
- **Inferred:** A program that cuts with a real tool after a T99 block can be
  refused because the check assumes T99 removed nothing. This errs toward
  refusing.

## Machine checks for the Gate

Before deploying, check every real tool in the table: a cutting tool needs a
nose radius (D) or edge angles (I/J) for the rapid check. Blade width alone is
not enough, so a parting or drilling tool stored as D0 I0 J0 is refused until
it gets one of those. **Observed:** the live `tool.tbl` (T1-T4, T99) has no such
tool. An old table such as `reference/Hardware Integration Resources/tool.tbl`
(T1-T6 all D0 I0 J0, including T5 Parting and T6 Center drill) would be
refused.

A migrated T99 changed on its card (renumbered, offsets or description) is
saved as `type=reference` and stays Reference. Only an untouched T99 row is
written back in its old form.

Open the Tools tab. T99 shows as Reference with its offsets unchanged. Do not
save the table unless Jacob chooses. Then regenerate Test Run Program and send
it to Edit/Run. No motion is needed.
