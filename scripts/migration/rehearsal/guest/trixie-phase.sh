#!/bin/bash
# REHEARSAL VM ONLY: one phase of docs/migration/procedure.md on the freshly
# installed Debian 13 VM, as jacob over ssh, with NO internet. The host times
# each call. Evidence goes to ~/evidence (copied off by the host).
#
#   trixie-phase.sh PHASE [ARGS]
#
# Media in the VM: /dev/vdb = offline kit (ext4, label KIT), /dev/vdc = the
# "external drive" with the phase 1 capture and the offline source copy.
set -euo pipefail
[ -e /etc/rehearsal-vm ] || { echo "not the rehearsal VM" >&2; exit 1; }
H=/home/jacob
CFG=$H/linuxcnc/configs/industry-cam
E=$H/evidence
KIT=/media/kit/kit
EXT=/media/external
mkdir -p "$E"
log() { printf '%s\n' "$*" | tee -a "$E/phase-notes.txt"; }
gap() { printf 'GAP %s\n' "$*" | tee -a "$E/gaps.txt"; }

phase=${1:?phase}; shift
case "$phase" in

mount-media)
    sudo mkdir -p /media/kit "$EXT"
    mountpoint -q /media/kit || sudo mount -o ro LABEL=KIT /media/kit
    mountpoint -q "$EXT" || sudo mount LABEL=EXTERNAL "$EXT"
    ls -la /media/kit/kit "$EXT" | tee "$E/media.txt"
    ;;

prereq)
    set +e +o pipefail
    # What a fresh Debian 13 netinst (Xfce, LAN at install) leaves before the kit.
    # offline-kit.md: "the container cannot show that a fresh netinst target has
    # the prerequisites (python3, sqv)". This row shows it.
    {
        . /etc/os-release; echo "os: $PRETTY_NAME ($(cat /etc/debian_version))"
        echo "kernel: $(uname -r)"
        for c in python3 sqv git gpg ip pgrep findmnt sha256sum nmcli; do
            printf '%-10s %s\n' "$c" "$(command -v "$c" || echo MISSING)"
        done
        dpkg-query -W -f='${Package} ${Version}\n' python3 sqv git network-manager lightdm xfce4 openssh-server 2>&1
        echo "packages installed: $(dpkg-query -W -f='${Status}\n' | grep -c 'install ok installed')"
        echo "apt sources:"; cat /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null | grep -v '^#' | sed '/^$/d'
        echo "NM profiles:"; nmcli -f NAME,UUID,TYPE,DEVICE,FILENAME con show
        echo "/etc/network/interfaces:"; grep -v '^#' /etc/network/interfaces | sed '/^$/d'
        echo "lsblk:"; lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINTS,PARTTYPENAME
        echo "swap:"; swapon --show
        echo "efi: $([ -d /sys/firmware/efi ] && echo yes || echo no)"
    } 2>&1 | tee "$E/fresh-netinst.txt"
    command -v python3 >/dev/null || gap "fresh netinst has no python3: install-offline.sh refuses before the kit can add it"
    command -v sqv >/dev/null || gap "fresh netinst has no sqv"
    command -v git >/dev/null || log "fresh netinst has no git (R2): procedure 3.3 stages a verified tarball, git checks after the kit"
    ;;

stage-checkout)   # stage-checkout D2_SHA TARBALL_SHA256 : procedure 3.3, the tarball block as written
    d2=${1:?}; sum=${2:?}
    command -v git >/dev/null && log "stage-checkout: git is present on the fresh system"
    cp "$EXT/rehearsal-blocks/3.3-unpack-tarball.sh" "$E/"
    D2="$d2" TARBALL="$EXT/source/industry-cam-$d2.tar.gz" TARBALL_SHA256="$sum" \
        bash "$EXT/rehearsal-blocks/3.3-unpack-tarball.sh" 2>&1 | tee "$E/stage-checkout.txt"
    test "${PIPESTATUS[0]}" = 0
    ls -la "$CFG" | head -5
    ;;

verify-checkout)  # verify-checkout D2_SHA : procedure 3.3, immediately after the kit apply
    d2=${1:?}
    D2="$d2" bash "$EXT/rehearsal-blocks/3.3-verify-after-kit.sh" 2>&1 | tee "$E/checkout-verify.txt"
    test "${PIPESTATUS[0]}" = 0
    ;;

