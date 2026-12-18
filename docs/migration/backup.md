# State archive: inventory, verification and dry-run restore

**Scope** · What phase 1.1 captures, how to prove the off-machine copy is whole,
and how to see what a restore would change before anything is written. None of
this replaces the full-disk image in phase 1.3, which is the only rollback.

Nothing here has been run on the lathe. It is software-verified against
synthetic fixtures only (`tests/migration/test_lathe_backup.py`).

## The pieces

| File | Role |
|---|---|
| `scripts/migration/lathe-inventory.json` | The reviewed list of what must be preserved, each entry `mandatory`, `conditional` or `optional`, with a restore mode. Change it in a PR, never on the machine. |
| `scripts/migration/capture-lathe-state.sh` | Phase 1.1. Captures network, system facts and Python runtime itself, then hands the inventory to `lathe_backup.py capture`, packages the result and verifies it. |
| `scripts/migration/lathe_backup.py` | Standard library only; runs on Bookworm's Python 3.11 and Trixie's 3.13. `capture`, `verify`, `restore-plan`. |

Run the Python tool isolated, always with the Debian interpreter:
`/usr/bin/python3 -I scripts/migration/lathe_backup.py …`. `-I` keeps the
checkout, `PYTHONPATH` and the user site out of it.

## What the inventory covers

| State | Items | Class |
|---|---|---|
| Offsets and parameters | `industry-cam.var` | mandatory, critical |
| Live tool table | `tool.tbl` from the live checkout, never the repository's | mandatory, critical |
| INI and HAL | `industry-cam.ini`, `industry-cam.hal`, `custom.hal`; postgui, commissioning and x-vernier files when present | mandatory / conditional |
| Commissioning state | `commissioning_state.json`, `.tool_tab_settings.json`, `~/.config/IndustryCAM` (QSettings), `session-notes/` | conditional |
| Firmware | `~/7i96s_7i85sd.bin` | mandatory, critical |
| Tuning | checkout `set-cpu-performance.sh` and unit, the **installed** `/etc/systemd/system/cpu-performance.service` and any drop-ins, `/etc/default/grub`, `~/.latency` | mandatory |
| Git state of the live checkout | branch and HEAD, porcelain v2 status, staged and unstaged **binary** diffs, untracked files, relevant ignored files, ignored list, worktrees, stashes, unpushed commits, sanitized remotes, and a bundle of every ref | mandatory |
| Regression inputs | every absolute path in `scripts/regression/corpus.txt` (nine Desktop files today) as its own item | mandatory |
| Operator programs | `~/linuxcnc/nc_files`, `~/Desktop/CNC Program Files` | conditional |
| Other Desktop material | `BACKUP linuxcnc`, `Kiro LinuxCNC`, and everything else on the Desktop (loose files and folders, including the installer copy) | conditional |
| Conversational-Lathe | `~/.convlathe` (jobs, NGC, recovery data). Its venv is rebuilt, never copied. | conditional |
| Logs and history | `linuxcnc_debug.txt`, `linuxcnc_print.txt`, `gmoccapy.log`, `qtvcp.log`, `gladevcp.log`, `.machine_log_history`, `.axis_mdi_history`, `autosave.halscope` | optional |
| Host settings | hostname, hosts, fstab, apt sources, udev rules, `sshd_config` and drop-ins, `~/.ssh/authorized_keys` | mandatory / conditional |
| Older trees | `industry-cam-backup-2026-05-17`, `industry-cam.pre-integration-2026-11-10` | optional |

**Classes.** A `mandatory` item that is absent, unreadable, changed while it
was copied, or over its size limit makes the capture INCOMPLETE. A
`conditional` item may be absent, but if present it must be captured whole. An
`optional` item only ever warns. Trees never follow symlinks; each symlink is
recorded with its target, warned about, and listed by the restore plan as
`symlink-not-captured`, because what it points to is not in the archive. A file
whose name is not valid UTF-8 cannot be recorded reliably: it makes its item
INCOMPLETE, by name, until it is renamed or copied off by hand. Untracked
directories in the checkout (a nested repository, for instance) are captured
whole under `git/untracked/`. A capture taken while `milltask`, `rtapi_app` or
`linuxcncsvr` is running is INCOMPLETE, because `industry-cam.var` is written
at shutdown.

**Not captured, deliberately:** SSH host private keys (root-only; see the open
question below), Wi-Fi or VPN profiles, the Python 3.11 user site, and any
venv.

## The partial-capture contract

Any failure, network or inventory:

1. the archive is still written, so the evidence survives;
2. it is named `…-INCOMPLETE.tar.gz` and holds `INCOMPLETE.txt` listing every
   reason (and `evidence/*-FAILED.txt` for a failed step);
3. the script exits 1;
4. `verify` rejects it, and `restore-plan` refuses to plan from it.

## The archive

~~~
lathe-state-<stamp>/
  manifest.json      schema lathe-state-manifest/1: complete, reasons, per-item status,
                     per-file path, SHA-256, size, item, source, mode, mtime
  SHA256SUMS         every file, manifest.json included (sha256sum -c compatible)
  INCOMPLETE.txt     only when incomplete
  files/config/…     inventory items under the live checkout
  files/home/…       … under the operator's home
  files/system/…     … under /
  files/corpus/NN/…  regression inputs
  git/               live checkout state
  network/  system/  evidence/
lathe-state-<stamp>.tar.gz.sha256   beside the tarball: record it off the machine
~~~

## Verify the off-machine copy

