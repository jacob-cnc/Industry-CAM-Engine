#!/bin/bash
# display_gui.sh — Called by LinuxCNC as the DISPLAY program
#
# This script is referenced in industry-cam.ini:
#   DISPLAY = /home/jacob/linuxcnc/configs/industry-cam/display_gui.sh
#
# At this point LinuxCNC is already running (realtime loaded, HAL active).
# We just need to start the Python GUI which connects to LinuxCNC via its API.
#
# The interpreter is chosen by scripts/runtime/runtime.sh for this platform
# (Bookworm: /usr/bin/python3 + ~/.local; Trixie: the D3 venv), never "python3
# on PATH". If it is missing or fails its checks - including LinuxCNC's own
# bindings not importing, which would otherwise start the GUI on simulated
# data - nothing starts, the reason goes to the log and a dialog, and the
# non-zero exit makes LinuxCNC shut down.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1
ICAM_LOG="${INDUSTRY_CAM_TEST_LOG:-/tmp/lcnc_gui.log}"   # test hook: tests/runtime
ICAM_NOTIFY=1
# shellcheck source=scripts/runtime/runtime.sh
. "$SCRIPT_DIR/scripts/runtime/runtime.sh"
icam_prepare display || exit
exec "$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}" -u "$SCRIPT_DIR/gui/main_window.py" "$@" >> "$ICAM_LOG" 2>&1
