# shellcheck shell=bash
# Industry CAM runtime selection. SOURCED by display_gui.sh, launch_gui.sh and
# scripts/run_tests.sh; not executable on its own.
#
# One job: decide, explicitly and the same way for every entry point, which
# Python runs the Industry CAM Engine, scrub the inherited environment, and
# refuse to start when that interpreter is missing or wrong. It never falls back
# to another interpreter: "python3 on PATH" is Miniforge on the lathe's
# interactive shell (docs/context/machine-facts.md section 8), and a GUI that
# quietly starts on the wrong runtime is the failure this file exists to stop.
#
# Platform selection:
#   The record is scripts/runtime/platforms/<codename>.conf, chosen by
#   VERSION_CODENAME in /etc/os-release. INDUSTRY_CAM_PLATFORM=bookworm|trixie
#   may name it explicitly (CI does); it must then agree with os-release, or
#   nothing starts. An unknown codename starts nothing.
#
#   bookworm  /usr/bin/python3 3.11 + ~/.local user site   (the lathe today)
#   trixie    ~/.venvs/industry-cam/bin/python -s, PYTHONNOUSERSITE=1 (D3)
#
# After icam_prepare <mode> returns 0 the caller execs:
#   "$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}" ...
#
# Exit codes (shared with scripts/run_tests.sh):
#   3  LinuxCNC is running (run_tests.sh only)
#   4  platform cannot be selected (unknown OS, disagreeing override, bad record)
#   5  interpreter or environment missing, damaged or wrong (preflight failed)
#
# Test hooks (hermetic tests only; each one is announced in the log when set):
#   INDUSTRY_CAM_TEST_OS_RELEASE    path read instead of /etc/os-release
#   INDUSTRY_CAM_TEST_PLATFORM_DIR  directory read instead of platforms/
# Operator override (announced too): INDUSTRY_CAM_VENV, the venv directory.

ICAM_RUNTIME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ICAM_ROOT="$(cd "$ICAM_RUNTIME_DIR/../.." && pwd)"
ICAM_LOG="${ICAM_LOG:-}"        # also append messages here when set
ICAM_NOTIFY="${ICAM_NOTIFY:-0}" # 1: show a failure dialog when a display exists

_icam_say() {
    # One line per message, to stderr and the log.
    local line="industry-cam runtime: $*"
    printf '%s\n' "$line" >&2
    if [[ -n "$ICAM_LOG" ]]; then
        printf '%s %s\n' "$(date '+%F %T')" "$line" >> "$ICAM_LOG" 2>/dev/null || true
    fi
}

_icam_notify() {
    # Best effort only, and it never runs the application: Debian's own Python
    # and PyQt5 show the message, then the launcher still exits non-zero.
    [[ "$ICAM_NOTIFY" == 1 ]] || return 0
    [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] || return 0
    [[ -x /usr/bin/python3 ]] || return 0
    ICAM_MSG="$1" timeout 600 /usr/bin/python3 -I -c '
import os, sys
try:
    from PyQt5.QtWidgets import QApplication, QMessageBox
except Exception:
    sys.exit(0)
app = QApplication(sys.argv)
box = QMessageBox(QMessageBox.Critical, "Industry CAM cannot start", os.environ["ICAM_MSG"])
box.exec_()
' >/dev/null 2>&1 || true
}

icam_fail() {
    # icam_fail <exit code> <message> [remedy]
    local code="$1" msg="$2" remedy="${3:-}"
    _icam_say "ERROR: $msg"
    [[ -n "$remedy" ]] && _icam_say "  fix: $remedy"
    _icam_say "  nothing was started. Log: ${ICAM_LOG:-stderr only}"
    _icam_notify "$msg${remedy:+

$remedy}

Nothing was started.${ICAM_LOG:+ Details: $ICAM_LOG}"
    return "$code"
}

# icam_conf_get <file> <KEY>: value of KEY=VALUE, comments and blanks ignored.
icam_conf_get() {
    local file="$1" key="$2" line
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*# || -z "${line//[[:space:]]/}" ]] && continue
        if [[ "${line%%=*}" == "$key" ]]; then
            printf '%s' "${line#*=}"
            return 0
        fi
    done < "$file"
    return 1
}