verify-checkout-refusals)  # verify-checkout-refusals D2_SHA : the post-kit block must STOP on a dirty tree and a corrupt index
    d2=${1:?}; blk="$EXT/rehearsal-blocks/3.3-verify-after-kit.sh"; out="$E/checkout-refusals.txt"; : > "$out"
    bad=0
    expect_stop() {  # expect_stop NAME
        set +e; D2="$d2" bash "$blk" > "$E/checkout-refusal-$1.log" 2>&1; local rc=$?; set -e
        printf '%-14s exit %s | %s\n' "$1" "$rc" "$(grep -m1 -E 'STOP|fatal|error' "$E/checkout-refusal-$1.log" || tail -1 "$E/checkout-refusal-$1.log")" | tee -a "$out"
        { [ "$rc" != 0 ] && ! grep -q '^OK:' "$E/checkout-refusal-$1.log"; } || { echo "  NOT REFUSED" | tee -a "$out"; bad=1; }
    }
    echo rehearsal > "$CFG/untracked-rehearsal-file"; expect_stop dirty-tree; rm -f "$CFG/untracked-rehearsal-file"
    cp "$CFG/.git/index" /tmp/index.good
    head -c 64 /dev/urandom > "$CFG/.git/index"; expect_stop corrupt-index
    cp /tmp/index.good "$CFG/.git/index"
    D2="$d2" bash "$blk" 2>&1 | tail -1 | tee -a "$out"     # back to clean: must pass again
    test "${PIPESTATUS[0]}" = 0 && [ "$bad" = 0 ]
    ;;

checks31)  # migration-day order step 5: 3.1 checks, no install
    { echo "holds: '$(apt-mark showhold)'"; dpkg-query -W -f='${Package} ${Status} ${Version}\n' linux-image-rt-amd64 linux-headers-rt-amd64; } \
        2>&1 | tee "$E/checks31.txt"
    [ -z "$(apt-mark showhold)" ] && [ "$(grep -c 'install ok installed' "$E/checks31.txt")" = 2 ]
    ;;

phase5-items)  # migration-day order step 10, the parts a VM can show: SSH host keys are new; fonts recorded
    { echo "new SSH host key fingerprints (read at the console, record before updating clients):"
      for k in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$k"; done
      echo "fonts:"; dpkg-query -W -f='${Package} ${Version}\n' 'fonts-*' 2>/dev/null; } 2>&1 | tee "$E/phase5-items.txt"
    ;;

kit-simulate|kit-apply)  # kit-* ROOT_DIGEST [LOG_TAG]
    root=${1:?}; tag=${2:-}
    cd "$CFG"
    a=(); [ "$phase" = kit-apply ] && a=(--apply)
    sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" "${a[@]}" \
        2>&1 | tee "$E/$phase$tag.log" | tail -25
    test "${PIPESTATUS[0]}" = 0
    ;;

kit-interrupt)   # kit-interrupt ROOT : kill dpkg mid-install, then the documented recovery
    root=${1:?}
    cd "$CFG"
    sudo bash -c "scripts/migration/offline-kit/install-offline.sh --kit '$KIT' --expect-root '$root' --apply \
        >'$E/kit-interrupt-1.log' 2>&1 & echo \$! > /tmp/kitpid"
    # Wait until dpkg is running, give it 15 s into the transaction, then kill it hard.
    for _ in $(seq 1 300); do pgrep -x dpkg >/dev/null && break; sleep 1; done
    sleep 15
    echo "killing dpkg $(pgrep -x dpkg | tr '\n' ' ')at $(date -u +%T)" > "$E/kit-interrupt.txt"
    sudo pkill -9 -x dpkg || true; sudo pkill -9 -x apt-get || true; sleep 2
    sudo pkill -9 -f install-offline.sh || true; sleep 2
    echo "--- after kill: dpkg --audit" | tee -a "$E/kit-interrupt.txt"
    sudo dpkg --audit 2>&1 | head -20 | tee -a "$E/kit-interrupt.txt" || true
    echo "--- re-run without recovery (must refuse)" | tee -a "$E/kit-interrupt.txt"
    if sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" --apply \
            >"$E/kit-interrupt-2.log" 2>&1; then
        echo "UNEXPECTED: installer ran over an interrupted dpkg state" | tee -a "$E/kit-interrupt.txt"; exit 1
    fi
    grep -E 'FAIL|dpkg --configure -a|lock' "$E/kit-interrupt-2.log" | head -5 | tee -a "$E/kit-interrupt.txt"
    echo "--- documented recovery: install-offline.sh --recover --apply (#74)" | tee -a "$E/kit-interrupt.txt"
    set +e
    sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" --recover --apply \
        >"$E/kit-interrupt-3.log" 2>&1
    rc=$?
    grep -iE 'recover|reinstall' "$E/kit-interrupt-3.log" | head -8 | tee -a "$E/kit-interrupt.txt"
    tail -2 "$E/kit-interrupt-3.log" | tee -a "$E/kit-interrupt.txt"
    [ "$rc" = 0 ] || gap "install-offline.sh --recover --apply did not repair the interrupted install (exit $rc)"
    exit "$rc"
    ;;

