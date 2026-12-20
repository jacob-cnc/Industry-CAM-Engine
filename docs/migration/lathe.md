# Lathe rebuild • Debian 13 and LinuxCNC 2.9.10

Use this sequence on the N150. The longer [procedure](procedure.md) is background for the offline kit and full qualification. Stop on failed checks. Keep drives and spindle physically inhibited independently of the PC throughout the rebuild.

**Do not select Home X or Home All.** This branch sets X to 0 at reference, then targets 4.25 inches **radius** at up to joint speed. The switches are absent. Compare the live settings and resolve [the final move](lathe-review.md) before powered use. This also matters on the old machine.

## 1 · While Bookworm still works

1. Label both cables and fill the [port card](lathe-ports.md). Photograph BIOS version, boot mode/order, storage, CPU power/idle, turbo, virtualization, onboard NIC and graphics settings privately. Keep firmware and BIOS unchanged. Power the touch display before boot.
2. Close LinuxCNC. With motion energy isolated and Mesa logic powered, record the output of `mesaflash --device 7i96s --addr 192.168.1.121 --readhmid` privately. Never flash the board for this migration.
3. Take a comparable baseline with `latency-histogram --nobase --servo 2000000 --sbinsize 2500 --sbins 200`. Record worst absolute jitter at idle and during repeatable CAM work with Mesa disconnected and the GUI in **offline** mode. Aim for 20 minutes each. Close the histogram before starting LinuxCNC.
4. Mount the writable 1 TB SSD. Use a filesystem supported by Clonezilla with more free space than the entire internal disk. For ext4 give jacob write access to the SSD mount root. Check model, serial, mount and capacity. If blank, prepare a filesystem separately only after positively identifying the SSD. Replace the example mount below. As jacob, use a **second checkout**.

~~~bash
lsblk -o NAME,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
SSD=/media/jacob/BACKUP
df -h "$SSD"
git clone -b trixie-deployment --single-branch https://github.com/jacob-cnc/Industry-CAM-Engine.git ~/lathe-prep
cd ~/lathe-prep
git rev-parse HEAD
scripts/migration/lathe-collect.sh "$SSD"
~~~

Save the deployment SHA separately. Open the printed folder. Check `references`, `live-status`, `local.patch`, `config/` and `system/report`. Look for extra HAL includes, compensation data, local components and service scripts outside the captured files. Save any extras beside the folder. Keep the entire SSD private. Unmount, reconnect, and run `sha256sum -c SHA256SUMS` inside the capture. Require all OK.

## 2 · Image first

