#!/bin/bash
# Run the whole test suite on a platform's interpreter, the way the lathe runs it.
#
#   ci/verify/run_suite.sh ci/platforms/<name>.json JUNIT.xml [PATH...]
#
# PATH defaults to the whole tests/ tree. With PATHs it runs just those, as its
# own process (the required subsets in the record), so a crash elsewhere in the
# suite cannot take their verdict with it.
#
# Bookworm goes through the production runner, scripts/run_tests.sh, unchanged.
# Trixie calls the D3 venv's interpreter explicitly with the same environment the
# runner sets (offscreen Qt at 96 DPI, no PYTHONPATH/PYTHONHOME/LD_LIBRARY_PATH),
# plus -s and PYTHONNOUSERSITE=1, until the production runner selects platforms
# itself (WP2); then this calls scripts/run_tests.sh for both.
# Paths in the record's pytest_ignore are passed as --ignore and printed, never silent.
set -euo pipefail
[[ $# -ge 2 && -f "$1" ]] || { echo "usage: $0 ci/platforms/<name>.json JUNIT.xml [PATH...]" >&2; exit 2; }
PLATFORM="$1"; JUNIT="$2"; shift 2
PATHS=("$@"); [[ ${#PATHS[@]} -gt 0 ]] || PATHS=(tests)
field() { /usr/bin/python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): d=d[k]
print("\n".join(d) if isinstance(d,list) else d)' "$PLATFORM" "$1"; }
args=("${PATHS[@]}" "--junitxml=$JUNIT")
while IFS= read -r p; do
    [[ -n "$p" ]] || continue
    echo "NOTE: --ignore=$p (platform record pytest_ignore)"
    args+=("--ignore=$p")
done < <(field pytest_ignore)
case "$(field install_mode)" in
    user)
        exec scripts/run_tests.sh "${args[@]}"
        ;;
    venv)
        V=$(field venv); V="${V/#\~/$HOME}"
        [[ -x "$V/bin/python" ]] || { echo "FAIL: no interpreter at $V/bin/python" >&2; exit 1; }
        for p in milltask rtapi_app linuxcncsvr; do
            pgrep -x "$p" >/dev/null && { echo "LinuxCNC is running ($p)" >&2; exit 3; }
        done
        exec env -u LD_LIBRARY_PATH -u PYTHONHOME -u PYTHONPATH PYTHONNOUSERSITE=1 \
            QT_QPA_PLATFORM=offscreen QT_FONT_DPI=96 \
            timeout 1800 nice -n 10 "$V/bin/python" -s -m pytest -q -p no:cacheprovider -rf "${args[@]}"
        ;;
esac
echo "FAIL: unknown install_mode" >&2; exit 1
