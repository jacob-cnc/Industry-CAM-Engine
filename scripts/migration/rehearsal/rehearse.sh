#!/bin/bash
# WP6 migration rehearsal driver. CI ONLY: a disposable GitHub runner with KVM.
# Never on the lathe. See docs/migration/rehearsal.md.
#
#   REHEARSAL_DIR=/mnt/rh scripts/migration/rehearsal/rehearse.sh STEP
#
# Steps, in order (each is one workflow step; state lives in REHEARSAL_DIR):
#   setup source kit before capture image install failures migrate rollback report
#
# What it rehearses on VMs: a fabricated Bookworm "lathe" captured with the
# reviewed capture script (phase 1.1) and imaged with procedure 1.3's raw
# fallback; the SAME disk reinstalled from the Debian 13 netinst (phase 2);
# phases 3-7 offline from the kit; failure recovery on a throwaway overlay; the
# rollback image restored to a spare disk and booted. VM evidence is never RT,
# latency, HAL-on-hardware, Mesa or machine qualification.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
step=${1:?step}
D2_FILE="$W/d2.sha"
G=/home/jacob/rehearsal/guest

case "$step" in

setup)
    sudo apt-get update -q
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
        qemu-system-x86 qemu-utils ovmf cloud-image-utils xorriso socat cpio gnupg e2fsprogs netpbm >/dev/null
    echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' \
        | sudo tee /etc/udev/rules.d/99-kvm4all.rules >/dev/null
    sudo udevadm control --reload-rules && sudo udevadm trigger --name-match=kvm && sudo udevadm settle || true
    { ls -l /dev/kvm; grep -m1 -o -E 'vmx|svm' /proc/cpuinfo; lsmod | grep kvm; } 2>&1 | tee "$EV/kvm.txt" || true
    [ -e /dev/kvm ] && [ ! -w /dev/kvm ] && sudo chmod 666 /dev/kvm
    test -w /dev/kvm || die "no usable /dev/kvm on this runner"
    sudo modprobe nbd max_part=8
    ssh-keygen -q -t ed25519 -N '' -f "$SSHKEY"
    { nproc; free -g; df -h "$W"; qemu-system-x86_64 --version | head -1; } | tee "$EV/runner.txt"
    ;;

source)   # the rehearsal source tree (D2 stand-in), reproducible merge of pinned heads
    rm -rf "$W/src"
    git clone -q "$GITHUB_WORKSPACE" "$W/src"
    cd "$W/src"
    for k in CANDIDATE WP2 WP4 WP5 WP7 LIVE; do
        sha=$(src_get "$k")
        git cat-file -e "$sha^{commit}" 2>/dev/null || git fetch -q origin "$sha" \
            || git fetch -q https://github.com/jacob-cnc/Industry-CAM-Engine.git "$sha"
        git cat-file -e "$sha^{commit}"
    done
    git checkout -q --detach "$(src_get CANDIDATE)"
    export GIT_AUTHOR_NAME=rehearsal GIT_AUTHOR_EMAIL=rehearsal@invalid GIT_COMMITTER_NAME=rehearsal \
        GIT_COMMITTER_EMAIL=rehearsal@invalid GIT_AUTHOR_DATE='2026-12-18T00:00:00Z' GIT_COMMITTER_DATE='2026-12-18T00:00:00Z'
    for k in WP2 WP4 WP5 WP7; do
        git merge -q --no-ff --no-edit -m "rehearsal: merge $k $(src_get "$k")" "$(src_get "$k")"
    done
    git rev-parse HEAD > "$D2_FILE"
    git branch -f rehearsal/d2 HEAD
    git branch -f rehearsal/live "$(src_get LIVE)"
    mkdir -p "$W/external-root/source" "$W/external-root/capture"
    git bundle create -q "$W/external-root/source/industry-cam.bundle" rehearsal/d2 rehearsal/live
    # The procedure's own blocks, extracted once from the stand-in's procedure.md.
    # Kept on the external medium under rehearsal-blocks/ (a rehearsal convenience).
    B="$W/external-root/rehearsal-blocks"; mkdir -p "$B"
    X() { python3 -I "$HERE/extract_block.py" "$W/src/docs/migration/procedure.md" "$1" > "$B/$2"; }
    X "After the owner confirms the above" 1.3-raw-image.sh
    X "After the owner confirms the exact target disk" 1.4-raw-restore.sh
    X "**Before migration day, on a trusted networked machine**" 3.3-phase0-tarball.sh
    X "**On the new install, as jacob, LinuxCNC not installed yet:**" 3.3-unpack-tarball.sh
    X "**Immediately after the kit apply passes**" 3.3-verify-after-kit.sh
    cp -r "$B" "$EV/"
    # Phase 0 tarball, the procedure's block with ONE substitution: the D2 stand-in
    # exists only in the bundle, so it is cloned from there instead of GitHub.
    sed 's#https://github.com/jacob-cnc/Industry-CAM-Engine#'"$W/external-root/source/industry-cam.bundle"'#' \
        "$B/3.3-phase0-tarball.sh" > "$W/phase0-tarball.sh"
    grep -q industry-cam.bundle "$W/phase0-tarball.sh" || die "phase 0 tarball block: clone URL not found"
    D2="$(cat "$D2_FILE")" OUT="$W/external-root/source" bash "$W/phase0-tarball.sh" 2>&1 | tail -3 | tee "$EV/phase0-tarball.txt"
    test "${PIPESTATUS[0]}" = 0 || die "phase 0 tarball block"
    awk '{print $1}' "$EV/phase0-tarball.txt" | tail -1 > "$W/tarball.sha256"
    grep -qE '^[0-9a-f]{64}$' "$W/tarball.sha256" || die "phase 0 tarball digest not printed"
    {
        echo "D2 stand-in (rehearsal merge, NOT D2): $(cat "$D2_FILE")"
        for k in CANDIDATE WP2 WP4 WP5 WP7 LIVE MILL; do echo "$k $(src_get "$k")"; done
        git log --oneline -5
    } | tee "$EV/source.txt"
    ;;

