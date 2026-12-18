# Offline installation kit · work package 5

**Status, 18 December 2026: tooling and CI proof in review. Nothing here has run on the lathe.**
The kit cuts the network out of phases 3 to 6 of the [procedure](procedure.md):
the Debian packages, LinuxCNC 2.9.10, Chrome, gh and the 62 Python wheels all
come from one verified directory on external media. It changes no step's
intent and no owner decision. D2 is still deferred, and nothing here selects a
deployment commit.

## What is in a kit

| Path | Contents | Provenance checked by `verify_kit.py` |
|---|---|---|
| `apt/repo/pool/*.deb`, `apt/repo/Packages` | Full dependency closure of every package group, resolved against an **empty** dpkg status | Each local stanza equals a stanza in a signed upstream `Packages`, except `Filename`; the file's SHA-256 and size match it |
| `provenance/apt-lists/` | The signed `InRelease` and `Packages` files apt used | `InRelease` verified with `sqv`: Debian's against the **target's own** `debian-archive-keyring.pgp`, third-party ones against keyrings whose fingerprints are in this checkout's spec. A Debian-signed release must be Origin `Debian`, codename `trixie`, suite `trixie`, `-updates` or `-security`. A third-party release must carry its spec suite. `Packages` digest must appear in a verified `InRelease`. **Each archive may supply only its own packages**: LinuxCNC only `linuxcnc-uspace`, `-dev` and `-doc-en`, Google only `google-chrome-stable`, GitHub only `gh`. Everything else must come from Debian |
| `apt/keyrings/` | LinuxCNC 2025, Google, GitHub CLI | Primary-key fingerprints parsed without gpg and compared with [`kit-spec.json`](../../scripts/migration/offline-kit/kit-spec.json). Any extra key fails |
| `apt/config/` | LinuxCNC 2.9.10 pin, `.sources` for the three third-party archives | Installed for later online use. The offline run does not use them |
| `python/wheels/`, `python/*.hashes.txt` | One binary wheel per pin, `--require-hashes` lock | Wheel SHA-256 = hashed lock = digest PyPI published for that filename (saved JSON). The hashed lock may hold only `name==version` rows with `--hash=sha256:` options; a duplicate row or any other option fails. **Python trust boundary:** PyPI signs nothing, so these three agree with each other only. That means something only if the root digest was recorded independently at a trusted build, which anchors the saved PyPI record to what TLS delivered then |
| `reference/` | Migration docs, tuning script and unit, `xvernier.comp`, the lock | Reading copies only. Install from the approved checkout |
| `KIT-INFO.json`, `MANIFEST.json`, `SHA256SUMS` | Build metadata, per-file inventory, checksums | **Root digest** = SHA-256 of `SHA256SUMS`, recorded outside the kit |

LinuxCNC 2.9.10 is checked twice. It must be signed by the LinuxCNC key, and
its digest must equal the copy vetted in Mach3-to-LinuxCNC (`599eec4`, unchanged
at `1e15609`). Only the key and those two `.deb` files come from the mill
repository. Its BIOS, network, tuning values and venv stay with the mill.

### Package groups

Defined in [`kit-spec.json`](../../scripts/migration/offline-kit/kit-spec.json). The installer takes `default_groups` unless `--groups` is given.

| Group | Default | Why |
|---|---|---|
| `core` | yes | Phases 3.1, 3.3, 4, 5: RT kernel metapackage and headers, LinuxCNC 2.9.10 and `-dev`, `build-essential` for `halcompile`, `mesaflash`, Python 3.13 / PyQt5 / venv, fonts, GL libs, `openssh-server`, `git`, the tools `set-cpu-performance.sh` calls, `sqv` |
| `third-party` | yes | `google-chrome-stable`, `gh` (D5). No VS Code, no `mesact` (D4) |
| `linuxcnc-docs` | no | `linuxcnc-doc-en` 2.9.10 |
| `firmware` | no | Realtek NIC, Intel graphics, microcode, if the installer missed one |
| `desktop` | no | Xfce + LightDM, for a netinst done **without** a network, which installs no desktop |
| `latency-tools` | no | `rt-tests`, `stress-ng`. **Proposal** pending the WP7 latency protocol |

