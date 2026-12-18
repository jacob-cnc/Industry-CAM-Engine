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
usage="usage: ci-offline-proof.sh ROOT_DIGEST GROUPS wp2|kit-only"
root=${1:?$usage}
groups=${2:?$usage}
mode=${3:?$usage}
case "$mode" in wp2|kit-only) ;; *) echo "$usage" >&2; exit 2 ;; esac
mkdir -p /report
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

report() { echo "$*" | tee -a /report/proof-report.txt; }

step "6. phase 6.2: work package 2's build-venv.sh from the kit, then its launcher preflight"
if [ "$mode" = wp2 ]; then
    [ -x /wp2/scripts/runtime/build-venv.sh ] && [ -x /wp2/scripts/runtime/verify.sh ] \
        || { report "step6 FAIL: WP2 tooling missing from the mounted tree"; exit 1; }
    cmp /wp2/requirements-lathe-trixie.txt "$kit/python/requirements-lathe-trixie.txt" \
        || { report "step6 FAIL: WP2 lock differs from the kit's"; exit 1; }
    # The externally satisfied pin case: Debian ships packaging 25.0 too.
    dpkg-query -W -f='debian python3-packaging ${Version}\n' python3-packaging | tee -a /report/proof-report.txt
    id kitop >/dev/null 2>&1 || useradd -m -s /bin/bash kitop
    su - kitop -c "cp -r /wp2 ~/wp2 && cd ~/wp2 && \
        scripts/runtime/build-venv.sh --target ~/.venvs/industry-cam \
            --wheelhouse $kit/python/wheels --hashes $kit/python/requirements-lathe-trixie.hashes.txt" \
        || { report "step6 FAIL: build-venv.sh"; exit 1; }
    su - kitop -c "cd ~/wp2 && QT_QPA_PLATFORM=offscreen scripts/runtime/verify.sh --mode full --json ~/verify-full.json" \
        || { report "step6 FAIL: verify.sh --mode full"; cp /home/kitop/verify-full.json /report/ 2>/dev/null; exit 1; }
    cp /home/kitop/verify-full.json /report/
    pkg=$(su - kitop -c "~/.venvs/industry-cam/bin/python -s -c 'import packaging;print(packaging.__file__)'")
    case "$pkg" in /home/kitop/.venvs/industry-cam/*) ;; *) report "step6 FAIL: packaging imports from $pkg"; exit 1 ;; esac
    su - kitop -c "~/.venvs/industry-cam/bin/python -I -m pip freeze --local" | grep -qx 'packaging==25.0' \
        || { report "step6 FAIL: packaging not in freeze --local"; exit 1; }
    test -f /home/kitop/.venvs/industry-cam/industry-cam-runtime.json || { report "step6 FAIL: no runtime marker"; exit 1; }
    report "step6 PASS: WP2 build-venv.sh + verify.sh full at ${WP2_SHA:-unknown}; packaging from $pkg"

    step "6c. WP2 failure contract: a bad hash file builds nothing usable"
    su - kitop -c "mkdir -p ~/bad && grep -v '^numpy' $kit/python/requirements-lathe-trixie.hashes.txt > ~/bad/hashes.txt; \
        cd ~/wp2 && if scripts/runtime/build-venv.sh --target ~/.venvs/industry-cam-bad \
            --wheelhouse $kit/python/wheels --hashes ~/bad/hashes.txt; then exit 1; fi; \
        test ! -e ~/.venvs/industry-cam-bad/industry-cam-runtime.json || test -e ~/.venvs/industry-cam-bad/BUILD-FAILED" \
        || { report "step6c FAIL: build-venv.sh accepted a bad hash file"; exit 1; }
    report "step6c PASS: bad hash file refused"
else
    report "step6 SKIPPED (kit-only mode): production venv builder not exercised"
    id kitop >/dev/null 2>&1 || useradd -m -s /bin/bash kitop
fi

step "6a. kit self-test venv (disposable path, same pip flags as the builder)"
su - kitop -c "bash $tools/install-venv-offline.sh --kit $kit --venv ~/selftest-venv" \
    || { report "step6a FAIL"; exit 1; }
report "step6a PASS: self-test venv, every pin from the venv"

step "7. halcompile builds the x-vernier component with the kit toolchain"
su - kitop -c "mkdir -p ~/hc && cp /src/rtcomp/xvernier.comp ~/hc/ && cd ~/hc && halcompile --compile xvernier.comp && ls -l xvernier.so"

step "8. a failed venv build is kept aside, not left in place"
su - kitop -c "mkdir -p ~/badkit/python/wheels && cp $kit/python/requirements-lathe-trixie.txt ~/badkit/python/ && \
    grep -v numpy $kit/python/requirements-lathe-trixie.hashes.txt > ~/badkit/python/requirements-lathe-trixie.hashes.txt; \
    if bash $tools/install-venv-offline.sh --kit ~/badkit --venv ~/selftest-bad; then exit 1; fi; \
    test ! -e ~/selftest-bad && ls -d ~/selftest-bad.failed-*"
if su - kitop -c "bash $tools/install-venv-offline.sh --kit $kit --venv ~/.venvs/industry-cam-x" >/dev/null 2>&1; then
    report "step8 FAIL: self-test accepted the production runtime path"; exit 1
fi
report "step8 PASS: failed self-test set aside; production path refused"

step "9. recovery from an interrupted install, offline (--recover)"
# Reproduces the dpkg state the WP6 VM rehearsal saw after killing dpkg during
# --apply: git half-installed with its md5sums gone (reinstreq), and packages
# left unpacked but not configured. Written into dpkg's status file directly so
# the test is deterministic; the recovery itself runs the real installer.
cp -a /var/lib/dpkg/status /tmp/dpkg-status.good
set_status() {  # PACKAGE NEW_STATUS [NEW_VERSION]
    python3 -I - "$@" <<'PY'
import sys
pkg, status = sys.argv[1], sys.argv[2]
ver = sys.argv[3] if len(sys.argv) > 3 else None
path = "/var/lib/dpkg/status"
out, hit = [], False
for stanza in open(path, encoding="utf-8").read().rstrip("\n").split("\n\n"):
    lines = stanza.split("\n")
    if f"Package: {pkg}" in lines:
        hit = True
        lines = [f"Status: {status}" if l.startswith("Status: ") else
                 (f"Version: {ver}" if ver and l.startswith("Version: ") else l) for l in lines]
    out.append("\n".join(lines))
assert hit, pkg
open(path, "w", encoding="utf-8").write("\n\n".join(out) + "\n")
PY
}
set_status git "install reinstreq half-installed"
rm -f /var/lib/dpkg/info/git.md5sums
set_status mesaflash "install ok unpacked"
set_status gh "install ok unpacked"
dpkg --audit | head -20 || true
test -n "$(dpkg --audit 2>&1)" || { echo "could not reproduce an interrupted state"; exit 1; }
if bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups" --apply >/tmp/r1.log 2>&1; then
    report "step9 FAIL: a normal run accepted an interrupted dpkg state"; exit 1
fi
grep -F -- '--recover --apply' /tmp/r1.log
bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups" --apply --recover >/tmp/r2.log 2>&1 \
    || { tail -60 /tmp/r2.log; report "step9 FAIL: --recover did not repair the state"; exit 1; }
grep -E 'install-offline: --recover:|install-offline: PASS' /tmp/r2.log
test -z "$(dpkg --audit 2>&1)" || { dpkg --audit; report "step9 FAIL: dpkg --audit not empty after --recover"; exit 1; }
test -s /var/lib/dpkg/info/git.md5sums || { report "step9 FAIL: git md5sums not restored"; exit 1; }
for p in git mesaflash gh; do
    test "$(dpkg-query -W -f='${Status}' "$p")" = "install ok installed" || { report "step9 FAIL: $p not installed"; exit 1; }
done
# A broken package the kit does not hold is refused, not guessed at.
set_status git "install reinstreq half-installed" "1:9.9.9-notinkit"
if bash "$tools/install-offline.sh" --kit "$kit" --expect-root "$root" --groups "$groups" --apply --recover >/tmp/r3.log 2>&1; then
    report "step9 FAIL: --recover accepted a package version the kit does not hold"; exit 1
fi
grep -F 'is not in the kit' /tmp/r3.log
cp -a /tmp/dpkg-status.good /var/lib/dpkg/status
report "step9 PASS: interrupted install refused, repaired offline by --recover; unknown version refused"

echo
report "ci-offline-proof: PASS ($mode mode; container evidence only; no realtime, HAL or machine claim)"