kit)   # WP5 build-kit.sh from the rehearsal tree, then a KIT disk
    rm -rf "$W/mill" "$W/out"
    git init -q "$W/mill"
    git -C "$W/mill" fetch -q --depth 1 https://github.com/jacob-cnc/Mach3-to-LinuxCNC "$(src_get MILL)"
    git -C "$W/mill" checkout -q FETCH_HEAD
    timed kit-build "$W/src/scripts/migration/offline-kit/build-kit.sh" "$W/out" "$W/mill" > "$EV/kit-build.log" 2>&1 \
        || { tail -40 "$EV/kit-build.log"; die "kit build"; }
    cp "$W/out/kit.ROOT-DIGEST" "$EV/"
    cp "$W/out/kit/KIT-INFO.json" "$EV/" 2>/dev/null || true
    # The kit is written by a root container; the KIT disk keeps root ownership.
    sudo mkdir -p "$W/kitroot" && sudo mv "$W/out/kit" "$W/kitroot/kit"
    kib=$(sudo du -sk "$W/kitroot" | cut -f1)
    truncate -s $(( (kib * 12 / 10 + 262144) * 1024 )) "$W/vm/kit.raw"
    sudo mkfs.ext4 -q -L KIT -d "$W/kitroot" "$W/vm/kit.raw"
    say "kit root digest $(cat "$EV/kit.ROOT-DIGEST"), $(sudo du -sh "$W/kitroot" | cut -f1)"
    ;;

before)   # a Bookworm VM shaped like the lathe
    cd "$W/vm"
    base=https://cloud.debian.org/images/cloud/bookworm/latest
    curl -fsSLO "$base/debian-12-genericcloud-amd64.qcow2"
    curl -fsSL "$base/SHA512SUMS" | grep ' debian-12-genericcloud-amd64.qcow2$' | sha512sum -c -
    qemu-img convert -O qcow2 debian-12-genericcloud-amd64.qcow2 lathe.qcow2
    qemu-img resize -q lathe.qcow2 32G
    cat > user-data <<EOF
#cloud-config
hostname: lathe
fqdn: lathe
manage_etc_hosts: true
users:
  - name: jacob
    groups: [sudo, dialout, audio, video, plugdev]
    shell: /bin/bash
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    ssh_authorized_keys: ["$(cat "$SSHKEY.pub")"]
package_update: true
packages: [git, ethtool, pciutils, iproute2, python3, python3-pip, python3-pyqt5, rsync]
runcmd:
  - touch /etc/rehearsal-vm