_icam_os_codename() {
    local f="${INDUSTRY_CAM_TEST_OS_RELEASE:-/etc/os-release}" v
    [[ -r "$f" ]] || return 1
    v="$(icam_conf_get "$f" VERSION_CODENAME)" || return 1
    v="${v//\"/}"
    v="${v//\'/}"
    [[ -n "$v" ]] && printf '%s' "$v"
}

icam_select_platform() {
    local dir="$ICAM_RUNTIME_DIR/platforms" codename key
    if [[ -n "${INDUSTRY_CAM_TEST_OS_RELEASE:-}" ]]; then
        _icam_say "TEST HOOK: os-release read from $INDUSTRY_CAM_TEST_OS_RELEASE"
    fi
    if [[ -n "${INDUSTRY_CAM_TEST_PLATFORM_DIR:-}" ]]; then
        dir="$INDUSTRY_CAM_TEST_PLATFORM_DIR"
        _icam_say "TEST HOOK: platform records read from $dir"
    fi
    codename="$(_icam_os_codename)" || {
        icam_fail 4 "cannot read VERSION_CODENAME from ${INDUSTRY_CAM_TEST_OS_RELEASE:-/etc/os-release}"
        return
    }
    if [[ -n "${INDUSTRY_CAM_PLATFORM:-}" && "$INDUSTRY_CAM_PLATFORM" != "$codename" ]]; then
        icam_fail 4 "INDUSTRY_CAM_PLATFORM=$INDUSTRY_CAM_PLATFORM but this OS is '$codename'" \
            "unset INDUSTRY_CAM_PLATFORM, or run on the platform it names"
        return
    fi
    if [[ ! "$codename" =~ ^[a-z0-9]+$ || ! -f "$dir/$codename.conf" ]]; then
        icam_fail 4 "no Industry CAM runtime is defined for OS '$codename'" \
            "supported: $(cd "$dir" 2>/dev/null && ls -- *.conf 2>/dev/null | sed 's/\.conf$//' | tr '\n' ' ')"
        return
    fi
    ICAM_PLATFORM="$codename"
    ICAM_RECORD="$dir/$codename.conf"
    for key in KIND BASE_PYTHON PYTHON_VERSION LOCK STRICT; do
        icam_conf_get "$ICAM_RECORD" "$key" >/dev/null || {
            icam_fail 4 "runtime record $ICAM_RECORD has no $key"
            return
        }
    done
    ICAM_KIND="$(icam_conf_get "$ICAM_RECORD" KIND)"
    ICAM_LOCK="$(icam_conf_get "$ICAM_RECORD" LOCK)"
    [[ "$ICAM_LOCK" == /* ]] || ICAM_LOCK="$ICAM_ROOT/$ICAM_LOCK"
    export ICAM_PLATFORM ICAM_RECORD ICAM_KIND ICAM_LOCK
}

icam_clean_env() {
    # Nothing inherited from a shell, Conda/Miniforge or another venv may steer
    # the interpreter. PYTHONPATH is rebuilt from reviewed paths only.
    local v p newpath=""
    for v in PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONUSERBASE PYTHONEXECUTABLE \
             PYTHONINSPECT PYTHONSAFEPATH PYTHONPLATLIBDIR PYTHONNOUSERSITE \
             VIRTUAL_ENV VIRTUAL_ENV_PROMPT CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL \
             CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M LD_LIBRARY_PATH LD_PRELOAD; do
        unset "$v"
    done
    # Drop Conda-style and venv bin directories from PATH so that nothing the
    # GUI starts can find their python3 either.
    IFS=: read -r -a _icam_parts <<< "$PATH"
    for p in "${_icam_parts[@]}"; do
        case "$p" in
            ""|*/miniforge*|*/mambaforge*|*/miniconda*|*/anaconda*|*/.venvs/*|*/venv/bin|*/.venv/bin) continue ;;
        esac
        newpath="${newpath:+$newpath:}$p"
    done
    PATH="${newpath:-/usr/bin:/bin}"
    export PATH
}

icam_select_python() {
    local base venv_rel
    base="$(icam_conf_get "$ICAM_RECORD" BASE_PYTHON)"
    ICAM_PYFLAGS=()
    case "$ICAM_KIND" in
        system-user-site)
            ICAM_PYTHON="$base"
            [[ -x "$ICAM_PYTHON" ]] || {
                icam_fail 5 "$ICAM_PYTHON is missing" "install Debian's python3"
                return
            }
            ;;
        venv)
            venv_rel="$(icam_conf_get "$ICAM_RECORD" VENV)" || {
                icam_fail 4 "runtime record $ICAM_RECORD has no VENV"
                return
            }
            if [[ -n "${INDUSTRY_CAM_VENV:-}" ]]; then
                ICAM_VENV="$INDUSTRY_CAM_VENV"
                _icam_say "venv overridden by INDUSTRY_CAM_VENV=$ICAM_VENV"
            else
                ICAM_VENV="$HOME/$venv_rel"
            fi
            ICAM_PYTHON="$ICAM_VENV/bin/python"
            if [[ ! -e "$ICAM_VENV/pyvenv.cfg" || ! -x "$ICAM_PYTHON" ]]; then
                icam_fail 5 "the Industry CAM environment $ICAM_VENV is missing or incomplete" \
                    "build it: scripts/runtime/build-venv.sh (docs/migration/venv.md)"
                return
            fi
            ICAM_PYFLAGS=(-s)
            export PYTHONNOUSERSITE=1 ICAM_VENV
            ;;
        *)
            icam_fail 4 "runtime record $ICAM_RECORD has unknown KIND '$ICAM_KIND'"
            return
            ;;
    esac
    export ICAM_PYTHON
}

