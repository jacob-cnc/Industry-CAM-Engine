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

`compare.py` prints one verdict per program. Its exit status is **not** the
acceptance test for R2: it exits 0 for `COMMENTS` and `MOTION/PART-OK`, and it only
sees cases that left an `.ngc` in at least one directory. Classify every case by
hand against this table.

| Class | How it is recognised | R1 (source change) | R2 (platform change) |
|---|---|---|---|
| **Timing only** | Raw bytes differ; after removing the line containing `Generation time` (and N-numbers) the text is identical. `compare.py` says `SAME` | Accept | Accept, and record the raw hashes and the one differing line |
| **Other comment change** | `compare.py` says `COMMENTS`; every motion line identical | Accept if the PR explains it | **Block until explained.** A platform must not change text the engine writes. A library version string, if one is ever added, is the only acceptable kind, and it is named |
| **Matching refusal** | `BOTH-REFUSE`, same dialog text (traceback stripped) | Accept | Accept, and confirm it is one of the expected refusals |
| **Refusal mismatch** | One side generates and one refuses, or both refuse with different text (`MISSING/FAILED`) | Block until explained | **Block** |
| **Warning difference** | Both generate but the `dialogs` or `notes` lists in `result.json` differ. `compare.py` does **not** check this | Review | **Block until explained.** Compare the lists directly |
| **Motion difference, part unchanged** | `MOTION/PART-OK`: a motion line differs, the finished part is within tolerance, no new gouge or left material | Review the motion diff like a machinist; accept only if the PR predicts it | **Block.** Same source on two platforms must give the same moves. Even a last-digit change in a coordinate means a library changed a number |
| **Material-result difference** | `PART-CHANGED`: finished part, gouge or left material changed | Stop. Owner review | **Block and reject the platform** until the cause is found |
| **Missing case** | Fewer than 23 cases in either directory, or an input whose hash differs | Block | Block |

"Block" means 7.14 is FAIL, the migration does not proceed past phase 7, and the
rollback criteria apply.

## 5. Acceptance for 7.14

All of:

1. 23 of 23 cases attempted on both sides, with matching input and table hashes.
2. For R2: every case is **Timing only** or **Matching refusal**. Nothing else.
3. The refusal set equals the expected set recorded on Bookworm, case by case.
4. Raw hashes, the per-case class and the R2 table are in the evidence record.

## 6. Gaps in the tooling (for work package 3)

Found reading `compare.py` and `regen.py` on `main`. Recorded here so the dual-
platform CI can close them; the machine procedure above works around each by hand.

1. `compare.py` derives the case list from the `.ngc` files present, so a case
   missing on both sides is invisible. It needs the expected manifest and a count.
2. Its exit code passes `COMMENTS` and `MOTION/PART-OK`. A `--platform` (strict)
   mode should fail on both.
3. It does not compare `dialogs` or `notes` for programs that generate.
4. `result.json` carries `seconds` (wall time) and no provenance (commit, table
   hash, interpreter, packages).
5. `regen.py` answers every dialog with its default. That is right for a refusal
   record, but a new confirmation dialog on one platform would be answered silently;
   item 3 is what catches it.
