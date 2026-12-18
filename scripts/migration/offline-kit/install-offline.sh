#!/bin/bash
# Install the lathe's Debian packages from the offline kit, with no network.
#
#   sudo scripts/migration/offline-kit/install-offline.sh --kit DIR --expect-root SHA256 \
#        [--groups core,third-party] [--apply]
#
# Run from the APPROVED CHECKOUT (procedure.md phase 3.3), as root, on the
# freshly installed Debian 13 system, with LinuxCNC not running.
#
# Without --apply it verifies the kit and SIMULATES the transaction (apt-get -s),
# changing nothing but a log file. With --apply it:
#   1. verifies the kit again (verify_kit.py from this checkout, anchored);
#   2. copies the local repository to /var/local/industry-cam-offline-kit/<root>
#      and re-checks every copied file against the kit's SHA256SUMS;
#   3. installs the LinuxCNC pin, the three third-party keyrings and their
#      sources (for ONLINE use later; they are not used by this run);
#   4. runs apt-get install against the kit repository ONLY (separate source
#      list and list directory, so apt cannot reach for the network);
#   5. checks the result: dpkg --audit empty, no held packages, every requested
#      package "install ok installed", linuxcnc-uspace exactly 1:2.9.10, and
#      linuxcnc, hal and PyQt5 importing from /usr/lib/python3/dist-packages.
#
# It does not touch GRUB arguments, NetworkManager, the tuning service, the
# checkout, tool.tbl, industry-cam.var or any user data: those are separate,
# reviewed phases of procedure.md. It does not create the Python venv: run
# install-venv-offline.sh as the operator afterwards.
#
# Re-running is safe. If a previous run was interrupted, dpkg --audit reports it
# and this script stops with the recovery command rather than guessing.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kit="" root="" groups="" apply=0
while [ $# -gt 0 ]; do
    case "$1" in
        --kit) kit=${2:?}; shift 2 ;;
        --expect-root) root=${2:?}; shift 2 ;;
        --groups) groups=${2:?}; shift 2 ;;
        --apply) apply=1; shift ;;
        -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$kit" ] && [ -n "$root" ] || { echo "usage: $0 --kit DIR --expect-root SHA256 [--groups a,b] [--apply]" >&2; exit 2; }
[[ "$root" =~ ^[0-9a-f]{64}$ ]] || { echo "--expect-root must be 64 lowercase hex digits" >&2; exit 2; }
kit=$(cd "$kit" && pwd)

stamp=$(date -u +%Y%m%dT%H%M%SZ)
logdir=/var/log/industry-cam-offline-kit
fail() { echo "install-offline: FAIL: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "run as root (sudo)"
mkdir -p "$logdir"
log="$logdir/install-$stamp.log"
exec > >(tee -a "$log") 2>&1
echo "install-offline: $stamp kit=$kit root=$root apply=$apply"

# --- preconditions --------------------------------------------------------
# /proc directly: procps (pgrep) is not guaranteed on a fresh system.
for c in /proc/[0-9]*/comm; do
    case "$(cat "$c" 2>/dev/null)" in
        rtapi_app|linuxcncsvr|milltask|linuxcnc|io|iocontrol)
            fail "LinuxCNC process $(cat "$c") is running; stop LinuxCNC first" ;;
    esac
done
[ "$(cut -d. -f1 /etc/debian_version)" = 13 ] || fail "this is not Debian 13 ($(cat /etc/debian_version))"
[ "$(dpkg --print-architecture)" = amd64 ] || fail "not amd64"
command -v python3 >/dev/null || fail "/usr/bin/python3 is missing; see docs/migration/offline-kit.md (bootstrap)"
command -v sqv >/dev/null || fail "sqv is missing (apt depends on it on Debian 13)"
audit=$(dpkg --audit 2>&1 || true)
if [ -n "$audit" ]; then
    echo "$audit"
    fail "dpkg reports unfinished packages. Recover with: dpkg --configure -a, then re-run this script"
fi

# --- 1. verify ------------------------------------------------------------
python3 -I "$here/verify_kit.py" --kit "$kit" --expect-root "$root" --require-anchor \
    --json "$logdir/verify-$stamp.json" || fail "kit verification failed; nothing was changed"

if [ -z "$groups" ]; then
    groups=$(python3 -I -c 'import json,sys;print(",".join(json.load(open(sys.argv[1]))["default_groups"]))' "$kit/KIT-INFO.json")
fi
pkgs=()
IFS=, read -r -a glist <<<"$groups"
for g in "${glist[@]}"; do
    f="$kit/apt/groups/$g.txt"
    [ -f "$f" ] || fail "unknown package group $g"
    while read -r p; do [ -n "$p" ] && pkgs+=("$p"); done <"$f"