## Building a kit

On any Linux host with Docker and network access. **Never on the lathe.**

~~~sh
git clone https://github.com/jacob-cnc/Mach3-to-LinuxCNC mill
git -C mill checkout 1e15609bfe3d24906d9ae0d87cba065366b9018d
scripts/migration/offline-kit/build-kit.sh /path/to/out mill
cat /path/to/out/kit.ROOT-DIGEST
~~~

Or run the `offline-kit` workflow by hand with `upload_kit` set. The job
summary prints the root digest. Record it in the readiness sign-off record and
on the PR. **That record, not the kit, is the anchor.** Build within a few days
of the migration so security updates are current. `KIT-INFO.json` keeps each
index's `Date`.

## Using it on the migrated PC

From the approved checkout. The scripts inside the kit are reading copies.

**The checkout comes before git.** A fresh netinst has `python3` and `sqv` but
**not `git`** (WP6 VM rehearsal, run 50398634520). Git is in the kit's `core`
group, so phase 3.3's `git rev-parse HEAD` check cannot run before the kit has
installed it. Bring the checkout on the kit medium as a tarball that includes
`.git`, and record its SHA-256 out of band next to the kit's root digest:

~~~sh
# before migration day, on a trusted machine
tar -C ~/linuxcnc/configs -czf industry-cam-checkout.tar.gz industry-cam
sha256sum industry-cam-checkout.tar.gz      # record this with the root digest
# on the new install: check the tarball, unpack, run the kit from it
echo "<recorded sha256>  industry-cam-checkout.tar.gz" | sha256sum -c -
mkdir -p ~/linuxcnc/configs && tar -C ~/linuxcnc/configs -xzf industry-cam-checkout.tar.gz
~~~

Until git is installed, the tarball digest is what authenticates the checkout,
and so the verifier inside it. Run phase 3.3's `git rev-parse HEAD` and
`git status --porcelain` checks right after `install-offline.sh --apply`
passes, before anything else uses the checkout.

~~~sh
KIT=/media/jacob/KIT/kit
ROOT=0000000000000000000000000000000000000000000000000000000000000000   # replace with the recorded root digest
EVIDENCE="$HOME/migration-evidence"; mkdir -p "$EVIDENCE"
sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$ROOT"           # verify + simulate
sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$ROOT" --apply   # install
git rev-parse HEAD; git status --porcelain                                                         # phase 3.3 checks, now git exists
# phase 6.2, as jacob: work package 2's reviewed builder, from the kit (PR #71)
scripts/runtime/build-venv.sh --target "$HOME/.venvs/industry-cam" \
    --wheelhouse "$KIT/python/wheels" --hashes "$KIT/python/requirements-lathe-trixie.hashes.txt"
scripts/runtime/verify.sh --json "$EVIDENCE/verify-full.json"
~~~

`install-offline.sh` refuses to run while LinuxCNC runs, on anything but Debian 13 amd64
and with an unfinished dpkg state. Each run copies the **whole** kit into a fresh
private directory, verifies that copy anchored to the root digest, and then reads
only the verified copy: groups, repository, keyrings, pin and sources. A stray or
changed file on the medium cannot reach apt. It points apt at that copy **only**,
using its own source list, list directory and preferences, with `trusted=yes`
on that one temporary source. The simulation and the real run both use
`--no-remove`. Both fail on a solver error, on any removal and on a missing
transaction summary, judged by `apt_check.py` from apt's full output and exit
status. It then checks:

- `dpkg --audit` is empty;
- no packages are held;
- every requested package is `install ok installed`;
- `linuxcnc-uspace` is exactly `1:2.9.10`;
- `linuxcnc`, `hal`, `_hal` and `PyQt5.QtCore` load from `/usr/lib/python3/dist-packages`.

It does not touch GRUB, NetworkManager, the tuning service, the checkout or
machine data. Re-running it is safe.

**If the install is interrupted** (power, a killed terminal), `dpkg --audit` is
not empty and a normal run refuses. `dpkg --configure -a` alone is not enough
when a package was cut off mid-unpack: dpkg marks it half-installed and needs it
reinstalled, which normally needs the network. The WP6 rehearsal reproduced this
with `git`. Re-run the same command with `--recover --apply`:

