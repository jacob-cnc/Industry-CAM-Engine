#!/bin/bash
# Trixie probe only.
# Refuses while LinuxCNC is up (tests/conftest.py also enforces it).
#
#   scripts/run_tests.sh                 # whole suite
#   scripts/run_tests.sh tests/unit -x   # any pytest arguments
set -u
cd "$(dirname "$0")/.."
for p in milltask rtapi_app linuxcncsvr; do
    if pgrep -x "$p" >/dev/null; then
        echo "LinuxCNC is running ($p): shut it down before running the tests." >&2
        exit 3
    fi
done
[ $# -eq 0 ] && set -- tests
export PYTHONNOUSERSITE=1
if [[ "${GITHUB_ACTIONS:-}" == true && "$*" == *"--junitxml=trixie-junit.xml"* ]]; then
    bash scripts/ci_venv_probe.sh || echo "VENV PREFLIGHT OR CORPUS FAILED - inspect the log"
fi
# Lathe display: 1920x1080 at 96 DPI (offscreen Qt would default to 100).
exec env -u LD_LIBRARY_PATH -u PYTHONHOME -u PYTHONPATH QT_QPA_PLATFORM=offscreen QT_FONT_DPI=96 \
    timeout 1800 nice -n 10 "$HOME/.venvs/industry-cam/bin/python" -s -m pytest -q -p no:cacheprovider -rf "$@"
