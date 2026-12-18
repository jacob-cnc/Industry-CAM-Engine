#!/bin/bash
# CI ONLY: prove the kit installs on a clean Debian 13 with NO network.
#
# Runs inside `docker run --network none debian:trixie` with the kit at /kit
# (read-only) and the checkout at /src (read-only). Never run on the lathe.
#
# What this proves: the kit's packages and wheels are complete and install from
# the kit alone; the verifier, installer and venv installer work end to end;
# LinuxCNC 2.9.10's Python bindings and PyQt5 come from Debian and the 62 pins
# from the venv; halcompile can build the x-vernier component with the kit's
# toolchain.
# What it does NOT prove: anything about the realtime kernel (a container runs
# the host's kernel), latency, HAL, Mesa, the display, or machine behaviour.
set -euo pipefail
[ -f /.dockerenv ] || { echo "ci-offline-proof: not in a container, refusing" >&2; exit 1; }
root=${1:?usage: ci-offline-proof.sh ROOT_DIGEST GROUPS}
groups=${2:?usage: ci-offline-proof.sh ROOT_DIGEST GROUPS}
kit=/kit
tools=/src/scripts/migration/offline-kit
step() { printf '\n=== %s ===\n' "$*"; }

step "0. the container really has no network"
if (exec 3<>/dev/tcp/deb.debian.org/443) 2>/dev/null; then
    echo "network reachable - this proof would be meaningless"; exit 1
fi
ip_out=$(cat /proc/net/route | awk 'NR>1' | wc -l)
echo "routes: $ip_out (expected 0); deb.debian.org unreachable"

step "1. bootstrap python3 from the kit (a CONTAINER-ONLY step)"
# The real target has /usr/bin/python3 from the Debian installer's desktop
# task; debian:trixie does not. The root digest check below authenticates
# every file, so installing python3 before the deep verification is safe here.
(cd "$kit" && test "$(sha256sum SHA256SUMS | cut -d' ' -f1)" = "$root" && sha256sum --quiet -c SHA256SUMS)
echo "SHA256SUMS matches the root digest and every file"
tmp=$(mktemp -d)
mkdir -p "$tmp/s" "$tmp/l/partial"
echo "deb [trusted=yes] file:$kit/apt/repo ./" >"$tmp/s/kit.list"
o=(-o "Dir::Etc::SourceList=/dev/null" -o "Dir::Etc::SourceParts=$tmp/s" -o "Dir::State::Lists=$tmp/l"
   -o "APT::Sandbox::User=root" -o "Acquire::Languages=none")
rm -f /etc/apt/apt.conf.d/docker-clean
DEBIAN_FRONTEND=noninteractive apt-get -q "${o[@]}" update
DEBIAN_FRONTEND=noninteractive apt-get -q -y "${o[@]}" install --no-install-recommends python3

step "2. negative check: a wrong root digest is refused"
if python3 -I "$tools/verify_kit.py" --kit "$kit" --expect-root "$(printf '0%.0s' {1..64})" >/tmp/neg.txt 2>&1; then
    echo "verifier accepted a wrong root digest"; exit 1
fi
tail -1 /tmp/neg.txt

step "3. install-offline.sh: simulate, then apply ($groups)"
bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups"
bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups" --apply

step "4. re-run changes nothing"
bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups" --apply >/tmp/rerun.log 2>&1 \
    || { tail -40 /tmp/rerun.log; exit 1; }
apply_log=$(ls -t /var/log/industry-cam-offline-kit/apply-*.txt | head -1)
python3 -I "$tools/apt_check.py" --status 0 --output "$apply_log" --expect-noop
sim_log=$(ls -t /var/log/industry-cam-offline-kit/simulate-*.txt | head -1)
python3 -I "$tools/apt_check.py" --status 0 --output "$sim_log" --expect-noop
tail -1 /tmp/rerun.log

step "4b. a kit with one stray file is refused before anything is read from it"
cp -a "$kit" /tmp/kit-extra
echo stray >/tmp/kit-extra/apt/repo/pool/stray.deb
if bash "$tools/install-offline.sh" --kit /tmp/kit-extra --expect-root "$root" --groups core >/tmp/extra.log 2>&1; then
    echo "installer accepted a kit with an extra file"; exit 1
fi
grep -E 'present but not listed|install-offline: FAIL' /tmp/extra.log
rm -rf /tmp/kit-extra
test -z "$(ls -A /var/local/industry-cam-offline-kit)" || { echo "refused run left a snapshot behind"; exit 1; }

step "5. installed platform"
dpkg-query -W -f='${Package} ${Version}\n' linuxcnc-uspace linuxcnc-uspace-dev python3 python3-pyqt5 \
    fonts-jetbrains-mono fonts-inter fonts-dejavu-core mesaflash linux-image-rt-amd64 gh google-chrome-stable 2>&1
ls /boot | grep -E 'vmlinuz.*rt' || true
apt-mark showhold

step "6. operator venv from the wheelhouse"
id kitop >/dev/null 2>&1 || useradd -m -s /bin/bash kitop
su - kitop -c "bash $tools/install-venv-offline.sh --kit $kit"

step "6b. work package 2's build-venv.sh from the same wheelhouse, hash-locked (if mounted)"
if [ -d /wp2/scripts/runtime ]; then
    cmp /wp2/requirements-lathe-trixie.txt "$kit/python/requirements-lathe-trixie.txt" \
        || { echo "WP2 checkout's lock differs from the kit's"; exit 1; }
    id kitop2 >/dev/null 2>&1 || useradd -m -s /bin/bash kitop2
    su - kitop2 -c "cp -r /wp2 ~/wp2 && cd ~/wp2 && \
        scripts/runtime/build-venv.sh --target ~/.venvs/industry-cam \
            --wheelhouse $kit/python/wheels --hashes $kit/python/requirements-lathe-trixie.hashes.txt && \
        QT_QPA_PLATFORM=offscreen scripts/runtime/verify.sh --json ~/verify.json; st=\$?; \
        python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print({k:v for k,v in d.items() if not isinstance(v,(list,dict))})' ~/verify.json || true; \
        exit \$st"
else
    echo "no WP2 checkout mounted; skipped"
fi

step "7. halcompile builds the x-vernier component with the kit toolchain"
su - kitop -c "mkdir -p ~/hc && cp /src/rtcomp/xvernier.comp ~/hc/ && cd ~/hc && halcompile --compile xvernier.comp && ls -l xvernier.so"

step "8. a failed venv build is kept aside, not left in place"
su - kitop -c "mkdir -p ~/badkit/python/wheels && cp $kit/python/requirements-lathe-trixie.txt ~/badkit/python/ && \
    grep -v numpy $kit/python/requirements-lathe-trixie.hashes.txt > ~/badkit/python/requirements-lathe-trixie.hashes.txt; \
    if bash $tools/install-venv-offline.sh --kit ~/badkit --venv ~/.venvs/bad; then exit 1; fi; \
    test ! -e ~/.venvs/bad && ls -d ~/.venvs/bad.failed-*"

echo
echo "ci-offline-proof: PASS (container evidence only; no realtime, HAL or machine claim)"