EOF
    cat > network-config <<'EOF'
version: 2
ethernets:
  enp2s0: {dhcp4: true}
EOF
    printf 'instance-id: rehearsal-lathe\nlocal-hostname: lathe\n' > meta-data
    cloud-localds --network-config=network-config seed.img user-data meta-data
    truncate -s 8G external.raw
    mkfs.ext4 -q -L EXTERNAL -d "$W/external-root" external.raw
    cp /usr/share/OVMF/OVMF_VARS_4M.fd before-vars.fd
    boot_before() { vm_start before-1 before-vars.fd online lathe.qcow2 seed.img external.raw && vm_wait_ssh 900 \
        && { vssh 'cloud-init status --wait >/dev/null; cloud-init status' || true; } \
        && vssh 'sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q network-manager >/dev/null && sudo adduser -q jacob netdev && systemctl is-active NetworkManager && dpkg-query -W network-manager git python3-pyqt5'; }
    timed before-boot boot_before
    vscp -q -r "$HERE" jacob@127.0.0.1:/home/jacob/rehearsal
    vssh "sudo mkdir -p /media/external && sudo mount LABEL=EXTERNAL /media/external && sudo chown jacob: /media/external/capture"
    timed before-seed vssh "bash $G/seed-bookworm-lathe.sh /media/external/source/industry-cam.bundle $(src_get LIVE)" \
        2>&1 | tee "$EV/before-seed.txt"
    vm_reboot
    vssh "sudo mount LABEL=EXTERNAL /media/external; nmcli -f NAME,DEVICE con show --active; ip -br addr; ip route" | tee "$EV/before-network.txt"
    grep -q 'Mesa 7i96s' "$EV/before-network.txt" || die "before VM: Mesa profile not active"
    ;;

capture)   # phase 1.1 with the staged reviewed capture script (D2 stand-in's copy)
    vssh "rm -rf ~/staged && mkdir ~/staged && cd ~/staged && git clone -q --no-checkout /media/external/source/industry-cam.bundle d2 && \
          git -C d2 checkout -q --detach $(cat "$D2_FILE") -- && cp -r d2/scripts/migration . && rm -rf d2"
    vssh "bash $G/inventory-i1-i6.sh ~/linuxcnc/configs/industry-cam $(src_get LIVE) $(cat "$D2_FILE")" \
        | tee "$EV/inventory-before.txt"
    set +e
    timed phase1.1-capture vssh 'CONFIG_DIR="$HOME/linuxcnc/configs/industry-cam" bash ~/staged/migration/capture-lathe-state.sh /media/external/capture' \
        > "$EV/capture.log" 2>&1
    rc=$?
    set -e
    tail -15 "$EV/capture.log"
    [ "$rc" = 0 ] || die "capture exit $rc"
    vssh 'ls -la /media/external/capture; sync'
    vm_poweroff
    # Off-machine verification of the copy on the external drive (host Python).
    sudo mkdir -p "$W/extmnt" && sudo mount -o ro,loop "$W/vm/external.raw" "$W/extmnt"
    a=$(sudo sh -c "ls $W/extmnt/capture/lathe-state-*.tar.gz" | head -1)
    timed phase1.1-offmachine-verify sudo python3 -I "$W/src/scripts/migration/lathe_backup.py" verify "$a" --require-sidecar \
        2>&1 | tail -5 | tee "$EV/capture-verify.txt"
    sudo du -h "$a" | tee -a "$EV/capture-verify.txt"
    sudo umount "$W/extmnt"
    ;;

