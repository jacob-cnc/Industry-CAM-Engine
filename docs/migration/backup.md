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
| `scripts/migration/lathe_restore.py` | Phase 6.1. The reviewed restore-apply: a no-write plan by default; with `--apply`, writes only reviewed `copy` items, journalled and atomic, then qualifies. Same inventory and rules as `restore-plan`. |

The tooling is **Linux-only** (POSIX paths; its tests skip elsewhere). Its evidence of record is the Debian CI run, not a Windows run.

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
| Conversational-Lathe | default data home `~/.convlathe`, the install record under each prefix in use, and every path a record or `CONVLATHE_HOME` names (see below). Its venv is rebuilt, never copied. | conditional, reconciled |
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
`differs`, `create`, `conflict-symlink`, `conflict-symlink-parent`, `conflict-not-file` or `unreadable`,
with `critical` on the offsets, tool table, INI, HAL and firmware. It also
gives a per-tool diff of `tool.tbl` (so a repository table on the target shows
up as T4 `D0.064000` → `D0.032000`), the parameter numbers that differ in
`industry-cam.var`, and a **git rehearsal**: it clones the captured bundle into
a private temporary directory, checks out the captured HEAD and re-applies the
staged and then the unstaged diff.

Every directory component from `/` down to each target is checked: if any
is a symlink (including the restore root itself), the file is
`conflict-symlink-parent`, because a match there may be bytes on another disk.
The tool-table and parameter diffs read the target only when it is a verified
regular file; otherwise they say the target was not compared. A link that is
meant to be there on the new system cannot pass `--expect-identical`: record it
and its reason in the sign-off, and compare its destination with a separate
`restore-plan` run whose roots point at the real directory.

It opens target files read-only and writes nothing outside its temporary
directory. It has two outcomes, both exit 3 on a difference. Either exits 1,
and never passes, if the archive failed verification (an `--evidence-only`
inspection included) or the Git rehearsal failed:

- `--expect-identical`, the **strict forensic** comparison: every restored
  file `identical` to the archive and every deploy-owned file
  `matches-deploy`. Nothing is waived, manual files and recorded symlinks
  included.
- `--qualify` (needs `--deploy-commit`), the **qualification** outcome for
  phase 6.1: `copy` files exactly `identical`, D2 files exactly
  `matches-deploy`, and every other difference (a `manual` file that differs,
  a recorded symlink, a D2 file that differs from the captured live one)
  explicitly disposed of in `--dispositions FILE`. The verdict itself also
  requires a verified archive and a successful Git rehearsal, so an
  evidence-only inspection never qualifies. Evidence items are not judged.

The verdict is decided once, before anything is printed or written: the
printed `QUALIFIED` / `NOT QUALIFIED` line, the `--json` file (`exit_code`,
`qualification.passed`, `strict.passed`) and the exit code always agree.

A dispositions file is a JSON list of reviewed differences:

~~~json
[{"target": "/etc/default/grub", "target_sha256": "<sha256 of the reviewed file>",
  "reason": "Debian 13 grub with the phase 3.2 boot arguments", "by": "Jacob"}]
~~~

Every entry needs exactly these four keys: `target` an absolute path,
`target_sha256` 64 lowercase hex or `null` (absent target or recorded
symlink), and `reason` and `by` non-blank strings. A malformed entry, a key
repeated inside an entry, or two entries for the same target are refused
with exit 64, not coerced or overwritten.
Each one matches only that exact target state: if the file changes after
review, the disposition is stale and qualification fails. A disposition that
matches no current difference also fails. A disposition never changes a file,
and nothing is waived silently.

