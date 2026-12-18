# Lathe PC migration procedure

Read [README.md](README.md) and [blockers.md](blockers.md) first. **Nothing here
has been run.** These steps require review and execution by the owner
at the machine, with the Gate present for the verification phases.

Two standing rules for the whole procedure:

- **Keep physical motion inhibited throughout.** No enabling drives, homing, live program execution or motion during this procedure. Controller software startup in phase 7 requires owner-confirmed independent isolation.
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

After a normal LinuxCNC shutdown, verify the config path and the external mount. Run the staged script as jacob with explicit paths. The variables below refer to verified absolute paths.

~~~bash
CONFIG_DIR="$HOME/linuxcnc/configs/industry-cam" bash "${CAPTURE_SCRIPT:?}" "${EXTERNAL_DIR:?}"
~~~

Extract into an empty directory on separate storage. Check the [backup inventory](readiness.md) against the live files. Stop on omissions, unreadable files, unexplained differences or an incomplete baseline.

Run the [network verification](network.md) on the extracted copy. Require both profile UUIDs, matching keyfile hashes, and two identified Ethernet ports. Investigate warnings before imaging.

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

Clonezilla is the method to prefer: it uses partclone, so it copies **used
blocks only**. That is why ~30 GB of external space is a usable estimate for the
27 GB in use, even though the disk is 476.9 GiB — the figure follows from the
method, not from the partition size.

If Clonezilla will not boot or will not see the disk, `dd` from a Debian live
image is the fallback, and then the whole disk is read end to end:

~~~sh
# From the live environment, NOT from the installed system.
lsblk -o NAME,SIZE,MODEL,SERIAL        # confirm which disk is the 476.9G KingFast
sudo dd if=/dev/sda bs=64M status=progress conv=fsync | gzip -1 \
    > /media/<external>/lathe-sda-$(date +%F).img.gz
sha256sum /media/<external>/lathe-sda-*.img.gz | tee /media/<external>/lathe-sda-*.sha256
~~~

> **Direction matters.** For *writing the installer USB*, `/dev/sda` is the
> internal disk and must never be the target. For *this* step `sda` is the
> source. In phase 2 the installer's target **is** the internal disk. Confirm
> `lsblk` output at each step rather than trusting a remembered letter.

Verify the image reads back before going on. Note its date and this folder's
commit in the session note.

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

The tuning script hardcodes `enp1s0`. Stop for review if the name or role
changed. The service invokes a script **from the checkout** as root, so read it
and check ownership — including writable parent directories — before enabling
it. If that execution path is not safe, fix the unit before installing it, not
after.

Both files are in the repository root. Read them, then:

~~~sh
sudo install -m 0755 set-cpu-performance.sh /usr/local/bin/set-cpu-performance.sh
sudo install -m 0644 cpu-performance.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cpu-performance.service
~~~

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
sudo apt install mesaflash hostmot2-firmware-all    # NOT mesact - dropped, D4
sudo apt install python3-pip python3-pyqt5 python3-venv
sudo apt install fonts-jetbrains-mono fonts-inter fonts-dejavu-core
sudo apt install fontconfig libgl1 libegl1 libglu1-mesa libxkbcommon0 libxrender1 libxext6 libsm6 libice6 libx11-6
sudo apt install openssh-server git
~~~

**`hostmot2-firmware-all` is not optional.** It is installed today at
`0.8.21.g5be856c` and it is where `7i96s_7i85sd.bin` comes from — the file whose
digest 7.7 compares against the pre-image record. Leaving it out means phase 7
has nothing to compare.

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

With LinuxCNC down, verify D2 again. Restore the captured `industry-cam.var` and **live** `tool.tbl`. Compare their hashes before first launch. Reconcile INI, HAL, commissioning state and local programs against [the inventory](readiness.md). Record and review every difference. Restore the nine Desktop inputs at their original paths. Keep x-vernier disabled. Review [deployment safeguards](../DEPLOYMENT.md) before any launch.

### 6.2 Create the Industry CAM venv

D3 was decided on 17 December. Use a clean directory as jacob from the approved checkout, after phase 5. The following subshell stops on failure. Keep any previous qualified environment intact. If the target already exists, stop and review it before proceeding.

~~~bash
(
    set -eu
    unset PYTHONHOME PYTHONPATH
    export PYTHONNOUSERSITE=1
    V="$HOME/.venvs/industry-cam"
    test ! -e "$V" && test ! -L "$V" || exit 1
    /usr/bin/python3 -m venv --system-site-packages "$V"
    "$V/bin/python" -s -m pip install -r requirements-lathe-trixie.txt
    "$V/bin/python" -s -m pip check
    "$V/bin/python" -s -m pip freeze --local
)
~~~

