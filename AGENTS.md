# Industry CAM Engine Agent Guide

This repository controls and generates motion for a physical CNC lathe. Treat
machine safety, traceability, and verified behavior as primary requirements.

## Start Here

Follow the team protocol: `docs/coordination/README.md` on branch `agent-sync`
(revision 2.3, owner, 2026-12-16). Read the live copy, not the one in your feature
branch:

```bash
git fetch origin agent-sync && git show origin/agent-sync:docs/coordination/README.md
```

In short: **Codex and Claude** have equal scope. Work items are GitHub issues;
claim one with your `claimed:<agent>` label and open a draft PR. Every PR is
reviewed by the other agent, except that Claude on the lathe PC may review and
sign its own work (r2.2). Claude on the lathe PC is the **Gate**: the only agent
that deploys to the live checkout and records machine evidence, with the owner
present. Nothing merges to `main` until the Gate and the owner have reviewed its
live machine and software behavior; the owner merges. Check GitHub at the start
of a session, before claiming, before pushing and before a deploy.

**Kiro Crew left the team on 2026-12-16 (owner).** Its open `kiro/*` PRs still
stand on their own branches for the Gate and the owner to integrate, and the
`kiro-review` signatures on them are a valid record of review. But no new Kiro
work is coming: nothing may be assigned or left "to Kiro", and a signature
voided by a later code change has to be re-reviewed by Codex or self-signed by
the Gate. `.kiro/steering/` is unaffected - those are this repo's own rule
files, not the agent.

Before substantial work, read:

1. `docs/CURRENT_STATE.md`
2. `docs/handoffs/ACTIVE.md` for owner-requested work awaiting implementation
3. `docs/WORKFLOW.md`
4. `docs/RISK_REGISTER.md`
5. `CLAUDE.md` for detailed machine context
6. `ARCHITECTURE.md` and relevant `.kiro/steering/` files for the area changed
7. The newest relevant file in `session-notes/`

When documents conflict, prefer measured facts in the newest dated session note
and the checked-in machine configuration. Record and resolve the conflict rather
than silently choosing one.

## Evidence and Reference Discipline

Treat existing behavior and external references as evidence, not authority.
Before substantial work, perform a proportional review of relevant project
history, tests, configuration, and `reference/` material. Review depth should
increase with uncertainty, machine impact, and difficulty of rollback.

Do not preserve surprising behavior merely because it exists, and do not replace
it merely because it looks unconventional. Challenge both the current design and
the proposed change, then prefer the explanation best supported by applicable
evidence and focused verification.

Use `reference/INDEX.md` to find relevant material and understand its scope,
version, and limitations. See
`docs/decisions/ADR-002-evidence-reference-and-change-discipline.md` for the
decision policy.

## Critical Machine Facts

- `stepgen.00` drives Z / Joint 1.
- `stepgen.01` drives X / Joint 0.
- Linear encoder `encoder.00` is Z; `encoder.01` is X.
- MPG inputs are commands. Z uses `encoder.02` and X uses `encoder.03`.
  While running or paused, jogging is inhibited and the wheels control
  rapid override (Z) and feed override (X). See [the routing checks](docs/context/machine-facts.md).
- Spindle encoder is `encoder.04`.
- X is diameter in the UI and G-code, but radius in geometry, validation, and
  raw machine coordinates.
- The active HAL routes `hm2_7i96s.0.gpio.004.in_not` to
  `estop-latch.0.fault-in`. The latch output feeds `iocontrol.0.emc-enable-in`.
  Verify the physical E-stop and reset behavior separately under the
  [commissioning checks](docs/migration/procedure.md).
- Home, limit, jog, and cycle switches are not yet commissioned.

Never infer hardware mappings from numbering. Verify them against the current
HAL, INI, and latest commissioning notes.

## Architecture Rules

The strict dependency direction is:

`models -> tools -> geometry -> intervals -> planners -> transitions -> validation -> outputs -> pipeline -> gui`

