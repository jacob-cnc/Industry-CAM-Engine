#!/bin/bash
# Build the Industry CAM venv (decision D3) from this checkout's reviewed lock.
#
#   scripts/runtime/build-venv.sh [--target DIR] [--wheelhouse DIR] [--hashes FILE] [--activate]
#
# Default target: a new, versioned directory next to the runtime path, e.g.
#   ~/.venvs/industry-cam-<lock sha12>-<UTC stamp>
# built where it will live (a venv is never moved). The runtime path in the
# platform record (~/.venvs/industry-cam) is then either that directory itself
# (--target ~/.venvs/industry-cam, procedure.md phase 6.2) or a symlink to one
# of the versioned builds (--activate). The symlink form keeps the previous
# qualified environment intact and paired with its code: rolling back is
# pointing the link back. --activate never replaces a real directory.
#
# --wheelhouse DIR installs with --no-index from DIR only (the offline kit), so
# a rebuild at the lathe needs no network.
#
# --hashes FILE installs from a hash-locked copy of the lock (the offline kit's
# python/requirements-lathe-trixie.hashes.txt) with pip --require-hashes. Its
# names and versions must equal the reviewed lock exactly, and every pin must
# carry a sha256, or nothing is built.
#
# The build is complete only when this script exits 0. It writes, inside the
# venv: pip-freeze.txt, the preflight report, and industry-cam-runtime.json
# (the marker the launchers require). A failed build is left in place for
# diagnosis with a BUILD-FAILED file in it, which the launchers refuse.
#
# Never run this on the production Bookworm platform: its record is not a venv.
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=runtime.sh
. "$here/runtime.sh"

target="" wheelhouse="" hashes="" activate=0
while (( $# )); do
    case "$1" in
        --target) target="${2:?--target needs a directory}"; shift 2 ;;
        --wheelhouse) wheelhouse="${2:?--wheelhouse needs a directory}"; shift 2 ;;
        --hashes) hashes="${2:?--hashes needs a file}"; shift 2 ;;
        --activate) activate=1; shift ;;
        -h|--help) sed -n '2,29p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

icam_select_platform || exit
icam_clean_env
if [[ "$ICAM_KIND" != venv ]]; then
    icam_fail 4 "the $ICAM_PLATFORM runtime is not a venv ($ICAM_KIND); nothing to build"
    exit
fi
base="$(icam_conf_get "$ICAM_RECORD" BASE_PYTHON)"
want="$(icam_conf_get "$ICAM_RECORD" PYTHON_VERSION)"
runtime_path="${INDUSTRY_CAM_VENV:-$HOME/$(icam_conf_get "$ICAM_RECORD" VENV)}"
lock_sha="$(sha256sum "$ICAM_LOCK" | cut -d' ' -f1)" || { icam_fail 5 "cannot read $ICAM_LOCK"; exit; }

got="$("$base" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
[[ "$got" == "$want" ]] || { icam_fail 5 "$base is Python '${got:-missing}', expected $want"; exit; }

