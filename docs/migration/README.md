> **trixie-deployment** · [Start the lightweight N150 rebuild](lathe.md). Keep motion isolated. Read the X homing warning before using this controller.

# Lathe PC migration to Debian 13

**This folder is the authoritative plan for moving the lathe controller PC from
Debian 12 / Python 3.11 / LinuxCNC 2.9.6 to Debian 13 / Python 3.13 / LinuxCNC
2.9.10.** If another document in this repository or in the mill repository says
something different about the lathe PC, this folder is right and that document
is stale — say so by fixing it, not by working around it.

**HOLD · 17 December 2026.** The controller remains on Bookworm according to the latest machine record. No migration or hardware verification has taken place. Start with the [readiness review](readiness.md) and the [LinuxCNC changes](upstream.md).

The owner chose 2.9.10, retained Chrome, gh and mesaflash, and dropped VS Code and mesact. The deployment commit (D2) waits for the Bookworm queue. **D3 is closed.** Industry CAM gets its own Python 3.13 venv with Debian system packages visible and the user site disabled. See the [venv qualification record](venv.md). Keep the existing rollback installation intact.

| Document | What it covers |
|---|---|
| [procedure.md](procedure.md) | The ordered runbook, phase 0 to phase 8, with the commands |
| [blockers.md](blockers.md) | What must be cleared first, and every open decision |
| [versions.md](versions.md) | How far each layer goes, where the ceiling is, and the one place the newest version was measured and refused |
| [D3 venv evidence](venv.md) | Runtime checks, regression comparison and remaining deployment requirements |
| [State archive](backup.md) | What phase 1.1 captures, how to verify the archive off the machine, and the dry-run restore |
| [Network backup and restore](network.md) | Capture both Ethernet profiles, verify the archive and match the NICs before restoring |
| [qualification/](qualification/README.md) | Machine qualification preparation: gate-queue reconciliation, latency protocol, 23-program evidence rules, inventories, rollback criteria, operator checklist |
| [machine-state.md](machine-state.md) | What this PC holds that a reinstall destroys, and what has to be rebuilt |
| [`requirements-lathe-trixie.txt`](../../requirements-lathe-trixie.txt) | Reviewed D3 input for the dedicated venv |

## This is a migration, not a commissioning

