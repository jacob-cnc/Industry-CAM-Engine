#!/bin/bash
# Create the Industry CAM venv (owner decision D3) from the offline kit's
# wheelhouse, with no network.
#
#   scripts/migration/offline-kit/install-venv-offline.sh --kit DIR [--venv PATH]
#
# Run as the operator (jacob), NOT root, after install-offline.sh --apply has
# passed, from the approved checkout. Default venv: ~/.venvs/industry-cam.
#
# Same environment as docs/migration/procedure.md phase 6.2, with the network
# replaced by the kit: Debian /usr/bin/python3, --system-site-packages,
# PYTHONNOUSERSITE=1, no inherited PYTHONPATH/PYTHONHOME, and pip limited to
# --no-index --require-hashes --only-binary against the kit's hashed lock.
#
# Refuses to touch an existing venv. On failure the half-built directory is
# renamed to <venv>.failed-<UTC time> (kept as evidence; venvs cannot be
# moved and used, so it is never renamed back) and the script exits 1.
#
# This is the kit's minimal path. The production build/rebuild tool and the
# launch-path checks belong to work package 2; it can install from the same
# wheelhouse with the same pip arguments. The full D3 acceptance run is in
# docs/migration/venv.md.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kit="" venv="$HOME/.venvs/industry-cam"
while [ $# -gt 0 ]; do
    case "$1" in
        --kit) kit=${2:?}; shift 2 ;;
        --venv) venv=${2:?}; shift 2 ;;
        -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$kit" ] || { echo "usage: $0 --kit DIR [--venv PATH]" >&2; exit 2; }
[ "$(id -u)" != 0 ] || { echo "install-venv-offline: run as the operator, not root" >&2; exit 1; }
kit=$(cd "$kit" && pwd)
lock="$kit/python/requirements-lathe-trixie.hashes.txt"
[ -f "$lock" ] || { echo "install-venv-offline: $lock missing" >&2; exit 1; }
if [ -e "$venv" ] || [ -L "$venv" ]; then
    echo "install-venv-offline: $venv already exists; review it, keep the qualified one, choose another path" >&2
    exit 1
fi

# The kit lock must be the checkout's lock: a kit built from other inputs is refused.
cmp -s "$kit/python/requirements-lathe-trixie.txt" "$here/../../../requirements-lathe-trixie.txt" || {
    echo "install-venv-offline: kit lock differs from this checkout's requirements-lathe-trixie.txt" >&2; exit 1; }

unset PYTHONHOME PYTHONPATH VIRTUAL_ENV PIP_INDEX_URL PIP_EXTRA_INDEX_URL PIP_FIND_LINKS PIP_REQUIRE_VIRTUALENV PIP_CONFIG_FILE
export PYTHONNOUSERSITE=1 PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1

failed() {
    local dest
    dest="$venv.failed-$(date -u +%Y%m%dT%H%M%SZ)"
    [ -e "$venv" ] && mv -- "$venv" "$dest" && echo "install-venv-offline: partial venv kept at $dest" >&2
    echo "install-venv-offline: FAIL: $*" >&2
    exit 1
}
trap 'failed "command failed at line $LINENO"' ERR

mkdir -p "$(dirname "$venv")"
/usr/bin/python3 -m venv --system-site-packages "$venv"
"$venv/bin/python" -s -m pip install --no-index --find-links "$kit/python/wheels" \
    --require-hashes --only-binary=:all: --no-cache-dir -r "$lock"
"$venv/bin/python" -s -m pip check

"$venv/bin/python" -I - "$venv" "$kit/python/requirements-lathe-trixie.txt" <<'PY'
import importlib, re, site, subprocess, sys
from importlib import metadata
from pathlib import Path

root, lock = Path(sys.argv[1]), Path(sys.argv[2])

def pins(text):
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, version = line.split("==")
            out[re.sub(r"[-_.]+", "-", name.lower())] = version
    return out

if sys.version_info[:2] != (3, 13) or Path(sys.prefix) != root or sys.prefix == sys.base_prefix:
    sys.exit(f"unexpected interpreter {sys.version} {sys.prefix}")
if site.ENABLE_USER_SITE:
    sys.exit("user site enabled")
expected = pins(lock.read_text())
actual = pins(subprocess.check_output([sys.executable, "-I", "-m", "pip", "freeze", "--local"], text=True))
if actual != expected:
    sys.exit(f"freeze differs from the lock: {sorted(actual.items() ^ expected.items())}")
for name, version in expected.items():
    dist = metadata.distribution(name)
    if dist.version != version or not Path(dist.locate_file("")).resolve().is_relative_to(root):
        sys.exit(f"wrong version or origin for {name}")
apt = Path("/usr/lib/python3/dist-packages")
for base, mods in [(apt, ("linuxcnc", "hal", "_hal", "PyQt5.QtCore")),
                   (root, ("numpy", "build123d", "OCP", "shapely", "scipy", "pyqtgraph", "matplotlib", "ezdxf"))]:
    for name in mods:
        path = Path(importlib.import_module(name).__file__).resolve()
        print(f"{name:14} {path}")
        if not path.is_relative_to(base):
            sys.exit(f"unexpected origin for {name}: {path}")
print(f"{len(expected)} pins installed from the kit; Debian bindings from {apt}")
PY
trap - ERR
echo "install-venv-offline: PASS: $venv"
