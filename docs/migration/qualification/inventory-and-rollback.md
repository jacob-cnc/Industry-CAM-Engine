# Before-and-after inventory, and rollback criteria

**Status: PROPOSAL for owner review.** Work package 4 builds the capture, manifest and
verification tooling (`scripts/migration/`); this page says what qualification needs
from it and how each item is judged after the migration. Where the two disagree, fix
one of them; do not pick silently.

## 1. Inventory: what is recorded twice and how it is compared

"Before" is taken on Bookworm in phase 1, LinuxCNC stopped. "After" is taken on
Trixie at the end of phase 7, before the phase 8 image. Each row says what the
comparison must show.

Rule column: **=** must be byte-identical (SHA-256); **Δ expected** must change in the
stated way and nothing else; **record** is kept for the record, not judged.

| # | Item | Before / after command or source | Rule |
|---|---|---|---|
| I1 | `tool.tbl` (live) | `sha256sum ~/linuxcnc/configs/industry-cam/tool.tbl` | **=** Check T4 VNMG `D0.064000`, T5, T6 by eye too |
| I2 | `industry-cam.var` | `sha256sum` | **=** |
| I3 | INI, HAL, `custom.hal`, `postgui.hal` | `sha256sum`, and `git diff <live commit> D2 -- *.ini *.hal` | **=** to D2's tracked files; differences from the live commit only as D2 explains them |
| I4 | Checkout | `git rev-parse HEAD; git status --porcelain` | **Δ expected**: HEAD = D2; `git status` itself exits 0 (checked separately from its output). Its output is at most ` M tool.tbl` and, if it was captured, `?? commissioning_state.json` (operator state restored by copy; rehearsal R7). ` M tool.tbl` appears unless D2 already holds the live bytes (the `procedure.md` 1.2 decision), in which case that line is absent. **In both cases `tool.tbl`'s SHA-256 must equal I1's captured hash.** Any other line fails. If D2 ever tracks `commissioning_state.json`, it is held at D2 and the `??` line disappears |
| I5 | Untracked and ignored files that matter (`scripts/xvernier/*.ngc`, `.tool_tab_settings.json`, others found by WP4) | WP4 manifest | **=** for each listed file |
| I6 | Mesa bitfile `~/7i96s_7i85sd.bin` | `sha256sum`, digest also kept outside the archive | **=** |
| I7 | Board identity | `mesaflash --device 7i96s --addr 192.168.1.121 --readhmid` | **=** pin functions; `--sserial` recorded separately (`machine-facts.md` §4) |
| I8 | HAL as loaded | with drives isolated: `halcmd show pin hm2_7i96s.0.encoder`, `... stepgen`, `halcmd show sig`, `halcmd show funct` | **=** names, nets and thread order. Values are not compared |
| I9 | Desktop regression inputs (9) and other operator programs | WP4 manifest with per-file SHA-256 | **=** at their original paths |
| I10 | Conversational-Lathe data (`~/.convlathe`, its jobs and NGC) | WP4 manifest | **=** |
| I11 | Network roles | `nmcli -f NAME,UUID,DEVICE con show; ip -br addr; ip route` | **=** roles: enp1s0 192.168.1.1/24 no gateway, shop DHCP default route on the other port. MACs equal |
| I12 | Tuning | §3 of [latency.md](latency.md) | **Δ expected**: same values; unit runs the root-owned copy (`procedure.md` 3.3) |
| I13 | Kernel, OS, LinuxCNC, interpreter | `uname -r`, `/etc/debian_version`, `dpkg-query -W linuxcnc-uspace`, interpreter path | **Δ expected**: 6.12 rt, 13.x, 1:2.9.10, `~/.venvs/industry-cam/bin/python` 3.13 |
| I14 | Python packages | `pip freeze --local` vs `requirements-lathe-trixie.txt` | **Δ expected**: equals the lock exactly |
| I15 | Holds and apt sources | `apt-mark showhold`; `ls /etc/apt/sources.list.d` | **Δ expected**: no holds; only Debian, LinuxCNC trixie, Chrome, gh |
| I16 | Realtime module not owned by a package | `dpkg -S /usr/lib/linuxcnc/modules/xvernier.so` | **Δ expected**: rebuilt; vernier HAL lines still commented in the INI |
| I17 | `~/.latency` | archive only | **record**. Not restored (see [latency.md](latency.md) §1) |
| I18 | Latency L1–L5 | [latency.md](latency.md) | judged there |
| I19 | 23-program outputs | [regression-evidence.md](regression-evidence.md) | judged there |
| I20 | SSH | `systemctl is-enabled ssh`; `sshd -T \| grep -E '^(port\|passwordauthentication\|permitrootlogin) '` | **=** unless the owner decides otherwise |

Keep the before and after inventories outside git. They contain network identities
and keyfile hashes.

## 2. Rollback triggers

The rollback is the phase 1.3 whole-disk image. Any one trigger below means restore
it; none of them is waived by a later PASS.

**Before erasing (stop, do not install):**
- The capture is `-INCOMPLETE`, fails WP4's verifier, or any of I1–I11 is missing
  from the archive.
- The image fails its own verification, or the restore target cannot be identified
  by model, serial and size.
- The Bookworm baselines (latency L1–L5, regression R2 Bookworm half) are not
  complete. Without them there is nothing to compare against after the change.
- Z1 and the three packets have not all recorded a verdict (B1).

**After installing (restore the image):**
- Latency verdict REJECT, REVIEW not accepted in writing by the owner, or INCOMPLETE after its one repeat.
- Any I-row with rule **=** differs, and the difference cannot be corrected from the
  verified archive in the same session.
- 7.7–7.12: any mapping, E-stop latch or feedback check FAIL. A SKIP on a required
  row counts as FAIL.
- 7.13: a test failure, an unexplained skip, or an architecture finding not in the
  baseline set (compare by identity, not count).
- 7.14: any case outside Timing only / Matching refusal.
- The downtime window the owner set for the session runs out with phase 7 not
  complete. **OWNER DECISION REQUIRED:** the length of that window.

A trigger is recorded with its raw evidence before the restore starts, and the failed
installation is imaged separately first if the owner wants to keep it for diagnosis.

## 3. What a completed rollback must show

Before the lathe goes back to work on the restored disk:

| Check | Expected |
|---|---|
| `uname -r`, `dpkg-query -W linuxcnc-uspace` | `6.1.0-30-rt-amd64`, `1:2.9.6` |
| `git rev-parse HEAD`, `git status --porcelain` in the live checkout | the pre-migration values recorded in phase 1 |
| I1, I2, I6 hashes | equal to the phase 1 capture |
| I11 network roles, Mesa route | as before; `ip route get 192.168.1.121` uses enp1s0 |
| Latency L1 (one 20 min idle run) | within the REVIEW band of the Bookworm baseline |
| LinuxCNC starts, drives isolated | no hm2 errors; E-stop latch press, release, reset behaves as before (7.9 procedure) |
| Owner sign-off | written, separate from the migration record |

The restored machine is then back where the Bookworm queue left it. Rehearsing this
restore on a spare disk before the real session is recommended in `procedure.md` 1.3;
it is the only way to know the image restores before it is needed.
