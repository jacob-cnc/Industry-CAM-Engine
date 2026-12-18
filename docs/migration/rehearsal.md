# Migration rehearsal · work package 6

**Status, 18 December 2026: draft. Nothing here ran on the lathe.** This page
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

## Timings

_Filled from the first complete run._

## Gaps found

_Filled from the first complete run._

## Running it

Dispatch `migration-rehearsal` (or push to its branch). It needs no secrets and
no owner settings. The evidence artifact holds logs, timings and reports from
fabricated state only. Re-pin `sources.env` when a package's head moves.
