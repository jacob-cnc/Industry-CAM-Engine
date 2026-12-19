#!/bin/bash
# REHEARSAL ONLY: procedure 1.4's restore block must refuse, writing nothing,
# in each failure case Codex asked for (#70 review). Each case runs the block
# exactly as extracted against a disposable target on /dev/nbd2 that is LARGER
# than the source (so no case can stop merely on "target smaller"). Unchanged
# target = the same sha256 of its whole qcow2 backing file and of its first
# 64 MiB (random marker, where any restore write starts) before and after.
#
#   restore-refusals.sh WORKDIR IMAGE_DIR BLOCK EVIDENCE_DIR   (EXPECT_BYTES in env)
set -euo pipefail
W=$1 IMG=$2 BLOCK=$3 EV=$4
: "${EXPECT_BYTES:?}"
R="$W/refusals"; rm -rf "$R"; mkdir -p "$R/stub" "$R/mnt"
out="$EV/restore-refusals.txt"; : > "$out"
qemu-img create -q -f qcow2 "$R/target.qcow2" $(( EXPECT_BYTES / 1048576 + 2048 ))M
sudo qemu-nbd --connect=/dev/nbd2 -f qcow2 "$R/target.qcow2"; sleep 2
mark() { sudo dd if=/dev/urandom of=/dev/nbd2 bs=1M count=64 status=none conv=fsync; }
mark
thash() { sync; echo "$(sudo sha256sum "$R/target.qcow2" | cut -c1-12)/$(sudo head -c 64M /dev/nbd2 | sha256sum | cut -c1-12)"; }

# Image directories: the real one read-only, an rw bind of it, and a copy whose
# SHA256SUMS is cut to one line (symlinked image: no image bytes are copied).
sudo mount --bind "$IMG" "$IMG" && sudo mount -o remount,bind,ro "$IMG"
sudo mkdir -p "$R/rw" && sudo mount --bind "$IMG" "$R/rw" && sudo mount -o remount,bind,rw "$R/rw"   # same files, rw mount
mkdir "$R/short" && ln -s "$IMG/disk.img.gz" "$R/short/disk.img.gz" && cp "$IMG/SOURCE-BYTES" "$R/short/" \
    && head -1 "$IMG/SHA256SUMS" > "$R/short/SHA256SUMS"
sudo mount --bind "$R/short" "$R/short" && sudo mount -o remount,bind,ro "$R/short"
# Valid-but-wrong and damaged gzip streams (#70 decompressed-size check). Each
# directory keeps the ORIGINAL SOURCE-BYTES and gets a regenerated, matching
# two-line SHA256SUMS, so only the decompression pass can catch it.
gz="$IMG/disk.img.gz"; gzbytes=$(stat -c %s "$gz"); bytes=$(cat "$IMG/SOURCE-BYTES")
mk() { mkdir -p "$R/$1" && cp "$IMG/SOURCE-BYTES" "$R/$1/"; }
mk gz-short;   gzip -dc "$gz" | head -c $(( bytes - 1 )) | gzip -1 > "$R/gz-short/disk.img.gz" || true
mk gz-long;    { cat "$gz"; printf x | gzip -1; } > "$R/gz-long/disk.img.gz"         # a second gzip member
mk gz-trunc;   head -c $(( gzbytes - 4096 )) "$gz" > "$R/gz-trunc/disk.img.gz"
mk gz-corrupt; cp "$gz" "$R/gz-corrupt/disk.img.gz"
printf '\xa5' | dd of="$R/gz-corrupt/disk.img.gz" bs=1 seek=$(( gzbytes / 2 )) conv=notrunc status=none
for v in gz-short gz-long gz-trunc gz-corrupt; do
    (cd "$R/$v" && sha256sum disk.img.gz SOURCE-BYTES > SHA256SUMS)
    sudo mount --bind "$R/$v" "$R/$v" && sudo mount -o remount,bind,ro "$R/$v"
    echo "$v: $(stat -c %s "$R/$v/disk.img.gz") bytes compressed, SOURCE-BYTES $(cat "$R/$v/SOURCE-BYTES")" >> "$out.inputs"
