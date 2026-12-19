# Readiness review · 17 December 2026

**Hold the reinstall.** Next, complete Z1 and reconcile the three Bookworm packets with the owner. Keep the live tool table and the corrected PR expectations together. Do not regenerate the hand-edited packets.

## Evidence and scope

| Record | What to carry forward |
|---|---|
| [Industry #65 at 734d040](https://github.com/jacob-cnc/Industry-CAM-Engine/tree/734d040/docs/migration) | Draft plan and 61 Python pins. The live checkout recorded in the guide is [cca4831](https://github.com/jacob-cnc/Industry-CAM-Engine/tree/cca4831). Neither revision is an approved deployment choice. |
| [Mach3-to-LinuxCNC #6](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/pull/6) | Its main-branch link to the lathe guide is premature while #65 is open. Use the dated [survey](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/blob/42d9847/commissioning/pc/lathe-pc-survey.md), [key and pin](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/tree/42d9847/commissioning/pc/files) and [package digests](https://github.com/jacob-cnc/Mach3-to-LinuxCNC/tree/42d9847/commissioning/pc/linuxcnc-2.9.10). Verify them at use. Leave the EliteDesk, 7I95T, BIOS and mill venv instructions with the mill. |
| [Conversational Lathe installer](https://github.com/jacob-cnc/Conversational-Lathe/blob/e17764d/docs/install.md) and [decisions](https://github.com/jacob-cnc/Conversational-Lathe/blob/e17764d/docs/decisions.md) | Same target, separate application. If present, preserve jobs, NGC, recovery data under ~/.convlathe and its install record. Rebuild its own venv separately after migration. Keep its venv separate from Industry CAM. |
| [D3 results](venv.md) | Dedicated venv on the four-fix stack. Review the program comparison before scheduling D2. |
| [Probe #64](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/64) and [fix-stack run](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50184193012) | Logs show 1,502 passed, 13 skipped, environment pins excluded, 36 layout passes and 15 architecture findings. Require an explicit clean-install result against the final combined revision. Keep [OCP 8](https://github.com/jacob-cnc/Industry-CAM-Engine/issues/66) separate. |

## Before scheduling downtime

- [ ] Record dispositions for [B1–B4](blockers.md). Check the live labels again. Review #58, #60, #62 and #63 in dependency order. Verify fixes and required assets actually coexist in the chosen build.
- [ ] Record D2 after the queue clears. Compare the red-button changes against the selected commit. Preserve the original branch and complete working state even if a different revision wins.
- [ ] D3 is settled. Reproduce the [venv checks](venv.md) against D2. Verify the live display launcher, offline launcher and test runner all select the same interpreter with the user site disabled. Compare the full 23-case corpus using captured inputs and the live tool table.
- [ ] Agree on a latency measurement protocol and rejection criterion before changing the OS. Record thread, period, duration, load and worst jitter on both systems. The historical 74,097 ns alone supplies no threshold.
- [ ] Confirm separate live recovery media, storage capacity, restore target identity and the operator responsible for recovery. Keep sensitive archives offline.

## Before erasing anything

| Required evidence | Acceptance |
|---|---|
| State archive | `lathe_backup.py verify --require-sidecar` exits 0 on the off-machine copy, and `restore-plan --include-evidence --expect-identical` exits 0 against the stopped system ([backup.md](backup.md)). Check T4 VNMG D0.064000, T5 and T6 in the plan's tool-table output. Investigate any discrepancy. |
| Local changes | Captured under `git/`: HEAD and branch, staged and unstaged binary diffs, untracked and relevant ignored files, worktrees, stashes, unpushed commits and a bundle of every ref. The restore plan's git rehearsal must re-apply them. Linked worktrees listed there are separate checkouts: capture them separately. |
| Programs and references | Desktop/CNC Program Files, BACKUP linuxcnc, Kiro LinuxCNC, nc_files and ~/.convlathe are copied whole up to 2 GiB each, and everything else on the Desktop up to 4 GiB; prior config trees are optional. Review anything in `evidence/too-large/` and every `symlink-not-captured` line of the restore plan with the owner. |
| [Regression corpus](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/734d040/scripts/regression/corpus.txt) | The manifest contains 23 paths, including 9 absolute Desktop paths and 14 repository paths. Archive all inputs and hashes. With LinuxCNC down, use the [regression tools](https://github.com/jacob-cnc/Industry-CAM-Engine/tree/734d040/scripts/regression) with the captured tool table. Preserve generated NGC, interpreter results, stderr and input-to-output mapping on external media. Require 23 complete cases. |
| Comparison design | Use identical source, settings, manifest and table for the platform comparison. If D2 differs from the running build, also record the old-build baseline and isolate the source change on Bookworm or a qualified twin. An unexplained mixed comparison blocks sign-off. |
| [Network backup](network.md) | Verify originals against extracted keyfiles and SHA256SUMS. Match the two physical ports to their roles. Record any missing optional diagnostics and resolve the gaps before reinstalling. |
| Hardware and services | Record both port MACs and NetworkManager roles, route, board identification and pin report, HAL mapping, firmware file digest, service units, SSH requirements and current governor/NIC results. Keep the original bitfile independently. Preserve the existing SSH requirement unless the owner changes it. Verify the installed tuning service uses its root-owned copy. No firmware writes. |
| Rollback | Complete [phase 1.3](procedure.md) and record the external image verification. Keep this original image separate from the later migrated image. |

## Sign-off record

For each check record date, operator, source and target SHA, evidence path, result and any exception. Record image ID, archive digest, installation media, network identities, D2, D3 and rollback decision. Keep commissioning approval separate from the software and recovery record.
