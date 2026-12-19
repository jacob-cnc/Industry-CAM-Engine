# 23-program regression: evidence requirements and difference classes

**Status: requirements only.** No comparison against the live tool table has run.
The tools are `scripts/regression/regen.py` and `compare.py` (present on `main`,
`claude/debug-campaign` and the gate branches); the corpus is
`scripts/regression/corpus.txt`.

## 1. The corpus (Verified)

`corpus.txt` on `main` has **23** lines: **9 absolute paths** under
`/home/jacob/Desktop/CNC Program Files/` (four NX corner-break JSONs, three GCH
boring programs, two "Regenerated 2026-11-10 (arc fix)" T4 programs) and **14
repository paths** (eight under `reference/CAD Reference/Engine Output/`, six under
`scripts/regression/corpus/`). No two share a file name, which matters because
`regen.py` names its outputs by base name only.

The nine Desktop inputs are not in git and are destroyed by the reinstall. Phase 1
must capture them; work package 4 owns that inventory.

Known expected outcome on the repository table (D3 probe, `venv.md`): of the 14
repository cases, 10 generate and 4 refuse (the original `Hemisphere Test`,
`Quarter-20 Cap Screw Op1`, `Test Cut`, `Test Program Tab`, whose T1 is now a Q3
boring bar). Those four refusals are fixtures and must stay refusals. Outcomes on
the **live** table, and for the nine Desktop cases, are **to be recorded**; there is
no prior result to compare against.

## 2. Three comparisons, kept apart

A single "before vs after" mixes two causes when D2 is not the commit the lathe runs
today. Each comparison changes **one** thing.

| ID | Base | New | What it isolates | Where |
|---|---|---|---|---|
| R1 | Live commit as found, Bookworm | D2, Bookworm | The source change | On the lathe, LinuxCNC down, before imaging (or a qualified Bookworm twin with the captured table) |
| R2 | D2, Bookworm | D2, Trixie | The platform change | Bookworm half before imaging; Trixie half at 7.14 |
| R3 | D2, Trixie (CI or VM) | D2, Trixie (lathe) | That the rehearsal environment predicts the machine | After 7.14; useful, not required |

If D2 equals the live commit, R1 is skipped and says so. **R2 is the migration's
evidence.** It must show the platform changed nothing.