grub)   # procedure 3.2, literally
    sudo sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2"/' /etc/default/grub
    sudo update-grub 2>&1 | tail -5
    grep '^GRUB_CMDLINE_LINUX_DEFAULT' /etc/default/grub | tee "$E/grub.txt"
    ;;

network)  # procedure 3.3 network roles, from the captured keyfiles
    arc=$(ls -d "$H"/restore-work/lathe-state-*/ | head -1)
    echo "before:" > "$E/network-restore.txt"
    nmcli -f NAME,UUID,TYPE,DEVICE,FILENAME con show >> "$E/network-restore.txt"
    # Stale profiles the installer made for the same ports.
    while IFS=: read -r uuid type; do
        case "$type" in 802-3-ethernet|ethernet) ;; *) continue ;; esac
        if ! grep -qix "uuid=$uuid" "$arc"/network/keyfiles/*; then
            echo "stale/duplicate profile removed: $uuid" | tee -a "$E/network-restore.txt"
            sudo nmcli con delete uuid "$uuid" >/dev/null
        fi
    done < <(nmcli -t -f UUID,TYPE con show)
    for k in "$arc"/network/keyfiles/*; do
        sudo install -o root -g root -m 0600 "$k" "/etc/NetworkManager/system-connections/$(basename "$k")"
    done
    (cd "$arc/network" && sha256sum -c SHA256SUMS) | tee -a "$E/network-restore.txt"
    sudo nmcli con reload
    echo "after (applied at reboot):" >> "$E/network-restore.txt"
    nmcli -f NAME,UUID,TYPE,DEVICE,FILENAME con show >> "$E/network-restore.txt"
    if grep -Eq '^[[:space:]]*(auto|allow-hotplug|iface)[[:space:]]+(en|eth)' /etc/network/interfaces; then
        gap "the installer left an ifupdown stanza in /etc/network/interfaces; NetworkManager will not manage that port"
        grep -v '^#' /etc/network/interfaces | sed '/^$/d' | tee -a "$E/network-restore.txt"
    fi
    ;;

tuning)  # procedure 3.3 tuning unit, the literal block from the approved checkout's procedure.md
    cd "$CFG"
    python3 -I - docs/migration/procedure.md > /tmp/tuning-block.sh <<'PY'
import re, sys
t = open(sys.argv[1]).read()
i = t.index("From the approved checkout root, after reviewing both source files:")
m = re.search(r"~~~bash\n(.*?)\n~~~", t[i:], re.S)
print(m.group(1))
PY
    cp /tmp/tuning-block.sh "$E/tuning-block.sh"
    bash /tmp/tuning-block.sh 2>&1 | tee "$E/tuning.txt"
    test "${PIPESTATUS[0]}" = 0
    sudo systemctl enable --now cpu-performance.service 2>&1 | tee -a "$E/tuning.txt" || \
        { gap "cpu-performance.service failed to start in the VM (no cpufreq/Mesa NIC here; check on the lathe)"; \
          sudo journalctl -u cpu-performance --no-pager | tail -15 | tee -a "$E/tuning.txt"; }
    ;;

after-reboot)  # 3.4 and 7.1-7.4 as far as a VM can show them
    set +e +o pipefail
    {
        echo "7.1 uname -r: $(uname -r)"; echo "7.1 cmdline: $(cat /proc/cmdline)"
        echo "7.2 holds: '$(apt-mark showhold)'"
        echo "7.3 governors:"; cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>&1 | head -4
        echo "3.4 drm:"; ls /sys/class/drm/
        echo "unit:"; systemctl is-active cpu-performance.service || true
        echo "NM:"; nmcli -f NAME,UUID,DEVICE con show --active
        echo "addresses:"; ip -br addr
        echo "routes:"; ip route
        echo "route to Mesa:"; ip route get 192.168.1.121
        echo "default routes:"; ip route show default
        echo "rt: $(cat /sys/kernel/realtime 2>/dev/null || echo 'no /sys/kernel/realtime')"
    } 2>&1 | tee "$E/after-reboot.txt"
    uname -r | grep -q -- '-rt-' || gap "booted kernel is not -rt after the kit install + reboot"
    ip route get 192.168.1.121 | grep -q 'dev enp1s0 src 192.168.1.1' || gap "Mesa route is not via enp1s0 src 192.168.1.1"
    [ "$(ip route show default | wc -l)" = 1 ] && ip route show default | grep -q enp2s0 || gap "default route not exactly one, via enp2s0"
    ;;

halcompile)  # phase 4 "Rebuild the realtime component", literal commands
    cd "$CFG"
    # Offline order step 9: checks only, the kit installed everything.
    { gpg --show-keys --with-fingerprint /etc/apt/keyrings/linuxcnc-archive-2025.gpg
      apt-cache policy linuxcnc-uspace linuxcnc-uspace-dev
      dpkg-query -W -f='${Status} ${Version}\n' linuxcnc-uspace build-essential
      /usr/bin/python3 -I -c 'import linuxcnc, hal; print(linuxcnc.__file__, hal.__file__)'; } 2>&1 | tee "$E/phase4-checks.txt"
    grep -q '0CE3 E444 25B1 1F87 1BBC  C6F5 E43B 5A8E 78CC 2927' "$E/phase4-checks.txt" || gap "phase 4: LinuxCNC keyring fingerprint not as written"
    grep -q 'install ok installed 1:2.9.10' "$E/phase4-checks.txt" || gap "phase 4: linuxcnc-uspace 1:2.9.10 not installed by the kit"
    dpkg-query -W -f='${Status}' build-essential 2>/dev/null | grep -q 'install ok installed' || gap "phase 4: build-essential not installed by the kit"
    grep -q '/usr/lib/python3/dist-packages/linuxcnc' "$E/phase4-checks.txt" || gap "phase 4: linuxcnc module not from dist-packages"
    sudo halcompile --install rtcomp/xvernier.comp 2>&1 | tail -5 | tee -a "$E/halcompile.txt"
    ls -l /usr/lib/linuxcnc/modules/xvernier.so | tee -a "$E/halcompile.txt"
    # Not machine evidence: loads the component and the stock E-stop latch under
    # the booted 6.12-rt kernel with uspace rtapi, no hardware.
    cat > /tmp/smoke.hal <<'HAL'
loadrt threads name1=servo period1=2000000
loadrt xvernier
loadrt estop_latch
addf xvernier servo
addf estop-latch.0 servo
start
show funct
stop
HAL
    timeout 60 halrun -f /tmp/smoke.hal 2>&1 | tee "$E/hal-smoke.txt"
    test "${PIPESTATUS[0]}" = 0
    ;;

capture-extract)   # verify the capture off its medium and extract it (the network keyfiles are needed at 3.3)
    cd "$CFG"
    a=$(ls "$EXT"/capture/lathe-state-*.tar.gz | grep -v INCOMPLETE | head -1)
    /usr/bin/python3 -I scripts/migration/lathe_backup.py verify "$a" --require-sidecar 2>&1 | tail -5 | tee "$E/restore-verify.txt"
    test "${PIPESTATUS[0]}" = 0
    rm -rf "$H/restore-work"; mkdir -m 700 "$H/restore-work"
    tar -xzf "$a" -C "$H/restore-work"
    ;;

restore-verify)   # restore-verify D2 : 6.1, the initial no-write plan against the new system, pinned to D2
    d2=${1:?}; cd "$CFG"
    a=$(ls "$EXT"/capture/lathe-state-*.tar.gz | grep -v INCOMPLETE | head -1)
    /usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$a" --require-sidecar \
        --config "$CFG" --home "$H" --system-root / --deploy-commit "$d2" \
        --json "$E/restore-plan-before.json" > "$E/restore-plan-before.txt" 2>&1 || true
    sed -n '/^Summary/,$p' "$E/restore-plan-before.txt"
    ;;

restore-apply)   # restore-apply D2 : 6.1 with R6 (lathe_restore.py, #78), its proofs, then the #72 verdicts
    d2=${1:?}; cd "$CFG"
    a=$(ls "$EXT"/capture/lathe-state-*.tar.gz | grep -v INCOMPLETE | head -1)
    RP=(/usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$a" --require-sidecar
        --config "$CFG" --home "$H" --system-root / --deploy-commit "$d2")
    R=(/usr/bin/python3 -I scripts/migration/lathe_restore.py "$a" --config "$CFG" --home "$H" --deploy-commit "$d2")
    out="$E/restore-apply.txt"; : > "$out"; bad=0
    step() {  # step NAME WANT_EXIT WANT_TEXT -- CMD...
        local name=$1 want=$2 text=$3; shift 4
        set +e; "$@" > "$E/r6-$name.txt" 2>&1; local rc=$?; set -e
        local ok=PASS; { [ "$rc" = "$want" ] && grep -qF -- "$text" "$E/r6-$name.txt"; } || { ok=FAIL; bad=1; }
        printf '%-22s exit %-3s (want %-3s) %s | %s\n' "$name" "$rc" "$want" "$ok" "$(grep -m1 -F -- "$text" "$E/r6-$name.txt" || tail -1 "$E/r6-$name.txt")" | tee -a "$out"
    }
    # Dispositions for the manual / live-differs items (the apply never writes those,
    # so their state is the same before and after the copy).
    set +e; "${RP[@]}" --qualify --json "$E/restore-plan-pre-qualify.json" > "$E/restore-plan-pre-qualify.txt" 2>&1; set -e
    /usr/bin/python3 -I "$H/rehearsal/guest/make_dispositions.py" "$E/restore-plan-pre-qualify.json" "$E/dispositions.json" | tee -a "$out"
    # (a) the no-write plan; a fresh install's own files are refused until reviewed.
    set +e; "${R[@]}" --json "$E/r6-plan-raw.json" > "$E/r6-plan-raw.txt" 2>&1; rc=$?; set -e
    echo "plan without --expected-existing: exit $rc" | tee -a "$out"; grep -E '^(BLOCKED|REFUSED)' "$E/r6-plan-raw.txt" | tee -a "$out" || true
    X=()
    if grep -q 'unexpected existing content' "$E/r6-plan-raw.txt"; then
        /usr/bin/python3 -I "$H/rehearsal/guest/make_dispositions.py" --expected-existing "$E/r6-plan-raw.json" "$E/expected-existing.json" | tee -a "$out"
        X=(--expected-existing "$E/expected-existing.json")
    fi
    step a-plan 0 "NO-WRITE PLAN" -- "${R[@]}" "${X[@]}" --json "$E/r6-plan.json"
    sed -n '/^Summary/p' "$E/r6-a-plan.txt" | tee -a "$out"
    # Refusals before any write.
    step short-sha 64 "full 40-hex" -- /usr/bin/python3 -I scripts/migration/lathe_restore.py "$a" --config "$CFG" --home "$H" --deploy-commit "${d2:0:12}" --apply
    step as-root 1 "BLOCKED" -- sudo /usr/bin/python3 -I scripts/migration/lathe_restore.py "$a" --config "$CFG" --home "$H" --deploy-commit "$d2" "${X[@]}" --apply
    # A real LinuxCNC realtime process: halrun with a loaded thread keeps rtapi_app up.
    # The check runs the no-write plan (a), so a missed block can never write.
    ( { echo "loadrt threads name1=rehearsal period1=1000000"; sleep 60; } | halrun > "$E/r6-halrun.txt" 2>&1 ) &
    for _ in $(seq 1 30); do pgrep -x rtapi_app >/dev/null && break; sleep 1; done
    if pgrep -x rtapi_app >/dev/null; then
        echo "running: $(pgrep -a -x rtapi_app)" | tee -a "$out"
        step linuxcnc-running 1 "BLOCKED" -- "${R[@]}" "${X[@]}"
    else
        echo "linuxcnc-running       NOT RUN: rtapi_app did not start" | tee -a "$out"; bad=1
    fi
    halrun -U >/dev/null 2>&1 || true; wait || true
    pgrep -x rtapi_app >/dev/null && { echo "rtapi_app still running" | tee -a "$out"; bad=1; }
    # Nothing may have been written by now.
    [ ! -e "$CFG/industry-cam.var" ] || { echo "UNEXPECTED: a file was written before the apply" | tee -a "$out"; bad=1; }
    # (b) interrupted apply: SIGKILL after the 3rd replacement (the module's own test hook), then resume.
    set +e
    /usr/bin/python3 -I -u -c 'import os, signal, sys
sys.path.insert(0, "scripts/migration")
import lathe_restore as r
def cp(stage, n):
    if stage == "replaced" and n >= 3:
        os.kill(os.getpid(), signal.SIGKILL)
r._crash_point = cp
sys.exit(r.main(sys.argv[1:]))' "$a" --config "$CFG" --home "$H" --deploy-commit "$d2" "${X[@]}" --apply --dispositions "$E/dispositions.json" \
        > "$E/r6-b-killed.txt" 2>&1
    rc=$?; set -e
    echo "b-killed               exit $rc (SIGKILL = 137) | $(grep -c '^  wrote' "$E/r6-b-killed.txt") file(s) written before the kill" | tee -a "$out"
    [ "$rc" = 137 ] && grep -q '^  wrote' "$E/r6-b-killed.txt" || bad=1
    echo "journal after the kill: $(ls -1 "$H"/.local/state/lathe-restore/*/ 2>&1 | tr '\n' ' ')" | tee -a "$out"
    step b-resume 0 "resumed from the journal" -- "${R[@]}" "${X[@]}" --apply --dispositions "$E/dispositions.json" --json "$E/r6-apply.json"
    grep -E '^(APPLIED|QUALIFIED|COPY COMPLETE)' "$E/r6-b-resume.txt" | tee -a "$out"
    total=$(sed -n 's/^Summary: \([0-9]*\) to write.*/\1/p' "$E/r6-a-plan.txt"); n=$(sed -n 's/^APPLIED: \([0-9]*\) file.*/\1/p' "$E/r6-b-resume.txt")
    echo "resume wrote $n of the plan's $total (so $(( total - n )) were written before the kill)" | tee -a "$out"
    [ -n "$n" ] && [ -n "$total" ] && [ "$n" -gt 0 ] && [ "$n" -lt "$total" ] || bad=1
    step b-repeat 0 "APPLIED: 0 file(s) written" -- "${R[@]}" "${X[@]}" --apply --dispositions "$E/dispositions.json"
    step b-no-dispositions 3 "COPY COMPLETE, NOT QUALIFIED." -- "${R[@]}" "${X[@]}" --apply
    # Drift after the restore: an edited restored file is refused, nothing written.
    f="$CFG/industry-cam.var"; cp -p "$f" /tmp/var.good; echo "5999 1.0" >> "$f"
    step drift-refused 3 "unexpected existing content" -- "${R[@]}" "${X[@]}" --apply --dispositions "$E/dispositions.json"
    cp -p /tmp/var.good "$f"
    # (c) the #72 verdicts on the restored state.
    set +e
    "${RP[@]}" --expect-identical --json "$E/restore-plan-strict.json" > "$E/restore-plan-strict.txt" 2>&1
    echo "strict (--expect-identical) exit $?: $(tail -1 "$E/restore-plan-strict.txt")" | tee -a "$out"
    "${RP[@]}" --qualify --dispositions "$E/dispositions.json" --json "$E/restore-plan-after.json" > "$E/restore-plan-after.txt" 2>&1
    rc=$?
    set -e
    echo "qualify with dispositions exit $rc: $(tail -1 "$E/restore-plan-after.txt")" | tee -a "$out"
    git -C "$CFG" status --porcelain | tee "$E/checkout-after-restore.txt"
    [ "$rc" = 0 ] || { bad=1; gap "6.1 qualification did not pass after the R6 restore (exit $rc)"; }
    [ "$bad" = 0 ] || gap "an R6 restore step did not behave as expected (restore-apply.txt)"
    [ "$bad" = 0 ]
    ;;

