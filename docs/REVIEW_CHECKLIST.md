# Review checklist (team protocol r2)

Every PR is reviewed by an agent other than its author before it goes to the
Gate or to the owner. Exception (protocol r2.2): Claude on the lathe PC (the
Gate) may review its own work and sign `Reviewed: claude @ <commit>`. This is the list the reviewer works through. It is
written for this repository: a CAM engine and GUI that drive a real lathe.

Scale the depth to the change class. A docs PR needs sections 1 and 9. A
planner change needs all of 1-7 and 9. A HAL change needs 1, 6, 7 and 9.

## How to report

Post one comment on the PR. List findings first, most serious first:

```
[BLOCKER] planners/finish_planner.py:212 - <what is wrong>, <evidence>, <what would fix it>
[SHOULD]  ...
[NOTE]    ...
```

- **BLOCKER:** unsafe motion, a check that can pass when it should fail, a wrong
  change class, lost machine state, or a test that does not test the claim.
- **SHOULD:** a real defect or gap that is not a safety problem.
- **NOTE:** style, naming, a question.

Give evidence for each finding: the line, the input that breaks it, the test
output, the rs274 canon line. Do not report a guess as a finding; ask it as a
question.

When there are no blockers left, end the comment with the line the protocol
reads, with the head commit's full 40-character SHA, and the reviewer's model
on the next line:

```
Reviewed: kiro-review @ bfb6b23bded31e7565bf91ee71b47547c3e62c55
Model: gpt-5.6-sol
```

The reviewer name is one of `kiro`, `kiro-review`, `codex`, `claude`. The
`Reviewed:` line must start a top-level paragraph as GitHub renders it: a blank
line before it, and not inside a code block, an HTML block or comment, a
`<details>` or other open HTML tag, a `>` quote or a list item. Anything else
counts as quoting a signature, not signing. The script fails closed: when it
cannot tell (for example a tab anywhere above the line), it does not count it.

Keep the signing comment free of `<` above the signature. The only `<` allowed
above it is inside an inline code span that opens and closes on the same line,
such as `` `jacob-cnc <jacob-cnc@users.noreply.github.com>` ``. Any other `<`
(raw HTML, `<details>`, an HTML comment, an autolink, `\<`, or a `<` in a span
that does not close on its line or follows an unclosed backtick run) means the
script does not count the signature. Put the `Reviewed:` line in its own
paragraph at the end of the comment. If a signature is not counted, post a new
plain one; do not edit around the rule.
`scripts/gate_packet.py` also accepts the older forms still on signed PRs:
`Reviewed: kiro-review (gpt-5.6-sol) @ <sha>`,
`Reviewed: kiro-review, gpt-5.6-sol @ <sha>`,
`Reviewed: kiro-review @ <sha> (gpt-5.6-sol)`, and a short SHA of at least 7
characters. The SHA must be the PR's head commit (a short SHA must be its
prefix); anything else is a stale review.

`kiro-review` is an independent Kiro reviewer (protocol r2.1): fresh context,
a different model family from the builder. It may sign a Kiro-authored PR;
the Kiro builder itself may not.

Then label the PR `needs-gate` (motion-affecting or machine-control) or
`ready-to-merge` (software-only). A new push to the PR makes the review stale;
review the new commits and post a new `Reviewed:` line.

## 1. Scope and change class

- [ ] The PR does what its issue asks, and nothing unrelated rides along.
- [ ] The class is right by the files touched, not by the label: anything in
      `planners/`, `transitions/`, `validation/`, `outputs/`, `geometry/`,
      `tools/`, tool geometry or offsets is at least **motion-affecting**;
      HAL, INI, `hal/live_backend.py`, jogging, homing, E-stop, spindle sync
      or I/O is **machine-control** (`AGENTS.md`, Change Classification).
- [ ] The base is the integration branch, and the branch is current with it.

## 2. Emitted motion (motion-affecting)

Read the G-code, not only the Python.

- [ ] Preamble and modal state: `G7` (diameter) before any motion, `G18`,
      `G40 G49 G80`, units. Every entry point that can start a program (thread,
      groove, tool change, Run From) leaves the same modal state.