# icam_preflight <mode>: run preflight.py on the selected interpreter, in the
# environment the application will get. Prints one line per failed check.
icam_preflight() {
    local mode="$1" out rc
    out="$("$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}" "$ICAM_RUNTIME_DIR/preflight.py" \
            --record "$ICAM_RECORD" --root "$ICAM_ROOT" --mode "$mode" 2>&1)"
    rc=$?
    if [[ -n "$out" ]]; then
        while IFS= read -r line; do _icam_say "$line"; done <<< "$out"
    fi
    if (( rc != 0 )); then
        local first
        first="$(grep -m1 '^industry-cam-preflight: FAIL' <<< "$out" | sed 's/^industry-cam-preflight: //')"
        icam_fail 5 "the $ICAM_PLATFORM runtime failed its checks (${first:-preflight exit $rc})" \
            "run scripts/runtime/verify.sh for the full report; rebuild with scripts/runtime/build-venv.sh if the environment is damaged"
        return
    fi
}

# icam_prepare <display|offline|tests|full>: everything above, in order.
icam_prepare() {
    local mode="$1" inherited="${PYTHONPATH:-}" keep="" p
    icam_select_platform || return
    icam_clean_env
    icam_select_python || return
    # Reviewed application paths only: the checkout root, plus - under
    # LinuxCNC only - the one entry the linuxcnc script itself prepends,
    # $LINUXCNC_HOME/lib/python = /usr/lib/python (2.9.10 deb, lines 47 and
    # 86-91, Codex review on PR #71). Anything else inherited is dropped, and
    # said so. verify.sh prints the installed script's lines for the record.
    if [[ "$mode" == display ]]; then
        IFS=: read -r -a _icam_parts <<< "$inherited"
        for p in "${_icam_parts[@]}"; do
            [[ -z "$p" ]] && continue
            if [[ "$p" == /usr/lib/python ]]; then
                keep="$keep:$p"
            else
                _icam_say "dropped inherited PYTHONPATH entry $p"
            fi
        done
    elif [[ -n "$inherited" ]]; then
        _icam_say "dropped inherited PYTHONPATH=$inherited"
    fi
    export PYTHONPATH="$ICAM_ROOT$keep"
    icam_preflight "$mode" || return
    _icam_say "$ICAM_PLATFORM: $ICAM_PYTHON ${ICAM_PYFLAGS[*]} ($mode)"
}
