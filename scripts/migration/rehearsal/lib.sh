# shellcheck shell=bash
# Host-side helpers for the WP6 migration rehearsal. Sourced by rehearse.sh.
# CI ONLY: runs on a disposable GitHub runner with KVM. Never on the lathe.

W=${REHEARSAL_DIR:?set REHEARSAL_DIR}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
EV="$W/evidence"            # uploaded: logs, timings, reports (no secrets: all fabricated)
TIMINGS="$EV/timings.jsonl"
SSHKEY="$W/ssh/id_ed25519"
SSHPORT=2222
mkdir -p "$EV" "$W/ssh" "$W/vm"

say() { printf '[rehearsal %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { say "FAIL: $*" >&2; exit 1; }

src_get() { sed -n "s/^$1=//p" "$HERE/sources.env"; }

# timed NAME CMD... : run CMD, record wall-clock seconds and status in timings.jsonl.
timed() {
    local name=$1; shift
    local t0 t1 rc
    say "BEGIN $name"
    t0=$(date +%s.%N)
    set +e; "$@"; rc=$?; set -e
    t1=$(date +%s.%N)
    python3 - "$name" "$t0" "$t1" "$rc" >>"$TIMINGS" <<'PY'
import json, sys
n, a, b, rc = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
print(json.dumps({"phase": n, "seconds": round(b - a, 1), "status": rc}))
PY
    say "END   $name rc=$rc ($(python3 -c "print(round($t1-$t0))")s)"
    return "$rc"
}

# ---------------------------------------------------------------- the VM
# Two NICs on PCIe root ports, so the guest names them enp1s0 / enp2s0 as on
# the lathe: enp1s0 = Mesa link (no outside world; 192.168.1.0/24; nothing
# answers at .121, so launch_gui.sh takes its offline path), enp2s0 = shop LAN (DHCP; internet only when allowed).
# Disks are virtio-blk on the root bus in the order given: vda, vdb, ...
VM_PID="$W/vm/qemu.pid"
VM_EXTRA=()   # extra qemu arguments for the next vm_start (installer kernel, cdrom)
vm_start() {   # vm_start NAME OVMF_VARS LAN(online|offline) DISK [DISK...]
    local name=$1 vars=$2 lan=$3; shift 3
    local restrict=on; [ "$lan" = online ] && restrict=off
    local args=() addr=4 d
    for d in "$@"; do
        local fmt=raw; [[ "$d" == *.qcow2 ]] && fmt=qcow2
        args+=(-drive "file=$d,if=none,id=d$addr,format=$fmt,cache=unsafe,discard=unmap"
               -device "virtio-blk-pci,drive=d$addr,bus=pcie.0,addr=0x$addr")
        addr=$((addr + 1))
    done
    qemu-system-x86_64 -name "$name" -machine q35,accel=kvm -cpu host -smp 4 -m 4096 \
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
        -drive if=pflash,format=raw,file="$vars" \
        -device pcie-root-port,id=rp1,bus=pcie.0,chassis=1,addr=0x10 \
        -device pcie-root-port,id=rp2,bus=pcie.0,chassis=2,addr=0x11 \
        -netdev user,id=mesa,restrict=on,net=192.168.1.0/24,host=192.168.1.254,dhcpstart=192.168.1.200 \
        -device virtio-net-pci,netdev=mesa,bus=rp1,mac=52:54:00:00:01:01 \
        -netdev "user,id=shop,restrict=$restrict,hostfwd=tcp:127.0.0.1:$SSHPORT-:22" \
        -device virtio-net-pci,netdev=shop,bus=rp2,mac=52:54:00:00:02:02 \
        "${args[@]}" "${VM_EXTRA[@]}" \
        -display none -vga std -serial "file:$EV/serial-$name.log" \
        -monitor "unix:$W/vm/monitor.sock,server,nowait" \
        -daemonize -pidfile "$VM_PID" || { say "qemu failed to start $name"; return 1; }
    say "VM $name started (LAN $lan): $*"
}

ssh_opts=(-i "$SSHKEY" -p "$SSHPORT" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=15)
vssh() { ssh "${ssh_opts[@]}" jacob@127.0.0.1 "$@"; }
vscp() { scp "${ssh_opts[@]/-p/-P}" "$@"; }   # remote side: jacob@127.0.0.1:PATH

vm_wait_ssh() {   # vm_wait_ssh TIMEOUT_S
    local deadline=$(( $(date +%s) + ${1:-600} ))
    until vssh true 2>/dev/null; do
        [ "$(date +%s)" -lt "$deadline" ] || { tail -50 "$EV"/serial-*.log; die "no ssh within ${1:-600}s"; }
        vm_running || { tail -50 "$EV"/serial-*.log; die "VM exited before ssh came up"; }
        sleep 5
    done
}
vm_running() { [ -f "$VM_PID" ] && kill -0 "$(cat "$VM_PID")" 2>/dev/null; }
vm_wait_exit() {  # vm_wait_exit TIMEOUT_S
    local deadline=$(( $(date +%s) + $1 ))
    while vm_running; do
        [ "$(date +%s)" -lt "$deadline" ] || { tail -80 "$EV"/serial-*.log; die "VM still running after $1 s"; }
        sleep 10
    done
    rm -f "$VM_PID"
}
vm_poweroff() {
    vssh 'sudo systemctl poweroff' 2>/dev/null || true
    vm_wait_exit 300
}
vm_reboot() {
    vssh 'sudo systemctl reboot' 2>/dev/null || true
    sleep 15
    vm_wait_ssh 600
}
vm_screendump() {  # vm_screendump FILE.ppm
    printf 'screendump %s\n' "$1" | socat - "UNIX-CONNECT:$W/vm/monitor.sock" >/dev/null 2>&1 || true
}