- [ ] X is diameter in G-code and the GUI, radius in geometry, validation and
      raw machine coordinates. Check each conversion the change touches.
- [ ] Rapids never enter material. The whole-program rapid check covers the
      change (all blocks, all tools, material carried across blocks).
- [ ] Approaches, retracts and links between passes are planned moves that the
      validator sees. No direct feed return; no output motion invented in the
      writer.
- [ ] Arc direction and I/K or R are right in G18 (the arc dialect LinuxCNC
      2.9 actually runs).
- [ ] Cutter compensation: entry and exit moves are long enough, on the right
      side (G41 inside, G42 outside on this lathe), and switched off before tool
      changes and park.
- [ ] Tool changes follow the tool actually loaded, park clear of the part, and
      apply `G43`.
- [ ] Every generated program the change affects ran through `rs274` (the CI
      suite does this for its fixtures). Motion that changed compared with the
      previous output is listed and explained.

## 3. Checks fail closed

- [ ] No silent fallback: no bare `except`, `except Exception: return []`,
      `pass`, or a default value that turns an error into SUCCESS.
- [ ] Validation is not weakened: no relaxed tolerance, no skipped check, no
      waiver without a stated geometric reason and a test that shows the
      waived case is safe.
- [ ] An operator-facing failure says the likely cause and fix in plain words,
      and keeps the raw error chained (`raise ... from e`) for the log.
- [ ] A settings error is reported as a settings error before planning, not
      patched around by changing geometry.

## 4. Architecture

- [ ] Dependency direction holds:
      `models -> tools -> geometry -> intervals -> planners -> transitions -> validation -> outputs -> pipeline -> gui`.
- [ ] Geometry answers come from the kernel (build123d/OCCT); Shapely only
      validates. No hand-rolled distance or intersection math where a kernel
      query exists. No second implementation of something that already exists.
- [ ] The architecture check in CI is no worse than its baseline.

## 5. Tests

- [ ] A test fails without the change and passes with it (say how you checked).
- [ ] Prefer invariants that must hold for any valid output (no gouge, closed
      chain, monotonic retract, every move inside travel) over one fixture's
      hard-coded numbers. One example is not ground truth.
- [ ] Geometry against NX ground truth when a reference model exists.
- [ ] The suite never talks to a machine: no new import of `linuxcnc` or `hal`
      outside the backend, no real `halcmd`.
- [ ] `lathe-twin` CI is green on the head commit.

## 6. Machine control (HAL, INI, backend)

- [ ] Pin and parameter names checked against LinuxCNC 2.9.6 and the Mesa
      7i96S/7i85S documentation, not inferred from numbering (`AGENTS.md`,
      Critical Machine Facts).
- [ ] Tuned INI values are preserved or reconciled on purpose.
- [ ] Nothing polls on the lathe PC: no loops, watchers or background
      `halcmd` in code or in the test steps.
- [ ] The PR has a Gate checklist: steps, expected result, abort condition,
      rollback. First runs are slow and in the air.

## 7. Machine state and files

- [ ] `tool.tbl`, `industry-cam.var` and offsets are untouched, or backed up
      and written atomically, with units stated.
- [ ] Saved programs and settings stay readable; a migration is explicit and
      tested.

## 8. GUI and runtime

- [ ] Nothing slow runs on the GUI thread (kernel calls, Shapely sweeps,
      waiting on LinuxCNC); long work has a worker and a cancel path.
- [ ] Commands to LinuxCNC check the mode and state first and report a refusal
      to the operator.
- [ ] Layouts fit the lathe's 1920x1080 display at 96 DPI.

## 9. Documentation and claims

- [ ] `docs/CURRENT_STATE.md`, `docs/RISK_REGISTER.md` and a session note are
      updated when the change affects them.
- [ ] The PR says "software-verified" or "machine-verified" correctly. Nothing
      is machine-verified before the Gate has run it.
- [ ] Observed, Verified, Inferred and Assumed claims are labelled
      (`AGENTS.md`, Documentation and Handoffs).