~~~bash
/usr/bin/python3 -I scripts/migration/lathe_backup.py verify \
    /media/…/lathe-state-<stamp>.tar.gz --require-sidecar
~~~

It reads the tarball in place; nothing is extracted. Exit 0 means all of:

- the tarball matches its `.sha256` sidecar;
- every member is a regular file or directory under one `lathe-state-*` top
  directory (no links, devices, absolute paths or `..`);
- every file matches the manifest's size and SHA-256, nothing is missing and
  nothing is extra, and `SHA256SUMS` agrees;
- the capture recorded itself complete, with no marker files;
- **against the verifier's own copy of the inventory** (pass the reviewed
  one with `--inventory`), every mandatory item is present with verified bytes,
  and every corpus path in the captured `corpus.txt` has its file. An archive
  captured with a different inventory fails. Re-computing checksums after
  deleting a file therefore does not get it past the verifier;
- `network/` holds the profile map, at least two keyfiles and two port
  records, all consistent with `network/SHA256SUMS`.

It prints paths, counts and digests, never file contents. `--json FILE` writes
the result for the sign-off record.

The verifier proves the archive is whole and consistent with itself. It
cannot prove the live machine had no other state worth keeping. The
[readiness](readiness.md) comparison against the stopped system is still
required.

## Dry-run restore

~~~bash
/usr/bin/python3 -I scripts/migration/lathe_backup.py restore-plan ARCHIVE \
    --config ~/linuxcnc/configs/industry-cam --home ~ [--system-root /] \
    [--include-evidence] [--expect-identical] [--json plan.json]
~~~

Verifies first and refuses an unverified archive (`--evidence-only` lists
one, still exit 1). For every restorable file it reports `identical`,
`differs`, `create`, `conflict-symlink`, `conflict-not-file` or `unreadable`,
with `critical` on the offsets, tool table, INI, HAL and firmware. It also
gives a per-tool diff of `tool.tbl` (so a repository table on the target shows
up as T4 `D0.064000` → `D0.032000`), the parameter numbers that differ in
`industry-cam.var`, and a **git rehearsal**: it clones the captured bundle into
a private temporary directory, checks out the captured HEAD and re-applies the
staged and then the unstaged diff.

It opens target files read-only and writes nothing outside its temporary
directory. `--expect-identical` exits 3 on any difference, recorded symlinks
included: use it after a
restore (phase 6.1, or a rehearsal VM) to prove the result matches the archive.

`manual` items (tuning unit, grub, hostname, hosts, udev, SSH) are compared
but are reapplied by hand under the named procedure step, never copied back
blindly. File modes and ownership are recorded in the manifest but not
compared.

## Exit status

| Code | `capture` | `verify` | `restore-plan` |
|---|---|---|---|
| 0 | complete | passed | verified, plan produced, git rehearsal ok |
| 1 | error | failed | archive unverified, or git rehearsal failed |
| 2 | INCOMPLETE | – | – |
| 3 | – | – | `--expect-identical` found a difference |
| 64 | usage or invalid inventory | same | same |

## Confidentiality

The archive holds NetworkManager keyfiles and `authorized_keys`. Keep it, its
extracted copies and `plan.json` on private encrypted media, out of Git, CI
artifacts, PRs and chat. Record verification outcomes, not contents.

## SSH host identity

**Decided (Jacob, 18 December 2026,
[PR #72](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/72#issuecomment-7832791468)):**
fresh Trixie host keys. Host private keys stay out of the archive and out of
the capture's privileges; the Bookworm public fingerprints are kept for
rollback; new fingerprints are verified at the controller console before any
client trust changes; host-key checking stays enabled. SSH access itself is preserved:
`sshd_config`, its drop-ins and `authorized_keys` are captured and reviewed
separately (`manual` items).

1. **Before the reinstall.** The capture records the Bookworm host **public**
   key fingerprints (algorithm and SHA-256) in
   `system/ssh-host-fingerprints.txt`. Also record them from the trusted local
   console, outside the archive. List every client, alias, address,
   nondefault port and unattended job that pins the old identity. No
   `known_hosts` or `HostKeyAlias` use exists in this repository; external
   clients still need checking. If a pinned dependency cannot be re-enrolled,
   take that exception to Jacob before reinstalling.
2. **After the reinstall.** A pinned client may refuse to connect outright,
   not just warn. On the installed controller's local console, read the new
   fingerprints, for example
   `ssh-keygen -l -E sha256 -f /etc/ssh/ssh_host_ed25519_key.pub`. On each
   client, check the offered key for the same algorithm against that
   independent record. Keep a copy of the client's original trust entries for
   rollback, replace only the relevant entries, and keep host-key checking
   enabled. Stop on any unexplained mismatch. Prove a login works before
   relying on remote access.
3. **On rollback.** Check the restored controller's keys against the recorded
   Bookworm fingerprints before restoring the clients' original entries.

References: [ssh(1) verifying host keys](https://man.openbsd.org/ssh.1#VERIFYING_HOST_KEYS),
[ssh-keygen(1)](https://man.openbsd.org/ssh-keygen.1).

## Open questions

- **Conversational-Lathe.** Only `~/.convlathe` is inventoried. Its checkout
  and install record locations need confirming against that project's
  installer before the inventory is final.
- **Size limits.** Program trees are capped at 2 GiB each and the rest of the
  Desktop at 4 GiB; over
  the cap the tree is listed in `evidence/too-large/` and the capture is
  INCOMPLETE. Check actual sizes on the day.
