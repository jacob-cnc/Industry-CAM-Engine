#!/bin/bash
# REHEARSAL VM ONLY. Fabricates a Bookworm "lathe" for the WP6 rehearsal: the
# shape of the real controller's state (docs/migration/machine-state.md,
# lathe-inventory.json), with stand-in contents. Every value here is invented
# or copied from the repository. Never run on the lathe.
#
#   seed-bookworm-lathe.sh BUNDLE LIVE_SHA
set -euo pipefail
bundle=${1:?bundle} live=${2:?live sha}
[ "$(hostname)" = lathe ] && [ -e /etc/rehearsal-vm ] || { echo "not the rehearsal VM" >&2; exit 1; }
H=/home/jacob
CFG=$H/linuxcnc/configs/industry-cam

# --- live checkout: a clone at the last gate, with the live-only state ------
mkdir -p "$H/linuxcnc/configs"
git clone -q --no-checkout "$bundle" "$CFG"
git -C "$CFG" checkout -q --detach "$live"
git -C "$CFG" remote set-url origin https://github.com/jacob-cnc/Industry-CAM-Engine.git
cd "$CFG"
# The live tool table is ahead of the repository (machine-state.md): T4 VNMG
# R.032 where git has CNMG R.016, plus T5 and T6. Stand-in rows of that shape.
python3 - <<'PY'
import re, pathlib
p = pathlib.Path("tool.tbl")
rows = [l for l in p.read_text().splitlines() if l.strip()]
out = []
for l in rows:
    if re.match(r"T4\s", l):
        l = re.sub(r"D[0-9.]+", "D0.064000", l)
        l = l.replace("insert=CNMG", "insert=VNMG")
    out.append(l)
meta = ";ice=2|xwear=0.000000000|zwear=0.000000000|type=custom|insert=Custom|blade=0.000|desc=rehearsal stand-in"
out.insert(-1, "T5 P5 X+0.000000 Z+0.000000 D0.000000 I0.0 J0.0 Q3 " + meta)
out.insert(-1, "T6 P6 X+0.000000 Z+0.000000 D0.031400 I95.0 J175.0 Q3 " + meta)
p.write_text("\n".join(out) + "\n")
PY
printf '5220\t1.000000\n5221\t-0.250000\n5222\t0.000000\n5223\t0.000000\n' > industry-cam.var
cp industry-cam.var industry-cam.var.bak
echo '{"steps": {"estop": "pass"}, "rehearsal": true}' > commissioning_state.json
echo '{"tool_table_path": "tool.tbl"}' > .tool_tab_settings.json
echo "# operator note left on the machine (rehearsal stand-in)" >> custom.hal

# --- home: firmware, latency record, Desktop programs ------------------------
head -c 2097152 /dev/urandom > "$H/7i96s_7i85sd.bin"     # stand-in bitfile (the real one is ~2 MB)
echo 74097 > "$H/.latency"
printf '# IO map record (stand-in)\n' > "$H/IO_Map_from_mesact"
printf '[EMC]\n' > "$H/.linuxcncrc"
printf 'set tool 1\n' > "$H/.axis_preferences"
mkdir -p "$H/.config/IndustryCAM" "$H/linuxcnc/nc_files"
printf '[General]\nsingle_block=false\n' > "$H/.config/IndustryCAM/run.conf"
printf 'G20 G7 G18\nG0 X1 Z0.1\nM2\n' > "$H/linuxcnc/nc_files/part.ngc"
# The nine Desktop regression inputs named in corpus.txt. Their real contents
# exist only on the lathe; repository programs stand in so 7.14 has inputs.
ref="reference/CAD Reference/Engine Output/Conv Tests"
i=0
mapfile -t stand < <(ls "$ref"/*.json)
while IFS= read -r p; do
    [[ "$p" == /home/jacob/Desktop/* ]] || continue
    mkdir -p "$(dirname "$p")"
    cp "${stand[$((i % ${#stand[@]}))]}" "$p"
    i=$((i + 1))
done < scripts/regression/corpus.txt
echo "desktop corpus stand-ins: $i"
mkdir -p "$H/Desktop/Installer"
printf 'stand-in SHA256SUMS\n' > "$H/Desktop/Installer/SHA256SUMS"

# --- system: tuning service, grub arguments, holds -------------------------
sudo install -m 0644 cpu-performance.service /etc/systemd/system/cpu-performance.service
sudo systemctl daemon-reload
sudo sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2"/' /etc/default/grub
grep -q '^GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub \
    || echo 'GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2"' | sudo tee -a /etc/default/grub >/dev/null

# --- network roles (survey): Mesa static on enp1s0, shop DHCP on enp2s0 -----
# Applied at the next boot, after cloud-init's ifupdown stanza is removed.
sudo nmcli connection add type ethernet ifname enp1s0 con-name "Mesa 7i96s" \
    ipv4.method manual ipv4.addresses 192.168.1.1/24 ipv4.never-default yes ipv6.method ignore \
    connection.autoconnect yes >/dev/null
sudo nmcli connection add type ethernet ifname enp2s0 con-name "Shop LAN" \
    ipv4.method auto connection.autoconnect yes >/dev/null
sudo rm -f /etc/network/interfaces.d/50-cloud-init
echo 'network: {config: disabled}' | sudo tee /etc/cloud/cloud.cfg.d/99-rehearsal-no-net.cfg >/dev/null
sudo sed -i 's/^managed=false/managed=true/' /etc/NetworkManager/NetworkManager.conf
sudo update-grub >/dev/null 2>&1 || true

# The lathe has no cloud-init; stop it probing for a datasource on later boots.
sudo touch /etc/cloud/cloud-init.disabled
echo "seed: done; reboot to bring up the NetworkManager roles"
