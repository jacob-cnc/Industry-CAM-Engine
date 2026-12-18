#!/bin/bash
# Install the lathe's Debian packages from the offline kit, with no network.
#
#   sudo scripts/migration/offline-kit/install-offline.sh --kit DIR --expect-root SHA256 \
#        [--groups core,third-party] [--apply] [--recover]
#
# Run from the APPROVED CHECKOUT (procedure.md phase 3.3), as root, on the
# freshly installed Debian 13 system, with LinuxCNC not running.
#
# Every run first copies the WHOLE kit into a fresh private directory and
# verifies that copy (verify_kit.py from this checkout, anchored to the root
# digest given here). Everything after that - the package groups, the apt
# repository, keyrings, pin and sources - is read from the verified copy only,
# never from the medium again.
#
# Without --apply it simulates (apt-get -s) and changes nothing but a log. With
# --apply it simulates, then installs the pin, keyrings and third-party sources
# (for ONLINE use later; this run does not use them), then installs with
# apt-get --no-remove against the verified copy ONLY: its own source list,
# list directory and preferences, and trusted=yes scoped to that one temporary
# source. Both the simulation and the real run fail on a solver failure or on
# any removal. Then it checks dpkg --audit, holds, every requested package,
# linuxcnc-uspace = 1:2.9.10, and that linuxcnc, hal, _hal and PyQt5 load from
# /usr/lib/python3/dist-packages.
#
# It does not touch GRUB arguments, NetworkManager, the tuning service, the
# checkout, tool.tbl, industry-cam.var or any user data. It does not create the
# Python venv. Re-running is safe. An interrupted dpkg state (dpkg --audit not
# empty) stops a normal run; re-run with --recover --apply, which repairs it
# from the verified copy only, with no network:
#   1. dpkg --configure -a (finishes unpacked packages);
#   2. each package dpkg marks half-installed or reinstreq is reinstalled with
#      dpkg -i from the verified kit pool - the exact Package, Version and
#      Architecture dpkg recorded; a package the kit does not hold fails;
#   3. dpkg --configure -a again, then apt-get -f install --no-remove against
#      the kit (no removal allowed), and dpkg --audit must be empty;
# then it continues with the normal simulate, install and checks.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kit="" root="" groups="" apply=0 recover=0
while [ $# -gt 0 ]; do
    case "$1" in
        --kit) kit=${2:?}; shift 2 ;;
        --expect-root) root=${2:?}; shift 2 ;;
        --groups) groups=${2:?}; shift 2 ;;
        --apply) apply=1; shift ;;
        --recover) recover=1; shift ;;
        -h|--help) sed -n '2,39p' "$0"; exit 0 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$kit" ] && [ -n "$root" ] || { echo "usage: $0 --kit DIR --expect-root SHA256 [--groups a,b] [--apply]" >&2; exit 2; }
[ "$recover" = 0 ] || [ "$apply" = 1 ] || { echo "--recover changes the system; it needs --apply" >&2; exit 2; }
[[ "$root" =~ ^[0-9a-f]{64}$ ]] || { echo "--expect-root must be 64 lowercase hex digits" >&2; exit 2; }
kit=$(cd "$kit" && pwd)

