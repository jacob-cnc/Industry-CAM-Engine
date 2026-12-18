# Required platform verification

Two workflows, one per lathe platform, each a thin caller of
`.github/workflows/platform-verify.yml`:

| Workflow | Platform | Record |
|---|---|---|
| `verify-bookworm` | **Production lathe today.** Debian 12, `/usr/bin/python3` 3.11, lock in `~/.local` (`pip --user`), LinuxCNC 2.9.6 | `ci/platforms/bookworm.json` |
| `verify-trixie` | **Approved migration target.** Debian 13, `/usr/bin/python3` 3.13, D3 venv `~/.venvs/industry-cam` (`--system-site-packages`, `PYTHONNOUSERSITE=1`), LinuxCNC 2.9.10 | `ci/platforms/trixie.json` |

They run on every pull request, on pushes to `main`, `claude/**` and `codex/**`,
weekly on a schedule (apt versions are pinned, so a Debian point release turns
the run red rather than slipping in), and by hand.

**A green run means every check below passed on that platform's packages in a
container.** No step has `continue-on-error`; steps after a failure still run so
the summary shows everything that is wrong, but the job stays red. Green is
*software-verified*, never realtime, HAL, motion or machine verification.

`verify-trixie` is red on any tree that lacks the four geometry compatibility
fixes (#58, #60, #62, #63): build123d 0.11 breaks 54 tests without them. That is
the correct answer for `main` today, not noise.

## What each check fails on

| Step | Script | Fails on |
|---|---|---|
| Provision | `ci/verify/provision.sh` | apt or LinuxCNC install failure (bounded retries for linuxcnc.org, then red), wrong Debian release, LinuxCNC key not matching the full fingerprint, `pip install` failure |
| Environment | `ci/verify/check_env.py` | wrong Python version, interpreter or prefix; a conda/Miniforge/pyenv path anywhere; user site visible (Trixie) or absent (Bookworm); `PYTHONPATH`/`PYTHONHOME` set; lock not exact pins, wrong pin count, **installed set ≠ lock in either direction**; `pip check`; any locked distribution installed outside the venv/user site; a Debian binding (`linuxcnc`, `hal`, `_hal`, PyQt5) that fails to import or loads from anywhere but `/usr/lib/python3/dist-packages`; a locked module loading from anywhere but the lock's site dir; PyQt5 or pinned apt versions differing; `rs274` missing or not from `linuxcnc-uspace` |
| Test suite | `ci/verify/run_suite.sh` | any pytest failure or crash (Bookworm runs the production `scripts/run_tests.sh`) |
| Suite gate | `ci/verify/check_junit.py` | missing, empty or truncated report; no test passed; fewer than `suite.min_collected` tests; a `suite.required_modules` module (rs274, architecture, verifier, xvernier) without a passing test; any failure or collection error; **any skip or xfail not in the record's `expected_skips`**; an allowlisted skip that no longer skips (remove it) |
| Required subsets | `run_suite.sh` + `check_junit.py --subset` | each `required_subsets` entry runs as its own pytest process with an exact test count, so a native crash elsewhere cannot take its verdict; entries marked `isolated` also run in a separate minimal job (Debian python3-pytest, no LinuxCNC archive) |
| Architecture | `ci/verify/check_architecture.py` | any architecture **error** whose identity (category, file, message; line ignored) is not in `ci/architecture-findings.json`, or a baseline error that has gone. A matching count is not enough. Warnings are diffed, never fatal |
| Regression inventory | `ci/verify/check_regression.py plan` | a corpus fixture missing on disk, corpus and `ci/regression/manifest.json` disagreeing, the number of machine-only Desktop entries changing, a recorded output missing |
| Regression compare | `ci/verify/check_regression.py compare` | an incomplete run (missing `.ngc` - refusals write an empty one - or `result.json`, non-boolean `generated`, bytes disagreeing with it); a manifest without well-formed sha256s; any byte of generated G-code differing from `ci/regression/expected/NAME.ngc` except the single generation-time comment (strict full-line mask, same line); any `result.json` field differing or present on one side only (only `seconds` and `program` ignored; tracebacks stripped only in an expected refusal's dialogs); timing-only cases reported apart from byte-identical; an expected refusal generating or no longer naming its reason; a program refusing; `regen.py` crashing |

`tests/ci/test_verifiers.py` builds each broken input synthetically and asserts
the checker reports it, so a checker that passes everything fails the suite.

## Limits, stated plainly

- The regression check uses the **repository** `tool.tbl`. The lathe's live table
  differs (live T4 is VNMG R.032, the repo's CNMG R.016, plus extra tools). A pass
  here says nothing about the live table.
- Nine corpus programs live on the lathe Desktop and cannot run in CI. They are
  counted (`machine_only_count`), never silently dropped, and must be compared on
  the lathe (`docs/migration/` phase 7.14).
- Byte-equal G-code on two platforms is not a machine test and not a safety
  approval.
- `tests/test_runtime_env.py` is Bookworm-pinned on `main`; Trixie ignores it
  (printed, via `pytest_ignore`) and relies on `check_env.py` until the production
  runner selects platforms explicitly.

## When a check goes red on purpose

- **G-code changed deliberately.** Download the run's `verify-bookworm-reports`
  artifact, then `python3 ci/verify/check_regression.py bless --out reports/regen`
  and commit `ci/regression/expected/` in the same change, so the reviewer reads
  the G-code diff. Record from Bookworm; Trixie must then match the same bytes.
  A Trixie-only difference is a platform difference: investigate, do not bless.
- **Architecture error fixed or (never casually) added.** `python3 ci/verify/check_architecture.py --write`
  and review the diff; keep `validation/architecture_baseline.json` (the count
  ratchet) consistent.
- **A skip is legitimate.** Add `classname::name` with the reason to the
  platform record's `expected_skips`.
- **Lock changed.** Update the lockfile, `lock_pin_count`, and for Trixie the
  migration evidence in `docs/migration/venv.md`.

## Probes are not verifiers

`trixie-twin` (#56, #64) and the D3 venv probe (`claude/debian13-codex-venv`)
are exploratory: they allow failures and report. They stay on their own branches
and are never required checks. A new probe goes in a workflow named `probe-*`,
triggered by `workflow_dispatch` or its own branch, never by `pull_request`.