done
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
    local stop; stop=$(grep -m1 -E 'STOP|stub failure|FAILED|WARNING|cmp:' "$R/$name.log" || tail -1 "$R/$name.log")
    local verdict=REFUSED
    if [ "$rc" = 0 ] || grep -qE '^(WRITING|WRITE start)' "$R/$name.log" || [ "$before" != "$after" ]; then verdict=NOT-REFUSED; fails=$((fails+1)); fi
    if [ -n "$want" ] && ! grep -qE "$want" "$R/$name.log"; then verdict="$verdict(unexpected-reason)"; fails=$((fails+1)); fi
    # The decompression cases must stop INSIDE the decompression pass, not at an earlier probe.
    if [ "${name#gz-}" != "$name" ] && ! grep -q '^PREFLIGHT decompress start' "$R/$name.log"; then
        verdict="$verdict(stopped-before-decompress)"; fails=$((fails+1)); fi
    printf '%-22s exit %-3s %-12s before %s after %s | %s\n' "$name" "$rc" "$verdict" "${before:0:16}" "${after:0:16}" "$stop" | tee -a "$out"
}

case_run failed-probe   "stub failure"                      IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES" PATH="$R/stub:$PATH"
case_run short-manifest "SHA256SUMS MUST HOLD EXACTLY 2"    IMAGE_DIR="$R/short" EXPECT_BYTES="$EXPECT_BYTES"
case_run bytes-mismatch "!= recorded"                        IMAGE_DIR="$IMG" EXPECT_BYTES=$((EXPECT_BYTES + 512))
case_run rw-medium      "NOT MOUNTED READ-ONLY"              IMAGE_DIR="$R/rw" EXPECT_BYTES="$EXPECT_BYTES"
# Expected STOP lines from #70 (1ccfe3c). A corrupted byte may also leave a
# clean gzip of a different length; either line is a correct refusal, logged.
case_run gz-short-1-byte "^IMAGE DECOMPRESSES TO $(( bytes - 1 )) BYTES, NOT $bytes - STOP$"  IMAGE_DIR="$R/gz-short" EXPECT_BYTES="$EXPECT_BYTES"
case_run gz-long-1-byte  "^IMAGE DECOMPRESSES TO $(( bytes + 1 )) BYTES, NOT $bytes - STOP$"  IMAGE_DIR="$R/gz-long" EXPECT_BYTES="$EXPECT_BYTES"
case_run gz-truncated    "^IMAGE DOES NOT DECOMPRESS CLEANLY - STOP$"                          IMAGE_DIR="$R/gz-trunc" EXPECT_BYTES="$EXPECT_BYTES"
case_run gz-corrupt      "^IMAGE DOES NOT DECOMPRESS CLEANLY - STOP$|^IMAGE DECOMPRESSES TO [0-9]+ BYTES, NOT $bytes - STOP$" IMAGE_DIR="$R/gz-corrupt" EXPECT_BYTES="$EXPECT_BYTES"
# Mounted target: a filesystem on the target, mounted read-only (no journal replay).
mark; sudo mkfs.ext4 -q -F /dev/nbd2 && sudo mount -o ro,noload /dev/nbd2 "$R/mnt"
case_run mounted-target "TARGET HAS MOUNTED FILESYSTEMS"     IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES"
sudo umount "$R/mnt"
# Swap-active target.
mark; sudo mkswap -q /dev/nbd2 >/dev/null 2>&1 || sudo mkswap /dev/nbd2 >/dev/null; sudo swapon /dev/nbd2
case_run swap-target    "TARGET HAS ACTIVE SWAP"                     IMAGE_DIR="$IMG" EXPECT_BYTES="$EXPECT_BYTES"
sudo swapoff /dev/nbd2

sudo umount "$R/short" "$R/rw" "$IMG" "$R/gz-short" "$R/gz-long" "$R/gz-trunc" "$R/gz-corrupt"
sudo qemu-nbd --disconnect /dev/nbd2
mkdir -p "$EV/refusal-logs" && cp "$R"/*.log "$EV/refusal-logs/" 2>/dev/null || true
rm -rf "$R/gz-short" "$R/gz-long" "$R/gz-trunc" "$R/gz-corrupt" "$R/target.qcow2"
{ echo "inputs:"; cat "$out.inputs"; } >> "$out" 2>/dev/null || true
echo "refusal cases not refused as expected: $fails" | tee -a "$out"
rm -f "$out.inputs"
[ "$fails" = 0 ]