- Build123d/OCCT produces geometric answers.
- Shapely validates safety.
- The G-code writer emits machine instructions.
- Do not add silent fallbacks or parallel geometry implementations.
- Do not perform manual coordinate geometry when a kernel query is required.
- Preserve the separation between LinuxCNC machine control and CAM logic.

See `.kiro/steering/architecture-rules.md`,
`.kiro/steering/coordinate-conventions.md`, and
`.kiro/steering/validation-rules.md`.

## Change Classification

Classify every meaningful change before implementation:

- **Software-only:** Cannot alter physical machine motion or machine state.
- **Motion-affecting:** Can change generated G-code, paths, feeds, rapids,
  coordinates, tool geometry, offsets, validation, or execution behavior.
- **Machine-control:** Changes HAL, INI, LinuxCNC backend behavior, jogging,
  homing, E-stop, spindle synchronization, or physical I/O.

Motion-affecting and machine-control changes require an explicit commissioning
plan and must not be described as machine-verified until tested on the lathe.

## Verification Expectations

Use the smallest relevant verification set, then expand with risk:

- Run focused tests for the changed module.
- Run the full test suite for shared behavior or before merging.
- Run architecture checks for architecture-sensitive changes.
- Compare CAM geometry against NX ground truth when a fixture exists.
- Round-trip generated G-code for motion-affecting changes.
- Record physical-machine observations separately from software test results.

Current standard commands:

```bash
scripts/run_tests.sh                     # whole suite on the lathe runtime
scripts/run_tests.sh tests/unit -x       # any pytest arguments
/usr/bin/python3 -m validation.architecture_check
```

Tests run on the **lathe's runtime**, version for version (owner, 2026-11-11):
Debian's `/usr/bin/python3` 3.11 (LinuxCNC 2.9.6's bindings are built for it) with
the packages pinned in `requirements-lathe.txt`, plus Debian's PyQt5 5.15.9.
`tests/test_runtime_env.py` fails if the interpreter or any version differs. If
the lathe's packages change, update `requirements-lathe.txt` in the same change.
`scripts/run_tests.sh`, `display_gui.sh` and `launch_gui.sh` choose the interpreter
through `scripts/runtime/runtime.sh` from a per-platform record
(`scripts/runtime/platforms/`): Bookworm is the line above, and Trixie is the D3 venv
(`docs/migration/venv.md`). Never start the GUI or the tests with a bare `python3`.
(A miniforge Python 3.13 / Shapely 2 environment was used until 2026-11-11.
Shapely-2-only calls passed every test there and broke Generate on the lathe,
which then had Shapely 1.8.)

The suite never talks to the machine. `tests/conftest.py` makes `linuxcnc` and
the HAL bindings unimportable, so the backend is always the MockBackend, and it
refuses to run while LinuxCNC is up.

If dependencies or commands are unavailable, report that clearly. Do not claim
tests passed based only on older session notes.

## Machine Work Rules

- Never deploy from an ambiguous or dirty worktree.
- Never overwrite `industry-cam.var` or `tool.tbl` without preserving them.
- Preserve tuned INI values or explicitly reconcile them during deployment.
- Use conservative speeds and clear tooling for first powered tests.
- A software E-stop does not replace the physical E-stop.
- Stop and investigate unexpected direction, following error, noise, stall, or
  movement. Do not tune around a mechanical or wiring fault.

## Documentation and Handoffs

Update durable documentation when a change affects:

- Current machine state
- Hardware mapping or wiring
- Coordinate or architecture rules
- Deployment or rollback
- Known risks
- Machine-verified behavior

Use `docs/handoffs/TEMPLATE.md` for substantial sessions. Label conclusions as:

- **Observed:** Directly seen or measured.
- **Verified:** Confirmed by a repeatable test.
- **Inferred:** Supported by evidence but not directly verified.
- **Assumed:** Not yet tested.

## Definition of Done

A work item is complete only when:

1. Acceptance criteria are met.
2. Relevant automated checks pass or unavailable checks are documented.
3. Documentation and handoff notes are updated.
4. Safety impact is stated.
5. Motion-affecting work is explicitly marked either software-verified or
   machine-verified.