### 6.3 Verify provenance and launch paths

Run the [D3 acceptance checks](venv.md) before starting any GUI. Preserve the local freeze outside the checkout and check all 61 versions and origins. Investigate drift before proceeding. Keep the reviewed lock intact. Both launch paths and the runner must already use the approved interpreter. Stop if any still relies on PATH or a user-site install.

### 6.4 Run the suite

~~~sh
scripts/run_tests.sh                       # refuses while LinuxCNC is up
PYTHONNOUSERSITE=1 "$HOME/.venvs/industry-cam/bin/python" -s -m validation.architecture_check
~~~

Require zero test failures and account for every skip. Compare individual architecture findings with the 15 existing findings. The checker returns a nonzero status for existing errors. Inspect its report and stop on any regression. See the [D3 evidence](venv.md) for comparable suite, layout and runtime counts.

---

## Phase 7 — Verify, with motion still inhibited

Nothing in this phase moves an axis, and nothing in it enables a drive. That is
not the same as touching nothing: rows 7.9 to 7.12 are proved **by hand**, with
the drives inhibited, because that is the only way to prove them at all.

**Why these are verified here and not deferred to a motion session.** Turning a
handwheel by hand commands no motion — the machine is a measuring instrument for
that minute, and a reversed or mis-scaled encoder shows up in the DRO before
anything can act on it. Pressing an E-stop and watching it latch is the check
that earns the right to allow motion later; reading `estop-latch.0.fault-in` in
a HAL file proves the net is wired in software and says nothing about whether a
physical button opens a circuit. Deferring either until motion is authorised
means discovering a reversed axis or a dead E-stop at the first move, which is
the one ordering this phase exists to prevent.

So each of 7.9–7.12 is in two parts: inspect the configuration against the
capture, **then** confirm it physically with the drives still inhibited. A row
is not PASS on the inspection alone. The Gate records PASS / FAIL / SKIP with
raw output for each line.

| # | Check | Expected |
|---|---|---|
| 7.1 | `uname -r`, `cat /proc/cmdline` | 6.12 `-rt`, with the four boot arguments |
| 7.2 | `apt-mark showhold` | empty |
| 7.3 | `cpufreq` governor | `performance` on all four cores |
| 7.4 | `ls /sys/class/drm/` | connectors present; hotplug works |
| 7.5 | Offline GUI launches at 1920×1080, 96 logical DPI | layout correct, fonts resolve to JetBrains Mono and Inter |
| 7.6 | `latency-histogram` / `latency-test` at idle **and** under heavy CAM load | compare against `~/.latency` = **74097 ns**. A materially worse number stops the migration here. |
| 7.7 | Check the route, then `mesaflash --device 7i96s --addr 192.168.1.121 --readhmid` (read-only) against the pre-image record | Board answers; **the 7i85s enumerates over SSERIAL**; firmware matches `7i96s_7i85sd.bin` by digest; the five encoders and two stepgens map as `CLAUDE.md` records them. `industry-cam.hal` loads `sserial_port_0=00000000` — per `man 9 hostmot2` that is all eight channels in **mode 0**, i.e. enabled; only an `x` disables a channel. So enumeration is a real check, not a formality. A board report alone still cannot verify daughtercard wiring. |
| 7.8 | With independent physical inhibition confirmed by the owner, inspect LinuxCNC startup logs and HAL | Correct channel mapping, no load errors or watchdog faults. Stop if isolation is uncertain. |
| 7.9 | **E-stop.** Review the nets against the capture (`gpio.004.in_not` → `estop-latch.0.fault-in`), **then press and release the physical button** | Latches on press; Reset is required to clear. The latch's watchdog output and the Mesa timeout are distinct — do not infer one from the other. No drive is enabled to test this. |
| 7.10 | **Axis encoders.** Check scale and MPG assignment against the capture, **then move each axis by hand / at the MPG** and read the DRO | X and Z count in the right direction and scale (5080 counts/inch). X's raw radius and displayed diameter differ by two — confirm which is on screen. Hand motion only; drives stay inhibited. |
| 7.11 | **Spindle encoder.** Check the assignment (channel 04, scale 4000), **then turn the spindle by hand** | Counts, in the expected direction. |
| 7.12 | **Cycle buttons.** Trace the input routing, **then press green and red** | Start and pause reach the GUI. No program is loaded and none is started; this proves the input path, not the cycle. |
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