[[ "$runtime_path" == /* ]] || { icam_fail 5 "INDUSTRY_CAM_VENV must be an absolute path, got '$runtime_path'"; exit; }
if [[ -z "$target" ]]; then
    target="${runtime_path}-${lock_sha:0:12}-$(date -u +%Y%m%dT%H%M%SZ)"
fi
# A relative --target would be built under the working directory but stored in
# the link relative to ~/.venvs/ (Codex review, PR #71). Make it absolute
# lexically: the parent is canonicalised, the final component is not followed,
# so a live link is never dereferenced here.
if [[ "$target" != /* ]]; then
    target="$PWD/$target"
fi
target="$(realpath -m -- "$(dirname -- "$target")")/$(basename -- "$target")"
if [[ -e "$target" || -L "$target" ]]; then
    icam_fail 5 "$target already exists; refusing to build over it" \
        "review it, then remove it or choose another --target"
    exit
fi
if (( activate )) && [[ -e "$runtime_path" && ! -L "$runtime_path" ]]; then
    icam_fail 5 "--activate: $runtime_path is a real directory, not a link; it is never replaced" \
        "build without --activate, or move that environment aside deliberately first"
    exit
fi
# Checked after the target guards, so a missing ensurepip never hides them.
"$base" -I -c 'import ensurepip, venv' 2>/dev/null \
    || { icam_fail 5 "$base cannot create a venv" "sudo apt install python3-venv"; exit; }
if [[ -n "$wheelhouse" && ! -d "$wheelhouse" ]]; then
    icam_fail 5 "wheelhouse $wheelhouse is not a directory"
    exit
fi

if [[ -n "$hashes" ]]; then
    # Same names and versions as the reviewed lock, and a sha256 on every pin.
    "$base" -I - "$ICAM_LOCK" "$hashes" <<'PY' || { icam_fail 5 "hash file $hashes does not match $(basename "$ICAM_LOCK")"; exit; }
import re, sys
def pins(path, need_hash):
    text = open(path).read().replace("\\\n", " ")
    out = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.\-]+)==(\S+)(.*)", line)
        if not m:
            sys.exit(f"not an exact pin: {raw!r}")
        extra = m.group(3).split()
        if need_hash:
            # Every trailing token must be exactly one sha256 option, and there
            # must be at least one (several are allowed). Codex, PR #71.
            if not extra:
                sys.exit(f"no sha256 for {m.group(1)}")
            bad = [t for t in extra if not re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", t)]
            if bad:
                sys.exit(f"{m.group(1)}: not a sha256 option: {bad[0]!r}")
        elif extra:
            sys.exit(f"unexpected text after pin: {raw!r}")
        key = re.sub(r"[-_.]+", "-", m.group(1)).lower()
        if key in out:
            sys.exit(f"duplicate pin {m.group(1)} in {path}")
        out[key] = m.group(2)
    return out
lock, hashed = pins(sys.argv[1], False), pins(sys.argv[2], True)
if lock != hashed:
    sys.exit(f"differs from the lock: {sorted(set(lock.items()) ^ set(hashed.items()))}")
print(f"hash file matches the lock: {len(lock)} pins, each with a sha256")
PY
fi

export PYTHONNOUSERSITE=1
fail_build() {
    { date -u '+%FT%TZ'; echo "$1"; } > "$target/BUILD-FAILED" 2>/dev/null
    rm -f "$target/industry-cam-runtime.json"
    icam_fail 5 "venv build failed at: $1 (left at $target for diagnosis)"
    exit
}

_icam_say "building $target from $ICAM_LOCK (${lock_sha:0:12}) with $base"
mkdir -p "$(dirname "$target")" || { icam_fail 5 "cannot create $(dirname "$target")"; exit; }
"$base" -I -m venv --system-site-packages "$target" || fail_build "venv creation"
py="$target/bin/python"
# --ignore-installed: with --system-site-packages, pip otherwise SKIPS any pin
# that an apt package already satisfies at the same version, and that package
# then resolves from /usr/lib/python3/dist-packages - outside the venv, owned by
# apt, free to change on the next upgrade. Found by this script's own preflight
# (lock.origin.*) on the first rehearsal; the target is always fresh, so this
# only ever affects what is visible from the system site.
# --no-deps: the lock is the full closure; nothing outside it may be pulled in.
# pip check below, scoped to the venv's own packages, proves the closure is
# consistent; the preflight's lock.closure.* proves it resolves inside the venv.
pip_args=(-s -m pip install --no-input --disable-pip-version-check --require-virtualenv
          --ignore-installed --no-deps)
if [[ -n "$wheelhouse" ]]; then
    pip_args+=(--no-index --find-links "$wheelhouse")
fi
if [[ -n "$hashes" ]]; then
    "$py" "${pip_args[@]}" --require-hashes -r "$hashes" || fail_build "pip install --require-hashes -r $(basename "$hashes")"
else
    "$py" "${pip_args[@]}" -r "$ICAM_LOCK" || fail_build "pip install -r $(basename "$ICAM_LOCK")"
fi
# pip check covers the whole environment, which with --system-site-packages
# includes Debian's own dist-infos. A stock Debian 13 install fails it with
# "apt-listchanges 4.8 requires debconf, which is not installed" (debconf's
# Python module ships without a dist-info; WP6 rehearsal run 50379076175).
# Those belong to dpkg, not to us: only a problem reported FOR a package that
# lives in this venv fails the build. Debian-owned lines are logged.
check_out="$("$py" -s -m pip check 2>&1)"; check_rc=$?
printf '%s\n' "$check_out"
if (( check_rc != 0 )); then
    ICAM_CHECK_OUT="$check_out" "$py" -s - <<'PY' || fail_build "pip check (a venv package is inconsistent)"
import os, re, sys, sysconfig
from importlib import metadata
site = sysconfig.get_paths()["purelib"]
norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
ours = {norm(d.metadata["Name"]) for d in metadata.distributions(path=[site])}
bad = 0
for line in os.environ["ICAM_CHECK_OUT"].splitlines():
    if not line.strip() or line.startswith("No broken requirements"):
        continue
    owner = norm(line.split()[0])
    if owner in ours:
        print(f"venv package inconsistent: {line}")
        bad += 1
    else:
        print(f"ignored, not a venv package (Debian-owned): {line}")
sys.exit(1 if bad else 0)
PY
fi
"$py" -s -m pip freeze --local > "$target/pip-freeze.txt" || fail_build "pip freeze"

commit="$(git -C "$ICAM_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
dirty="$(git -C "$ICAM_ROOT" status --porcelain 2>/dev/null | grep -c . || true)"
ICAM_M_TARGET="$target" ICAM_M_LOCK="$ICAM_LOCK" ICAM_M_SHA="$lock_sha" \
ICAM_M_COMMIT="$commit" ICAM_M_DIRTY="$dirty" ICAM_M_WHEELS="$wheelhouse" \
ICAM_M_HASHES="${hashes:+$(sha256sum "$hashes" | cut -d' ' -f1)}" \
ICAM_M_PLATFORM="$ICAM_PLATFORM" "$py" -I -c '
import json, os, platform, sys, datetime
e = os.environ
print(json.dumps({
    "platform": e["ICAM_M_PLATFORM"],
    "python": platform.python_version(),
    "lock": os.path.basename(e["ICAM_M_LOCK"]),
    "lock_sha256": e["ICAM_M_SHA"],
    "source_commit": e["ICAM_M_COMMIT"],
    "source_dirty_files": int(e["ICAM_M_DIRTY"] or 0),
    "wheelhouse": e["ICAM_M_WHEELS"] or None,
    "hashes_sha256": e["ICAM_M_HASHES"] or None,
    "built_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
}, indent=2))' > "$target/industry-cam-runtime.json" || fail_build "writing the marker"

# The same full check the launchers run, plus importing every CAM package.
ICAM_VENV="$target" PYTHONPATH="$ICAM_ROOT" "$py" -s "$here/preflight.py" \
    --record "$ICAM_RECORD" --root "$ICAM_ROOT" --mode full \
    --json "$target/preflight-full.json" || fail_build "preflight (see $target/preflight-full.json)"

if (( activate )); then
    # Record the link it replaces, switch atomically, then prove the result.
    previous="$(readlink -- "$runtime_path" 2>/dev/null || true)"
    printf '%s\n' "${previous:-none}" > "$target/previous-activation.txt"
    tmp="$runtime_path.new.$$"
    mkdir -p -- "$(dirname -- "$runtime_path")" &&
    ln -s "$target" "$tmp" && mv -T "$tmp" "$runtime_path" \
        || { rm -f "$tmp"; icam_fail 5 "built $target but could not point $runtime_path at it (unchanged: ${previous:-no link})"; exit; }
    if [[ "$(readlink -- "$runtime_path")" != "$target" || \
          "$(realpath -- "$runtime_path")" != "$(realpath -- "$target")" ]]; then
        icam_fail 5 "$runtime_path does not resolve to $target after activation; previous target was ${previous:-none}"
        exit
    fi
    _icam_say "$runtime_path -> $target (previous: ${previous:-none})"
fi
_icam_say "built $target"
