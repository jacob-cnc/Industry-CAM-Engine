# Machine facts, each with the command that proves it

Facts about **this lathe PC**, verified on the machine on the date shown, with
the command that re-proves each one. Nothing here is from memory and nothing is
from prose elsewhere in the repository.

**Use it like this: if you are about to assert one of these in a commit message,
a PR comment or a document, run the command first.** Every entry exists because
getting it wrong has already cost something.

Verified 2026-12-18 on Debian 12 / LinuxCNC 1:2.9.6. Re-run after the Debian 13
migration — `docs/migration/` governs that, and these commands are also phase 7's
evidence.

---

## 1. Feedback and commands are different pins, on adjacent channel numbers

The single most dangerous confusion on this machine. All five encoders are
`hm2_7i96s.0.encoder.NN`, so the names look alike and the roles are opposite.

| Channel | Role | Signal destinations | Feedback or command? |
|---|---|---|---|
| `encoder.00` | Z linear scale | `joint.1.motor-pos-fb` | **Feedback** |
| `encoder.01` | X linear scale | `joint.0.motor-pos-fb` | **Feedback** |
| `encoder.02` | Z MPG handwheel | `joint.1.jog-counts`, `axis.z.jog-counts` via mux, `halui.rapid-override.counts` | **COMMAND** |
| `encoder.03` | X MPG handwheel | `joint.0.jog-counts`, `axis.x.jog-counts` via mux, `halui.feed-override.counts` | **COMMAND** |
| `encoder.04` | Spindle, 1000 PPR | `spindle.0.revs` | Feedback |

~~~sh
grep -nE '^net .*([.]motor-pos-fb|spindle-pos|mpg-|jog-|compound-|program-|override[.]count)' ~/linuxcnc/configs/industry-cam/industry-cam.hal
~~~

Trace the named nets in the live file. The mux selects direct MPG counts
or compound-slide counts for each axis. The raw MPG counts also feed
the override inputs independently of this selection.

- **Jogging.** The HAL asserts `jog-enable` when the machine is on,
  `compound-jog-inhibit` is clear and `program-active` is false.
  See [motion(9)](linuxcnc/motion.9.txt) for manual-mode requirements.
- **Running or paused.** Either state sets `program-active`, which blocks
  jogging and enables both override count inputs. The **X wheel changes feed
  override** and the **Z wheel changes rapid override**. A paused program still
  accepts override changes.

Treat the wheels as command inputs even when jog is disabled. Verify MPG inputs
separately from linear feedback. Only the scales on channels 00 and 01 measure
slide displacement. Follow the [isolated checks in phase 7](../migration/procedure.md).

## 2. stepgen numbering is REVERSED relative to joint numbering

| stepgen | axis | joint | scale feedback |
|---|---|---|---|
| `stepgen.00` | Z | Joint **1** | `encoder.00` |
| `stepgen.01` | X | Joint **0** | `encoder.01` |

~~~sh
grep -n 'stepgen.0[01]' ~/linuxcnc/configs/industry-cam/industry-cam.hal
~~~

Never assume stepgen N drives joint N.

## 3. Scale signs are deliberate and asymmetric

`STEP_SCALE` is negative on **both** axes; `ENCODER_SCALE` is **−5080 on X and
+5080 on Z**.

~~~sh
grep -n 'STEP_SCALE\|ENCODER_SCALE' ~/linuxcnc/configs/industry-cam/industry-cam.ini
~~~

Flipping `ENCODER_SCALE` alone makes the loop positive-feedback and unstable. The
reasoning is in `session-notes/2026-05-20-axis-convention-triple-flip.md`. The
INI is the source of truth; any table, including this one, is a snapshot.

X is **diameter** in G-code and the DRO, **radius** internally — a factor of two
between the number on screen and the number in the kernel.

## 4. `sserial_port_0=00000000` does NOT mean "eight channels, all present"

`industry-cam.hal:21` loads:

~~~
loadrt hm2_eth board_ip="192.168.1.121" config="num_encoders=5 num_stepgens=2 sserial_port_0=00000000"
~~~

Per `hostmot2(9)` (`linuxcnc/hostmot2.9.txt`): a `0` sets that channel to **mode
0**, an `x` **disables** it, and **surplus characters are ignored**.

So the eight zeros prove the channels are in mode 0. They do **not** prove eight
physical channels exist, and they do **not** prove a Smart Serial remote answers.
Whether the 7i85s appears as an sserial remote is a question for the board, not
for the config string:

