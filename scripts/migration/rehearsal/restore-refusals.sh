#!/bin/bash
# REHEARSAL ONLY: procedure 1.4's restore block must refuse, writing nothing,
# in each failure case Codex asked for (#70 review). Each case runs the block
# exactly as extracted against a disposable 256 MiB target on /dev/nbd2 and
# hashes the WHOLE target before and after.
#
#   restore-refusals.sh WORKDIR IMAGE_DIR BLOCK EVIDENCE_DIR   (EXPECT_BYTES in env)
set -euo pipefail
W=$1 IMG=$2 BLOCK=$3 EV=$4
: "${EXPECT_BYTES:?}"
R="$W/refusals"; rm -rf "$R"; mkdir -p "$R/stub" "$R/mnt"
out="$EV/restore-refusals.txt"; : > "$out"
qemu-img create -q -f qcow2 "$R/target.qcow2" 256M
sudo qemu-nbd --connect=/dev/nbd2 -f qcow2 "$R/target.qcow2"; sleep 2
sudo dd if=/dev/urandom of=/dev/nbd2 bs=1M count=256 status=none conv=fsync
thash() { sudo sha256sum /dev/nbd2 | cut -c1-64; }

# Image directories: the real one read-only, an rw bind of it, and a copy whose
# SHA256SUMS is cut to one line (symlinked image: no image bytes are copied).
sudo mount --bind "$IMG" "$IMG" && sudo mount -o remount,bind,ro "$IMG"
sudo mkdir -p "$R/rw" && sudo mount --bind "$IMG" "$R/rw" && sudo mount -o remount,bind,rw "$R/rw"   # same files, rw mount
mkdir "$R/short" && ln -s "$IMG/disk.img.gz" "$R/short/disk.img.gz" && cp "$IMG/SOURCE-BYTES" "$R/short/" \
    && head -1 "$IMG/SHA256SUMS" > "$R/short/SHA256SUMS"
sudo mount --bind "$R/short" "$R/short" && sudo mount -o remount,bind,ro "$R/short"
printf '#!/bin/sh\necho "swapon: stub failure (rehearsal)" >&2\nexit 2\n' > "$R/stub/swapon"; chmod +x "$R/stub/swapon"

fails=0
case_run() {  # case_run NAME EXPECTED_STOP_TEXT [env assignments...] -- prepared by caller
    local name=$1 want=$2; shift 2
    local before after rc
    before=$(thash)
    set +e
    env TARGET=/dev/nbd2 "$@" bash "$BLOCK" > "$R/$name.log" 2>&1
    rc=$?
    set -e
    after=$(thash)
    local stop; stop=$(grep -m1 -E 'STOP|stub failure|FAILED|WARNING' "$R/$name.log" || tail -1 "$R/$name.log")
    local verdict=REFUSED
    if [ "$rc" = 0 ] || grep -q '^WRITING' "$R/$name.log" || [ "$before" != "$after" ]; then verdict=NOT-REFUSED; fails=$((fails+1)); fi
    if [ -n "$want" ] && ! grep -qF "$want" "$R/$name.log"; then verdict="$verdict(unexpected-reason)"; fails=$((fails+1)); fi
    printf '%-22s exit %-3s %-12s before %s after %s | %s\n' "$name" "$rc" "$verdict" "${before:0:16}" "${after:0:16}" "$stop" | tee -a "$out"
}

case_run failed-probe   "stub failure"                      IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES" PATH="$R/stub:$PATH"
case_run short-manifest "SHA256SUMS MUST HOLD EXACTLY 2"    IMAGE_DIR="$R/short" EXPECT_BYTES="$EXPECT_BYTES"
case_run bytes-mismatch "!= recorded"                        IMAGE_DIR="$IMG" EXPECT_BYTES=$((EXPECT_BYTES + 512))
case_run rw-medium      "NOT MOUNTED READ-ONLY"              IMAGE_DIR="$R/rw" EXPECT_BYTES="$EXPECT_BYTES"
# Mounted target: a filesystem on the target, mounted read-only (no journal replay).
sudo mkfs.ext4 -q -F /dev/nbd2 && sudo mount -o ro,noload /dev/nbd2 "$R/mnt"
case_run mounted-target "TARGET HAS MOUNTED FILESYSTEMS"     IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES"
sudo umount "$R/mnt"
# Swap-active target.
sudo mkswap -q /dev/nbd2 >/dev/null 2>&1 || sudo mkswap /dev/nbd2 >/dev/null; sudo swapon /dev/nbd2
# lsblk lists active swap as MOUNTPOINTS "[SWAP]", so the mount probe may stop first.
case_run swap-target    "TARGET HAS"                        IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES"
sudo swapoff /dev/nbd2

sudo umount "$R/short" "$R/rw" "$IMG"
sudo qemu-nbd --disconnect /dev/nbd2
cp "$R"/*.log "$EV/" 2>/dev/null || true
echo "refusal cases not refused as expected: $fails" | tee -a "$out"
[ "$fails" = 0 ]
