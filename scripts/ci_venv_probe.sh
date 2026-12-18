#!/bin/bash
# CI only. The existing trixie-twin job provides the user-site control.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_REF:-}" == refs/heads/claude/debian13-codex-venv ]]
export PYTHONNOUSERSITE=1
export DEBIAN_FRONTEND=noninteractive
apt-get update -o Acquire::Retries=3
apt-get install -y --no-install-recommends python3-venv
V="$HOME/.venvs/industry-cam"
export V
/usr/bin/python3 -m venv --system-site-packages "$V"
"$V/bin/python" -s -m pip install -r requirements-lathe-trixie.txt
"$V/bin/python" -s -m pip freeze --local > local.txt
cat local.txt
"$V/bin/python" -s -m pip check
"$V/bin/python" -I - <<'PY'
import importlib, os, site, sys, re
from pathlib import Path
from importlib import metadata
assert sys.version_info[:2] == (3,13) and sys.prefix == os.environ["V"]
assert not site.ENABLE_USER_SITE and site.getusersitepackages() not in sys.path
print(sys.version, sys.path)
def pins(path):
    return {re.sub(r"[-_.]+","-",k.lower()):v for k,v in
            re.findall(r"^([a-zA-Z0-9_.-]+)==([^\s]+)",Path(path).read_text(),re.M)}
expected = pins("requirements-lathe-trixie.txt")
actual = pins("local.txt")
print("Local pin difference:", actual.items() ^ expected.items(), flush=True)
assert len(expected)==61 and actual==expected, actual.items() ^ expected.items()
for name, version in expected.items():
    dist = metadata.distribution(name)
    assert dist.version == version and Path(dist.locate_file("")).is_relative_to(sys.prefix), name
for name in ("linuxcnc","hal","_hal","PyQt5.QtCore","numpy","build123d","OCP","shapely","scipy","pyqtgraph"):
    path = Path(importlib.import_module(name).__file__).resolve()
    print(name,path,flush=True)
    base = "/usr/lib/python3/dist-packages" if name in ("linuxcnc","hal","_hal","PyQt5.QtCore") else sys.prefix
    assert path.is_relative_to(base), (name,path)
print("61 local pins matched")
PY
rc=0
"$V/bin/python" -s -m validation.architecture_check > /tmp/venv-arch.txt 2>&1 || rc=$?
cat /tmp/venv-arch.txt
test "$rc" -le 1
errors=$(sed -n 's/^  Errors: *\([0-9]*\).*/\1/p' /tmp/venv-arch.txt | head -n1)
test "$errors" -le 15

echo 'VENV ORIGINS, PINS AND ARCHITECTURE PASSED'
set -euo pipefail
mapfile -t files < <(grep -v '^/' scripts/regression/corpus.txt)
test "${#files[@]}" -eq 14
args=(scripts/regression/regen.py --tool-table tool.tbl)
rc=0
env -u PYTHONNOUSERSITE /usr/bin/python3 "${args[@]}" --out /tmp/control "${files[@]}" || rc=1
"$V/bin/python" -s "${args[@]}" --out /tmp/venv "${files[@]}" || rc=1
"$V/bin/python" -s scripts/regression/compare.py /tmp/control /tmp/venv || rc=1
for f in "${files[@]}"; do
  n=$(basename "$f" .json)
  test -s "/tmp/venv/$n.ngc" && cmp "/tmp/control/$n.ngc" "/tmp/venv/$n.ngc" || rc=1
done
test $rc -eq 0

echo 'VENV CORPUS PASSED'
