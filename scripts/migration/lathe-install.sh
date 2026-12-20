#!/bin/bash
# Fresh Trixie desktop only. Leaves tuning, profiles and controller startup to the operator.
set -euo pipefail
die() { echo "$*" >&2; exit 1; }
cd "$(dirname "$0")/../.."
[[ $# == 1 && ( $1 == --plan || $1 == --install ) ]] || die "Usage: $0 --plan | --install"
kit=scripts/migration/offline-kit
# Read the rehearsed dependency data without running the offline kit.
plan=$(/usr/bin/python3 -I - "$kit/kit-spec.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
m = s["third_party"]["linuxcnc"]["mill_repo"]
debs = [(p, h) for p, h in m["files"].items() if p.endswith(".deb")]
assert len(debs) == 2
for path, digest in debs:
    print(digest, "https://raw.githubusercontent.com/jacob-cnc/Mach3-to-LinuxCNC/" + m["commit"] + "/" + path)
print(*(p for p in s["package_groups"]["core"]["packages"]
        if not p.startswith("linuxcnc-") and p not in {"openssh-server", "sqv"}),
      "solaar network-manager ethtool iputils-ping lm-sensors curl")
PY
)
if [[ $1 == --plan ]]; then
    echo "$plan"
    echo "Build xvernier, activate reviewed Trixie venv and verify imports."
    exit 0
fi
. /etc/os-release
[[ $EUID != 0 && $ID == debian && $VERSION_CODENAME == trixie &&
   $(dpkg --print-architecture) == amd64 && $HOME == /home/jacob &&
   $PWD == "$HOME/linuxcnc/configs/industry-cam" ]] || die "Expected jacob's fresh Debian 13 amd64 checkout"
if pgrep -x 'linuxcnc|rtapi_app|milltask' >/dev/null; then die "Close LinuxCNC"; fi
[[ -z $(git status --porcelain) && $(git branch --show-current) == trixie-deployment ]] || die "Use a clean trixie-deployment checkout"
unset INDUSTRY_CAM_VENV PYTHONPATH PYTHONHOME
mapfile -t lines <<< "$plan"
read -ra packages <<< "${lines[2]}"
sudo install -m 0644 "$kit/00-linuxcnc-pin.pref" /etc/apt/preferences.d/
sudo apt-get update
sudo apt-get install --no-remove "${packages[@]}"
tmp=$(mktemp -d /tmp/lathe.XXXXXXXX)
trap 'rm -f -- "$tmp"/*.deb; rmdir "$tmp"' EXIT
debs=()
for row in "${lines[@]:0:2}"; do
    read -r sha url <<< "$row"
    file=$tmp/${url##*/}
    curl -fsSL --proto '=https' --retry 3 -o "$file" "$url"
    echo "$sha  $file" | sha256sum -c -
    [[ $(dpkg-deb -f "$file" Version) == 1:2.9.10 ]] || die "Wrong LinuxCNC version"
    debs+=("$file")
done
chmod 755 "$tmp"
chmod 644 "${debs[@]}"
sudo apt-get install --no-remove "${debs[@]}"
for name in linuxcnc-uspace linuxcnc-uspace-dev; do
    [[ $(dpkg-query -W -f='${Status} ${Version}' "$name") == 'install ok installed 1:2.9.10' ]] || die "Wrong $name"
done
sudo halcompile --install rtcomp/xvernier.comp
test -s /usr/lib/linuxcnc/modules/xvernier.so
mkdir -p "$HOME/linuxcnc/nc_files"
scripts/runtime/build-venv.sh --activate
scripts/runtime/verify.sh
scripts/runtime/verify.sh --mode display
echo "Installed. Follow docs/migration/lathe.md before launching anything."
