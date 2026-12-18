# Industry CAM Python environment · D3

**Owner decision, 17 December 2026.** Build a dedicated venv from Debian's /usr/bin/python3 on Trixie. Use --system-site-packages for the Debian LinuxCNC 2.9.10 bindings and PyQt5. Disable the user site during installation, testing and launch. Install the [61 pins](../../requirements-lathe-trixie.txt) inside this environment. Keep Bookworm unchanged until its machine work is complete.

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

## Verify the approved build before deployment

Use [phase 6](procedure.md) from the approved checkout. Save the lock digest, Python version, local freeze, package check, apt versions and module paths with the migration evidence. Run the following from the checkout. Isolated mode keeps the repository's own hal package out of this specific Debian binding check.

~~~bash
(
    set -eu
    export PYTHONNOUSERSITE=1
    V="$HOME/.venvs/industry-cam"
    sha256sum requirements-lathe-trixie.txt
    dpkg-query -W linuxcnc-uspace python3-pyqt5 fonts-jetbrains-mono fonts-inter fonts-dejavu-core
    "$V/bin/python" -I -m pip check
    "$V/bin/python" -I - <<'PY'
import importlib
from importlib import metadata
from pathlib import Path
import re, site, subprocess, sys

def pins(text):
    result = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name, version = line.split("==")
        key = re.sub(r"[-_.]+", "-", name.lower())
        if key in result:
            raise SystemExit(f"duplicate pin {name}")
        result[key] = version
    return result

root = Path.home() / ".venvs/industry-cam"
print(sys.version, sys.executable, sys.path)
if sys.version_info[:2] != (3, 13) or Path(sys.prefix) != root or sys.prefix == sys.base_prefix:
    raise SystemExit("unexpected interpreter")
if site.ENABLE_USER_SITE or site.getusersitepackages() in sys.path:
    raise SystemExit("user site visible")
expected = pins(Path("requirements-lathe-trixie.txt").read_text())
actual = pins(subprocess.check_output(
    [sys.executable, "-I", "-m", "pip", "freeze", "--local"], text=True))
if len(expected) != 61 or actual != expected:
    raise SystemExit(f"lock drift {actual.items() ^ expected.items()}")
for name, version in expected.items():
    dist = metadata.distribution(name)
    if dist.version != version or not Path(dist.locate_file("")).resolve().is_relative_to(root):
        raise SystemExit(f"wrong version or origin for {name}")
apt = Path("/usr/lib/python3/dist-packages")
for base, modules in [(apt, ("linuxcnc", "hal", "_hal", "PyQt5.QtCore")),
                      (root, ("numpy", "build123d", "OCP", "shapely", "scipy", "pyqtgraph"))]:
    for name in modules:
        path = Path(importlib.import_module(name).__file__).resolve()
        print(name, path)
        if not path.is_relative_to(base):
            raise SystemExit(f"unexpected origin for {name}")
PY
)
~~~

Require a zero exit status. Check the apt versions against the [platform record](versions.md). System packages remain visible and can change independently. A matching freeze alone cannot confirm the modules loaded by a launcher.

## Launch and rollback conditions

Before selecting D2, review the following together in the deployment build. The guide PR leaves the current production scripts unchanged.

- Both display_gui.sh and the offline branch of launch_gui.sh must execute the absolute venv interpreter with -s and PYTHONNOUSERSITE=1. Remove inherited Python path overrides, retaining only reviewed application paths. Keep the LinuxCNC executable and its Debian dependencies under system management.
- scripts/run_tests.sh must use the same interpreter and retain its running-controller refusal. Verify tests/test_runtime_env.py against the Trixie lock, Python 3.13, Debian Qt and fonts, mock backend and logical DPI. Check module paths in the actual launch context as well as in isolated mode. Do not invoke the smart launcher to test offline behavior while it can reach the machine.
- A missing environment or failed preflight must prevent launch. Never switch silently to system Python or the user site. Rehearse a rebuild in a fresh directory and keep the previous qualified code and venv paired. Recreate environments at their intended paths instead of moving them.
- Require the complete 23-program comparison with the captured live table and all nine Desktop inputs. Preserve the original disk image for OS rollback. A Python environment change cannot roll back LinuxCNC, the kernel or machine state.
