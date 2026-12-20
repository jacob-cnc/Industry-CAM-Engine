#!/bin/bash
# Run on Bookworm from a separate checkout. No sudo or hardware queries.
set -euo pipefail
umask 077
die() { echo "$*" >&2; exit 1; }
[[ $# == 1 && $EUID != 0 ]] || die "Run as operator: $0 SSD_MOUNTPOINT"
ssd=$(realpath -e -- "$1")
mountpoint -q "$ssd" && [[ $(stat -c %d "$ssd") != "$(stat -c %d /)" ]] ||
    die "Expected a mounted, separate SSD. Check lsblk."
if pgrep -x 'linuxcnc|rtapi_app|milltask' >/dev/null; then die "Close LinuxCNC first"; fi
live=$HOME/linuxcnc/configs/industry-cam
cd "$live"
for f in industry-cam.ini industry-cam.hal custom.hal; do
    [[ -s $f ]] || die "Missing $live/$f"
done
dest=$ssd/lathe-$(date -u +%Y%m%dT%H%M%SZ)
mkdir "$dest"
trap 'echo "Capture failed. Ignore $dest" >&2' ERR
mkdir "$dest/config" "$dest/system"
shopt -s nullglob
for f in *.ini *.hal *.tcl *.comp rtcomp/*.comp *.tbl *.var *.service set-cpu-performance.sh commissioning_state.json; do
    [[ -f $f ]] || continue
    cp -L --parents -- "$f" "$dest/config/"
done
awk '/^\[/{x=($0 ~ /^\[JOINT_0\]/)} x && /^HOME/ {print}' industry-cam.ini | tee "$dest/x-home"
echo "Do not home. Review HOME vs HOME_OFFSET before enabling motion."
git rev-parse HEAD > "$dest/live-revision"
git status --short > "$dest/live-status"
git diff HEAD -- '*.ini' '*.hal' '*.comp' set-cpu-performance.sh > "$dest/local.patch"
grep -Ei '^[[:space:]]*(HALFILE|POSTGUI_HALFILE|USER_M_PATH|SUBROUTINE_PATH|DISPLAY|PARAMETER_FILE|TOOL_TABLE)[[:space:]]*=' industry-cam.ini > "$dest/references"
for f in "$HOME"/7i96s_7i85sd.bin "$HOME"/.latency /etc/default/grub /etc/default/grub.d/*.cfg /usr/local/bin/set-cpu-performance.sh; do
    [[ ! -f $f ]] || cp -L -- "$f" "$dest/system/"
done
{
    uname -a
    cat /proc/cmdline
    lscpu
    lsblk -o NAME,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
    ip -br link
    ip -br addr
    ip route
    nmcli -f GENERAL.DEVICE,GENERAL.HWADDR,GENERAL.CONNECTION,IP4 device show
    nmcli -t -f UUID,TYPE connection show | while IFS=: read -r uuid type; do
        [[ $type == 802-3-ethernet || $type == ethernet ]] || continue
        nmcli -f connection.interface-name,connection.autoconnect,ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.never-default,ipv6.method,802-3-ethernet.mtu connection show uuid "$uuid"
    done
    systemctl --no-pager cat cpu-performance.service
    systemctl is-active irqbalance || :
    /sbin/tc qdisc show
    ps -eo comm,cls,rtprio,psr | grep -E 'napi/|irq/' || :
    for f in /sys/devices/system/cpu/cpu[0-9]*/{cpufreq/scaling_{governor,min_freq,max_freq},cpuidle/state*/{name,disable},thermal_throttle/*_throttle_count} /sys/class/net/*/threaded; do
        echo "$f $(cat "$f" 2>/dev/null || echo unavailable)"
    done
    ls -l /usr/lib/linuxcnc/modules/
} > "$dest/system/report"
cd "$dest"
find config system x-home live-revision live-status local.patch references -type f -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
sync
sha256sum -c SHA256SUMS --quiet
echo "Private capture verified: $dest. Check references, live-status and report before imaging."
