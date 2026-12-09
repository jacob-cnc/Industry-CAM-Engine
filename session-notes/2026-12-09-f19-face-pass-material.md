# 2026-12-09 - F19: face passes only when they remove material (issue #23)

Owner ruling, 2026-12-09: a face pass exists only if it removes material, as the
software interprets the stock and the finished part. Found in F2 (PR #21).
Contour, offset roughing and cleanup behaviour are out of scope (owner: they get
a later overhaul).

## Cause (Observed)

`planners/face_planner.py` stepped Z from the model's `z_start` down to the
allowance and fed across the face band without asking whether stock was there.

- **Z start at or below the allowance.** `model_builder._safe_z_start` raises
  `z_start` to allowance/2 + .050 for approach clearance and sets
  `StockDef.face_at_z0` (the face is already at Z0). The planner still faced
  from that clearance Z down to the allowance: 2 passes in the air with the
  roughing tool (OD X1.4 -> X0 at Z.020 and Z.010 for a 1.4 bar, allowance .020).
  The same happened on ID.
- **OD X start outside the stock OD.** The band runs from the stock OD outward
  to X start, which is air (e.g. stock 1.4, X start 1.6: `G01 X1.4 -> X1.6`).

## Change

- `models/stock.py`: `stock_front_z(stock)`, the bar's front face as the engine
  models it (Z0 when `face_at_z0`, else Z start). It replaces three copies of the
  same expression in `validation/cut_regions.py` (`stock_polygon`),
  `validation/rapid_collision.py` (`material_at_start`) and
  `outputs/gcode_writer.py` (`; Stock Face Z:` header). Same values; one definition.
- `planners/face_planner.py`: no pass when the face band does not overlap the
  bar in X (axis or pilot hole to the stock OD); a pass level is kept only when
  it is below `stock_front_z`. Passes are never trimmed: with this stock model a
  pass that touches the bar removes material across its whole band.
- `tests/integration/test_face_pass_material.py`: every face pass removes area > 0
  from the cut-region check's own Shapely model (stock minus part), over OD/ID,
  4 Z starts, 2 allowances and 3-5 X starts; the F2 case has no face passes; X
  start outside the bar has none; stock proud of Z0 is still faced to the
  allowance. Under rs274 (CI): run to PROGRAM_END, no rapid into material, no
  gouge, nothing left. 28 of these cases fail on the base `d5a39cf`.

## What changes in emitted G-code (Verified, Windows twin, no rs274)

- **Saved programs:** 21 in the repo (`reference/CAD Reference/Engine Output/**`,
  `tests/fixtures/arc_testbed`, `scripts/regression/corpus`), generated through
  `ProgramTab._on_generate_clicked` on base and branch with
  `tests/fixtures/tool.tbl`. 16 post and are identical apart from the
  generation-time / engine header lines; 5 are refused identically on both by
  that tool table (T1 there is a boring bar; T99 has no edge angles). None of
  them has Z start at or below its allowance or X start outside the bar. The
  owner's Desktop programs in `corpus.txt` are not on this PC: regenerate them at
  the Gate.
- **Grid of 208 cases** (OD step, OD straight, ID bore; Z start 0/.005/.05/.1;
  allowance .004/.020; staircase and offset-contour; 3-6 X starts):
  128 identical (80 of them with face passes); 74 lose only their FACE PASSES
  section (54 face at Z0, 20 X start outside the bar), the rest of the program
  identical apart from N numbers and the F word moving to the first feed;
  6 ID offset-contour cases at face at Z0 additionally lose the cleanup's first
  `G00` "rise to clearance Z" (it was the link from the last face pass; ID
  offset-contour plans no roughing passes, a pre-existing F2 finding). Their
  first move is then park -> above the entry point, the same as an ID
  offset-contour program that never had face passes.

## Open

- The kernel stock face (`zone_builder`, used by `zone_query.contains("stock")`
  in `plan_rough_links`) still runs up to the raised `z_start` when the face is
  at Z0. Not changed here: it affects roughing links, which are out of scope.
- `outputs/dxf_exporter.py` and `outputs/graph_adapter.py` still draw a True
  Face Zone from Z start; display only.