~~~sh
mesaflash --device 7i96s --addr 192.168.1.121 --sserial     # remotes, if any
mesaflash --device 7i96s --addr 192.168.1.121 --readhmid    # FPGA configuration
~~~

Those report different things, and neither reports flash contents — `--verify`
does. `mesaflash(1)` is in `linuxcnc/mesaflash.1.txt`.

## 5. The Mesa bitfile belongs to no package

`~/7i96s_7i85sd.bin` is an **unowned file dated 2022**. `hostmot2-firmware-all`
is an empty metapackage whose dependencies are nine *older* boards and do not
include the 7i96S, and it is **absent from both trixie indexes**, so installing
it after the migration would fail.

~~~sh
dpkg -S 7i96s_7i85sd.bin            # no path found
dpkg -L hostmot2-firmware-all       # /usr/share/doc only
dpkg-query -W -f='${Depends}\n' hostmot2-firmware-all
~~~

**Therefore:** the bitfile is preserved from the capture and compared by digest.
It cannot be reinstalled from apt.

## 6. `xvernier.so` belongs to no package either; `estop_latch.so` does

~~~sh
dpkg -S /usr/lib/linuxcnc/modules/xvernier.so      # no path found
dpkg -S /usr/lib/linuxcnc/modules/estop_latch.so   # linuxcnc-uspace
~~~

`xvernier.so` is rebuilt with `sudo halcompile --install rtcomp/xvernier.comp`.
It is compiled against both LinuxCNC and the kernel, so it does not survive a
platform change.

## 7. The E-stop latch's watchdog is not the Mesa watchdog

`gpio.004.in_not` → `estop-latch.0.fault-in`. The button is **NC**: `.in` TRUE
means released. A plain `and2` does not work here and a permanently-high
`emc-enable-in` is worse; both were tried on 2026-11-10. `estop_latch(9)` is in
`linuxcnc/estop_latch.9.txt`. Do not infer a watchdog-to-latch connection from
the component names.

~~~sh
grep -n '^net estop-' ~/linuxcnc/configs/industry-cam/industry-cam.hal
~~~

This checks the configured signal path. Physical latch and reset behavior require
separate evidence under phase 7.9.

## 8. `python3` is not the LinuxCNC runtime

~~~sh
which python3            # /home/jacob/miniforge3/bin/python3  - NOT the runtime
/usr/bin/python3 -V      # 3.11.2 - the interpreter LinuxCNC's bindings live in
~~~

Use `/usr/bin/python3` or `scripts/run_tests.sh` for anything runtime-related.
After the migration the runtime is the venv at `~/.venvs/industry-cam`
(decision D3) — see `docs/migration/venv.md`.

## 9. Two traps that are about tools, not about the machine

**`dd ... conv=fsync | gzip` reports success after failing.** `fsync` on a pipe
returns `EINVAL`, `dd` exits 1, and the pipeline still returns **0** without
`set -o pipefail` — while `gzip -t` passes on the truncated result.

~~~sh
printf 'x' > /tmp/fx; ( dd if=/tmp/fx conv=fsync | gzip > /tmp/fx.gz ); echo $?   # 0
~~~

**`mesanet.com` answers a path that does not exist with its homepage and HTTP
200.** `curl -f` succeeds and you get HTML named `.pdf`. Check magic bytes, which
is what `scripts/context/refresh-context.sh` does.

Both are the same shape: a zero exit status from a tool that did not do the job.

## 10. Numbers that are easy to half-remember

| | |
|---|---|
| Mesa 7i96s | `192.168.1.121` (board), host `192.168.1.1/24` on **enp1s0** |
| Shop LAN | DHCP on **enp2s0** — the only default route |
| Linear scales | Sino KA300/KA500, 5 µm = **5080 counts/inch** |
| MPGs | 100 PPR, `encoder.02`/`.03`, scale 100 |
| Spindle | 1000 PPR, `encoder.04`, scale 4000 |
| Servo period | 2 000 000 ns (2 ms); Mesa watchdog 5 000 000 ns |
| Latency reference | `~/.latency` = **74097 ns** |
| Boot arguments | `isolcpus=2,3 irqaffinity=0,1 intel_idle.max_cstate=2 processor.max_cstate=2` (N150, four cores — wrong for the mill) |
| Architecture check | **15** errors is the baseline, not a regression |
