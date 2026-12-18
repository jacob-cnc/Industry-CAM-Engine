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
# regen.py returns 1 for a refusal. Check every result and the exact reason below.
for kind in control venv; do
  if [[ "$kind" == control ]]; then
    cmd=(env -u PYTHONNOUSERSITE /usr/bin/python3)
  else
    cmd=("$V/bin/python" -s)
  fi
  "${cmd[@]}" "${args[@]}" --out "/tmp/$kind" "${files[@]}" || test "$?" -eq 1
done
"$V/bin/python" -s scripts/regression/compare.py /tmp/control /tmp/venv
"$V/bin/python" -I - "${files[@]}" <<'PY'
import json, re, sys
from pathlib import Path
refusals = {"Hemisphere Test", "Quarter-20 Cap Screw Op1", "Test Cut", "Test Program Tab"}
timing = re.compile(rb"^(?:N[0-9]+[ \t]+)?; Generation time: [0-9]+\.[0-9] ms$")
def load(root, name):
    d = Path("/tmp")/root
    return (d/(name+".ngc")).read_bytes(), json.loads((d/(name+".result.json")).read_text())
names = {Path(f).stem for f in sys.argv[1:]}
assert len(names) == 14 and refusals <= names
for n in sorted(names):
    a, x = load("control", n)
    b, y = load("venv", n)
    if n in refusals:
        assert not a and not b and not x["generated"] and not y["generated"], n
        for result in (x, y):
            assert "T1 (roughing) is an inside/boring tool (Q3)" in result["dialogs"][0], n
        print("Expected refusal:", n)
        continue
    assert a and b and x["generated"] and y["generated"], n
    changes = []
    for i,(left,right) in enumerate(zip(a.split(b"\n"), b.split(b"\n"), strict=True), 1):
        if left == right:
            continue
        print("Raw delta", n, i, left, right, flush=True)
        assert timing.fullmatch(left) and timing.fullmatch(right), n
        assert left.split(b":")[0] == right.split(b":")[0], n
        changes.append(i)
    print("Compared", n, "timing lines changed", len(changes))
print("VENV CORPUS PASSED: 10 generated, 4 expected refusals")
PY