image)   # phase 1.3 raw fallback, the procedure's own block, on the powered-off disk
    sudo qemu-nbd --connect=/dev/nbd0 -f qcow2 "$W/vm/lathe.qcow2"
    sleep 2
    mkdir -p "$W/imgstore" && sudo mount --bind "$W/imgstore" "$W/imgstore" && sudo chown "$USER" "$W/imgstore"
    cp "$W/external-root/rehearsal-blocks/1.3-raw-image.sh" "$W/image-block.sh"
    export SOURCE=/dev/nbd0 EXTERNAL_DIR="$W/imgstore"
    # Phase 1 identity record, kept OUTSIDE the image directory (1.4 EXPECT_BYTES).
    lsblk -bdno SIZE /dev/nbd0 | tr -d ' ' > "$W/source-bytes.identity"
    echo "source disk bytes (lsblk -bdno SIZE): $(cat "$W/source-bytes.identity")" | tee "$EV/source-identity.txt"
    { lsblk -o NAME,TYPE,SIZE,MODEL,SERIAL,MOUNTPOINTS /dev/nbd0; swapon --show; findmnt --mountpoint "$EXTERNAL_DIR"; df -h "$EXTERNAL_DIR"; } \
        | tee "$EV/image-preflight.txt"
    timed phase1.3-raw-image bash "$W/image-block.sh" 2>&1 | grep -v '^[0-9]* bytes' | tail -5 | tee "$EV/image.txt"
    grep -q 'Verified raw image' "$EV/image.txt" || die "raw image block did not verify"
    sudo umount "$W/imgstore" && sudo mount --bind "$W/imgstore" "$W/imgstore"
    d=$(ls -d "$W"/imgstore/lathe-image.*/ | head -1)
    (cd "$d" && timed phase1.3-remount-checksum sha256sum -c SHA256SUMS) | tee -a "$EV/image.txt"
    ls -la "$d" | tee -a "$EV/image.txt"
    sudo qemu-nbd --disconnect /dev/nbd0
    ;;

install)   # phase 2: Debian 13 netinst onto the SAME disk, LAN on (owner decision)
    cd "$W/vm"
    base=https://cdimage.debian.org/debian-cd/current/amd64/iso-cd
    curl -fsSLO "$base/SHA256SUMS" && curl -fsSLO "$base/SHA256SUMS.sign"
    iso=$(grep -o 'debian-13[.0-9]*-amd64-netinst.iso' SHA256SUMS | head -1)
    [ -n "$iso" ] || die "no Debian 13 netinst in $base"
    export GNUPGHOME="$W/gnupg"; mkdir -p -m 700 "$GNUPGHOME"
    gpg -q --keyserver hkps://keyring.debian.org --recv-keys DF9B9C49EAA9298432589D76DA87E80D6294BE9B \
        || gpg -q --keyserver hkps://keyserver.ubuntu.com --recv-keys DF9B9C49EAA9298432589D76DA87E80D6294BE9B
    gpg --verify SHA256SUMS.sign SHA256SUMS 2>&1 | tee "$EV/iso-verify.txt"
    grep -q 'Good signature' "$EV/iso-verify.txt" && grep -q 'DF9B 9C49 EAA9 2984 3258  9D76 DA87 E80D 6294 BE9B' "$EV/iso-verify.txt"
    curl -fsSLO "$base/$iso"
    grep " $iso\$" SHA256SUMS | sha256sum -c - | tee -a "$EV/iso-verify.txt"
    xorriso -osirrox on -indev "$iso" -extract /install.amd/vmlinuz vmlinuz -extract /install.amd/initrd.gz initrd.gz 2>/dev/null
    rm -rf pre && mkdir pre && cp "$HERE/preseed-trixie.cfg" pre/preseed.cfg && cp "$SSHKEY.pub" pre/rehearsal_authorized_keys
    cat initrd.gz > initrd-preseed.gz && (cd pre && find . | cpio -H newc -o --quiet | gzip) >> initrd-preseed.gz
    cp /usr/share/OVMF/OVMF_VARS_4M.fd trixie-vars.fd
    VM_EXTRA=(-kernel vmlinuz -initrd initrd-preseed.gz -drive "file=$iso,media=cdrom,readonly=on"
              -append "auto=true priority=critical locale=en_US.UTF-8 keymap=us preseed/file=/preseed.cfg netcfg/choose_interface=enp2s0 console=ttyS0,115200n8 --- console=ttyS0,115200n8")
    echo "$iso" > "$EV/iso.txt"
    run_install() { vm_start install trixie-vars.fd online lathe.qcow2 && vm_wait_exit 5400; }
    timed phase2-install run_install
    VM_EXTRA=()
    grep -E 'Debian GNU/Linux|tasksel|Installation complete|ERROR|error' "$EV/serial-install.log" | tail -15 || true
    ;;