**Files the deploy commit owns (`deploy`).** The INI and HAL files, the
x-vernier and commissioning configs, `xvernier.comp` and both launchers
(`display_gui.sh`, `launch_gui.sh`) come from D2, **never from the archive**.
Copying the Bookworm launchers back would undo the new venv startup, and the
live `custom.hal` line would contradict D2 (rehearsal finding R5, PR #77).
For these the plan checks the target against the **approved deploy commit**,
not against the archive. Pass it with `--deploy-commit <full D2 SHA>`, taken
from the independent readiness record: the target checkout's HEAD must equal
it, and ownership and blobs come from that commit's **tree** (`git ls-tree`),
never the index, so a staged removal cannot hand a file back to the archive.
Without `--deploy-commit` the plan is diagnostic only.

| Action | Meaning |
|---|---|
| `matches-deploy` | The target equals the pinned D2's committed file (I3). |
| `matches-head-unpinned` | Equal to whatever HEAD is checked out; no D2 was given. Diagnostic, fails both outcomes. |
| `deploy-modified` | The target differs from D2's file, for instance an old launcher copied back. Fails. |
| `deploy-missing` | D2's file is absent from the target. Fails. |
| `deploy-unverifiable` | Not a git checkout, HEAD is not the pinned D2, or a git read failed. Fails closed. |

**Ownership is by destination.** Every file that would land inside the target
checkout is checked against D2's tree, whichever item carries it, an
`--extra` included. Two archive files bound for one destination are
`conflict-duplicate-destination` unless they are the same bytes under the same
rule from the reviewed inventory; an `--extra` may never alias another item. If
D2's tree cannot be read, `copy` files inside the checkout are marked
`ownership_unverified` and fail.

When D2's file differs from the captured live one the plan also says
`live-differs` (`live_differs_from_deploy` in JSON). That is expected for the
launchers. For anything else, `custom.hal` especially, confirm that D2
deliberately carries or drops the live change, using `git/unstaged.diff` and
`git/staged.diff`, and record it in the sign-off. Nothing is copied to make
it go away.

Any `copy` item whose path D2 tracks is also held at D2, so a file that D2
starts tracking later cannot be silently overwritten. The one deliberate
exception is the live `tool.tbl` (`overrides_deploy`, procedure 1.2), which is
why I4 expects `M tool.tbl` after a correct restore. The restore mode comes
from the verifier's reviewed inventory, not from the archive.

`manual` items (tuning unit, grub, hostname, hosts, udev, SSH) are compared
but are reapplied by hand under the named procedure step, never copied back
blindly. File modes and ownership are recorded in the manifest but not
compared.

## Restore apply (`lathe_restore.py`)

`restore-plan` only compares. `lathe_restore.py` is the one reviewed tool that
writes a restore, and only onto a **new** system during phase 6.1, never onto
the running Bookworm controller. Run it as jacob, with LinuxCNC stopped, from
the reviewed checkout:

~~~sh
R="/usr/bin/python3 -I scripts/migration/lathe_restore.py $ARCHIVE \
   --config ~/linuxcnc/configs/industry-cam --home ~ --deploy-commit $D2"
$R --json plan.json                     # no-write plan (the default)
$R --apply --dispositions disp.json --json apply.json
~~~

It never takes a plan file as authority. Every run re-verifies the archive
(the `.sha256` sidecar is required; a directory is refused), re-checks that the
checkout's HEAD is the pinned D2 and that the Git rehearsal passes, and runs a
fresh preflight. Any of the following blocks it with exit 1 before anything is
written:

- no LinuxCNC process may be running;
- it must be run as the owner of the target home, so not as root;
- the home and checkout roots must not be reached through a link;
- there must be free space for the staged copy, the preserved files and the
  temporary files, plus 64 MiB.

**What it writes.** Only entries that the reviewed inventory marks `copy`
(after ownership by destination), and only inside the target home or
checkout. It never writes `deploy` (D2), `manual`, `evidence` or system
files, the network profiles, SSH host keys or `authorized_keys`, an operator
`--extra`, or a corpus alias. An `--extra` is listed as `not-applied` and
must be restored by hand; the qualification then proves it arrived.

**What refuses the whole apply** (exit 3, nothing written):

- a link in a destination path;
- a duplicate or ambiguous destination;
- unverified ownership;
- any existing target that is not:
  - absent;
  - already identical;
  - the D2 version of an `overrides_deploy` item (the live `tool.tbl`); or
  - listed in a reviewed `--expected-existing FILE` (the dispositions format:
    target, target_sha256, reason, by).

An `--expected-existing` entry that matches nothing is stale and also refuses.

**How it writes.** It first records the plan in a journal, by default
`~/.local/state/lathe-restore/<archive digest>/journal.json`. Each needed
archive member is staged there and checked against the verified manifest
SHA-256. Each file it will replace is copied first to `preserved/`. Then, one
file at a time, it:

1. creates any missing parent directories;
2. writes a temporary file beside the target, then fsyncs it and checks its hash;
3. **rechecks the target immediately before replacing it**;
4. renames the temporary file over the target atomically;
5. fsyncs the directory;
6. marks the file done in the journal.

**Interrupted, repeated, drifted.** Rerunning the same command resumes from
the journal:

- a file already replaced is recognised;
- a leftover temporary file is removed;
- any target that is neither its recorded prior state nor the archive version
  stops the apply (exit 1) or refuses it (exit 3), with nothing further written.

A repeat after completion writes zero files. A journal from another archive,
D2 or target is refused; move it aside only after review.

**Copy is not qualification.** After writing, it runs the same qualification
as `restore-plan --deploy-commit D2 --qualify --dispositions` (above). It
prints `QUALIFIED` and exits 0 only if that passes. Otherwise it prints
`COPY COMPLETE, NOT QUALIFIED.` and exits 3.

| Code | `lathe_restore.py` |
|---|---|
| 0 | no-write plan clean, or applied (or nothing to do) and qualified |
| 1 | archive, D2, Git rehearsal or preflight blocked; drift or I/O error during apply |
| 3 | apply refused by the plan, or copy complete but not qualified |
| 64 | usage (short SHA, directory archive, bad `--expected-existing` / `--dispositions`) |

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

## Paths outside the fixed inventory

Some state has no fixed location. Reconcile it **before** the capture and pass
it to the script after the output directory:

~~~bash
CONFIG_DIR=… bash capture-lathe-state.sh "$EXTERNAL_DIR" \
    --extra /home/jacob/jobs-elsewhere \
    --convlathe-prefix /opt/convlathe \
    --extra-checkout /home/jacob/src/Conversational-Lathe
~~~

- `--extra PATH` copies a file or tree (no size cap) as a **mandatory**
  `extra.NN` item; the verifier requires it and `restore-plan` compares it at
  its original path.
- `--extra-checkout PATH` records another git checkout's full git state
  (`extra-git.NN`: HEAD, staged and unstaged diffs, untracked and relevant
  ignored files, bundle of every ref).
- `--reviewed-path PATH` states that a path was looked at and holds nothing to
  keep (an install prefix rebuilt by the installer, for instance). It is
  recorded in the manifest.

**Conversational-Lathe** (per its installer at e17764d,
[`install.sh` 19–23, 115–116](https://github.com/jacob-cnc/Conversational-Lathe/blob/e17764d/packaging/linux/install.sh#L19-L23)
and [`environment.py` 69–85](https://github.com/jacob-cnc/Conversational-Lathe/blob/e17764d/convlathe/environment.py#L69-L85),
reviewed by Codex on PR #72): the installer writes
`$CONVLATHE_PREFIX/share/convlathe/install-record.json` with the venv beside
it (default prefix `~/.local`). The record is `doctor` JSON, with
`package_dir`, `python_executable` and `data_dir` nested under `inventory`.
There is no fixed checkout; for an editable install `package_dir` is a
subdirectory of the checkout. `CONVLATHE_HOME` moves recovery and settings
data, and jobs and NGC can be saved anywhere. The capture therefore:

- checks every prefix in use: the default, `$CONVLATHE_PREFIX` if set, and
  each `--convlathe-prefix PATH`. A prefix with `share/convlathe` or
  `bin/convlathe` is an install; its record is captured as its own
  **mandatory** `convlathe.record.NN` item and must be present, non-empty
  and valid JSON, even if the prefix is also an `--extra`. Both a default and
  a custom install are kept when both exist. Its installer tolerates a failed
  `doctor`, so a missing record is possible: reconcile it first;
- makes the capture INCOMPLETE when `~/.convlathe` exists but no install is
  found under any known prefix (pass `--convlathe-prefix`);
- collects every absolute path in each record and in `CONVLATHE_HOME`, and
  makes the capture INCOMPLETE for each existing one that is not covered by
  the inventory, an `--extra`, an `--extra-checkout` or a `--reviewed-path`.
  A path inside a git checkout must be covered by `--extra-checkout` **of the
  checkout root**, so local work outside the package is kept. The prefix
  itself needs no backup: the installer rebuilds it;
- never copies a virtual environment, from any tree (a directory holding
  `pyvenv.cfg` is skipped and noted). System paths (`/usr`, `/bin`, `/lib`)
  are ignored;
- cannot see job folders that nothing records. Ask the owner where jobs and
  NGC are saved and pass each folder outside the Desktop with `--extra`.

A bundle or snapshot install needs no checkout.

## Size limits

The 2 GiB (program trees, `~/.convlathe`) and 4 GiB (rest of the Desktop)
caps are **provisional and fail closed**. Over a cap the tree is listed in
`evidence/too-large/` and the capture is INCOMPLETE; a listing never clears
that. Before the capture, check sizes and free space:

~~~bash
du -sh ~/Desktop/* ~/linuxcnc/nc_files ~/.convlathe 2>/dev/null
df -h "$EXTERNAL_DIR"
~~~

Allow roughly the total plus the git bundle, twice over for the tarball while
it is written. If a tree is over its cap, raise the cap in
`lathe-inventory.json` through a reviewed PR and capture again. A separate,
independently verified copy of the tree can be kept as well, but it does not
replace the capture: an archive that says INCOMPLETE is never signed off.

## Open questions

- None open in WP4 at this revision. The inventory is still awaiting Codex's
  full review.
