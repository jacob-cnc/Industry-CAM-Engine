#!/bin/bash
# capture-lathe-state.sh - read the lathe PC's state into one tarball.
#
# Phase 1 of docs/migration/procedure.md. Run as the normal operator after
# LinuxCNC shutdown. No machine settings are changed. sudo reads only the
# saved NetworkManager Ethernet profiles. Treat the archive as confidential.
#
# What is captured is the reviewed inventory in lathe-inventory.json, copied by
# lathe_backup.py with a per-file SHA-256 in manifest.json. Check the archive
# off the machine with:
#
#   /usr/bin/python3 -I scripts/migration/lathe_backup.py verify ARCHIVE --require-sidecar
#
# Exit 0 only when everything mandatory was captured. Any failure still writes
# the archive (named -INCOMPLETE, with INCOMPLETE.txt inside) and exits 1, and
# the verifier rejects such an archive.
#
# It does NOT replace the full-disk image. The image is the rollback; this is the
# record that tells you what to put back and in what state you found it.
#
#   scripts/migration/capture-lathe-state.sh [output-dir [--extra PATH ...]]
#
# Default output dir is the current directory. Write it to external media, or
# copy the tarball off the machine afterwards - it is worthless on the disk you
# are about to overwrite.

set -u
umask 077
if (( EUID == 0 )); then
    echo "Run as the operator, without sudo on the script." >&2
    exit 1
fi

