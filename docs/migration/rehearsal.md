# Migration rehearsal · work package 6

**Status, 19 December 2026: combined run with every reviewed head green end to end, R6 restore tool included ([run 50430231368](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50430231368)). Earlier baseline: [run 50406295617](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50406295617). Nothing here ran on the lathe.**
records a rehearsal of the migration day in virtual machines, what it measured,
and what it found missing from the runbook and its tooling.

## What was rehearsed

The `migration-rehearsal` workflow runs on a GitHub runner with KVM and drives
the whole day against VMs, with the reviewed scripts run as they would be at
the machine:

| Step | Procedure | How it is rehearsed |
|---|---|---|
| Before | – | A Debian 12 VM shaped like the lathe: two NICs named `enp1s0` (Mesa, 192.168.1.1/24, no gateway) and `enp2s0` (shop DHCP) as NetworkManager profiles, the live checkout at `gate/2026-12-16`, a live-style `tool.tbl` (T4 VNMG `D0.064000`, T5, T6), `industry-cam.var`, the nine Desktop corpus inputs, a 2 MB stand-in bitfile, the installed tuning unit and boot arguments. **All contents are fabricated or copied from the repository.** |
| 1.1 | Capture | `capture-lathe-state.sh` from a separately staged copy (#72), to an `EXTERNAL` disk; then `lathe_backup.py verify --require-sidecar` off the machine. |
| 1.3 | Image | The raw-fallback block, extracted verbatim from `procedure.md`, against the powered-off disk exposed as a whole-disk block device. Then the remount checksum check. |
| 2 | Install | The Debian 13 netinst from `cdimage.debian.org`, its `SHA256SUMS` verified against the Debian CD key, installed **onto the same disk** with the phase 2 table preseeded (UEFI, GPT, EFI + ext4 root + 1 GB swap, Xfce/LightDM, all components, shop LAN on). |
| Failures | – | On a throwaway overlay of the fresh install: `install-offline.sh --apply` killed mid-`dpkg`, the refusal, `dpkg --configure -a`, re-run; `build-venv.sh` killed mid-build, the launcher refusal, the rebuild refusal. |
| 3–7 | Migrate | With **no internet** (both NICs restricted): the fresh-system prerequisites, the checkout staged from the offline copy, `install-offline.sh` (#74) simulate and apply, `git` verification of D2, 3.2 GRUB, the network profiles restored from the captured keyfiles, the 3.3 tuning block verbatim, reboot, 3.4 and 7.1–7.4, phase 4 `halcompile --install` and a HAL load test, the phase 5/6.1 restore with `restore-plan` before and after, 6.2 `build-venv.sh` from the kit (#71), 6.3 `verify.sh --mode full`, 6.4 the suite and architecture check, 7.5 an offscreen launch and font match, and the after inventory. |
| Rollback | 1.3 | The phase 1.3 image written to a **spare** blank disk, compared, booted, and its I1/I2/I4/I6 compared with phase 1. |

The source tree is a **stand-in for D2**, which the owner has deferred: WP1's
candidate (#73) with #71, #72 and #74 merged in, pinned in
`scripts/migration/rehearsal/sources.env`. All three merges are clean.

## What a VM can and cannot establish

| Claim | Container | VM (this rehearsal) | Lathe only |
|---|---|---|---|
| Kit is complete and installs offline | yes (#74) | yes, on a real netinst | |
| Fresh netinst has what the kit installer needs | no | **yes** | |
| Same-disk reinstall, UEFI, GRUB, boot to 6.12-rt | no | yes | firmware quirks of the N150 |
| Boot arguments reach `/proc/cmdline` | no | yes | that they help latency |
| NetworkManager roles restored from captured keyfiles | no | yes (names, routes) | real NICs, MACs, Mesa link |
| Tuning unit installs as root-owned copy | no | yes | governors, NIC queues, IRQ threads |
| `xvernier` builds and loads under 2.9.10 uspace | build only | yes (no hardware) | anything about servo timing |
| Venv, preflight, suite, architecture | yes | yes | |
| GUI launch | offscreen | offscreen + fonts | 1920×1080 display, DPI, touch |
| Capture, verify, restore, `restore-plan` | fixtures (#72) | yes, end to end | the real home, Conversational-Lathe data |
| Image restores and boots | no | yes (procedure correctness) | **time** on the real disk and USB |
| Latency, Mesa, HAL nets, E-stop, encoders, MPG, spindle | no | no | 7.6–7.12 |

Timings below are a runner's (4 vCPU, NVMe, a datacentre mirror). They bound
the work the scripts do, not the lathe's hours.

## Combined run, 19 December 2026

[Run 50430231368](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50430231368),
harness `12c8938`. VM evidence only: no live disk, controller, deployment or
machine test. The VM's Mesa network answers nothing at 192.168.1.121.

| Input | Pin |
|---|---|
| #73 WP1 candidate | `0bc42d6ddad7424ca3b3e1fb239a8a6021dfd529` |
| #71 WP2 runtime | `f4e43fd0862b1a8c8ed517235e4f8856ea818dff` |
| #78 R6 restore (on #72 `c8c3934`) | `a8eb2a4872e309b704b7549a43b1c85c7372bc2a` |
| #74 WP5 kit | `3ec5887671071cc060fa98e3f88f0dc473025717` |
| #70 WP7 procedure | `1ccfe3c60804cc5b322303766108847c3ff507cf` |
| Bookworm "before" checkout | `6a22c79b49f5c34012d41b73ba12308e91105ddb` (gate/2026-12-16) |
| **D2 stand-in** (merge of the five above, fixed dates; **not D2**) | `0eca79947163fc471e4eb639747530d3b5c603ea` |
| Kit root digest | `f9f67f73685809a3a1d413ad1446afd530a8f0357a17d14b441a7289a54612f9` |
| Phase 0 checkout tarball SHA-256 | `2158f7974e0342a5bce5ec080b70276c469a0073900834a2c06f8e10e3a30df8` |

Exceptions: the phase 0 tarball block clones from the stand-in's bundle, not
GitHub, because the stand-in exists only in the run. Dispositions and
expected-existing entries are generated by the harness and say
`WP6 rehearsal (VM, not owner review)`. On the lathe each is an owner decision.

What ran, in the order of procedure phase 3's offline list:

- **1.3 image, 1.4 restore.** The 1.3 block wrote `SOURCE-BYTES` (34359738368). The 1.4 block restored from a read-only mount to a 34 GiB spare. Preflight decompress took 14 s, write and compare 70 s, 85 s in total. The spare booted with I1, I2, I4 and I6 equal to phase 1. Ten refusal cases stopped with #70's exact line before any write, with the target hash unchanged: failed probe, one-line manifest, `EXPECT_BYTES` mismatch, rw medium, gzip one byte short, gzip one byte long (an extra member), truncated, corrupted, mounted target and swap target (`restore-refusals.txt`).
- **3.3.** The tarball was staged by digest. Right after the kit, the git checks passed. They stopped on a dirty tree (`CHECKOUT NOT CLEAN - STOP`) and on a corrupt index (exit 128), then passed again.
- **Kit.** Simulate, apply (60 s) and a repeat apply (8 s) all passed. An apply killed mid-dpkg was refused, then repaired by `--recover --apply`. 3.1 and phase 4 were checks only: no holds, the rt kernel and headers, the LinuxCNC key fingerprint, 1:2.9.10, and the modules from dist-packages. The new SSH host key fingerprints were recorded.
- **6.1 with R6** (`trixie/restore-apply.txt`):
  - The no-write plan listed 20 writes, and no unexpected existing content was found on the fresh install.
  - Refusals happened before any write for a short SHA (64), running as root (BLOCKED) and a running `rtapi_app` under `halrun` (BLOCKED).
  - The apply was killed with SIGKILL after 4 replacements (through the module's test hook). It then resumed from the journal, wrote 16, and reached QUALIFIED.
  - A repeat apply wrote 0 ("already completed"). Without dispositions it gave COPY COMPLETE, NOT QUALIFIED (3). An edited `industry-cam.var` was refused.
  - `restore-plan --qualify --dispositions` exited 0. `--expect-identical` exited 3, as designed.
  - #72's negative cases 0–8 and a final positive check all gave the expected exit code and text, with the JSON agreeing (`trixie/verdict-negatives.txt`).
- **I1–I6.** I1, I2, I5 and I6 were equal to phase 1. I3 matched D2. I4 had HEAD = D2 and `git status` exit 0, with only ` M tool.tbl` and `?? commissioning_state.json`, and tool.tbl's hash equal to I1 (`inventory-compare.txt`).
- **6.2–6.4.** The venv from the kit took 21 s. `verify.sh` passed 318 checks. The suite gave **5298 passed** in 10.4 min. The GUI stayed up offline for 45 s.

The extra decompression pass costs one more full read of the image. On the
lathe's 476.9 GiB disk that adds roughly one `gzip -dc` of the whole image to
the restore (an estimated 20–40 min on the N150 from USB). The rollback
projection becomes **about 2–3 h**, still inside the 1.5–3 h estimate, at its
upper end.

## Timings

Run [50398634520](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50398634520)
(D2 stand-in `c944aaa`, WP2 at `f4e43fd`); confirmed by run
[50406295617](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50406295617)
(WP5 at `d718210`): apply 82 s, suite 16.2 min, rollback write 50 s, compare 38 s,
interrupted kit install repaired by `--recover --apply` in 109 s. Runner wall clock, 4 vCPU, NVMe,
datacentre mirror. **These bound the work the scripts do, not the lathe's hours.**

| Phase | Rehearsal | What the lathe adds | Projected at the lathe |
|---|---:|---|---:|
| 1.1 capture + off-machine verify | 4 s (28 MB archive) | Real home (Desktop folders up to the 2/4 GiB caps), extract and read the inventory against live files, network.md checks | 30–45 min |
| 1.3 raw image (dd + gzip + full `cmp`), remount check | 2 min for a 32 GiB disk | 476.9 GiB read **twice** (dd, then `cmp`) at SATA/USB speed, `gzip -1` on an N150 | 60–100 min (Clonezilla used-blocks: 20–40) |
| 2 Debian 13 netinst (Xfce, LAN) | 4–6 min unattended | Typing the answers, shop-LAN download speed, UEFI menu on the N150 | 30–60 min |
| 3–5 kit simulate + apply | 10 s + 87 s | Kit is copied off USB and verified on every run (twice: simulate, apply); N150 dpkg | 10–20 min |
| 3.2 GRUB, 3.3 checkout/network/tuning, reboot, 3.4/7.1–7.4 | under 1 min | Owner reviews each block, MAC/port matching, display check | 30–45 min |
| 4 `halcompile --install` | 1 s | | 5 min |
| 5/6.1 restore + both `restore-plan` runs | 3 s | Reviewing every `differs` (custom.hal, launchers, grub, hosts, sshd), T4/T5/T6 by eye | 30–45 min |
| 6.2 venv from the kit | 31 s | N150 | 3–5 min |
| 6.3 `verify.sh --mode full` | 4 s | | 5 min |
| 6.4 suite | **17.4 min** (5245 passed) | N150 is slower than 4 runner vCPU | 30–45 min |
| Architecture check | seconds | Compare 15 findings by identity | 10 min |

What this changes in the 10–11 hour estimate: the scripted work for phases
1.1–6.4 is under 30 minutes of machine time in the VM, so the day is set by
four things the VM cannot shorten: the whole-disk image (1–2 h by the raw
fallback, about half that with Clonezilla), the latency runs L1–L5 (about
2 h of clock time before any repeat), the phase 7 physical checks with the
Gate, and owner review between blocks. Phases 0–6 on day 1 fit in roughly
5–7 hours including L1–L4. That leaves margin inside the two-day window rather
than calling for a longer one. The suite must still run once on the lathe,
because 17 minutes on 4 runner cores is not the N150's time.

**Rollback (restore estimate 1.5–3 h).** The rehearsal wrote the phase 1.3
image to a spare blank disk (49 s), compared it byte for byte (42 s), booted it
(10 s) and found I1, I2, I4 and I6 equal to the phase 1 values, with the Mesa
route back on `enp1s0`. Scaled to the real disk the write and compare are each
one full-disk pass, about 25–50 min each at SATA/USB speeds. With the boot,
the inventory checks and the one 20-minute L1 latency run that
`inventory-and-rollback.md` §3 requires, that is **1.5–2.5 h for the raw image**.
That is inside the 1.5–3 h estimate, but toward its upper half. Only a timed
spare-disk restore on the lathe's own hardware measures it.

## Gaps found

Each is reported to the package that owns the file. None was fixed by editing
another package's files from here.

| # | Gap | Evidence | Owner / closed by |
|---|---|---|---|
| R1 | **Venv build failed `pip check` on a real netinst.** Debian's `apt-listchanges` (standard task) requires `debconf`, which has no dist-info, and `--system-site-packages` exposes it. A container never shows it. | Run 50379076175 `trixie/build-venv.log` | WP2. **Closed** by #71 `f4e43fd`; run 50430231368 venv OK, 318 checks |
| R2 | **A fresh netinst has no `git`.** Procedure 3.3 clones and verifies D2 before the kit, but offline `git` arrives only with the kit, and the kit installer runs from the checkout. `python3` and `sqv` are present. | `trixie/fresh-netinst.txt` | **Closed** by #70 `1ccfe3c` 3.3 (tarball by digest, git checks after the kit); run 50430231368 `trixie/stage-checkout.txt`, `checkout-refusals.txt` |
| R3 | **Procedure phases 3.1, 4, 5 and 6.2 still give online `apt` commands.** The kit flow is only in `offline-kit.md`. There is no single ordered offline runbook. | `procedure.md` at the D2 stand-in | **Closed** by #70 `7fc19d6` (Migration-day order, offline); run 50430231368 follows it, no `apt install` outside the kit |
| R4 | **Interrupted kit install cannot be recovered as documented.** dpkg killed 15 s into apply left `git` half-installed. `dpkg --configure -a` then re-run still refuses (`dpkg --audit` not empty) and there is no network to reinstall. `dpkg -i` of that `.deb` from the kit pool, then the re-run, passed. | `failures/kit-interrupt.txt` | WP5. **Closed** by #74 `d718210` `--recover --apply`; run 50430231368 `failures/kit-interrupt.txt` |
| R5 | **Restore inventory says `copy` for tracked files that D2 owns.** Copying the Bookworm `display_gui.sh` and `launch_gui.sh` back would undo #71's interpreter selection, and `custom.hal`'s uncommitted live line conflicts with D2's file. `inventory-and-rollback.md` I3 says those must equal D2. So `restore-plan --expect-identical` (exit 3) can never pass after a correct restore. | `trixie/restore-apply.txt`, `restore-plan-after.txt` | **Closed** by #72 `c8c3934` (pinned D2 ownership, `--qualify --dispositions`); run 50430231368 QUALIFIED, strict exit 3 by design |
| R6 | **There is no restore apply tool.** `restore-plan` stops at the dry run, and phases 5/6.1 copy by hand. The rehearsal's `restore_apply.py` did it (29 copied, 3 kept at D2, 8 manual) but it is not reviewed tooling. | same | **Implemented** by #78 `a8eb2a4` (draft, in review) and rehearsed in run 50430231368; the rehearsal helper is removed. Open until #78 is reviewed |
| R7 | **I4 fails as written.** After the restore, `git status` shows `?? commissioning_state.json` as well as `M tool.tbl`. That file is an untracked inventory item restored by copy. | `trixie/inventory-after.txt` | **Closed** by #70 `64aeb71` (I4 allows it, tool.tbl = I1); run 50430231368 I4 PASS |
| R8 | **The raw-fallback image has no written restore command.** 1.3 says "use the matching recovery method". The rehearsal used `gzip -dc | dd`, then `gzip -dc | cmp`. | `rollback-*` timings | **Closed** by #70 `1ccfe3c` §1.4; run 50430231368 restore + 10 refusals |
| R9 | `launch_gui.sh` goes into full machine mode if anything answers ping at 192.168.1.121. That is by design, but a simulation or VM must keep .121 silent. The GUI also ignores SIGTERM: the probe needed KILL at 45 s. | `trixie/gui.txt` | Note only |

Rehearsal artifacts, not gaps: no default route on the restricted VM LAN; no
cpufreq in a VM (7.3); `xvernier.so` is unowned by dpkg, which is correct (I16).

## Running it

Dispatch `migration-rehearsal` (or push to its branch). It needs no secrets and
no owner settings. The evidence artifact holds logs, timings and reports from
fabricated state only. Re-pin `sources.env` when a package's head moves.
