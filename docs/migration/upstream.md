# LinuxCNC 2.9.6 to 2.9.10 review

**S2 · Source review only, 17 December 2026.** Compared upstream release tags [v2.9.6 to v2.9.10](https://github.com/LinuxCNC/linuxcnc/compare/v2.9.6...v2.9.10) (68dfb4b172 to 86cdca76fa) against the recorded [HAL](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/cca4831/industry-cam.hal) and [INI](https://github.com/jacob-cnc/Industry-CAM-Engine/blob/cca4831/industry-cam.ini). Repeat the configuration comparison against the live capture and D2. This review covers the requested controller paths. It provides no installed-package or machine result.

## What changed

| Release | Finding | Check |
|---|---|---|
| 2.9.7 | [HALUI](https://github.com/LinuxCNC/linuxcnc/commit/ea970c400b) removed axis-mask filtering in the axis selection pin loop. | Compare named X and Z pins and connections. Extra axis pins do not establish a configured axis. |
| 2.9.8 | [Python initialization](https://github.com/LinuxCNC/linuxcnc/commit/258e0b5d2d) now checks initialization state. [AXIS](https://github.com/LinuxCNC/linuxcnc/commit/7852337dfd) restored MDI queuing. | Check actual display and plugin startup logs. AXIS behavior alone says nothing about the custom GUI. |
| 2.9.9 | [Teleop](https://github.com/LinuxCNC/linuxcnc/commit/7b019a6815) updates position and velocity commands even when a limit violation is reported. [G7x](https://github.com/LinuxCNC/linuxcnc/commit/111fd21339) handles a pocket endpoint that could loop. | Review jog command and stop traces in simulation. Replay any affected saved cycles with a timeout. Reserve powered checks for the Gate. |
| 2.9.9 | [Tool parsing](https://github.com/LinuxCNC/linuxcnc/commit/188652f9cf) changed tokenization and [file handling](https://github.com/LinuxCNC/linuxcnc/commit/e654a6126a) changed open-error checks. [Machine positions](https://github.com/LinuxCNC/linuxcnc/commit/fd9ad58980) appear in #5021–5029. | Compare parsed rows including orientation, diameter, offsets and comments. Inspect saved macros for collisions and confirm machine coordinates in the applicable units. |
| 2.9.10 | [Offset split](https://github.com/LinuxCNC/linuxcnc/commit/81cde99a82) supersedes [2.9.9 semantics](https://github.com/LinuxCNC/linuxcnc/commit/725231f348). #5401–5409 report the loaded tool's stored offsets. #5081–5089 report applied offsets. | Check X and Z separately with an isolated tool table. Verify G43 with differing H, G49 cancellation and a loaded-tool G10 edit. Check any dynamic or additive offsets used by saved programs. |

## Phase 7.15 · Offline only

Use separate, disposable parameter and tool files with the standalone interpreter or an isolated simulator disconnected from hardware. Keep the production checkout and live offsets untouched. Scan all 23 programs and operator macros, including indirect parameter access. Record expected and observed values before and after each offset operation. Compare path results across versions even when the NGC bytes match. Stop on parse errors, timeouts, unexpected differences or unresolved coverage.

## Phase 7.16 · Configuration review

The tag diff showed no direct edits in src/emc/tp or the HostMot2 Ethernet, stepgen, encoder and watchdog driver sources. HostMot2 changes were confined to [Modbus timing and errors](https://github.com/LinuxCNC/linuxcnc/commit/ccb56bf047) and [startup logging](https://github.com/LinuxCNC/linuxcnc/commit/0d7ae60c8b). The [HAL component cleanup](https://github.com/LinuxCNC/linuxcnc/commit/4d37d4a724) removed the nofp declaration from estop_latch. Its logic was unchanged in this diff. Kernel, network and integration behavior still require independent evidence.

| Recorded configuration | Compare with the captured system |
|---|---|
| Z joint 1 | stepgen.00, linear encoder.00 (+5080), MPG.02 |
| X joint 0 | stepgen.01, linear encoder.01 (−5080), MPG.03. Raw radius and displayed diameter differ by two. |
| Spindle | encoder.04, scale 4000 |
| Ethernet | 7i96s at 192.168.1.121, five encoders, two stepgens, watchdog 5,000,000 ns and servo period 2,000,000 ns |
| Interlock | gpio.004.in_not feeds estop-latch.0.fault-in. Verify reset routing separately. The latch watchdog output and the Mesa timeout are distinct. |

Inspect the [HostMot2 reference](https://linuxcnc.org/docs/2.9/html/man/man9/hostmot2.9.html) and [E-stop latch reference](https://linuxcnc.org/docs/2.9/html/man/man9/estop_latch.9.html) alongside actual nets. Do not infer a watchdog-to-latch connection from the component names. Document any mismatch for the owner. Physical response and powered tests remain outside this review.