All runs in a comparison use the **same** inputs (by SHA-256), the **same** tool table
(the captured live `tool.tbl`, by SHA-256; never the repository's), and the same
`corpus.txt`.

## 3. What each run must record

`regen.py` writes `<name>.ngc` and `<name>.result.json` per case. That is not enough
on its own: the result file records no source commit, tool table, interpreter or
package set. Alongside each output directory, record:

- `git rev-parse HEAD` and `git status --porcelain` of the generating checkout;
- SHA-256 of `tool.tbl` and of every input JSON (in corpus order);
- `uname -r`, `cat /etc/debian_version`, the interpreter path and version, and
  `python -m pip freeze --local` (Trixie) or the `requirements-lathe.txt` check
  (Bookworm);
- `dpkg-query -W linuxcnc-uspace` (the `rs274` used for cut sections);
- the full stdout/stderr of `regen.py` and `compare.py`, and their exit codes;
- SHA-256 of every `.ngc` and `.result.json` produced;
- a count: **23 cases attempted, N generated, M refused**.

Keep the outputs on the external evidence medium, not only on the controller.

## 4. Difference classes and what each means

`compare.py` prints one verdict per program. Neither its verdict nor its exit status
is the acceptance test for R2:

- It exits 0 for `COMMENTS` and `MOTION/PART-OK`, and only sees cases that left an
  `.ngc` in at least one directory.
- **`SAME` cannot prove timing-only.** `_norm` (compare.py:41–51) strips every N-number
  and drops *any* line containing `Generation time`. Codex showed on `b8b5381` that
  `N1 G1 …` vs `N2 G1 …`, and `G1 X1 ; Generation time` vs `G1 X2 ; Generation time`,
  both normalise equal (PR #70 review).
- On `SAME` it stops (compare.py:109–112) without looking at diagnostics, rapid
  checks or section results.
- `BOTH-REFUSE` (compare.py:99–103) also matches two **empty** dialog lists.

So for R2 every case is classified by these rules, applied to the raw files.

**Byte rule.** Compare the two `.ngc` files byte for byte. The one permitted
difference is the numeric value inside the writer's standalone summary line
`; Generation time: <n> ms` (`outputs/gcode_writer.py:187`): the same number of
such lines on both sides, at the same line index, each matching
`^; Generation time: [0-9]+\.[0-9] ms$`, with every other byte of the file identical,
line endings included. Anything else is a difference.

**Diagnostic rule.** Even when the bytes pass, compare `result.json` field by field:
`generated`, `status`, `dialogs`, `notes`, `rapids` (including any rapid-collision
errors), and the section results `areas` and `wkt`. Only `seconds` and `program`
(the input path) may differ. Section results are compared exactly; a tolerance is a
review item, not a pass.

| Class | Recognised by | R1 (source change) | R2 (platform change) |
|---|---|---|---|
| **Byte-identical** | Byte rule with no difference at all; diagnostic rule passes | Accept | Accept |
| **Timing-only** | Byte rule passes using its one permitted difference; diagnostic rule passes. Reported separately from byte-identical, with both raw hashes and the two values | Accept | Accept. Byte equality for that case stays **open** in the record, as `procedure.md` 7.14 requires, closed only by this explicit timing-only finding |
| **Expected refusal** | Both sides `generated: false`, **non-empty** dialog text, identical after the traceback is stripped, and equal to the refusal recorded for that case on Bookworm | Accept | Accept |
| **Other comment change** | A comment line other than the timing line differs; motion identical | Accept if the PR explains it | **Block** |
| **Diagnostic difference** | Bytes pass but any compared `result.json` field differs | Review | **Block** |
| **Refusal mismatch** | One side generates and one refuses; both refuse with different or empty text; or a refusal not in the expected set | Block until explained | **Block** |
| **Motion difference, part unchanged** | `MOTION/PART-OK` | Review the motion diff like a machinist; accept only if the PR predicts it | **Block.** Even a last-digit coordinate change means a library changed a number |
| **Material-result difference** | `PART-CHANGED` | Stop. Owner review | **Block and reject the platform** until the cause is found |
| **Missing case** | Fewer than 23 cases on either side, or an input or table hash differs | Block | Block |

"Block" means 7.14 is FAIL, the migration does not proceed past phase 7, and the
rollback criteria apply.

## 5. Acceptance for 7.14

All of:

1. 23 of 23 cases attempted on both sides, with matching input and table hashes.
2. For R2: every case is **Byte-identical**, **Timing-only** or **Expected refusal**
   under the rules above. Nothing else.
3. The expected-refusal set is positive evidence: for each such case the Bookworm
   record holds its non-empty refusal text, and Trixie reproduces it exactly.
4. Interpreter results compared as `procedure.md` 7.14 and 7.15 require (the
   `rs274`-derived sections above, plus the offline interpreter comparisons).
5. Raw hashes, the per-case class, and every timing-only value pair are in the
   evidence record.

## 6. Gaps in the tooling (for work package 3)

Found reading `compare.py` and `regen.py` on `main`, extended by the Codex review on
PR #70. The machine procedure above works around each by hand.

1. `compare.py` derives the case list from the `.ngc` files present, so a case
   missing on both sides is invisible. It needs the expected manifest and a count.
2. Its exit code passes `COMMENTS` and `MOTION/PART-OK`. A strict platform mode
   should fail on both.
3. `_norm` strips N-numbers and drops any line containing `Generation time`, so
   `SAME` can hide a motion change. A strict mode needs the byte rule in §4.
4. It skips diagnostics on `SAME` and never compares `dialogs`, `notes`, `rapids`
   or section results for programs that generate.
5. `BOTH-REFUSE` accepts two empty dialog lists. A strict mode needs the expected
   refusal text per case.
6. `result.json` carries `seconds` (wall time) and no provenance (commit, table
   hash, interpreter, packages).
7. `regen.py` answers every dialog with its default. Right for a refusal record,
   but a new confirmation dialog on one platform would be answered silently; item 4
   is what catches it.
