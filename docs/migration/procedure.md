# Lathe PC migration procedure

Read [README.md](README.md) and [blockers.md](blockers.md) first. **Nothing here
has been run.** The commands are written to be executed in order, by the owner
at the machine, with the Gate present for the verification phases.

Two standing rules for the whole procedure:

- **Machine startup stays inhibited until phase 7 signs off.** No motion, no
  program run, no homing, until the machine checks pass and the owner says so.
- **`sudo` on this PC needs a password and an agent's `!` prefix has no tty.**
  Root commands an agent issues go through `pkexec` with `DISPLAY=:0.0`, which
  puts the polkit dialog on the shop monitor. Commands the *owner* types are
  plain `sudo`. The commands below are written as `sudo`.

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
   and no CI until a workflow reaches `main`.
3. **`tests/test_runtime_env.py` and `requirements-lathe.txt` have a plan**, so
   the first post-migration test run is read as signal and not as 30 known
   failures.
4. **A full-disk image tool is on hand.** The Debian 13 netinst USB cannot image
   a disk; see phase 1.

Record the commit the migrated machine will come back on. It is a deliberate
choice, not "whatever was checked out".

---

## Phase 1 — Capture and image (on the machine, LinuxCNC down)

### 1.1 Capture the state

~~~sh
cd ~/linuxcnc/configs/industry-cam
scripts/migration/capture-lathe-state.sh /media/jacob/<EXTERNAL>
~~~

Read-only. It writes one timestamped tarball with the system facts, package
state, boot arguments, apt sources, udev rules, enabled units, the unowned HAL
modules, the `pip --user` freeze, the machine-state files, the live checkout's
git state **including untracked files**, and the home-directory files. Copy it
off the machine. See [machine-state.md](machine-state.md) for what it collects
and why each item matters.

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

The Debian 13 netinst USB **is not an imaging tool** and the system cannot image
its own mounted root. Boot a live environment (Clonezilla, or a Debian live
image) and write a full-disk image of `sda` to external media.

~~~sh
# From the live environment, NOT from the installed system.
lsblk -o NAME,SIZE,MODEL,SERIAL        # confirm which disk is the 476.9G KingFast
sudo dd if=/dev/sda bs=64M status=progress conv=fsync | gzip -1 \
    > /media/<external>/lathe-sda-$(date +%F).img.gz
sha256sum /media/<external>/lathe-sda-*.img.gz | tee /media/<external>/lathe-sda-*.sha256
~~~

Verify the image can be read back before going on. Note its date and this
folder's commit in the session note.

> **Direction matters.** For *writing the installer USB*, `/dev/sda` is the
> internal disk and must never be the target. For *this* step `sda` is the
> source. In phase 2 the installer's target **is** the internal disk. Confirm
> `lsblk` output at each step rather than trusting a remembered letter.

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
| Network | Shop LAN on one port; the Mesa port is configured in phase 6 | |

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

### 3.3 CPU governor

~~~sh
sudo install -m 0755 set-cpu-performance.sh /usr/local/bin/set-cpu-performance.sh
sudo install -m 0644 cpu-performance.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cpu-performance.service
~~~

(Both files are in the repository root. Read them before installing.)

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
sudo install -m 0644 <mill-repo>/commissioning/pc/files/linuxcnc-archive-2025.gpg \
    /etc/apt/keyrings/linuxcnc-archive-2025.gpg
gpg --show-keys --with-fingerprint /etc/apt/keyrings/linuxcnc-archive-2025.gpg
# Must read 0CE3 E444 25B1 1F87 1BBC  C6F5 E43B 5A8E 78CC 2927
#   "LinuxCNC Archive Signing Key", created 2025-10-16

echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/linuxcnc-archive-2025.gpg] https://www.linuxcnc.org/ trixie base 2.9-uspace" \
    | sudo tee /etc/apt/sources.list.d/linuxcnc-uspace.list