~~~sh
sudo scripts/migration/offline-kit/install-offline.sh --kit "$KIT" --expect-root "$ROOT" --apply --recover
~~~

It verifies a fresh snapshot as usual, then works from that snapshot only:

1. It runs `dpkg --configure -a`.
2. It reinstalls every half-installed or reinstreq package with `dpkg -i`, from
   the kit's pool, at exactly the Package, Version and Architecture dpkg recorded.
   A package the kit does not hold stops the run.
3. It runs `dpkg --configure -a` and `apt-get -f install --no-remove` against the
   kit, judged like the install.
4. It requires `dpkg --audit` to be empty.

It then continues with the normal simulation, install and checks. On failure
the snapshot is kept.

**Phase 6.2 has one path: `build-venv.sh`.** It writes the runtime marker the
launchers require, runs the launcher preflight and refuses an existing target.
`install-venv-offline.sh` is a **kit self-test only**: it needs `--venv` and
refuses the production runtime path. It uses the builder's pip flags
(`--no-index --require-hashes --only-binary --ignore-installed --no-deps`), so a
pin that Debian also ships, such as `packaging` 25.0, is still installed in the
venv. It then checks that every pin is in `freeze --local` and resolves on
import from the venv.

## What the CI proof establishes, and what it does not

The `offline-kit` workflow builds a kit, then installs it in a fresh
`debian:trixie` container started with `--network none`. It runs the installer,
then #71's `build-venv.sh --wheelhouse --hashes` and `verify.sh --mode full` at a
recorded WP2 commit, with Debian's `python3-packaging` present, and confirms
that `packaging` imports from the venv. It then runs the kit self-test venv and
`halcompile --compile rtcomp/xvernier.comp`. A dispatch with `wp2_ref=kit-only`
skips the builder and says so in the report. A WP2 ref that cannot be fetched
fails the run.
It also shows that a wrong root digest is refused, that a kit with one stray
file is refused and leaves no snapshot, that a re-run changes zero packages,
and that a failed venv build is set aside. It reproduces the dpkg state of an
interrupted install: `git` half-installed with its md5sums gone, and packages
left unpacked. It shows that a normal run refuses that state and that
`--recover` repairs it offline, and that a broken package at a version the kit
does not hold is refused. Synthetic-fixture tests cover kits
that are missing, damaged, unreadable, incomplete, resealed after tampering, or
signed by the wrong key.

A container shares the runner's kernel. **The proof says nothing about the
6.12 PREEMPT_RT kernel booting, latency, HAL, the Mesa link, the display or the
machine.** It is not machine qualification. One step exists only in the
container: `debian:trixie` has no `python3`, so the proof installs it from the
kit after the root-digest check. The WP6 VM
rehearsal (run 50398634520, Debian 13.8.0 netinst with the standard, Xfce and
ssh tasks) confirmed that `python3` and `sqv` are present on a fresh netinst and
`git` is not. On 4 vCPU with NVMe, simulate took 10 s, apply took 87 s for the
default groups, and the re-run was a no-op.

## Open points

- **Desktop at phase 2: decided (owner, 2026-12-18): shop LAN during the Debian
  install.** The installer downloads Xfce as usual and the kit covers everything
  after that. The kit's optional `desktop` group stays as a fallback if the LAN
  is down on the day.
- **Lock is now 62 pins.** Found by this kit's offline install: matplotlib's and
  pytest's `packaging` was met silently by Debian's `python3-packaging`. The owner
  chose to pin it (`packaging==25.0`, PR #71). This branch carries the same lock
  file so the kit is built from it. The CI proof also runs #71's
  `build-venv.sh --wheelhouse --hashes` and `verify.sh` against the kit.
- **GitHub CLI key rotation.** The `2C61…6059` key expired on 5 September 2026
  ([cli/cli#13118](https://github.com/cli/cli/issues/13118)). The kit requires
  `7F38…3325`. Do not restore the Bookworm PC's `githubcli-archive-keyring.gpg`.
- **Kit storage.** About 2 GB. Keep it with the rollback image, offline, and
  never commit it. It contains only public packages, so there is no secret in it.