verdict-negatives)   # verdict-negatives D2 : #72's negative verdict cases (wp4/verdict-negative-cases.md)
    d2=${1:?}; cd "$CFG"
    a=$(ls "$EXT"/capture/lathe-state-*.tar.gz | grep -v INCOMPLETE | head -1)
    RP=(/usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$a" --require-sidecar
        --config "$CFG" --home "$H" --system-root / )
    D="$E/dispositions.json"; out="$E/verdict-negatives.txt"; : > "$out"; bad=0; w=/tmp/vn; rm -rf $w; mkdir -p $w
    vcase() {  # vcase NAME EXPECTED_EXIT EXPECTED_TEXT -- ARGS...
        local name=$1 want=$2 text=$3; shift 4
        set +e; "$@" > "$w/$name.txt" 2>&1; local rc=$?; set -e
        local j="-"; [ -s "$w/$name.json" ] && j=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("exit_code"), (d.get("qualification") or {}).get("passed"), (d.get("strict") or {}).get("passed"))' "$w/$name.json" 2>&1)
        local ok=PASS
        [ "$rc" = "$want" ] && grep -qF -- "$text" "$w/$name.txt" || { ok=FAIL; bad=1; }
        if [ "$j" != "-" ] && [ "${j%% *}" != "$rc" ]; then ok="FAIL(json exit_code $j != $rc)"; bad=1; fi
        printf '%-2s %-24s exit %-3s (want %s) json[exit q s]=%s %s | %s\n' "$name" "" "$rc" "$want" "$j" "$ok" "$(tail -1 "$w/$name.txt")" | tee -a "$out"
        cp "$w/$name.txt" "$E/verdict-$name.txt"
    }
    vcase 0 0 "QUALIFIED: restore matches" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions "$D" --json "$w/0.json"
    vcase 1 64 "--qualify needs --deploy-commit" -- "${RP[@]}" --qualify
    vcase 2 3 "matches-head-unpinned" -- "${RP[@]}" --expect-identical --json "$w/2.json"
    vcase 3 3 "NOT QUALIFIED" -- "${RP[@]}" --deploy-commit "$(git rev-parse HEAD~1)" --qualify --dispositions "$D" --json "$w/3.json"
    # 4: the old Bookworm launcher copied back over D2's
    root=$(ls -d "$H"/restore-work/lathe-state-*/ | head -1)
    ap=$(python3 -I -c 'import json,sys; print(next(e["archive_path"] for e in json.load(open(sys.argv[1]))["entries"] if e["target"].endswith("/display_gui.sh")))' "$E/restore-plan-before.json")
    cp "$root/$ap" display_gui.sh
    vcase 4 3 "deploy-modified [deploy]" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions "$D" --json "$w/4.json"
    git checkout -- display_gui.sh
    # 5: drift in a disposed manual target makes its disposition stale
    t=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); ts=[x["target"] for x in d]; print("/etc/default/grub" if "/etc/default/grub" in ts else next(x for x in ts if x.startswith("/etc/")))' "$D")
    sudo cp -p "$t" /tmp/vn-drift.bak; sudo sh -c "echo '# drift' >> '$t'"
    vcase 5 3 "disposition matches no current difference" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions "$D" --json "$w/5.json"
    sudo cp -p /tmp/vn-drift.bak "$t"
    echo "   (case 5 drifted $t, restored)" | tee -a "$out"
    python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); d[0]["by"]=""; json.dump(d,open(sys.argv[2],"w"))' "$D" $w/bad.json
    vcase 6 64 "by must be a non-blank string" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions $w/bad.json --json "$w/6.json"
    python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); json.dump(d+[d[0]],open(sys.argv[2],"w"))' "$D" $w/dup.json
    vcase 7 64 "duplicate target" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions $w/dup.json --json "$w/7.json"
    head -c -4096 "$a" > $w/bad.tar.gz; cp "$a.sha256" $w/bad.tar.gz.sha256 2>/dev/null || true
    vcase 8 1 "NOT QUALIFIED" -- /usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan $w/bad.tar.gz --require-sidecar \
        --config "$CFG" --home "$H" --system-root / --evidence-only --deploy-commit "$d2" --qualify --json "$w/8.json"
    vcase 0b 0 "QUALIFIED: restore matches" -- "${RP[@]}" --deploy-commit "$d2" --qualify --dispositions "$D" --json "$w/0b.json"   # state restored
    [ "$bad" = 0 ] || gap "a #72 negative verdict case did not behave as expected (verdict-negatives.txt)"
    [ "$bad" = 0 ]
    ;;