done
echo "install-offline: groups ${groups}: ${#pkgs[@]} requested packages"

# --- 2. stage the repository ----------------------------------------------
if [ "$apply" = 1 ]; then
    stage=/var/local/industry-cam-offline-kit/${root:0:16}
    install -d -o root -g root -m 0755 /var/local/industry-cam-offline-kit "$stage"
    cp -a --no-preserve=ownership "$kit/apt/repo/." "$stage/"
    chown -R root:root "$stage"; chmod -R u=rwX,go=rX "$stage"
    (cd "$kit" && grep '  apt/repo/' SHA256SUMS | sed 's|  apt/repo/|  |') >"$stage.SHA256SUMS"
    (cd "$stage" && sha256sum --quiet -c "$stage.SHA256SUMS") || fail "staged copy differs from the kit"
else
    # Simulation reads the kit in place. apt's sandbox user must be able to
    # read it; when it cannot (a private mount), run as root without sandbox.
    stage="$kit/apt/repo"
fi

# --- apt configured to see ONLY the kit ------------------------------------
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/sources.d" "$tmp/lists/partial" "$tmp/prefs.d"
echo "deb [trusted=yes] file:$stage ./" >"$tmp/sources.d/kit.list"
cp "$kit/apt/config/00-linuxcnc-pin.pref" "$tmp/prefs.d/"
aptopts=(-o "Dir::Etc::SourceList=/dev/null" -o "Dir::Etc::SourceParts=$tmp/sources.d"
         -o "Dir::State::Lists=$tmp/lists" -o "Dir::Etc::PreferencesParts=$tmp/prefs.d"
         -o "Acquire::Languages=none" -o "APT::Sandbox::User=root")
export DEBIAN_FRONTEND=noninteractive
apt-get -q "${aptopts[@]}" update
apt-cache "${aptopts[@]}" policy linuxcnc-uspace | sed -n '1,6p'

if [ "$apply" = 0 ]; then
    apt-get "${aptopts[@]}" -s install "${pkgs[@]}" | tee "$logdir/simulate-$stamp.txt" | grep -E '^(Inst|Conf|Remv)|newly installed' || true
    if grep -q '^Remv' "$logdir/simulate-$stamp.txt"; then
        echo "install-offline: WARNING the simulated transaction REMOVES packages; review the list above"
    fi
    echo "install-offline: SIMULATION ONLY. Nothing installed. Re-run with --apply."
    exit 0
fi

# --- 3. permanent apt configuration for later online use ------------------
install -d -m 0755 /etc/apt/keyrings
for k in "$kit"/apt/keyrings/*; do install -o root -g root -m 0644 "$k" /etc/apt/keyrings/; done
install -o root -g root -m 0644 "$kit/apt/config/00-linuxcnc-pin.pref" /etc/apt/preferences.d/00-linuxcnc-pin.pref
for s in "$kit"/apt/config/*.sources; do install -o root -g root -m 0644 "$s" /etc/apt/sources.list.d/; done

# --- 4. install ------------------------------------------------------------
apt-get -q -y "${aptopts[@]}" install "${pkgs[@]}"

# --- 5. check --------------------------------------------------------------
bad=0
audit=$(dpkg --audit 2>&1 || true)
[ -z "$audit" ] || { echo "$audit"; echo "FAIL dpkg --audit is not empty"; bad=1; }
held=$(apt-mark showhold)
[ -z "$held" ] || { echo "FAIL held packages: $held"; bad=1; }
for p in "${pkgs[@]}"; do
    name=${p%%=*}
    st=$(dpkg-query -W -f='${Status}' "$name" 2>/dev/null || true)
    [ "$st" = "install ok installed" ] || { echo "FAIL $name: '${st:-not installed}'"; bad=1; }
done
v=$(dpkg-query -W -f='${Status} ${Version}' linuxcnc-uspace 2>/dev/null || true)
if printf '%s\n' "${pkgs[@]}" | grep -q '^linuxcnc-uspace='; then
    [ "$v" = "install ok installed 1:2.9.10" ] || { echo "FAIL linuxcnc-uspace: '$v'"; bad=1; }
    /usr/bin/python3 -I - <<'PY' || bad=1
import importlib, pathlib, sys
base = pathlib.Path("/usr/lib/python3/dist-packages")
for name in ("linuxcnc", "hal", "_hal", "PyQt5.QtCore"):
    path = pathlib.Path(importlib.import_module(name).__file__).resolve()
    print(f"{name:14} {path}")
    if not path.is_relative_to(base):
        sys.exit(f"FAIL {name} is not from {base}")
PY
fi
if [ "$bad" != 0 ]; then
    fail "post-install checks failed; log $log"
fi
echo "install-offline: PASS. Log $log. Next: install-venv-offline.sh as the operator."