sudo install -m 0644 <mill-repo>/commissioning/pc/files/00-linuxcnc-pin.pref \
    /etc/apt/preferences.d/00-linuxcnc-pin.pref
sudo apt update
~~~

The suite carries 2.9.5 through 2.9.10, so **pin first, then install.** Review
the simulated transaction before committing to it:

~~~sh
apt-cache policy linuxcnc-uspace linuxcnc-uspace-dev
apt-get -s install linuxcnc-uspace=1:2.9.10 linuxcnc-uspace-dev=1:2.9.10
sudo apt install -y linuxcnc-uspace=1:2.9.10 linuxcnc-uspace-dev=1:2.9.10
~~~

**Check:**

~~~sh
dpkg-query -W -f='${Status} ${Version}\n' linuxcnc-uspace   # install ok installed 1:2.9.10
/usr/bin/python3 -c 'import linuxcnc, hal; print(linuxcnc.version)'
~~~

Both modules must come from `/usr/lib/python3/dist-packages`. CI has already
shown this exact combination working: LinuxCNC 1:2.9.10 from the trixie suite
with `linuxcnc` and `hal` importing on Python 3.13.5
([run 50174026885](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50174026885)).

### Only two third-party sources carry forward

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
sudo apt install mesaflash hostmot2-firmware-all          # NOT mesact - dropped
sudo apt install fonts-jetbrains-mono fonts-inter fonts-dejavu-core
sudo apt install openssh-server git
~~~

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

### 6.1 The checkout

~~~sh
mkdir -p ~/linuxcnc/configs && cd ~/linuxcnc/configs
git clone git@github.com:jacob-cnc/Industry-CAM-Engine.git industry-cam
cd industry-cam && git checkout <the commit chosen in phase 0> && git log --oneline -1
~~~

Then restore the machine-state files from the tarball over the checkout:
`industry-cam.var`, `tool.tbl` (the live one — see 1.2), and reconcile
`industry-cam.ini` rather than overwriting it. `docs/DEPLOYMENT.md` governs this
step and lists what must be preserved.

### 6.2 Python packages

~~~sh
/usr/bin/python3 -m pip install --user --break-system-packages \
    -r requirements-lathe-trixie.txt
~~~

`~/.local/lib/python3.11` does not carry over — the path is interpreter-versioned
and becomes `python3.13`. All 61 packages are reinstalled; none are copied. The
lock was resolved and proven by two CI runs that produced it byte for byte.

**Check that numpy came from pip, not apt.** Trixie's `python3-numpy` is 2.2.4 and
satisfies a bare `>=2`, which would leave numpy unpinned by the lock *and* a
downgrade from today's 2.4.5. The lock pins 2.5.5; confirm where it resolved from:

~~~sh
/usr/bin/python3 -c 'import numpy; print(numpy.__version__, numpy.__file__)'
# expect 2.5.5 under ~/.local/lib/python3.13/site-packages, NOT /usr/lib/python3/dist-packages
~~~

PyQt5 comes from apt, never pip. Confirm:

~~~sh
/usr/bin/python3 -c 'from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR; print(PYQT_VERSION_STR, QT_VERSION_STR)'
/usr/bin/python3 -c 'import build123d, OCP, shapely, pyqtgraph; print("geometry stack ok")'
~~~

### 6.3 Repin the environment tests to this machine

Take the versions from **the PC**, not from CI — point releases move.

~~~sh
/usr/bin/python3 -m pip freeze --user > requirements-lathe-trixie.txt   # regenerate from reality
~~~

Then update `tests/test_runtime_env.py`: the interpreter assertion (3.11 → 3.13),
`PYQT_VERSION_STR`, the three font package versions, and point `LOCK` at the
trixie lock. Thirty of its assertions are expected to fail until this is done —
that is the to-do list, not a defect. Also update `pyproject.toml`'s mypy
`python_version` and the header comments in `scripts/run_tests.sh` and
`requirements-lathe.txt`.

