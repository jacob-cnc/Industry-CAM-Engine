#!/bin/bash
# Run the test suite on this platform's Industry CAM runtime - the interpreter
# and packages the GUI runs, selected by scripts/runtime/runtime.sh:
#   Bookworm (the lathe today): /usr/bin/python3 3.11 + the ~/.local packages
#                               (requirements-lathe.txt)
#   Trixie (D3):                ~/.venvs/industry-cam/bin/python -s,
#                               PYTHONNOUSERSITE=1 (requirements-lathe-trixie.txt)
# INDUSTRY_CAM_PLATFORM=bookworm|trixie names the platform explicitly (CI); it
# must agree with /etc/os-release.
#
# Refuses while LinuxCNC is up (tests/conftest.py also enforces it).
#
#   scripts/run_tests.sh                 # whole suite
#   scripts/run_tests.sh tests/unit -x   # any pytest arguments
#
# Exit 3: LinuxCNC is running. 4: no runtime for this OS. 5: the runtime failed
# its preflight (one "industry-cam-preflight: FAIL <id>: ..." line per check).
# Anything else is pytest's own status.
set -u
cd "$(dirname "$0")/.." || exit 1
for p in milltask rtapi_app linuxcncsvr; do
    if pgrep -x "$p" >/dev/null; then
        echo "LinuxCNC is running ($p): shut it down before running the tests." >&2
        exit 3
    fi
done
[ $# -eq 0 ] && set -- tests
# shellcheck source=runtime/runtime.sh
. scripts/runtime/runtime.sh
icam_prepare tests || exit
# Lathe display: 1920x1080 at 96 DPI (offscreen Qt would default to 100).
exec env QT_QPA_PLATFORM=offscreen QT_FONT_DPI=96 \
    timeout 1800 nice -n 10 "$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}" -m pytest -q -p no:cacheprovider -rf "$@"
