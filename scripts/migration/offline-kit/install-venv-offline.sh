#!/bin/bash
# KIT SELF-TEST ONLY: build a throwaway venv from the offline kit's wheelhouse
# and check that every pin installs and loads from it, with no network.
#
#   scripts/migration/offline-kit/install-venv-offline.sh --kit DIR --venv /tmp/some-new-dir
#
# This is NOT procedure.md phase 6.2. The production venv is built by work
# package 2's reviewed builder from the same kit, which also writes the
# industry-cam-runtime.json marker the launchers require and runs the launcher
# preflight:
#
#   scripts/runtime/build-venv.sh --target "$HOME/.venvs/industry-cam" \
#       --wheelhouse <kit>/python/wheels --hashes <kit>/python/requirements-lathe-trixie.hashes.txt
#   scripts/runtime/verify.sh --json <evidence file>
#
# --venv is required and must not be the production runtime path, so this
# script cannot produce a markerless ~/.venvs/industry-cam that the builder
# would then refuse to replace.
#
# Same pip contract as the builder: Debian /usr/bin/python3, --system-site-
# packages, PYTHONNOUSERSITE=1, no inherited PYTHONPATH/PYTHONHOME, and
# pip --no-index --require-hashes --only-binary --ignore-installed --no-deps, so
# a pin that Debian also ships (python3-packaging 25.0) is still installed in
# the venv rather than "already satisfied" from /usr/lib/python3/dist-packages.
# Then every pin must be in freeze --local AND import from the venv.
#
# Refuses an existing target. On failure the half-built directory is renamed
# to <venv>.failed-<UTC time> and the script exits 1.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kit="" venv=""
while [ $# -gt 0 ]; do
    case "$1" in
        --kit) kit=${2:?}; shift 2 ;;
        --venv) venv=${2:?}; shift 2 ;;
        -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$kit" ] && [ -n "$venv" ] || { echo "usage: $0 --kit DIR --venv NEW_DIR (self-test only)" >&2; exit 2; }
case "$(realpath -m -- "$venv")" in
    "$(realpath -m -- "$HOME/.venvs/industry-cam")"|"$(realpath -m -- "$HOME/.venvs/industry-cam")"-*)
        echo "install-venv-offline: $venv is the production runtime path; use scripts/runtime/build-venv.sh" >&2; exit 2 ;;
esac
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
    --require-hashes --only-binary=:all: --ignore-installed --no-deps --no-cache-dir -r "$lock"
"$venv/bin/python" -s -m pip check

"$venv/bin/python" -I - "$venv" "$kit/python/requirements-lathe-trixie.txt" <<'PY'
import importlib, importlib.util, re, site, subprocess, sys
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
# The distribution metadata can be right while the import still resolves
# elsewhere; check what Python actually loads for every pin with a package.
for name in expected:
    dist = metadata.distribution(name)
    # Derive the top-level names from the files the wheel actually installed
    # (RECORD), not top_level.txt: that file is advisory and can name modules
    # the wheel does not ship (cadquery-ocp-novtk lists cadquery_ocp_novtk and
    # dist besides OCP). A package directory, a .py file or an extension
    # module at the top of site-packages is importable; anything else
    # (.libs, .dist-info, .data, bin, ../) is skipped by the identifier test.
    tops = set()
    for f in dist.files or []:
        if not f.parts or f.parts[0] in ("..", "bin"):
            continue
        if len(f.parts) > 1:
            tops.add(f.parts[0])
        elif f.suffix in (".py", ".so"):
            tops.add(f.name.split(".", 1)[0])
    for top in sorted(tops):
        if not top.isidentifier() or top.startswith("_"):
            continue
        # find_spec resolves exactly as import would, without running the module.
        spec = importlib.util.find_spec(top)
        if spec is None:
            sys.exit(f"{name}: top-level module {top} not found")
        where = spec.origin if spec.origin not in (None, "built-in", "frozen") else \
            next(iter(spec.submodule_search_locations or []), None)
        if where and not Path(where).resolve().is_relative_to(root):
            sys.exit(f"{name}: {top} resolves to {where}, not the venv")
apt = Path("/usr/lib/python3/dist-packages")
for base, mods in [(apt, ("linuxcnc", "hal", "_hal", "PyQt5.QtCore")),
                   (root, ("numpy", "build123d", "OCP", "shapely", "scipy", "pyqtgraph", "matplotlib", "ezdxf", "packaging"))]:
    for name in mods:
        path = Path(importlib.import_module(name).__file__).resolve()
        print(f"{name:14} {path}")
        if not path.is_relative_to(base):
            sys.exit(f"unexpected origin for {name}: {path}")
print(f"{len(expected)} pins installed from the kit; Debian bindings from {apt}")
PY
trap - ERR
echo "install-venv-offline: PASS: $venv"