### 6.4 Run the suite

~~~sh
scripts/run_tests.sh                       # refuses while LinuxCNC is up
/usr/bin/python3 -m validation.architecture_check
~~~

Expect the suite green and the architecture check at **15 errors** — the same
baseline as bookworm, confirmed on trixie by both CI runs. CI with the fix stack
on this platform was **1502 passed, 0 failed, 13 skipped**
([run 50174179287](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50174179287));
the machine's own count differs because machine-bound tests skip differently.
Any *failure* is a finding; investigate it, do not loosen an assertion.

---

## Phase 7 — Verify, with motion still inhibited

Nothing in this phase moves an axis. The Gate records PASS / FAIL / SKIP with
raw output for each line.

| # | Check | Expected |
|---|---|---|
| 7.1 | `uname -r`, `cat /proc/cmdline` | 6.12 `-rt`, with the four boot arguments |
| 7.2 | `apt-mark showhold` | empty |
| 7.3 | `cpufreq` governor | `performance` on all four cores |
| 7.4 | `ls /sys/class/drm/` | connectors present; hotplug works |
| 7.5 | GUI launches at 1920×1080, 96 logical DPI | layout correct, fonts resolve to JetBrains Mono and Inter |
| 7.6 | `latency-histogram` / `latency-test` at idle **and** under heavy CAM load | compare against `~/.latency` = **74097 ns**. A materially worse number stops the migration here. |
| 7.7 | `ping 192.168.1.121`, `mesaflash --device 7i96s --addr 192.168.1.121 --readhmid` | board answers, 7i85s SSERIAL enumerated, firmware matches `7i96s_7i85sd.bin` |
| 7.8 | LinuxCNC starts; `dmesg`/`linuxcnc_debug.txt` clean | no HAL load errors, no watchdog bite |
| 7.9 | E-stop: press and release | latches; Reset required; a watchdog bite also latches |
| 7.10 | Encoders: move each axis **by hand / MPG at the handwheel**, read the DRO | X and Z count in the right direction and scale (5080 counts/inch) |
| 7.11 | Spindle encoder: turn by hand | counts |
| 7.12 | Green / red cycle buttons | start / pause reach the GUI |
| 7.13 | `scripts/run_tests.sh` with LinuxCNC down | green |
| 7.14 | Generate the 23-program corpus and diff the G-code | byte-identical to the pre-migration output |

7.14 is the strongest software check available: the fix stack was verified
byte-identical on the corpus, so a difference here means the machine's
environment, not the code, changed something.

**Only after 7.1–7.14 pass** does the owner authorise motion, and then the normal
Gate process applies — the machine checklists on the still-open gate packets, in
their existing order. The migration does not grant motion.

---

## Phase 8 — Record and image again

1. **Image the migrated machine** before any machine work, so a rebuild never
   means re-deriving the tuning. Note the date and this folder's commit.
2. Write the session note: `session-notes/<date>-debian13-migration.md` — every
   phase's result, the latency numbers at idle and under load, what the
   EliteDesk-derived notes got wrong, and anything this procedure got wrong.
3. Update, in the same PR:
   - `CLAUDE.md` — the platform line (currently "LinuxCNC 2.9.6 … Debian 12
     bookworm, kernel 6.1.0-30-rt-amd64");
   - `requirements-lathe.txt` → replaced by the trixie lock;
   - `docs/CURRENT_STATE.md` and `docs/RISK_REGISTER.md`;
   - this folder — mark the status, and strike the display workaround if 3.4
     cleared it;
   - the mill repository's `commissioning/pc/README.md` and
     `lathe-pc-survey.md`, whose "the lathe still runs Debian 12 and LinuxCNC
     2.9.6" statements become wrong the moment this finishes.
4. Keep `requirements-lathe.txt` and the bookworm `lathe-twin.yml` in git
   history, not deleted: they are the rollback image's matching software.