Use a spare [Clonezilla Live USB](https://clonezilla.org/clonezilla-live.php) so the Debian installer stays intact. Shut down cleanly. Boot Clonezilla in the existing firmware mode, leaving the internal filesystems unmounted.

1. Choose **device-image → local_dev**. Connect the SSD when prompted. Choose the **external SSD partition** as image repository and its top directory. Check serials and sizes against step 1.
2. Choose **Beginner → savedisk**. Name the image `lathe-bookworm-before-trixie`. Source is the **whole internal drive**, historically about 477 GiB, including EFI, root and swap. Check the summary. Cancel on uncertainty.
3. Request the saved-image check. Require success and confirm the image appears on the SSD after remounting. This checks readability, not bootability. Shut down and **disconnect the SSD before partitioning**. [Illustrated steps](https://www.clonezilla.org/show-live-doc-content.php?topic=clonezilla-live%2Fdoc%2F01_Save_disk_image)

**Rollback** if isolation, timing, configuration or controller checks cannot be recovered. Save new work separately. Boot Clonezilla, select the SSD as image repository again, choose **restoredisk**, select the verified Bookworm image and confirm the **internal drive as destination** by serial. Restoration overwrites that drive. Prefer a spare equal-or-larger drive when available. Disconnect media, restore BIOS settings if changed and repeat isolated safety checks before use.

## 3 · Install with shop Ethernet only

Use your Debian 13 amd64 USB on the internal drive. Choose Xfce, standard utilities, NetworkManager, required Intel/Realtek firmware and user `jacob` with sudo. Keep Mesa unplugged. Check shop DHCP and internet. Run each block from a terminal as jacob.

~~~bash
sudo apt update
sudo apt install git ca-certificates python3
mkdir -p ~/linuxcnc/configs
git clone -b trixie-deployment --single-branch https://github.com/jacob-cnc/Industry-CAM-Engine.git ~/linuxcnc/configs/industry-cam
cd ~/linuxcnc/configs/industry-cam
git rev-parse HEAD
scripts/migration/lathe-install.sh --plan
~~~

Compare the SHA from step 1. Review unexpected changes before proceeding. Then run

~~~bash
scripts/migration/lathe-install.sh --install
scripts/run_tests.sh
~~~

Require both runtime checks and the suite to pass. With Mesa still unplugged run `./launch_gui.sh`. Confirm **OFFLINE MODE**, fonts, 1920×1080 layout, touch, preview and generation. Close the GUI. The same launcher can start live control when Mesa is reachable. The installer uses the pinned .debs and apt preference, builds xvernier and the 62-pin venv, and installs Solaar. Leave xvernier disabled.

## 4 · Reconcile the actual machine

Reconnect the SSD. From the new checkout set `OLD` to the verified capture directory.

~~~bash
OLD=/media/jacob/BACKUP/lathe-REPLACE
(cd "$OLD" && sha256sum -c SHA256SUMS)
for f in "$OLD"/config/*; do
    [ -f "$f" ] && diff -u "$f" "./${f##*/}"
done
diff -u "$OLD/config/rtcomp/xvernier.comp" rtcomp/xvernier.comp
~~~

A diff exit of 1 means the files differ. Minus lines are old. Plus lines are deployment defaults. Missing optional files and differences need review. Keep the new launchers, watchdog and pause logic. Transfer only confirmed machine values with an editor, especially **custom.hal**, signed scales, PID, step timing, acceleration, following errors, limits, compensation, spindle and [XVERNIER] coefficients. Check every referenced path. Resolve conflicts using the [review sheet](lathe-review.md). Rebuild any additional required component from reviewed source using `sudo halcompile --install path/to/file.comp`. Never reuse old binaries.

Save a private copy of your changes with `git diff > "$OLD/reconciled.patch"` and copy any new local files alongside it. Keep the reviewed settings fixed. Skip old offsets, preferences and table. Treat all shipped tool rows as unverified.

## 5 · Restore network and timing

Match ports by label and captured MAC with `ip -br link`. Check `nmcli device` and `nmcli connection show`. Keep shop on DHCP, bound to its own port. Use the NetworkManager editor to restrict generic wired profiles to the correct port and prevent competing autoconnects. Stop if the shop subnet overlaps Mesa. Substitute the verified Mesa interface below. Connect only the board to that port.

~~~bash
MESA=enp1s0
sudo nmcli connection add type ethernet ifname "$MESA" con-name "MESA 7i96s" \
  ipv4.method manual ipv4.addresses 192.168.1.1/24 ipv4.never-default yes \
  ipv6.method ignore connection.autoconnect yes
sudo nmcli connection up "MESA 7i96s"
ip route get 192.168.1.121
ip route show default
~~~

Expect dedicated source 192.168.1.1 and shop default only. No Mesa gateway or DNS. If a Mesa profile already exists, edit it instead. Compare `system/report` and the saved GRUB settings. With `sudoedit /etc/default/grub` preserve other needed flags and reconcile the surveyed line

~~~text
GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2"
~~~

Run `sudo update-grub`. Check `systemctl is-active irqbalance` and disable with `sudo systemctl disable --now irqbalance` if active and the original was inactive. Compare the tuning script and service with the capture. Confirm N150 CPU numbers and idle state 1 = C1 before enabling. Install a root-owned copy, substituting the confirmed interface throughout.

~~~bash
(
  set -eu
  : "${MESA:?set the verified Mesa interface first}"
  test -d "/sys/class/net/$MESA"
  d=$(mktemp -d)
  sed "s/enp1s0/$MESA/g" set-cpu-performance.sh > "$d/tune"
  sed 's|^ExecStart=.*|ExecStart=/bin/bash /usr/local/bin/set-cpu-performance.sh|' cpu-performance.service > "$d/unit"
  sudo install -m 0755 "$d/tune" /usr/local/bin/set-cpu-performance.sh
  sudo install -m 0644 "$d/unit" /etc/systemd/system/cpu-performance.service
  sudo systemctl daemon-reload
  systemctl cat cpu-performance.service
)
~~~

Confirm only the root-owned script runs. Run `sudo systemctl enable cpu-performance.service`. Eject SSD. Reboot into the **RT** kernel, using GRUB Advanced options if needed. Verify the default also boots RT unattended before trusting future starts.

## 6 · Verify before use

Work down the [short checklist](lathe-review.md#checks-after-reboot). Keep the SSD intact through the first proven job.
