# Industry CAM Python environment · D3

**Owner decision, 17 December 2026.** Build a dedicated venv from Debian's /usr/bin/python3 on Trixie. Use --system-site-packages for the Debian LinuxCNC 2.9.10 bindings and PyQt5. Disable the user site during installation, testing and launch. Install the [62 pins](../../requirements-lathe-trixie.txt) inside this environment (61 until 18 December, when `packaging` was added; see below). Keep Bookworm unchanged until its machine work is complete.

## CI evidence

[Run 50207013478, attempt 2](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50207013478/attempts/2) tested [87f36d6](https://github.com/jacob-cnc/Industry-CAM-Engine/commit/87f36d6) on Debian 13 with the four fixes through #63. Attempt 1 timed out fetching LinuxCNC before Python setup. The second attempt used the same 61 pins in the user-site control and the fresh venv.

| Check | Observed |
|---|---|
| Python 3.13.5 and dependencies | 61 local versions matched, no extra pins, no broken requirements. The user site was absent. |
| Debian modules | linuxcnc, hal, _hal and PyQt5.QtCore resolved under /usr/lib/python3/dist-packages. |
| Venv modules | NumPy, build123d, OCP, Shapely, SciPy and pyqtgraph resolved inside the venv. |
| Engine and GUI | 1,502 passed, 0 failed, 13 skipped. |
| Environment | 67 passed separately, including the 61 pins. |
| Layout | 36 passed on the separate layout rerun. These tests also appear in the suite. |
| Architecture | 15 findings, same count as the existing baseline. Review the findings on D2. |

**Program comparison.** The first raw comparison failed even though the workflow showed success. The repository comparator reported ten normalized matches and four matching refusals. All ten generated files differed at the byte level. The comparator removes timing comments and line numbers, so its verdict alone cannot establish raw equality.

[Follow-up run 50209043620](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50209043620) on [2049d5e](https://github.com/jacob-cnc/Industry-CAM-Engine/commit/2049d5e) repeated the counts above. The stricter check compared raw bytes line by line, including N numbers. Exactly one numeric generation-time comment changed in each of the ten outputs. All other bytes matched. Four expected refusals were checked explicitly. **The venv passed the software comparison. Raw files were not byte-identical.** Preserve the raw evidence and settle treatment of timing comments with the owner before closing phase 7.14.

The probe also logged rapid-intersection diagnostics on some jobs in both environments. Preserve and review these separately before any machine use. Agreement across environments does not establish that a program is safe to cut.

The four original programs were Hemisphere Test, Quarter-20 Cap Screw Op1, Test Cut and Test Program Tab. Both environments refused the outside profile with the repository's T1 boring tool. Their T4-derived counterparts generated. Do not change the tool table or suppress validation to force a pass. The remaining nine programs exist on the lathe Desktop. Treat this as a comparison of runtime behavior with the repository tool table. It provides no live-table, clearance, realtime or motion approval.

The existing trixie-twin workflow installs a user-site control first. Its candidate freeze and default architecture step describe that control. The separate [probe script](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/2049d5e/scripts/ci_venv_probe.sh) creates the venv, checks origins, runs its own architecture check and compares generated programs. The [test runner](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/2049d5e/scripts/run_tests.sh) invokes pytest with that venv for the suite, layouts and [Trixie environment tests](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/2049d5e/tests/test_runtime_env.py). Read the logs and JUnit results because this exploratory workflow allows failures. Never install its CI bootstrap on the controller.

## Production runtime (work package 2)

Every entry point selects its interpreter the same way, through `scripts/runtime/runtime.sh`, and none of them uses `python3` from `PATH` (on the lathe's interactive shell that is Miniforge, [machine-facts 8](../context/machine-facts.md)).

| Entry point | Mode | What it starts |
|---|---|---|
| `display_gui.sh` (LinuxCNC `DISPLAY`) | `display` | the GUI, after proving `linuxcnc`, `_hal` and `hal.py` import from Debian |
| `launch_gui.sh`, offline branch only | `offline` | the GUI on the mock backend |
| `scripts/run_tests.sh` | `tests` | pytest; the running-controller refusal (exit 3) is unchanged |
| `scripts/runtime/verify.sh` | `full` (default) | nothing; the evidence report, importing every CAM package |
| `scripts/runtime/build-venv.sh` | `full` | builds the venv, then the same report |

**Platform selection.** The record is `scripts/runtime/platforms/<codename>.conf`, chosen by `VERSION_CODENAME` in `/etc/os-release`. `INDUSTRY_CAM_PLATFORM=bookworm|trixie` may name it explicitly, which CI does, and must then agree with the OS. An unknown OS starts nothing. The records carry the interpreter, the lock and its pin count, the PyQt5 and font versions, and whether checks are strict. `tests/test_runtime_env.py` asserts the same record, so there is one copy of each expectation.

| | Bookworm (production until cutover) | Trixie (D3) |
|---|---|---|
| Interpreter | `/usr/bin/python3` 3.11, no venv | `~/.venvs/industry-cam/bin/python -s`, `PYTHONNOUSERSITE=1` |
| Packages | `~/.local` user site, `requirements-lathe.txt` (45) | inside the venv, `requirements-lathe-trixie.txt` (62), nothing extra |
| Checks | fatal: interpreter, Debian PyQt5, and under LinuxCNC the bindings. Lock drift and origins are WARN lines | every check fatal |

Bookworm keeps its runtime exactly; the only change there is that the interpreter is named instead of found on `PATH`, and that a GUI whose LinuxCNC bindings do not import no longer starts on simulated data (`hal/factory.py` falls back to the mock backend silently). Bookworm checks stay non-fatal for lock drift so the launcher is never stricter than what the queued gate packets were qualified on. When Bookworm is retired, delete its record.

**Environment scrub.** Before the interpreter runs, the selector unsets `PYTHONHOME`, `PYTHONSTARTUP`, `PYTHONUSERBASE`, `VIRTUAL_ENV`, the Conda variables and `LD_LIBRARY_PATH`, removes Conda and venv directories from `PATH`, and rebuilds `PYTHONPATH` as the checkout root. Under LinuxCNC only, it keeps inherited `/usr/lib/...` entries: the `linuxcnc` script prepends `$LINUXCNC_HOME/lib/python`. Every dropped entry is logged.

**Preflight** (`scripts/runtime/preflight.py`, standard library only) runs on the selected interpreter in the environment the application will get, and prints one line per finding: `industry-cam-preflight: FAIL <check-id>: <message>`. It checks the interpreter version and base, the venv (`pyvenv.cfg` system-site and home, the build marker, the lock digest it was built from, no `BUILD-FAILED`), the user site, every `sys.path` entry, every lock pin's version and origin, no package in the venv outside the lock, no package in `/usr/local/lib/python3*/dist-packages`, and where PyQt5, `linuxcnc`, `_hal` and the CAM packages resolve. A failure starts nothing: the reason goes to stderr, `/tmp/lcnc_gui.log` and a dialog shown by Debian's own Python, and the exit status is 5 (4 for no platform). Under LinuxCNC that exit makes LinuxCNC shut down.

**Build.** `scripts/runtime/build-venv.sh` is the only supported way to make the venv. It refuses on Bookworm, refuses to build over an existing path, installs with `--ignore-installed --no-deps` (see below), runs `pip check`, writes `pip-freeze.txt`, the marker (`industry-cam-runtime.json`: lock digest, source commit, Python, wheelhouse) and `preflight-full.json` into the venv. `--wheelhouse DIR` installs with `--no-index` from the offline kit. `--hashes FILE` (the kit's `python/requirements-lathe-trixie.hashes.txt`) installs with `--require-hashes`. The builder first proves that the file names exactly the lock's pins and versions with a sha256 on each, and the marker records the file's digest.

**Finding, first rehearsal (18 December).** Without `--ignore-installed`, pip skips any pin that a system-site package already satisfies at the same version. That package then imports from outside the venv, owned by apt or a root pip install. The rehearsal caught three (`pygments`, `requests`, `typing-extensions`) through `lock.origin.*`. A `pip freeze --local` comparison does not see it, because freeze lists only the venv. Codex's probe checked every origin and passed, so its CI image held no same-version copy; the lathe, with a desktop's worth of apt Python packages, is not guaranteed to be the same, and the rehearsal host was not.

**Finding, offline-kit build (18 December, WP5).** The 61-pin lock is not closed. `matplotlib` (and `pytest`) require `packaging`, which is not in the lock. pip reports it "already satisfied" from Debian's `python3-packaging` in `/usr/lib/python3/dist-packages`, which arrives with `python3-pip`. `pip check` and `freeze --local` both pass. The preflight now checks the closure (`lock.closure.*`). The 2049d5e CI evidence carried the same gap. **Resolved by the owner on 18 December:** `packaging==25.0` (Debian's own version, recommended by Codex) is pin 62. The CI evidence above is a 61-pin result.

### Rebuild and rollback

A venv is never moved. Build each one where it will live:

~~~bash
scripts/runtime/build-venv.sh --activate
# -> ~/.venvs/industry-cam-<lock sha12>-<UTC stamp>, and ~/.venvs/industry-cam -> it
~~~

`--activate` switches the `~/.venvs/industry-cam` symlink atomically and never replaces a real directory, so the phase 6.2 build (a real directory) is changed only by deliberate hand. Roll back by checking out the previous qualified commit and pointing the link at its venv. The marker's lock digest pairs code and venv: if they disagree, nothing starts (`venv.lock-digest`).

### Evidence

`scripts/runtime/verify.sh --json FILE` replaces the earlier hand-run check. Keep the JSON with the migration evidence. System packages can still change independently, so record the apt versions as well:

~~~bash
dpkg-query -W linuxcnc-uspace python3-pyqt5 fonts-jetbrains-mono fonts-inter fonts-dejavu-core
~~~

## Still required before D2

- Require the complete 23-program comparison with the captured live table and all nine Desktop inputs. Preserve the original disk image for OS rollback. A Python environment change cannot roll back LinuxCNC, the kernel or machine state.
- Do not invoke `launch_gui.sh` to test offline behaviour while it can reach the machine: it starts LinuxCNC when the Mesa card answers. Its offline branch is covered by the shared selector's tests and by `verify.sh --mode offline`.
- The INI's `[FILTER] py = python3` still runs `python3` from `PATH` for `.py` programs. It is not changed here because it is INI, a machine-control change; it needs its own decision.
