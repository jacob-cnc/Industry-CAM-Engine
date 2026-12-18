# Lathe PC migration procedure

Read [README.md](README.md) and [blockers.md](blockers.md) first. **Nothing here
has been run.** These steps require review and execution by the owner
at the machine, with the Gate present for the verification phases.

Standing rules for the whole procedure:

- **Keep powered motion inhibited throughout.** No drive enable, commanded motion, homing or live program execution. The owner and Gate must confirm independent isolation of axis and spindle drives before controller startup or physical checks. Only the approved isolated manual checks in phase 7 may involve physical displacement.
- The owner reviews privileged commands locally. Set `MILL_REPO` to the verified
  local mill source path before phase 4.
- **`sudo` on this PC needs a password, and an agent's `!` prefix has no tty.**
  Root commands an *agent* issues go through `pkexec` with `DISPLAY=:0.0`, which
  puts the polkit dialog on the shop monitor. Commands the *owner* types are
  plain `sudo`, and everything below is written as `sudo`. This is a fact about
  how the two of us reach root on this machine, not a review policy.

---

## Phase 0 — Clear the gates (off the machine)

Do not start until every item in [blockers.md](blockers.md) marked **BLOCKING**
is cleared. In short:

1. **Z1 and the three gate packets are through.** The packets' expected
   coordinates are pinned to bookworm / Python 3.11 / the live tool table.
   Migrating first invalidates their evidence base and forces re-verification of
   26 signed PRs with no Kiro to re-review.
2. **PRs #58 → #60 → #62 → #63 are merged.** build123d 0.11 is not optional:
   the dependency closure forces it, and without those four the suite fails 54
   tests on the new platform. They are software-verified only — no machine test,
   and no standing CI on `main`.
3. **`tests/test_runtime_env.py` and `requirements-lathe.txt` have a plan**, so
   the first post-migration test run is read as signal and not as 30 known
   failures.
4. **A full-disk image tool is on hand.** The Debian 13 netinst USB cannot image
   a disk; see phase 1.

Complete [readiness.md](readiness.md). Record the full D2 SHA, D3 venv evidence and the B4 CI decision. Test a clean install with the reviewed lock. Stage the reviewed capture script separately because the live branch can predate it. Preserve an offline copy of the approved source, reviewed mill assets and installer verification files before phase 1.

---

## Phase 1 — Capture and image (on the machine, LinuxCNC down)

### 1.1 Capture the state

Read [Network backup and restore](network.md) first. Use a local terminal as jacob. The script calls sudo for each saved wired keyfile. Never run the entire capture under sudo. Use private, encrypted external storage.

After a normal LinuxCNC shutdown, verify the config path and the external mount. Run the staged script as jacob with explicit paths. The variables below refer to verified absolute paths. Stage the whole `scripts/migration/` folder: the script needs `lathe_backup.py` and the reviewed `lathe-inventory.json` beside it. What it captures, and what each check means, is in [backup.md](backup.md).

~~~bash
CONFIG_DIR="$HOME/linuxcnc/configs/industry-cam" bash "${CAPTURE_SCRIPT:?}" "${EXTERNAL_DIR:?}"
~~~

Require exit 0. An archive ending in `-INCOMPLETE.tar.gz`, or containing `INCOMPLETE.txt` or any `evidence/*-FAILED.txt`, is recovery evidence only. Stop, correct the failure and repeat capture. An archive alone never authorizes erasure.

Copy the tarball and its `.sha256` sidecar off the machine and record the digest separately. Verify the off-machine copy with the reviewed inventory, then dry-run a restore against the still-running system. Both must exit 0, and every restorable file must be `identical`:

~~~bash
/usr/bin/python3 -I scripts/migration/lathe_backup.py verify "${ARCHIVE:?}" --require-sidecar
/usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan "$ARCHIVE" \
    --config "$HOME/linuxcnc/configs/industry-cam" --home "$HOME" --include-evidence --expect-identical
~~~

The verifier proves the archive is whole. It cannot prove nothing else on the disk mattered: still check the [readiness inventory](readiness.md) against the live files. Stop on omissions, unreadable files, unexplained differences or an incomplete baseline.

Run the [network verification](network.md) on the extracted copy. Require both profile UUIDs, matching keyfile hashes, and two identified Ethernet ports. Investigate warnings before imaging.

