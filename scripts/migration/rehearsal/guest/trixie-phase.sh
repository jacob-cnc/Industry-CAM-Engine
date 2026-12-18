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
    command -v git >/dev/null || gap "fresh netinst has no git: procedure 3.3 clones/verifies the checkout BEFORE the kit installs git"
    ;;

stage-checkout)   # stage-checkout D2_SHA : procedure 3.3, from the offline source copy
    d2=${1:?}
    mkdir -p "$H/linuxcnc/configs"
    if command -v git >/dev/null; then
        git clone -q --no-checkout "$EXT/source/industry-cam.bundle" "$CFG"
        git -C "$CFG" checkout -q --detach "$d2"
    else
        # No git yet: unpack the checkout copy WITH its .git (made by the host from
        # the same bundle); git verification follows once the kit has installed git.
        tar -xf "$EXT/source/industry-cam-checkout.tar" -C "$H/linuxcnc/configs"
        log "stage-checkout: no git on the fresh system; unpacked the checkout tarball, verification deferred to after the kit"
    fi
    ls -la "$CFG" | head -5
    ;;

verify-checkout)  # verify-checkout D2_SHA
    d2=${1:?}
    head=$(git -C "$CFG" rev-parse HEAD); st=$(git -C "$CFG" status --porcelain)
    echo "HEAD $head; porcelain: '${st}'" | tee "$E/checkout-verify.txt"
    [ "$head" = "$d2" ] && [ -z "$st" ]
    ;;

kit-simulate|kit-apply)  # kit-* ROOT_DIGEST
    root=${1:?}
    cd "$CFG"
    a=(); [ "$phase" = kit-apply ] && a=(--apply)
    sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" "${a[@]}" \
        2>&1 | tee "$E/$phase.log" | tail -25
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
    echo "--- documented recovery: dpkg --configure -a, then re-run" | tee -a "$E/kit-interrupt.txt"
    sudo rm -f /var/lib/dpkg/lock /var/lib/dpkg/lock-frontend /var/cache/apt/archives/lock
    sudo dpkg --configure -a >"$E/kit-interrupt-configure.log" 2>&1 || {
        echo "dpkg --configure -a failed:" | tee -a "$E/kit-interrupt.txt"; tail -20 "$E/kit-interrupt-configure.log" | tee -a "$E/kit-interrupt.txt"; }
    set +e
    sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" --apply \
        >"$E/kit-interrupt-3.log" 2>&1
    rc=$?
    tail -3 "$E/kit-interrupt-3.log" | tee -a "$E/kit-interrupt.txt"
    if [ "$rc" != 0 ]; then
        gap "after an interrupted kit install, the documented recovery (dpkg --configure -a, re-run) is not enough: $(sudo dpkg --audit 2>&1 | grep -B1 -A3 'reinstalled' | grep -E '^ [a-z0-9]' | awk '{print $1}' | sort -u | tr '\n' ' ')needs reinstalling and install-offline.sh refuses while dpkg --audit is not empty"
        echo "--- REHEARSAL REMEDY (not reviewed): dpkg -i the half-installed packages from the kit pool, then re-run" | tee -a "$E/kit-interrupt.txt"
        for p in $(sudo dpkg --audit 2>&1 | grep -E '^ [a-z0-9]' | awk '{print $1}' | sed 's/:amd64$//' | sort -u); do
            deb=$(ls "$KIT"/apt/repo/pool/"${p}"_*.deb 2>/dev/null | head -1)
            echo "  $p -> ${deb:-NOT IN KIT}" | tee -a "$E/kit-interrupt.txt"
            [ -n "$deb" ] && sudo dpkg -i "$deb" >>"$E/kit-interrupt-remedy.log" 2>&1
        done
        sudo dpkg --configure -a >>"$E/kit-interrupt-remedy.log" 2>&1
        sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$root" --apply \
            >"$E/kit-interrupt-4.log" 2>&1
        rc=$?
        tail -2 "$E/kit-interrupt-4.log" | tee -a "$E/kit-interrupt.txt"
    fi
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
    sudo apt-get install -y build-essential 2>&1 | tail -3 | tee "$E/halcompile.txt" || gap "phase 4 'sudo apt install build-essential' fails offline"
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

restore-verify)   # phase 5/6.1: verify the capture off its medium, extract, dry-run plan
    cd "$CFG"
    a=$(ls "$EXT"/capture/lathe-state-*.tar.gz | grep -v INCOMPLETE | head -1)
    /usr/bin/python3 -I scripts/migration/lathe_backup.py verify "$a" --require-sidecar 2>&1 | tail -5 | tee "$E/restore-verify.txt"
    rm -rf "$H/restore-work"; mkdir -m 700 "$H/restore-work"
    tar -xzf "$a" -C "$H/restore-work"
    /usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$a" --require-sidecar \
        --config "$CFG" --home "$H" --json "$E/restore-plan-before.json" > "$E/restore-plan-before.txt" 2>&1 || true
    sed -n '/^Summary/,$p' "$E/restore-plan-before.txt"
    ;;

restore-apply)
    cd "$CFG"
    root=$(ls -d "$H"/restore-work/lathe-state-*/ | head -1)
    /usr/bin/python3 -I "$H/rehearsal/guest/restore_apply.py" "$E/restore-plan-before.json" "$root" "$CFG" \
        "$E/restore-applied.json" 2>&1 | tee "$E/restore-apply.txt"
    set +e
    /usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$(ls "$EXT"/capture/lathe-state-*.tar.gz | head -1)" \
        --require-sidecar --config "$CFG" --home "$H" --expect-identical --json "$E/restore-plan-after.json" \
        > "$E/restore-plan-after.txt" 2>&1
    rc=$?
    set -e
    sed -n '/^Summary/,$p' "$E/restore-plan-after.txt"
    echo "restore-plan --expect-identical exit $rc" | tee -a "$E/restore-apply.txt"
    git -C "$CFG" status --porcelain | tee "$E/checkout-after-restore.txt"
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