The mill repository
([Mach3-to-LinuxCNC](https://github.com/jacob-cnc/Mach3-to-LinuxCNC),
`commissioning/pc/`) describes building a **new HP EliteDesk** for the **3040
mill** from bare hardware. That folder and this one target the same Debian 13 /
Python 3.13 / LinuxCNC 2.9.10 platform, and the facts that belong to *trixie
itself* are shared — the archive signing key, the `linux-image-rt-amd64`
metapackage, apt pinning, `sqv` rejecting the old DSA key. Nothing else is.

The difference is not cosmetic. The mill PC has nothing to lose: there is no OS
on it, no calibration, no machine state, and the mill is inhibited. The lathe PC
is a **production controller that cuts metal**, and migrating it means
destroying a working installation and rebuilding it around state that only
exists on that disk.

**Do not copy from the mill folder:**

| Mill document | Why it does not apply here |
|---|---|
| `bios-elitedesk.md` | Different machine. The lathe is an Intel N150 mini PC. |
| `rt-tuning.md`'s core choice | `isolcpus=2,3` is correct for the N150's four cores and **wrong** for the EliteDesk. The lathe's values are already derived and validated — see [machine-state.md](machine-state.md). |
| `runtime-deps.md` / `.venv-mill` | Industry CAM uses its own venv, lock and acceptance checks. Keep it separate from both other applications. |
| `checklist.md`, `check-pc-setup.sh`, `check_mill_runtime.py` | Written against the mill's packages, GUI and venv. |
| `install-guide.md` §9 Network | The mill's 7I95T, not the lathe's 7i96s at 192.168.1.121. |
| `lathe-pc-survey.md` | A **read-only as-found record from 16 December 2026**, taken to derive the mill build. It is evidence, not a plan, and it describes the lathe *before* this migration. |

What the mill folder is genuinely useful for: `linuxcnc-2.9.10/` holds the pinned
2.9.10 `.deb` files with the digests published in the signed upstream index, and
`files/linuxcnc-archive-2025.gpg` holds the verified new signing key. The
procedure here points at both rather than duplicating them.

**"Lathe later from a rollback image" (Jacob, 2026-12-17) means:** take a full
disk image of the working lathe *before* migrating it, so a failed migration is
a restore and not a rebuild. It does **not** mean imaging the mill PC onto the
lathe — different hardware, different Mesa cards, different machine config.

## Platform: today and target

| | Today (verified on the PC, 2026-12-17) | Target |
|---|---|---|
| OS | Debian 12.12 bookworm | Debian 13 trixie (13.8.0 netinst, USB written and verified) |
| Kernel | 6.1.0-30-rt-amd64 (`linux-image-6.1.0-30-rt-amd64` 6.1.124-1, **versioned image only — cannot be updated**) | 6.12 series PREEMPT_RT via `linux-image-rt-amd64` (metapackage, so it tracks) |
| Interpreter | `/usr/bin/python3` 3.11.2-1+b1 | 3.13.5 |
| LinuxCNC | `linuxcnc-uspace` 1:2.9.6 (bookworm suite) | 1:2.9.10 (trixie suite) — the **newest that exists for trixie**, and the mill's pin |
| PyQt5 | 5.15.9+dfsg-1 (apt) | 5.15.11 / Qt 5.15.15 (apt) |
| Geometry | build123d 0.10.0, cadquery-ocp 7.8.1.1.post1, vtk 9.3.1 | build123d 0.11.1, cadquery-ocp-novtk 7.9.3.1.1, **no vtk** |
| Python set | `requirements-lathe.txt`, 47 packages in `~/.local/lib/python3.11` | `requirements-lathe-trixie.txt` in `~/.venvs/industry-cam` with 62 pinned packages (61 before 18 December) ([versions.md](versions.md)) |
| GPU | Intel `8086:46d4`, unsupported by 6.1's i915 — no DRM connectors, monitor must be on at POST | Supported from 6.12. The migration is the fix. |

## What is proven, and where

The [D3 probe](venv.md) passed on the four-fix stack with 61 local pins, 1,502
suite passes, 13 skips, 67 runtime passes and 36 layout passes. Ten generated
programs differed only in timing comments, and four matching refusals were
confirmed. The full live-table comparison over all 23 cases remains open.

The two runs below came first and established that baseline under `pip --user`.
Both are CI runs of `trixie-twin` on 2026-12-17, on Debian 13 with LinuxCNC
**2.9.10** installed from the trixie suite and its `linuxcnc` and `hal` modules
importing on Python 3.13.5:

| Run | Branch | Suite | Layout | Architecture |
|---|---|---|---|---|
| [50183262841](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50183262841) | `claude/debian13-probe-2910` (platform only, no fixes) | 1690 passed, **54 failed** | 36 / 0 | 15 = baseline |
| [50184193012](https://github.com/jacob-cnc/Industry-CAM-Engine/actions/runs/50184193012) | `claude/debian13-verify-stack` (the four-PR fix stack) | **1502 passed, 0 failed**, 13 skipped | 36 / 0 | 15 = baseline |

The second run tested the fixes at `8692e5b`. Its workflow excludes `tests/test_runtime_env.py` and allows some steps to fail. Read the counts and logs. The candidate set produced the lock. Repeat the clean install and full suite on the eventual D2 commit.

Those two supersede the first pair (50174026885 / 50174179287), which resolved
numpy from apt at 2.2.4 before the lock pinned it at 2.5.5. Same result, 0
failed, on the set actually being installed — see [versions.md](versions.md).

**What is NOT proven, and cannot be proven in CI:** the realtime kernel, latency,
HAL, Mesa link, motion, and every behavioural difference between LinuxCNC 2.9.6
and 2.9.10. CI has no hardware. See [blockers.md](blockers.md).

## Order of work, in one line

Clear the Bookworm queue → review and merge the four fixes → close the remaining [blockers](blockers.md) →
image the PC → install → restore → verify without motion → gate with the owner.