Keep the original `~/7i96s_7i85sd.bin` digest outside the archive and compare the extracted file to it. Save the pre-image board report described in 7.7 under the same isolation conditions. Record any actual Smart Serial remotes separately. Stop if required baseline evidence is missing.

### 1.2 Commit or carry the tool table deliberately

The live `tool.tbl` is **ahead of the repository** (T4 is VNMG R.032 here, CNMG
R.016 in git; T5 and T6 do not exist in git at all). Decide now whether it is
committed to a branch or restored from the tarball, and write the decision in
the session note. A migration that silently restores the repository's table
changes every comp entry coordinate on the machine.

### 1.3 Full-disk image — the only rollback

There is **no separate `/home` partition**: `sda2` is root and home together, so
the install destroys the home directory. The image is what makes a failed
migration a restore instead of a rebuild.

Use separate live imaging media and external storage. Follow the [Clonezilla whole-disk guide](https://clonezilla.org/show-live-doc-content.php?topic=clonezilla-live/doc/01_Save_disk_image). Identify source, installer and destination by model, serial and size each boot. The internal KingFast was 476.9 GiB. Device letters can change. Keep its partitions unmounted during imaging.

Save the whole disk including EFI and partition metadata. Check the imaging log and run image verification from external storage. Record checksums, device IDs, recovery media and restore procedure. Confirm the recovery environment can open the image and identify the intended restore target. Prefer a restore rehearsal on a spare disk. Stop before partitioning if recovery is uncertain. Disconnect backup storage during installation.

[Clonezilla](https://clonezilla.org/) normally copies used blocks for supported filesystems. Treat 30 GB as a rough estimate for the surveyed 27 GB of used data. Check actual usage, method per partition, capacity and headroom. Sector copies can require the entire partition size.

**Raw fallback only.** From a separate Debian live environment, use a stable whole-disk path for SOURCE and a separate, mounted, private external filesystem for EXTERNAL_DIR. Confirm model, size, serial, source partitions unmounted, swap inactive and destination on another physical device. Device letters can change at every boot. Allow for the entire raw disk plus compression overhead, check filesystem file-size limits and retain all earlier images. Stop if identification or capacity is uncertain.

~~~bash
lsblk -o NAME,TYPE,SIZE,MODEL,SERIAL,MOUNTPOINTS
swapon --show
findmnt --mountpoint "${EXTERNAL_DIR:?}"
df -h "$EXTERNAL_DIR"
~~~

> **Direction matters, and it reverses between steps.** Here `SOURCE` is the
> disk being *read*. When the installer USB is written it is the *target*, and
> the internal disk must never be it. In phase 2 the installer's target **is**
> the internal disk. Three steps, two directions; confirm `lsblk` each time
> rather than trusting a letter remembered from the last one.

After the owner confirms the above, run from a local terminal in Bash. Keep the
source offline and unchanged through the second read. The `cmp` reads the whole
disk a second time, so budget the time: this is the rollback, and a wrong image
is found here or at the worst possible moment.

~~~bash
(
    set -euo pipefail
    umask 077
    : "${SOURCE:?verified whole disk}" "${EXTERNAL_DIR:?external mount}"
    [[ -b "$SOURCE" && "$(lsblk -dnro TYPE "$SOURCE")" == disk ]] || exit 1
    mountpoint -q "$EXTERNAL_DIR"
    dest=$(mktemp -d -- "$EXTERNAL_DIR/lathe-image.XXXXXXXX")
    cd "$dest"
    sudo dd if="$SOURCE" bs=64M status=progress | gzip -1 > disk.img.gz.partial
    sync -f disk.img.gz.partial
    gzip -dc disk.img.gz.partial | sudo cmp - "$SOURCE"
    mv -- disk.img.gz.partial disk.img.gz
    sha256sum disk.img.gz > SHA256SUMS
    sync -f SHA256SUMS
    sha256sum -c SHA256SUMS
    printf 'Verified raw image in %s\n' "$dest"
)
~~~

Require exit 0, the verification message and a subsequent checksum check after safely remounting the external media. A partial image, missing manifest or failed comparison blocks installation. Record the disk IDs, evidence location and commit. Disconnect the backup medium before installing Debian. Use the matching recovery method for the image format.

On failure, keep motion inhibited and preserve logs separately. With owner
authorization, boot recovery media, recheck identities and restore the verified
original whole-disk image to the confirmed internal disk. Recheck boot, network,
live state and safety controls before any separate return-to-service decision.

---

## Phase 2 — Install Debian 13

Media: Debian **13.8.0** amd64 netinst, already written to the 494 GB SanDisk
and verified byte-for-byte, its SHA-256 taken from a `SHA256SUMS` signed by the
published Debian CD key `DF9B 9C49 EAA9 2984 3258 9D76 DA87 E80D 6294 BE9B`. A
durable copy with `SHA256SUMS` and `.sign` is on `~/Desktop` — **copy it off
before the disk is overwritten.**

Match the existing build so nothing else becomes a variable:

| Setting | Value | Why |
|---|---|---|
| Hostname | `lathe` | Log timestamps and notes compare across machines |
| First user | `jacob`, in `sudo`, `dialout`, `audio`, `video`, `plugdev` | `dialout` for Mesa serial tools |
| Partitioning | Guided, whole disk: ~512 MB EFI, root ext4, ~1 GB swap | Same shape as today |
| Desktop | **Xfce with LightDM.** Not GNOME. | Light enough to stay out of the servo thread |
| Sources | All components (`main contrib non-free non-free-firmware`) | Intel firmware lives in `non-free-firmware` |
| Network | Shop LAN on one port; the Mesa port is configured in phase 3.3 | |

Do **not** add any third-party apt source during the install.

---

## Phase 3 — Real-time kernel and boot arguments

### 3.1 The metapackage, not a versioned image

~~~sh
sudo apt update
sudo apt install linux-image-rt-amd64 linux-headers-rt-amd64
~~~

This is a correction, not a copy: today's PC has **only** the versioned
`linux-image-6.1.0-30-rt-amd64`, and both it and its headers are on `apt-mark
hold`. That is why its kernel has never updated. Installing the metapackage and
leaving it unheld is the fix. Confirm afterwards:

~~~sh
apt-mark showhold            # expect nothing
uname -r                     # expect a 6.12 series -rt kernel after reboot
~~~

### 3.2 Boot arguments

~~~sh
sudo sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2"/' /etc/default/grub
sudo update-grub
~~~

These are the lathe's own derived values — `isolcpus=2,3` isolates two of the
N150's four cores. They are **not** a general setting and are wrong for the
mill's EliteDesk. Reason and evidence: [machine-state.md](machine-state.md).

### 3.3 Stage the checkout and restore the two network roles

Install git, ca-certificates, gnupg, iproute2, procps and util-linux. Restore the reviewed source from the offline copy into `~/linuxcnc/configs/industry-cam`. From that directory verify `git rev-parse HEAD` equals D2 and `git status --porcelain` is empty. Confirm the service, script, component and reviewed Python lock are available. Stop if anything differs.

Follow the [profile restoration and route checks](network.md) with LinuxCNC stopped. Resolve stale or duplicate profiles before enabling the tuning service.

Match the physical ports and MAC addresses to the pre-image inventory. The [survey](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/blob/42d9847/commissioning/pc/lathe-pc-survey.md) recorded shop DHCP on enp2s0 and a dedicated Mesa interface on enp1s0 with 192.168.1.1/24, no gateway, IPv6 ignored and autoconnect. Restore those roles in NetworkManager. Check `ip route get 192.168.1.121` for the Mesa interface and source, and confirm only the shop interface supplies the default route.

The tuning script hardcodes `enp1s0`. Stop if the name or role changed. The source unit runs a script from the operator's checkout as root. Install a reviewed, root-owned copy and point the installed unit at that exact copy. Leave the source checkout unchanged. Check ownership and write permissions along both target paths and review any existing unit or drop-ins before proceeding. Stop on unexpected overrides, symlinks or writable parent directories.

From the approved checkout root, after reviewing both source files:

~~~bash
(
    set -euo pipefail
    stage=$(mktemp -d)
    unit="$stage/cpu-performance.service"
    sed 's|^ExecStart=/bin/bash /home/jacob/linuxcnc/configs/industry-cam/set-cpu-performance\.sh$|ExecStart=/bin/bash /usr/local/bin/set-cpu-performance.sh|' cpu-performance.service > "$unit"
    test "$(grep '^ExecStart=' "$unit")" = 'ExecStart=/bin/bash /usr/local/bin/set-cpu-performance.sh'
    sudo install -o root -g root -m 0755 set-cpu-performance.sh /usr/local/bin/set-cpu-performance.sh
    sudo install -o root -g root -m 0644 "$unit" /etc/systemd/system/cpu-performance.service
    sudo systemctl daemon-reload
    systemctl cat cpu-performance.service
    systemctl show -p ExecStart cpu-performance.service
)
~~~

Require exit 0. Verify the effective command uses the installed script and compare it with the reviewed source. Only then run `sudo systemctl enable --now cpu-performance.service`. Reinstall and review the copy after future approved tuning changes.

After the reboot, inspect the unit log, the CPU governors, the NIC queue
discipline and the receive-thread priorities. **A clean unit exit is not
evidence**; 7.3 checks the governors themselves.

### 3.4 Reboot, then check the display

The N150's GPU is `8086:46d4`, which 6.1's i915 does not recognise — hence no
DRM connectors and a monitor that must be on at POST. 6.12 supports it. After
the reboot, confirm the connectors exist and hotplug works:

~~~sh
ls /sys/class/drm/            # expect card0-* connectors, not just card0
~~~

If they do, the workaround notes in the repository are obsolete and should be
struck, not carried forward.

---

## Phase 4 — LinuxCNC 2.9.10

The trixie archive is signed with an **RSA-4096** key, not the 2008 DSA "EMC
Archive Signing Key" this machine uses today. Debian 13's apt verifies with
Sequoia (`sqv`), which rejects DSA and SHA-1 outright, so copying the old key
forward cannot work — apt fails `NO_PUBKEY E43B5A8E78CC2927`.

Use the key and pin files already vendored, verified and digest-published in the
mill repository (`commissioning/pc/files/`), rather than re-deriving them:

~~~sh
sudo install -d -m 0755 /etc/apt/keyrings
sudo install -m 0644 "${MILL_REPO:?}"/commissioning/pc/files/linuxcnc-archive-2025.gpg \
    /etc/apt/keyrings/linuxcnc-archive-2025.gpg
gpg --show-keys --with-fingerprint /etc/apt/keyrings/linuxcnc-archive-2025.gpg
# Must read 0CE3 E444 25B1 1F87 1BBC  C6F5 E43B 5A8E 78CC 2927
#   "LinuxCNC Archive Signing Key", created 2025-10-16

echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/linuxcnc-archive-2025.gpg] https://www.linuxcnc.org/ trixie base 2.9-uspace" \
    | sudo tee /etc/apt/sources.list.d/linuxcnc-uspace.list
sudo install -m 0644 "${MILL_REPO:?}"/commissioning/pc/files/00-linuxcnc-pin.pref \
    /etc/apt/preferences.d/00-linuxcnc-pin.pref
sudo apt update
~~~

The suite carries 2.9.5 through 2.9.10, so **pin first, then install.** Review
the simulated transaction before committing to it:

~~~sh
apt-cache policy linuxcnc-uspace linuxcnc-uspace-dev
apt-get -s install linuxcnc-uspace=1:2.9.10 linuxcnc-uspace-dev=1:2.9.10
sudo apt install linuxcnc-uspace=1:2.9.10 linuxcnc-uspace-dev=1:2.9.10
~~~

**Check:**

~~~sh
dpkg-query -W -f='${Status} ${Version}\n' linuxcnc-uspace   # install ok installed 1:2.9.10
/usr/bin/python3 -I -c 'import linuxcnc, hal; print(linuxcnc.__file__, hal.__file__)'
~~~

Both modules must come from `/usr/lib/python3/dist-packages`. CI has already
shown this exact combination working: LinuxCNC 1:2.9.10 from the trixie suite
with `linuxcnc` and `hal` importing on Python 3.13.5
([run 50183262841](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50183262841)).

### Additional sources alongside the new LinuxCNC archive

Decided by the owner, 2026-12-17. Add these, and nothing else:

| Source | Why it earns its place |
|---|---|
| `dl.google.com/linux/chrome` | Kept |
| `cli.github.com` | `gh`, which the Gate uses to record evidence |

Dropped: the dead `linuxcnc.org buster` line, QtPyVCP and openSUSE EtherLab
(nothing installed from any of them), **VS Code**, and **`mesact`** — a
configuration generator, not runtime, whose trixie availability therefore no
longer needs checking. `~/IO_Map_from_mesact` is still kept as a record, and
mesact can be reinstalled on the day a config genuinely needs regenerating.

**`mesaflash` is not `mesact`.** It comes from Debian, it stays, and phase 7.7
uses it to talk to the 7i96s. Table: [machine-state.md](machine-state.md).

### Rebuild the realtime component

~~~sh
cd ~/linuxcnc/configs/industry-cam
sudo apt install build-essential
sudo halcompile --install rtcomp/xvernier.comp
ls -l /usr/lib/linuxcnc/modules/xvernier.so
~~~

`xvernier.so` is the one HAL module on this machine that no package owns, so
nothing brings it back. It is compiled against LinuxCNC and the kernel, so the
2.9.6 / 6.1 binary is not reusable. `estop_latch` is stock and arrives with the
package — nothing to do. Note that the vernier HAL files are commented out in
the INI, so the module is loaded only when the owner enables them.

---

## Phase 5 — Mesa tools, fonts, desktop

~~~sh
sudo apt install mesaflash    # NOT mesact - dropped, D4
sudo apt install python3-pip python3-pyqt5 python3-venv
sudo apt install fonts-jetbrains-mono fonts-inter fonts-dejavu-core
sudo apt install fontconfig libgl1 libegl1 libglu1-mesa libxkbcommon0 libxrender1 libxext6 libsm6 libice6 libx11-6
sudo apt install openssh-server git
~~~

The [Bookworm index](https://www.linuxcnc.org/dists/bookworm/base/binary-amd64/Packages.gz) describes `hostmot2-firmware-all` 0.8.21.g5be856c as an empty metapackage. Its dependencies do not include 7i96S firmware. The checked Trixie [base](https://www.linuxcnc.org/dists/trixie/base/binary-amd64/Packages.gz) and [2.9-uspace](https://www.linuxcnc.org/dists/trixie/2.9-uspace/binary-amd64/Packages.gz) indexes had no such package. Preserve the captured file independently. Do not add Bookworm sources or flash a board to resolve a package discrepancy.

`mesaflash` is **not** `mesact`. mesaflash comes from Debian and stays; mesact is
the dropped config generator (D4). One letter apart, and this is the line where
they get confused.

`openssh-server` is installed today. Keep it unless the owner decides a
controller should not accept remote logins; that is a decision to take
deliberately, not by omission.

Chrome and `gh` come from their own sources (phase 4). VS Code does not come
back.

Record the versions trixie gives — CI saw `fonts-jetbrains-mono 2.304+ds-5`,
`fonts-inter 4.1+ds-1`, `fonts-dejavu-core 2.37-8`, and the layout tests passed
36 / 0 on them, so the fonts are a known-good change rather than a risk. They
still have to be **pinned to what the machine actually has** in phase 6.

Restore from the tarball: `~/7i96s_7i85sd.bin`, `~/IO_Map_from_mesact`, and the
shop-hygiene items (`~/.linuxcncrc`, `~/.axis_preferences`, `~/.axisrc`). Do
**not** restore `~/.local/lib/python3.11` — see phase 6.

---

## Phase 6 — The CAM engine and its runtime

### 6.1 Restore state into the verified phase 3.3 checkout

With LinuxCNC down, verify D2 again. Before restoring, run `lathe_backup.py restore-plan` against the new system and review every `differs`, `create` and conflict ([backup.md](backup.md)). Restore with `lathe_restore.py` only, never by hand-copying ([backup.md](backup.md#restore-apply-lathe_restorepy)): run its no-write plan, review it, then rerun it with `--apply --dispositions <file>`. It writes only the `copy` items: the captured `industry-cam.var`, the **live** `tool.tbl`, commissioning state and the home and Desktop data. **It never copies back the INI, HAL, `custom.hal` or the launchers**: D2 owns them (`deploy` in the inventory), and the Bookworm launchers would undo the venv startup. Its closing qualification (the same as `restore-plan --deploy-commit "$D2" --qualify --dispositions <file>` against the D2 checkout) must exit 0, with the copied files `identical`, the D2-owned files `matches-deploy`, and no changed rows in its tool-table section. Review every `live-differs` line, `custom.hal` above all, against the captured git diffs, and every differing manual file, and record each decision as a disposition ([backup.md](backup.md)). Reconcile local programs against [the inventory](readiness.md). Record and review every difference. Restore the nine Desktop inputs at their original paths. Keep x-vernier disabled. Review [deployment safeguards](../DEPLOYMENT.md) before any launch.

### 6.2 Create the Industry CAM venv

D3 was decided on 17 December. Build it as jacob from the approved checkout, after phase 5, with the reviewed builder. It refuses to build over anything that exists, installs exactly the lock (`--ignore-installed --no-deps`, so no pin is silently satisfied by an apt package), runs `pip check` and the full runtime preflight, and only then writes the marker the launchers require. A failed build is left in place with a `BUILD-FAILED` file, which the launchers refuse.

~~~bash
sudo apt install python3-venv                   # ensurepip; Debian splits it out
scripts/runtime/build-venv.sh --target "$HOME/.venvs/industry-cam"
# or, from the offline kit:
scripts/runtime/build-venv.sh --target "$HOME/.venvs/industry-cam" \
    --wheelhouse <kit>/python/wheels --hashes <kit>/python/requirements-lathe-trixie.hashes.txt
~~~

For a later rebuild, keep the qualified environment: build a versioned sibling and switch the link, which is the rollback too (see [venv.md](venv.md#rebuild-and-rollback)).

### 6.3 Verify provenance and launch paths

~~~bash
scripts/runtime/verify.sh --json ~/migration-evidence/runtime-full.json
scripts/runtime/verify.sh --mode display        # with LinuxCNC down: expects the bindings to import
~~~

Require exit 0 and keep the JSON with the migration evidence; it records the interpreter, `sys.path`, the lock digest, the venv marker and every module origin. Both launch paths and the runner already use the same selector (`scripts/runtime/runtime.sh`), so this is the check of what they will start. Investigate any `FAIL` line before proceeding. Keep the reviewed lock intact.

### 6.4 Run the suite

~~~sh
scripts/run_tests.sh                       # refuses while LinuxCNC is up
PYTHONNOUSERSITE=1 "$HOME/.venvs/industry-cam/bin/python" -s -m validation.architecture_check   # same interpreter the runner selected
~~~

Require zero test failures and account for every skip. Compare individual architecture findings with the 15 existing findings. The checker returns a nonzero status for existing errors. Inspect its report and stop on any regression. See the [D3 evidence](venv.md) for comparable suite, layout and runtime counts.

---

## Phase 7 — Verify, with motion still inhibited

Keep the owner and Gate present. Verify independent drive isolation before any physical interaction. Inspect each mapping and then require functional evidence for 7.9–7.12. If the approved machine procedure cannot demonstrate a check safely with drives inhibited, record it as blocked. Do not enable motion to finish a row. Record PASS / FAIL / SKIP with raw evidence.

The [7I85S manual](https://www.mesanet.com/pdf/parallel/7i85sman.pdf) describes multiplexed encoder signals and a separate serial interface. In [HostMot2](https://linuxcnc.org/docs/2.9/html/man/man9/hostmot2.9.html), zero selects mode 0 for an available channel and x disables one. Extra characters are ignored. The eight zeros in the HAL configuration establish neither eight physical channels nor a 7I85S Smart Serial identity. [Mesaflash](https://manpages.debian.org/trixie/mesaflash/mesaflash.1.en.html) distinguishes the FPGA report, Smart Serial discovery and flash verification.

The recorded [HAL](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/cca4831/industry-cam.hal#L357-L362) routes MPG counts to [jog inputs](https://linuxcnc.org/docs/2.9/html/man/man9/motion.9.html). Treat MPGs and cycle buttons as command sources. Use a reviewed input-only test arrangement that prevents jog, override, start or resume requests from taking effect. Never use an MPG as evidence of linear travel.

| # | Check | Expected |
|---|---|---|
| 7.1 | `uname -r`, `cat /proc/cmdline` | 6.12 `-rt`, with the four boot arguments |
| 7.2 | `apt-mark showhold` | empty |
| 7.3 | `cpufreq` governor | `performance` on all four cores |
| 7.4 | `ls /sys/class/drm/` | connectors present; hotplug works |
| 7.5 | Offline GUI launches at 1920×1080, 96 logical DPI | layout correct, fonts resolve to JetBrains Mono and Inter |
| 7.6 | `latency-histogram` / `latency-test` at idle **and** under heavy CAM load | compare against `~/.latency` = **74097 ns**. A materially worse number stops the migration here. |
| 7.7 | With LinuxCNC stopped and the board isolated from powered motion, compare the dedicated route and `mesaflash --device 7i96s --addr 192.168.1.121 --readhmid` with the phase 1 report. Compare the restored bitfile SHA-256 with the captured file digest. | FPGA pin functions match the baseline. Check any documented Smart Serial remotes separately. File equality proves preservation only. A board flash comparison needs separate approved evidence. No firmware writes. |
| 7.8 | Reconfirm independent physical inhibition with the owner. Inspect startup logs and active HAL against the capture. | Five active encoders and two stepgens with the recorded assignments. No load errors or watchdog faults. Stop on any uncertainty. |
| 7.9 | **E-stop.** Review the nets against the capture (`gpio.004.in_not` → `estop-latch.0.fault-in`), **then press and release the physical button** | Record the input transition and latch state before, during and after the press. Release alone must not clear the latch. An already-latched display alone cannot prove the transition. The latch's watchdog output and the Mesa timeout are distinct — do not infer one from the other. No drive is enabled to test this. |
| 7.10 | **Linear scales.** Confirm actual feedback channels, then require independent evidence of direction and scale from an approved, isolated manual displacement of known distance. | Z encoder.00 (+5080 counts/in) and X encoder.01 (−5080 counts/in) agree with the captured INI. Compare actual feedback to physical displacement, accounting for X radius versus diameter display. A commanded DRO alone is insufficient. |
| 7.10a | **MPG inputs.** Check raw wheel counts separately with command paths inhibited. | Z encoder.02 and X encoder.03 respond on the intended channels. No axis motion or override change. |
| 7.11 | **Spindle feedback.** Confirm channel 04 and scale 4000. Require an owner-approved manual check under verified isolation with no stored-energy hazard. | Recorded counts agree with direction and known rotation. |
| 7.12 | **Cycle inputs.** Trace both routes and observe green and red transitions only in the isolated input test. | Correct input changes independently recorded. No program loaded, running, paused or queued. No cycle command accepted. The live GUI can invoke cycle start on a green edge. |
| 7.13 | Stop LinuxCNC and run the full suite including environment checks | No failures. Account for skips and compare architecture findings individually. |
| 7.14 | Compare all 23 cases with identical inputs and tool table | Record raw hashes and review every difference, including timing comments. Keep the byte-equality requirement open on any mismatch. Compare interpreter results and refusal reasons. Account for all 23 cases. See the [D3 probe](venv.md). |
| 7.15 | Run the [offline interpreter comparisons](upstream.md) in isolation | Record offset, tool parsing and applicable cycle results. |
| 7.16 | Review the [HAL and jog changes](upstream.md) | Account for all differences and list deferred functional tests. |

A failed or skipped required check blocks progression. Store the evidence and
take the phase 8 image before any powered testing.

**What phase 7 still does not grant.** It does not inject faults, drive the
watchdog to a bite, enable a drive, home an axis or run a program. Those belong
to an owner-authorised Gate session under the approved commissioning procedure,
on the machine checklists of the still-open gate packets, in their existing
order. Passing 7.1–7.16 is what makes that session reasonable to hold; it is not
the session, and the migration does not grant motion. The machine stays out of
production until the owner signs it off.

## Phase 8 — Record and image again

1. **Image the migrated machine** before any machine work, so a rebuild never
   means re-deriving the tuning. Note the date and this folder's commit.
2. Write the session note: `session-notes/<date>-debian13-migration.md` — every
   phase's result, the latency numbers at idle and under load, what the
   EliteDesk-derived notes got wrong, and anything this procedure got wrong.
3. Update, in the same PR:
   - `CLAUDE.md` — the platform line (currently "LinuxCNC 2.9.6 … Debian 12
     bookworm, kernel 6.1.0-30-rt-amd64");
   - record the deployed `requirements-lathe-trixie.txt` digest and interpreter path, retaining the Bookworm lock for rollback,
   - `docs/CURRENT_STATE.md` and `docs/RISK_REGISTER.md`;
   - this folder — mark the status, and strike the display workaround if 3.4
     cleared it;
- in a separate mill PR, refresh the runtime baseline links and constraints after qualification. Preserve the dated survey as historical evidence and link the new record.

4. Keep `requirements-lathe.txt` and the bookworm `lathe-twin.yml` in git
   history, not deleted: they are the rollback image's matching software.
