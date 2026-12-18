#!/bin/bash
# capture-lathe-state.sh - read the lathe PC's state into one tarball.
#
# Phase 1 of docs/migration/procedure.md. Run as the normal operator after
# LinuxCNC shutdown. No machine settings are changed. sudo reads only the
# saved NetworkManager Ethernet profiles. Treat the archive as confidential.
#
# It does NOT replace the full-disk image. The image is the rollback; this is the
# record that tells you what to put back and in what state you found it.
#
#   scripts/migration/capture-lathe-state.sh [output-dir]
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
STAMP="$(date +%Y-%m-%d-%H%M%S)"
WORK="$(mktemp -d)" || exit 1
DEST="$WORK/lathe-state-$STAMP"
CONFIG_DIR="${CONFIG_DIR:-$HOME/linuxcnc/configs/industry-cam}"

trap 'rm -rf "$WORK"' EXIT

mkdir -p "$DEST"/{system,config,home,evidence} || exit 1

say() { printf '%s\n' "$*"; }
grab() {  # grab <source> <destination-subdir>  - copies if it exists, notes if not
    local src="$1" sub="$2"
    if [ -e "$src" ]; then
        cp -a "$src" "$DEST/$sub/" 2>/dev/null && say "  + $src"
    else
        say "  - $src (absent)" >> "$DEST/absent.txt"
    fi
}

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

say "[1/5] System facts"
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

grab /etc/default/grub system
grab /etc/apt/sources.list system
grab /etc/apt/sources.list.d system
grab /etc/udev/rules.d system
grab /etc/systemd/system/cpu-performance.service system
grab /etc/hostname system
grab /etc/hosts system
grab /etc/fstab system
systemctl list-unit-files --state=enabled > "$DEST/system/enabled-units.txt" 2>&1
id > "$DEST/system/user-groups.txt" 2>&1

# ------------------------------------------------------------- python runtime
say "[2/5] Python runtime"
{
    echo "## /usr/bin/python3"; /usr/bin/python3 -VV
    echo; echo "## pip --user freeze"
} > "$DEST/system/python.txt" 2>&1
/usr/bin/python3 -m pip freeze --user >> "$DEST/system/python.txt" 2>&1
/usr/bin/python3 -m pip list --user --format=freeze > "$DEST/system/pip-user-freeze.txt" 2>&1
/usr/bin/python3 -c 'from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
print("PyQt5", PYQT_VERSION_STR, "Qt", QT_VERSION_STR)' \
    >> "$DEST/system/python.txt" 2>&1

# ------------------------------------------------------- machine state + config
say "[3/5] Machine state and LinuxCNC config"
for f in industry-cam.var industry-cam.ini industry-cam.hal custom.hal postgui.hal \
         tool.tbl industry-cam.var.bak; do
    grab "$CONFIG_DIR/$f" config
done
if [ -d "$CONFIG_DIR/.git" ]; then
    {
        echo "## Live checkout: $CONFIG_DIR"
        git -C "$CONFIG_DIR" status --short --branch
        echo; echo "## HEAD"; git -C "$CONFIG_DIR" log --oneline -3
        echo; echo "## Uncommitted diff (tracked files)"
        git -C "$CONFIG_DIR" diff
        echo; echo "## Untracked files - IN NO BRANCH, lost unless copied"
        git -C "$CONFIG_DIR" ls-files --others --exclude-standard
    } > "$DEST/config/git-state.txt" 2>&1
    # The untracked files themselves, since no branch holds them.
    git -C "$CONFIG_DIR" ls-files --others --exclude-standard -z 2>/dev/null \
      | while IFS= read -r -d '' rel; do
            mkdir -p "$DEST/config/untracked/$(dirname "$rel")"
            cp -a "$CONFIG_DIR/$rel" "$DEST/config/untracked/$rel" 2>/dev/null
        done
fi

# ------------------------------------------------------------------- home files
say "[4/5] Home directory files"
for f in .linuxcncrc .axis_preferences .axisrc .pncconf-preferences .latency \
         autosave.halscope 7i96s_7i85sd.bin IO_Map_from_mesact; do
    grab "$HOME/$f" home
done
for f in linuxcnc_debug.txt linuxcnc_print.txt gmoccapy.log qtvcp.log gladevcp.log \
         .machine_log_history .axis_mdi_history; do
    grab "$HOME/$f" evidence
done
# Named, not copied: these are large and the owner decides what of them matters.
{
    echo "# Directories to review by hand before the disk is overwritten."
    echo "# Listed, deliberately NOT copied - too large, and the owner chooses."
    for d in "$HOME/Desktop" "$HOME/linuxcnc/nc_files" \
             "$HOME/linuxcnc/configs/industry-cam-backup-2026-05-17" \
             "$HOME/linuxcnc/configs/industry-cam.pre-integration-2026-11-10"; do
        [ -e "$d" ] || continue
        printf '\n## %s  (%s)\n' "$d" "$(du -sh "$d" 2>/dev/null | cut -f1)"
        find "$d" -maxdepth 2 -printf '  %y %p\n' 2>/dev/null | head -60
    done
} > "$DEST/home/review-by-hand.txt" 2>&1

# ------------------------------------------------------------------ latency etc
say "[5/5] Evidence"
grab "$CONFIG_DIR/session-notes" evidence
cp "$0" "$DEST/" 2>/dev/null

# ------------------------------------------------------------------- manifest
{
    echo "# lathe-state-$STAMP"
    echo "# Captured $(date -Is) by $(basename "$0"), read-only."
    echo
    find "$DEST" -type f -printf '%10s  %P\n' | sort -k2
} > "$DEST/MANIFEST.txt"

suffix=""
if (( NET_FAILED )); then
    suffix="-INCOMPLETE"
fi
TARBALL="$OUT_DIR/lathe-state-$STAMP$suffix.tar.gz"
# Do not overwrite an earlier archive or follow an existing output symlink.
if (set -C; tar -czf - -C "$WORK" "lathe-state-$STAMP" > "$TARBALL"); then
    say
    say "Wrote $TARBALL ($(du -h "$TARBALL" | cut -f1))"
    say "SHA-256: $(sha256sum "$TARBALL" | cut -d' ' -f1)"
    say
    say "PRIVATE: contains network keyfiles. Verify the off-machine copy before reinstall."
    say "It is NOT the rollback - the full-disk image is. See docs/migration/procedure.md."
else
    say "FAILED to write $TARBALL" >&2
    exit 1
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
