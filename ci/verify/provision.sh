#!/bin/bash
# Build a platform's runtime in a disposable Debian container, from its record.
#
#   ci/verify/provision.sh ci/platforms/<name>.json      (as root, from the repo root)
#
# CI ONLY. Never run this on the lathe: it adds apt sources, installs packages
# and writes ~/.local or ~/.venvs as root in a throwaway container. The lathe's
# own procedure is docs/migration/procedure.md (Trixie) and requirements-lathe.txt's
# header (Bookworm).
#
# Every failure is fatal (set -e, no continue-on-error): an environment that did
# not come up must turn the job red, not skip to a summary. The LinuxCNC archive
# times out from GitHub runners now and then, so that one step retries a bounded
# number of times and then fails.
set -euo pipefail
[[ $# -eq 1 && -f "$1" ]] || { echo "usage: $0 ci/platforms/<name>.json" >&2; exit 2; }
PLATFORM="$1"
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -o Acquire::Retries=5)

"${APT[@]}" update
"${APT[@]}" install -y --no-install-recommends python3 ca-certificates gnupg dirmngr procps coreutils git

field() { /usr/bin/python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): d=d[k]
print("\n".join(d) if isinstance(d,list) else d)' "$PLATFORM" "$1"; }

PLAT=$(field name)
DEBIAN=$(field debian)
# Read the codename without sourcing os-release (it defines NAME, VERSION, ...).
CODENAME=$(sed -n 's/^VERSION_CODENAME=//p' /etc/os-release | tr -d '"')
if [[ "$CODENAME" != "$DEBIAN" ]]; then
    echo "FAIL: container is $CODENAME, platform $PLAT wants $DEBIAN" >&2; exit 1
fi

mapfile -t PKGS < <(field apt_install)
"${APT[@]}" install -y --no-install-recommends "${PKGS[@]}"

# --- LinuxCNC (uspace, no realtime) from its own archive, key checked by full fingerprint
FPR=$(field linuxcnc.key_fingerprint)
LCNC_VERSION=$(field linuxcnc.version)
SOURCE=$(field linuxcnc.source)
install -d -m 0755 /etc/apt/keyrings
GNUPGHOME="$(mktemp -d)"; export GNUPGHOME
for attempt in 1 2 3 4 5; do
    gpg --batch --keyserver hkps://keyserver.ubuntu.com --recv-keys "$FPR" && break
    [[ $attempt -eq 5 ]] && { echo "FAIL: could not fetch LinuxCNC key $FPR" >&2; exit 1; }
    sleep $((attempt * 15))
done
got=$(gpg --batch --with-colons --fingerprint "$FPR" | awk -F: '$1=="fpr"{print $10; exit}')
[[ "$got" == "$FPR" ]] || { echo "FAIL: keyserver returned $got, wanted $FPR" >&2; exit 1; }
gpg --batch --export "$FPR" > /etc/apt/keyrings/linuxcnc.gpg
echo "${SOURCE/deb /deb [signed-by=/etc/apt/keyrings/linuxcnc.gpg] }" > /etc/apt/sources.list.d/linuxcnc.list
cat /etc/apt/sources.list.d/linuxcnc.list
for attempt in 1 2 3 4 5; do
    if "${APT[@]}" update && "${APT[@]}" install -y --no-install-recommends "linuxcnc-uspace=$LCNC_VERSION"; then
        break
    fi
    [[ $attempt -eq 5 ]] && { echo "FAIL: linuxcnc-uspace=$LCNC_VERSION did not install after 5 attempts" >&2; exit 1; }
    echo "attempt $attempt to reach the LinuxCNC archive failed; retrying in $((attempt * 20))s"
    sleep $((attempt * 20))
done
command -v rs274

# --- The CAM packages, exactly as the platform installs them
LOCK=$(field lockfile)
case "$(field install_mode)" in
    user)
        /usr/bin/python3 -m pip install --retries 5 --user --break-system-packages --no-warn-script-location -r "$LOCK"
        ;;
    venv)
        V=$(field venv); V="${V/#\~/$HOME}"
        export PYTHONNOUSERSITE=1
        [[ -e "$V" ]] && { echo "FAIL: $V already exists in a fresh container" >&2; exit 1; }
        /usr/bin/python3 -m venv --system-site-packages "$V"
        "$V/bin/python" -s -m pip install --retries 5 --no-warn-script-location -r "$LOCK"
        ;;
    *) echo "FAIL: unknown install_mode" >&2; exit 1 ;;
esac
echo "provisioned $PLAT"