failures)   # recovery rehearsals on a throwaway overlay of the fresh install
    cd "$W/vm"
    qemu-img create -q -f qcow2 -b lathe.qcow2 -F qcow2 fail.qcow2
    cp trixie-vars.fd fail-vars.fd
    root=$(cat "$EV/kit.ROOT-DIGEST")
    vm_start failures fail-vars.fd offline fail.qcow2 kit.raw external.raw
    vm_wait_ssh 600
    vscp -q -r "$HERE" jacob@127.0.0.1:/home/jacob/rehearsal
    P="bash $G/trixie-phase.sh"
    vssh "$P mount-media && $P stage-checkout $(cat "$D2_FILE") $(cat "$W/tarball.sha256")"
    timed failure-kit-interrupt-recover vssh "$P kit-interrupt $root" || say "kit interruption rehearsal FAILED (see evidence)"
    timed failure-venv-interrupt vssh "$P venv-interrupt" || say "venv interruption rehearsal FAILED (see evidence)"
    mkdir -p "$EV/failures" && vscp -q -r jacob@127.0.0.1:/home/jacob/evidence/. "$EV/failures/" || true
    vm_poweroff
    rm -f fail.qcow2 fail-vars.fd
    ;;

migrate)   # phases 3-7 on the real reinstalled disk, offline
    cd "$W/vm"
    root=$(cat "$EV/kit.ROOT-DIGEST"); d2=$(cat "$D2_FILE")
    P="bash $G/trixie-phase.sh"
    first_boot() { vm_start trixie-1 trixie-vars.fd offline lathe.qcow2 kit.raw external.raw && vm_wait_ssh 600; }
    timed first-boot first_boot
    vscp -q -r "$HERE" jacob@127.0.0.1:/home/jacob/rehearsal
    vm_screendump "$EV/first-boot-display.ppm"
    rc=0
    sync_ev() { mkdir -p "$EV/trixie" && timeout 120 scp "${ssh_opts[@]/-p/-P}" -q -r jacob@127.0.0.1:/home/jacob/evidence/. "$EV/trixie/" 2>/dev/null || true; }
    # Each phase has a wall-clock limit, so one hang cannot eat the job; evidence
    # is copied off after every phase.
    run() { timed "$1" timeout -k 30 "${LIMIT:-1200}" ssh "${ssh_opts[@]}" jacob@127.0.0.1 "$P ${*:2}" || { rc=1; say "phase $1 FAILED"; }; sync_ev; }
    run media mount-media
    run prereq prereq
    run order2-phase3.3-stage-checkout stage-checkout "$d2" "$(cat "$W/tarball.sha256")"
    run order3-kit-simulate kit-simulate "$root"
    run order3-kit-apply kit-apply "$root"
    # The "Migration-day order (offline)" list at the head of procedure phase 3 (#70).
    run order4-phase3.3-git-checks verify-checkout "$d2"
    run order4-git-check-refusals verify-checkout-refusals "$d2"
    run order3-kit-apply-repeat kit-apply "$root" -repeat
    run order5-phase3.1-checks checks31
    run order6-phase3.2-grub grub
    run order7-capture-verify-extract capture-extract
    run order7-phase3.3-network network
    run order7-phase3.3-tuning tuning
    timed order8-reboot vm_reboot
    run media-2 mount-media
    run order8-phase3.4-7.1-checks after-reboot
    run order9-phase4-checks-halcompile halcompile
    run order10-phase5-items phase5-items
    run order11-phase6.1-dry-run restore-verify "$d2"
    run order11-phase6.1-restore-qualify restore-apply "$d2"
    run order11-phase6.1-verdict-negatives verdict-negatives "$d2"
    run phase6.2-venv venv || true
    if ! vssh "test -e /home/jacob/.venvs/industry-cam/industry-cam-runtime.json"; then
        run phase6.2-venv-after-workaround venv --after-workaround
    fi
    run phase6.3-verify verify
    LIMIT=3000 run phase6.4-suite suite
    run phase7.5-gui gui
    run inventory-after inventory-after
    vssh "bash $G/inventory-i1-i6.sh ~/linuxcnc/configs/industry-cam $(src_get LIVE) $d2" > "$EV/inventory-after-i1-i6.txt" 2>&1 || true
    python3 -I "$HERE/compare_inventory.py" "$EV/inventory-before.txt" "$EV/inventory-after-i1-i6.txt" | tee "$EV/inventory-compare.txt" || rc=1
    mkdir -p "$EV/trixie" && vscp -q -r jacob@127.0.0.1:/home/jacob/evidence/. "$EV/trixie/" || true
    vm_screendump "$EV/final-display.ppm"
    vm_poweroff
    exit "$rc"
    ;;