OUT_DIR="${1:-$PWD}"
(( $# > 0 )) && shift
# Anything after the output directory goes to lathe_backup.py capture: the
# reconciled --extra PATH, --extra-checkout PATH and --reviewed-path PATH.
EXTRA_ARGS=("$@")
STAMP="$(date +%Y-%m-%d-%H%M%S)"
WORK="$(mktemp -d)" || exit 1
DEST="$WORK/lathe-state-$STAMP"
CONFIG_DIR="${CONFIG_DIR:-$HOME/linuxcnc/configs/industry-cam}"
SYSTEM_ROOT="${SYSTEM_ROOT:-/}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
PY=/usr/bin/python3
for f in lathe_backup.py lathe-inventory.json; do
    if [ ! -f "$SCRIPT_DIR/$f" ]; then
        echo "Missing $SCRIPT_DIR/$f - stage the whole scripts/migration folder." >&2
        exit 1
    fi
done

trap 'rm -rf "$WORK"' EXIT

mkdir -p "$DEST"/{system,evidence} || exit 1

say() { printf '%s\n' "$*"; }

say "Capturing lathe PC state -> $DEST"

# ---------------------------------------------------------------- system facts
# Capture saved settings even when the Mesa cable is disconnected. NetworkManager
# may hide secret values in nmcli output, so also preserve the exact wired files.
capture_network() {
    local net="$DEST/network" uuid type file name dev method addresses
    local mesa=0 shop=0 ports=0
    local LC_ALL=C
    export LC_ALL
    mkdir -p "$net/keyfiles" "$net/profiles" "$net/ports" || return 1

    nmcli -t -e no -f UUID,TYPE,FILENAME connection show > "$WORK/connections" || return 1
    while IFS=: read -r uuid type file; do
        case "$type" in ethernet|802-3-ethernet) ;; *) continue ;; esac
        name=${file##*/}
        if [[ ! "$uuid" =~ ^[[:xdigit:]-]{36}$ || -z "$name" || "$name" == .* ||
              "$file" != "/etc/NetworkManager/system-connections/$name" ||
              -e "$net/keyfiles/$name" ]]; then
            say "Cannot identify a unique persistent Ethernet keyfile for $uuid" >&2
            return 1
        fi
        say "  + Ethernet profile $uuid ($name)"
        nmcli -m multiline connection show uuid "$uuid" > "$net/profiles/$uuid.txt" || return 1
        [[ -s "$net/profiles/$uuid.txt" ]] || return 1
        method=$(nmcli -g ipv4.method connection show uuid "$uuid") || return 1
        addresses=$(nmcli -g ipv4.addresses connection show uuid "$uuid") || return 1
        if [[ "$method" == manual && "$addresses" == *192.168.1.1/24* ]]; then
            mesa=1
        elif [[ "$method" == auto ]]; then
            shop=1
        fi
        # Only the fixed, validated keyfile read needs privilege. Keep the
        # caller's HOME, git context, temporary files and output unprivileged.
        sudo /usr/bin/cat -- "$file" > "$net/keyfiles/$name" || return 1
        if ! grep -Fxiq -- "uuid=$uuid" "$net/keyfiles/$name"; then
            say "Missing or mismatched UUID in $name. Compare with NetworkManager." >&2
            return 1
        fi
        printf '%s\t%s\t%s\n' "$uuid" "$method" "$file" >> "$net/profile-map.tsv" || return 1
    done < "$WORK/connections"
    if (( !mesa || !shop )); then
        say "Missing expected Mesa static address or shop DHCP profile. Review saved settings." >&2
        return 1
    fi

    nmcli -t -e no -f TYPE,DEVICE device status > "$WORK/devices" || return 1
    while IFS=: read -r type dev; do
        [[ "$type" == ethernet ]] || continue
        [[ "$dev" =~ ^[a-zA-Z0-9_.-]+$ ]] || return 1
        nmcli device show "$dev" > "$net/ports/$dev.txt" || return 1
        ip -details link show dev "$dev" >> "$net/ports/$dev.txt" || return 1
        grep -q 'link/ether ' "$net/ports/$dev.txt" || return 1
        ports=$((ports + 1))
        {
            ethtool -i "$dev" || echo "WARNING: driver query unavailable"
            ethtool -P "$dev" || echo "WARNING: permanent MAC unavailable"
            ethtool -k "$dev" || echo "WARNING: offload query unavailable"
            tc -s qdisc show dev "$dev" || echo "WARNING: qdisc unavailable"
            echo "Threaded NAPI:"
            cat "/sys/class/net/$dev/threaded" || echo "WARNING: threaded flag unavailable"
        } >> "$net/ports/$dev.txt" 2>&1 || return 1
    done < "$WORK/devices"
    if (( ports < 2 )); then
        say "Expected both wired interfaces. Found $ports." >&2
        return 1
    fi
    ps -e -o pid,cls,rtprio,comm | awk 'NR == 1 || $4 ~ /^(napi|irq)[/]/' \
        > "$net/receive-threads.txt" || return 1
    ip -br address > "$net/addresses.txt" || return 1
    ip route show table all > "$net/routes.txt" || return 1
    (cd "$net" && sha256sum keyfiles/* > SHA256SUMS) || return 1
    if grep -q 'WARNING:' "$net"/ports/*.txt; then
        say "WARNING: incomplete optional NIC diagnostics. Review network/ports/ before reinstall." >&2
    fi
}

say "Capturing saved Ethernet settings. sudo may prompt for keyfile access."
NET_FAILED=0
if ! capture_network; then
    NET_FAILED=1
    # Record it inside the archive, and keep going. This script runs minutes
    # before a disk wipe: a partial capture plus a loud failure is strictly
    # better than no capture at all. The nonzero exit below is the gate.
    {
        echo "NETWORK CAPTURE FAILED at $(date -Is)."
        echo "This archive is INCOMPLETE. Do not reinstall on the strength of it."
        echo "See docs/migration/network.md for what was required and why."
    } > "$DEST/evidence/NETWORK-CAPTURE-FAILED.txt" || {
        say "WARNING: could not write network failure marker. Capture remains incomplete." >&2
    }
    say "FAILED network capture. Continuing so the rest is still saved." >&2
fi

say "[1/4] System facts"
{
    echo "# Captured $(date -Is) on $(hostname)"
    echo
    echo "## OS";            cat /etc/debian_version; . /etc/os-release && echo "$PRETTY_NAME"
    echo; echo "## Kernel";  uname -a
    echo; echo "## Booted cmdline"; cat /proc/cmdline
    echo; echo "## CPU";     lscpu | sed -n '1,22p'
    echo; echo "## Memory";  free -h
    echo; echo "## Disks";   lsblk -o NAME,SIZE,FSTYPE,UUID,MOUNTPOINT
    echo; echo "## Mounts";  findmnt -t ext4,vfat,xfs,btrfs 2>/dev/null
    echo; echo "## Graphics"; lspci -nn | grep -iE 'vga|display'
    echo; echo "## Network"; ip -br addr; echo; ip route
} > "$DEST/system/facts.txt" 2>&1

# Package state: the full selection, and the versions that matter by name.
dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' > "$DEST/system/dpkg-all.tsv" 2>&1
dpkg --get-selections > "$DEST/system/dpkg-selections.txt" 2>&1
{
    for p in linuxcnc-uspace linuxcnc-uspace-dev python3 python3-pyqt5 \
             fonts-jetbrains-mono fonts-inter fonts-dejavu-core mesaflash mesact \
             hostmot2-firmware-all; do
        printf '%-28s %s\n' "$p" "$(dpkg-query -W -f='${Version}' "$p" 2>&1)"
    done
    echo
    echo "kernel images known to dpkg (status matters - a metapackage that is"
    echo "'not-installed' is why a kernel never updates, and 'hold' pins it):"
    dpkg-query -W -f='  ${Package} [${Version}] ${Status}\n' 'linux-image*' 2>/dev/null
    echo
    echo "packages on hold:"
    dpkg --get-selections | awk '$2=="hold"{print "  " $1}'
} > "$DEST/system/key-versions.txt" 2>&1

# Realtime components NOT owned by a package - these must be rebuilt by hand.
{
    echo "# HAL modules in /usr/lib/linuxcnc/modules and who owns them."
    echo "# An UNOWNED module was built here with halcompile and must be rebuilt"
    echo "# after the migration: it is compiled against LinuxCNC and the kernel."
    echo
    unowned=""
    for f in /usr/lib/linuxcnc/modules/*.so; do
        [ -e "$f" ] || continue
        owner="$(dpkg -S "$f" 2>/dev/null | cut -d: -f1)"
        [ -n "$owner" ] || unowned="$unowned $(basename "$f")"
    done
    echo "## UNOWNED - REBUILD THESE:${unowned:-  (none)}"
    echo
    echo "## Full list"
    for f in /usr/lib/linuxcnc/modules/*.so; do
        [ -e "$f" ] || continue
        owner="$(dpkg -S "$f" 2>/dev/null | cut -d: -f1)"
        printf '%-56s %s\n' "$f" "${owner:-UNOWNED}"
    done
} > "$DEST/system/hal-modules.txt" 2>&1

systemctl list-unit-files --state=enabled > "$DEST/system/enabled-units.txt" 2>&1
id > "$DEST/system/user-groups.txt" 2>&1
# SSH host identity, PUBLIC halves only (world-readable; no sudo). The private
# keys stay out of the archive: the migrated controller gets fresh keys and
# clients re-enrol against these and the new fingerprints. See backup.md.
{
    echo "# SSH host public key fingerprints (algorithm, SHA-256) at capture."
    found=0
    for k in "$SYSTEM_ROOT"/etc/ssh/ssh_host_*_key.pub; do
        [ -e "$k" ] || continue
        found=1
        ssh-keygen -l -E sha256 -f "$k" || echo "WARNING: could not fingerprint $k"
    done
    (( found )) || echo "WARNING: no host public keys found under ${SYSTEM_ROOT%/}/etc/ssh"
} > "$DEST/system/ssh-host-fingerprints.txt" 2>&1

# ------------------------------------------------------------- python runtime
say "[2/4] Python runtime"
{
    echo "## /usr/bin/python3"; /usr/bin/python3 -VV
    echo; echo "## pip --user freeze"
} > "$DEST/system/python.txt" 2>&1
/usr/bin/python3 -m pip freeze --user >> "$DEST/system/python.txt" 2>&1
/usr/bin/python3 -m pip list --user --format=freeze > "$DEST/system/pip-user-freeze.txt" 2>&1
/usr/bin/python3 -c 'from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
print("PyQt5", PYQT_VERSION_STR, "Qt", QT_VERSION_STR)' \
    >> "$DEST/system/python.txt" 2>&1

# ----------------------------------------- inventory, git state and manifest
say "[3/4] Reviewed inventory, git state, per-file checksums"
mkdir -p "$DEST/evidence/tooling" || exit 1
cp -- "$0" "$SCRIPT_DIR/lathe_backup.py" "$SCRIPT_DIR/lathe-inventory.json" \
    "$DEST/evidence/tooling/" 2>/dev/null ||
    say "WARNING: could not copy the capture tooling into the archive." >&2
# Named, not copied: a listing of the Desktop as found, for the owner's review.
{
    echo "# Top of the Desktop as found. Inventory trees are copied; anything else"
    echo "# here is the owner's call before the disk is overwritten."
    find "$HOME/Desktop" -maxdepth 2 -printf '  %y %s %p\n' 2>/dev/null | sort -k3
} > "$DEST/evidence/desktop-listing.txt" 2>&1
CAPTURE_ARGS=("${EXTRA_ARGS[@]}")
(( NET_FAILED )) && CAPTURE_ARGS+=(--failed network)
"$PY" -I "$SCRIPT_DIR/lathe_backup.py" capture --dest "$DEST" --config "$CONFIG_DIR" \
    --home "$HOME" --system-root "$SYSTEM_ROOT" "${CAPTURE_ARGS[@]}"
CAPTURE_RC=$?
if (( CAPTURE_RC != 0 && CAPTURE_RC != 2 )); then
    {
        echo "INVENTORY CAPTURE FAILED (lathe_backup.py exit $CAPTURE_RC) at $(date -Is)."
        echo "This archive is INCOMPLETE and has no trustworthy manifest."
    } > "$DEST/evidence/INVENTORY-CAPTURE-FAILED.txt" 2>/dev/null
    say "FAILED inventory capture. Packaging what exists as evidence." >&2
fi

say "[4/4] Packaging"
suffix=""
if (( NET_FAILED || CAPTURE_RC != 0 )); then
    suffix="-INCOMPLETE"
fi
TARBALL="$OUT_DIR/lathe-state-$STAMP$suffix.tar.gz"
# Do not overwrite an earlier archive or follow an existing output symlink.
if (set -C; tar -czf - -C "$WORK" "lathe-state-$STAMP" > "$TARBALL"); then
    DIGEST="$(sha256sum "$TARBALL" | cut -d' ' -f1)"
    printf '%s  %s\n' "$DIGEST" "$(basename "$TARBALL")" > "$TARBALL.sha256"
    say
    say "Wrote $TARBALL ($(du -h "$TARBALL" | cut -f1))"
    say "SHA-256: $DIGEST  (also in $(basename "$TARBALL").sha256 - record it OFF the machine)"
    say
    say "PRIVATE: contains network keyfiles. Verify the off-machine copy before reinstall."
    say "It is NOT the rollback - the full-disk image is. See docs/migration/procedure.md."
else
    say "FAILED to write $TARBALL" >&2
    exit 1
fi

if (( CAPTURE_RC != 0 )); then
    say >&2
    say "=====================================================================" >&2
    say "INCOMPLETE: required state was missing, unreadable or changed while" >&2
    say "copying (see INCOMPLETE.txt in the archive and the list above). The" >&2
    say "archive is evidence only and does NOT satisfy migration readiness." >&2
    say "=====================================================================" >&2
fi

if [ "$NET_FAILED" -ne 0 ]; then
    say >&2
    say "=====================================================================" >&2
    say "INCOMPLETE: the network capture FAILED. The archive above was written" >&2
    say "anyway so nothing else is lost, but it is NOT sufficient to reinstall" >&2
    say "on. Fix the network capture and run this again. See network.md." >&2
    say "=====================================================================" >&2
    exit 1
fi
(( CAPTURE_RC == 0 )) || exit 1

# The archive must pass the same independent verifier the off-machine check uses.
if ! "$PY" -I "$SCRIPT_DIR/lathe_backup.py" verify "$TARBALL" --require-sidecar; then
    say "FAILED self-verification of $TARBALL. Do not rely on it." >&2
    exit 1
fi