venv)   # 6.2 via the kit (offline-kit.md), WP2 builder
    cd "$CFG"
    if [ "${1:-}" = --after-workaround ]; then
        # REHEARSAL WORKAROUND, not a reviewed step: see rehearsal.md gap on pip check.
        mv "$H/.venvs/industry-cam" "$H/.venvs/industry-cam.failed-pipcheck"
        sudo apt-get purge -y apt-listchanges 2>&1 | tail -2
        gap "6.2 needed a workaround: build-venv.sh pip check failed on Debian's apt-listchanges (requires debconf); purged apt-listchanges and rebuilt"
    fi
    scripts/runtime/build-venv.sh --target "$H/.venvs/industry-cam" \
        --wheelhouse "$KIT/python/wheels" --hashes "$KIT/python/requirements-lathe-trixie.hashes.txt" \
        2>&1 | tee "$E/build-venv.log" | tail -15
    test "${PIPESTATUS[0]}" = 0
    ;;

venv-interrupt)   # a killed build is refused by the launchers and blocks a blind rebuild
    set +e +o pipefail
    cd "$CFG"
    t="$H/.venvs/industry-cam-interrupted"
    scripts/runtime/build-venv.sh --target "$t" --wheelhouse "$KIT/python/wheels" \
        --hashes "$KIT/python/requirements-lathe-trixie.hashes.txt" >"$E/venv-interrupt.log" 2>&1 &
    p=$!
    for _ in $(seq 1 120); do [ -e "$t/bin/pip" ] && break; sleep 1; done
    sleep 8; kill -9 "$p" 2>/dev/null || true; pkill -9 -f "$t/bin/python" || true; sleep 1
    {
        echo "after kill: marker=$( [ -e "$t/industry-cam-runtime.json" ] && echo present || echo absent ) BUILD-FAILED=$( [ -e "$t/BUILD-FAILED" ] && echo present || echo absent )"
        if INDUSTRY_CAM_VENV="$t" scripts/runtime/verify.sh --mode tests >/tmp/vi.txt 2>&1; then
            echo "UNEXPECTED: verify accepted the interrupted venv"
        else
            echo "verify refuses the interrupted venv:"; grep -m3 'FAIL' /tmp/vi.txt || tail -3 /tmp/vi.txt
        fi
        if scripts/runtime/build-venv.sh --target "$t" --wheelhouse "$KIT/python/wheels" \
                --hashes "$KIT/python/requirements-lathe-trixie.hashes.txt" >/tmp/vr.txt 2>&1; then
            echo "UNEXPECTED: rebuild over the interrupted target succeeded"
        else
            echo "rebuild into the same target refused:"; tail -2 /tmp/vr.txt
        fi
    } | tee "$E/venv-interrupt.txt"
    rm -rf "$t"
    ! grep -q UNEXPECTED "$E/venv-interrupt.txt"
    ;;