rollback)   # the rollback: restore the phase 1.3 image to a SPARE disk, boot it, check
    cd "$W/vm"
    d=$(ls -d "$W"/imgstore/lathe-image.*/ | head -1)
    export EXPECT_BYTES; EXPECT_BYTES=$(cat "$W/source-bytes.identity")
    cp "$W/external-root/rehearsal-blocks/1.4-raw-restore.sh" "$W/restore-block.sh"
    timed phase1.4-refusals bash "$HERE/restore-refusals.sh" "$W" "${d%/}" "$W/restore-block.sh" "$EV" \
        || say "1.4 refusal cases: at least one NOT refused as expected (see restore-refusals.txt)"
    # The spare is LARGER than the source (34 vs 32 GiB), as a real spare usually is.
    qemu-img create -q -f qcow2 spare.qcow2 34G
    # Zero runs are not stored in the qcow2 (the image is mostly zeros); every
    # byte is still written and compared through the block device.
    sudo qemu-nbd --connect=/dev/nbd1 -f qcow2 --discard=unmap --detect-zeroes=unmap spare.qcow2; sleep 2
    sudo mount -o remount,bind,ro "$W/imgstore"     # 1.4: the image medium is mounted read-only
    export TARGET=/dev/nbd1 IMAGE_DIR="${d%/}"
    { lsblk -o NAME,TYPE,SIZE,MODEL,SERIAL,MOUNTPOINTS; swapon --show; findmnt --mountpoint "$IMAGE_DIR" || findmnt --target "$IMAGE_DIR"; } \
        > "$EV/restore-preflight.txt" 2>&1 || true
    echo "block started $(date -Is)" > "$EV/restore.log"
    timed phase1.4-raw-restore bash "$W/restore-block.sh" >> "$EV/restore.log" 2>&1 || true
    grep -E '^block started|^PREFLIGHT|^WRITE|^Restored|STOP|OK$|^[a-z]+:' "$EV/restore.log" | tail -12 | tee "$EV/restore.txt"
    sudo qemu-nbd --disconnect /dev/nbd1
    grep -q 'Restored and compared' "$EV/restore.txt" || die "procedure 1.4 restore block did not complete"
    cp /usr/share/OVMF/OVMF_VARS_4M.fd spare-vars.fd   # a new disk's firmware has no boot entry yet
    rb_boot() { vm_start rollback spare-vars.fd offline spare.qcow2 && vm_wait_ssh 600; }
    timed rollback-boot rb_boot
    timed rollback-checks vssh "bash $G/inventory-i1-i6.sh ~/linuxcnc/configs/industry-cam $(src_get LIVE) $(cat "$D2_FILE")" \
        > "$EV/inventory-rollback.txt"
    vssh 'echo "os $(cat /etc/debian_version) kernel $(uname -r)"; nmcli -f NAME,DEVICE con show --active; ip route get 192.168.1.121' \
        | tee "$EV/rollback-system.txt"
    vm_poweroff
    if diff <(grep '^I' "$EV/inventory-before.txt") <(grep '^I' "$EV/inventory-rollback.txt"); then
        say "rollback: I1, I2, I4, I6 equal the phase 1 values"
    else
        die "rollback inventory differs from phase 1"
    fi
    ;;

report)
    python3 -I "$HERE/report.py" "$EV" | tee "$EV/report.md"
    [ -n "${GITHUB_STEP_SUMMARY:-}" ] && cat "$EV/report.md" >> "$GITHUB_STEP_SUMMARY"
    for f in "$EV"/*.ppm; do [ -e "$f" ] && pnmtopng "$f" > "${f%.ppm}.png" 2>/dev/null && rm -f "$f"; done
    ;;

*) die "unknown step $step" ;;
esac