stamp=$(date -u +%Y%m%dT%H%M%SZ)
logdir=/var/log/industry-cam-offline-kit
fail() { echo "install-offline: FAIL: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "run as root (sudo)"
umask 022
mkdir -p "$logdir"
log="$logdir/install-$stamp.log"
exec > >(tee -a "$log") 2>&1
echo "install-offline: $stamp kit=$kit root=$root apply=$apply recover=$recover"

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
command -v python3 >/dev/null || fail "/usr/bin/python3 is missing; see docs/migration/offline-kit.md"
command -v sqv >/dev/null || fail "sqv is missing (apt depends on it on Debian 13)"
audit=$(dpkg --audit 2>&1 || true)
if [ -n "$audit" ]; then
    echo "$audit"
    [ "$recover" = 1 ] || fail "dpkg reports unfinished packages (an interrupted install). Re-run this same command with --recover --apply; it repairs them from the verified kit, offline"
    echo "install-offline: --recover: repairing the dpkg state above from the verified kit"
elif [ "$recover" = 1 ]; then
    echo "install-offline: --recover: dpkg --audit is clean; nothing to repair"
fi

# --- 1. private snapshot of the whole kit, then verify THAT copy -----------
base=/var/local/industry-cam-offline-kit
install -d -o root -g root -m 0700 "$base"
need=$(du -sk "$kit" | cut -f1)
free=$(df -Pk "$base" | awk 'NR==2{print $4}')
[ "$free" -gt $((need + 1048576)) ] || fail "not enough space in $base: need ${need} KiB + 1 GiB, have ${free} KiB"
snap=$(mktemp -d "$base/run-$stamp-XXXXXX")
tmp=""
keep_snap=0
cleanup() { [ "$keep_snap" = 1 ] || rm -rf "$snap"; [ -z "$tmp" ] || rm -rf "$tmp"; }
trap cleanup EXIT
mkdir "$snap/kit"
cp -a --no-preserve=ownership "$kit/." "$snap/kit/"
chown -R root:root "$snap"
python3 -I "$here/verify_kit.py" --kit "$snap/kit" --expect-root "$root" --require-anchor \
    --json "$logdir/verify-$stamp.json" || fail "the private copy of the kit failed verification; nothing was changed"
K="$snap/kit"   # from here on, only the verified snapshot is read

if [ -z "$groups" ]; then
    groups=$(python3 -I -c 'import json,sys;print(",".join(json.load(open(sys.argv[1]))["default_groups"]))' "$K/KIT-INFO.json")
fi
pkgs=()
IFS=, read -r -a glist <<<"$groups"
for g in "${glist[@]}"; do
    { [[ "$g" =~ ^[a-z0-9-]+$ ]] && [ -f "$K/apt/groups/$g.txt" ]; } || fail "unknown package group $g"
    while read -r p; do [ -n "$p" ] && pkgs+=("$p"); done <"$K/apt/groups/$g.txt"
done
echo "install-offline: groups ${groups}: ${#pkgs[@]} requested packages"

# --- apt sees ONLY the verified snapshot -----------------------------------
tmp=$(mktemp -d)
mkdir -p "$tmp/sources.d" "$tmp/lists/partial" "$tmp/prefs.d"
echo "deb [trusted=yes] file:$K/apt/repo ./" >"$tmp/sources.d/kit.list"
cp "$K/apt/config/00-linuxcnc-pin.pref" "$tmp/prefs.d/"
aptopts=(-o "Dir::Etc::SourceList=/dev/null" -o "Dir::Etc::SourceParts=$tmp/sources.d"
         -o "Dir::State::Lists=$tmp/lists" -o "Dir::Etc::PreferencesParts=$tmp/prefs.d"
         -o "Acquire::Languages=none" -o "APT::Sandbox::User=root")
export DEBIAN_FRONTEND=noninteractive
apt-get -q "${aptopts[@]}" update
apt-cache "${aptopts[@]}" policy linuxcnc-uspace | sed -n '1,6p'

# --- 1b. --recover: repair an interrupted dpkg run from the verified copy ---
if [ "$recover" = 1 ] && [ -n "$audit" ]; then
    keep_snap=1
    dpkg --configure -a || echo "install-offline: dpkg --configure -a reported errors; continuing with reinstalls"
    # Package, Architecture, Version of every package dpkg wants reinstalled.
    broken=$(dpkg-query -W -f='${db:Status-Status} ${db:Status-Eflag} ${Package} ${Architecture} ${Version}\n' |
             awk '$1=="half-installed" || $2=="reinstreq" {print $3, $4, $5}')
    while read -r name arch ver; do
        [ -n "$name" ] || continue
        deb=$(python3 -I - "$K/apt/repo/Packages" "$name" "$arch" "$ver" <<'PY'
import sys
index, name, arch, ver = sys.argv[1:]
for stanza in open(index, encoding="utf-8").read().split("\n\n"):
    f = dict(l.split(": ", 1) for l in stanza.splitlines() if ": " in l and not l.startswith(" "))
    if (f.get("Package"), f.get("Architecture"), f.get("Version")) == (name, arch, ver):
        print(f["Filename"]); break
PY
)
        [ -n "$deb" ] || fail "--recover: $name $arch $ver is not in the kit; snapshot kept at $snap"
        echo "install-offline: --recover: reinstalling $name $ver from $deb"
        dpkg -i "$K/apt/repo/$deb" || echo "install-offline: dpkg -i $name reported errors; continuing"
    done <<<"$broken"
    dpkg --configure -a || true
    fix="$logdir/recover-$stamp.txt"
    set +e
    apt-get -q -y "${aptopts[@]}" --no-remove -f install 2>&1 | tee "$fix"
    st=${PIPESTATUS[0]}
    set -e
    python3 -I "$here/apt_check.py" --status "$st" --output "$fix" || fail "--recover: apt-get -f install failed; snapshot kept at $snap"
    audit=$(dpkg --audit 2>&1 || true)
    [ -z "$audit" ] || { echo "$audit"; fail "--recover: dpkg --audit is still not empty; snapshot kept at $snap"; }
    echo "install-offline: --recover: dpkg state repaired; continuing with the normal install"
    keep_snap=0
fi

# --- 2. simulate (both modes) ---------------------------------------------
sim="$logdir/simulate-$stamp.txt"
set +e
apt-get "${aptopts[@]}" -s --no-remove install "${pkgs[@]}" >"$sim" 2>&1
st=$?
set -e
grep -E '^(Inst|Remv)' "$sim" | sed -n '1,400p' || true
python3 -I "$here/apt_check.py" --status "$st" --output "$sim" || fail "simulation rejected; see $sim"
if [ "$apply" = 0 ]; then
    echo "install-offline: SIMULATION ONLY. Nothing installed. Re-run with --apply."
    exit 0
fi

# --- 3. permanent apt configuration for later online use ------------------
install -d -m 0755 /etc/apt/keyrings
for k in "$K"/apt/keyrings/*; do install -o root -g root -m 0644 "$k" /etc/apt/keyrings/; done
install -o root -g root -m 0644 "$K/apt/config/00-linuxcnc-pin.pref" /etc/apt/preferences.d/00-linuxcnc-pin.pref
for s in "$K"/apt/config/*.sources; do install -o root -g root -m 0644 "$s" /etc/apt/sources.list.d/; done

# --- 4. install ------------------------------------------------------------
keep_snap=1   # kept as evidence until the post-checks pass
real="$logdir/apply-$stamp.txt"
set +e
apt-get -q -y "${aptopts[@]}" --no-remove install "${pkgs[@]}" 2>&1 | tee "$real"
st=${PIPESTATUS[0]}
set -e
python3 -I "$here/apt_check.py" --status "$st" --output "$real" || fail "apt-get install failed; snapshot kept at $snap"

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
if printf '%s\n' "${pkgs[@]}" | grep -q '^linuxcnc-uspace='; then
    v=$(dpkg-query -W -f='${Status} ${Version}' linuxcnc-uspace 2>/dev/null || true)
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
[ "$bad" = 0 ] || fail "post-install checks failed; snapshot kept at $snap; log $log"
keep_snap=0
echo "install-offline: PASS. Log $log. Next: phase 6.2 as the operator (not root): scripts/runtime/build-venv.sh --wheelhouse/--hashes from this kit; see docs/migration/offline-kit.md."