verify)   # 6.3
    cd "$CFG"
    QT_QPA_PLATFORM=offscreen scripts/runtime/verify.sh --mode full --json "$E/verify-full.json" 2>&1 | tee "$E/verify.txt" | tail -15
    test "${PIPESTATUS[0]}" = 0
    ;;

suite)   # 6.4 / 7.13
    cd "$CFG"
    set +e
    scripts/run_tests.sh > "$E/suite.txt" 2>&1; rc=$?
    PYTHONNOUSERSITE=1 "$H/.venvs/industry-cam/bin/python" -s -m validation.architecture_check > "$E/architecture.txt" 2>&1; arc=$?
    set -e
    tail -5 "$E/suite.txt"; tail -3 "$E/architecture.txt"
    echo "suite exit $rc; architecture exit $arc" | tee -a "$E/phase-notes.txt"
    exit "$rc"
    ;;

gui)   # 7.5 as far as a VM can: offline launch stays up 45 s; fonts resolve
    cd "$CFG"
    {
        fc-match 'JetBrains Mono'; fc-match 'Inter'
        set +e
        QT_QPA_PLATFORM=offscreen QT_FONT_DPI=96 timeout -k 10 45 ./launch_gui.sh > "$E/gui-launch.log" 2>&1
        rc=$?
        set -e
        echo "launch_gui.sh offscreen: exit $rc (124 = still running when stopped at 45 s)"
        tail -5 "$E/gui-launch.log"
    } 2>&1 | tee "$E/gui.txt"
    grep -qE 'exit (124|137)' "$E/gui.txt"
    ;;

