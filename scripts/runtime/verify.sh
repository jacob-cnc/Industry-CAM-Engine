#!/bin/bash
# Full runtime report for this platform: the checks every launcher runs, plus
# importing every CAM package. Evidence for docs/migration/procedure.md 6.3.
#
#   scripts/runtime/verify.sh [--mode full|display|offline|tests] [--json FILE]
#
# Exit 0 = this checkout would start on this machine's reviewed runtime.
# Exit 4 = no runtime for this OS; 5 = the runtime failed a check (one
# "industry-cam-preflight: FAIL <id>: ..." line per failed check).
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=runtime.sh
. "$here/runtime.sh"
mode=full json=""
while (( $# )); do
    case "$1" in
        --mode) mode="${2:?}"; shift 2 ;;
        --json) json="${2:?}"; shift 2 ;;
        -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
icam_select_platform || exit
icam_clean_env
icam_select_python || exit
export PYTHONPATH="$ICAM_ROOT"
echo "platform $ICAM_PLATFORM ($ICAM_RECORD)"
echo "python   $ICAM_PYTHON ${ICAM_PYFLAGS[*]}"
echo "lock     $ICAM_LOCK $(sha256sum "$ICAM_LOCK" | cut -c1-64)"
# What LinuxCNC's own launcher puts on PYTHONPATH for the DISPLAY program; the
# selector keeps only /usr/lib/python from it. Recorded, not assumed.
if [[ -r /usr/bin/linuxcnc ]]; then
    echo "linuxcnc $(dpkg-query -W -f='${Package} ${Version}' linuxcnc-uspace 2>/dev/null)"
    grep -n -E '^[[:space:]]*(LINUXCNC_HOME=|PYTHONPATH=|export PYTHONPATH)' /usr/bin/linuxcnc | sed 's/^/  \/usr\/bin\/linuxcnc:/'
fi
exec "$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}" "$here/preflight.py" \
    --record "$ICAM_RECORD" --root "$ICAM_ROOT" --mode "$mode" ${json:+--json "$json"}