inventory-after)   # I-rows a VM can produce, for comparison with the capture
    {
        cd "$CFG"
        echo "I1 $(sha256sum tool.tbl)"; echo "I2 $(sha256sum industry-cam.var)"
        echo "I4 HEAD $(git rev-parse HEAD) status: $(git status --porcelain | tr '\n' ' ')"
        echo "I6 $(sha256sum "$H/7i96s_7i85sd.bin")"
        echo "I13 $(uname -r) $(cat /etc/debian_version) $(dpkg-query -W -f='${Version}' linuxcnc-uspace) $(readlink -f "$H/.venvs/industry-cam/bin/python")"
        echo "I14 freeze-vs-lock:"; diff <("$H/.venvs/industry-cam/bin/python" -I -m pip freeze --local | sort -f) \
            <(grep -E '^[A-Za-z0-9_.-]+==' requirements-lathe-trixie.txt | sort -f) && echo "  equal"
        echo "I15 holds '$(apt-mark showhold)'; sources: $(ls /etc/apt/sources.list.d | tr '\n' ' ')"
        echo "I16 $(dpkg -S /usr/lib/linuxcnc/modules/xvernier.so 2>&1 | head -1)"
        echo "I20 ssh $(systemctl is-enabled ssh 2>&1)"
    } 2>&1 | tee "$E/inventory-after.txt"
    ;;

*) echo "unknown phase $phase" >&2; exit 2 ;;
esac
