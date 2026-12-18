# Latency: protocol and proposed acceptance criteria

**Status: PROPOSAL. OWNER DECISION REQUIRED on §5.** Nothing here has been measured.
This replaces nothing in `procedure.md`; it defines what 7.6 means by "materially
worse", which the procedure leaves open and `readiness.md` asks to be agreed before
the OS changes.

## 1. Why the existing number cannot be the threshold

`~/.latency` = 74097 ns is recorded in `machine-facts.md` §10. It is not a usable
comparison point on its own (Verified from the script, which is byte-identical in
LinuxCNC v2.9.6 and v2.9.10:
`curl -sL https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.6/scripts/latency-test`):

1. **It is an all-time maximum.** On exit `latency-test` writes
   `max(this run's jitter, the existing ~/.latency)` back to the file. The number is
   the worst value ever seen, from any run, on any date.
2. **Its thread and period are unknown.** The default is a 25 µs base thread **and**
   a 1 ms servo thread, and the file keeps the worse of the two. This machine runs one
   2 ms servo thread (`industry-cam.ini` `SERVO_PERIOD = 2000000`) and no base thread.
3. **Its load and tuning are unknown.** The current tuning (frequency pinned at
   2.4 GHz, per-core idle states, threaded NAPI at FIFO 70) arrived in stages
   (`set-cpu-performance.sh`, `session-notes/2026-11-09-pc-os-rt-tuning.md`). The
   file does not say which stage it came from.

**Trap to avoid:** phase 1 captures `~/.latency`. If it is restored onto Trixie
before measuring, `latency-test` there can never report a value below 74097 and
hides any improvement. **Do not restore `~/.latency`.** Keep it in the archive as a
record only.

## 2. A hard ceiling the configuration already states

`industry-cam.hal` sets `hm2_7i96s.0.dpll.01.timer-us -200` and puts the stepgens on
that timer (`stepgen.timer-number 1`). `hostmot2(9)` says timer-us "should be a
negative number with a magnitude larger than the largest latency"
(`docs/context/linuxcnc/hostmot2.9.txt`, encoder `timer-number`). So the running
configuration already assumes **servo-thread latency below 200 µs**. A measurement at
or above that is outside the configuration's own design margin on either OS.

The other relevant limits, from the same files: `hm2_eth` read timeout defaults to
80 % of the thread period (1.6 ms here, `hm2_eth(9)` `packet-read-timeout`; the HAL
does not set it), and the Mesa watchdog is 5 ms.

## 3. Conditions that must match on both systems

Record each, before and after every run. A run whose conditions differ from its
counterpart on the other OS is not a comparison and is repeated.

| Condition | Command (one-shot) |
|---|---|
| Kernel and arguments | `uname -r; cat /proc/cmdline` |
| Isolated CPUs | `cat /sys/devices/system/cpu/isolated` (expect `2-3`) |
| Governor and pinned frequency, all cores | `grep . /sys/devices/system/cpu/cpu*/cpufreq/scaling_{governor,min_freq,max_freq}` |
| Idle states enabled per core | `grep . /sys/devices/system/cpu/cpu*/cpuidle/state*/{name,disable}` |
| Tuning service | `systemctl status --no-pager cpu-performance.service` and the log from this boot |
| Mesa NIC queue and NAPI priority | `tc qdisc show dev enp1s0; cat /sys/class/net/enp1s0/threaded; ps -eLo pid,cls,rtprio,psr,comm \| grep -E 'napi/enp1s0\|irq/.*enp1s0'` |
| Thermal throttling (start and end) | `grep . /sys/devices/system/cpu/cpu*/thermal_throttle/*_count` |
| Display | monitor on, same resolution, same desktop session (Xfce on Trixie; record the Bookworm desktop as found) |
| Network | shop LAN connected, Mesa link up, same cabling |
| What else runs | `ps -eo pid,pcpu,comm --sort=-pcpu \| head -15` at start |

Bookworm's `max_cstate` value has a written history: the 2026-11-09 note says `=1`,
the tuning script and `machine-facts.md` say `=2` (the script explains that `=1`
exposes only POLL on this N150). Record what `/proc/cmdline` actually shows; do not
copy either note.

## 4. Runs

Every run: LinuxCNC **not** running, **no pytest** on the machine, owner present.
The 2026-11-09 note records that a latency test running alongside the test suite
froze this PC, and the coordination rules forbid background pollers. So each load
below is a single bounded foreground job with a time limit, and a freeze is a
result to record, not a reason to retry.

| Run | Tool | Duration | Load |
|---|---|---|---|
| L1 | `latency-histogram --nobase --servo 2000000 --sbinsize 2500 --sbins 200 --text "L1 idle <OS>"` | 20 min | Logged-in desktop, nothing else open |
| L2 | same, note "L2 GUI" | 20 min | Industry CAM GUI open via the offline launcher, preview visible, no generation |
| L3 | same, note "L3 CAM" | until the job ends, at least 15 min | One foreground `timeout 30m` run of `scripts/regression/regen.py` over the 14 repository corpus programs, into a scratch directory, with the captured live table. This is the same Generate work the operator triggers, without the test suite |
| L4 | `latency-test 2ms` (one 2 ms thread) | 10 min | Idle. Gives a `latency-test` figure at the machine's own period for the record. Move `~/.latency` aside first and restore it afterwards |
| L5 | LinuxCNC up, **drives isolated, machine OFF or E-stopped**, no program | 30 min | Idle controller. Before and after, one-shot: `halcmd show pin hm2_7i96s.0.packet-error` (covers `-level` and `-exceeded`) and the board's io-error pin (`hm2_eth(9)` names it `io-error` in prose; take the exact name from the listing below). Afterwards: `grep -c 'error finishing read' /tmp/lcnc_gui.log ~/linuxcnc_print.txt 2>/dev/null` and `journalctl -k -b --no-pager \| grep -ci hm2` |

L1–L3 use `latency-histogram` because it reports the servo thread alone at the real
period and keeps the distribution, not just one maximum. Save a screenshot of the
histogram window at the end of each run and copy the max/min/sdev figures into the
evidence record. L5 is the only run that exercises the hm2_eth packet path, which a
plain latency test does not.

Pin names in L5 are as `hm2_eth(9)` documents them; confirm with
`halcmd show pin hm2_7i96s.0 | grep -i error` the first time and use what is there.

Bin settings: `histobins` compiles in at most 200 bins (`availablebins = 200` in
`src/hal/components/histobins.comp`, v2.9.6). The default 100 ns bins span 20 µs in
total; 2.5 µs bins span 500 µs, so a 200 µs excursion lands in a bin instead of the
undisplayed overflow. The reported maximum is what goes in the verdict either way.
If the tool refuses the setting, reduce `--sbins` and record what was used.

**Run the whole set on Bookworm first**, during the last Bookworm session (stage
B6 in [operator-checklist.md](operator-checklist.md)), so the baseline exists under
this protocol before anything is erased. Then the same set on Trixie at 7.6.

## 5. Proposed acceptance criteria · OWNER DECISION REQUIRED

Per run, compare Trixie's servo max jitter `T` with Bookworm's `B` for the same run.

| Verdict | Condition | Action |
|---|---|---|
| **REJECT** | Any run `T ≥ 200 µs` (the DPLL margin, §2); or L5 shows any `error finishing read`, a non-zero `packet-error-level` at the end, `packet-error-exceeded`, an io error or a watchdog bite; or the machine freezes; or §3 shows the RT thread not on CPU 2–3 | Stop at 7.6. Rollback per [inventory-and-rollback.md](inventory-and-rollback.md) |
| **REVIEW** | No REJECT, and some run has `T > 1.25 × B` **and** `T − B > 15 µs` | Owner decides with the histograms. Default is rollback unless the owner accepts in writing |
| **PASS** | No REJECT, no REVIEW | Continue to 7.7 |

Reasoning, for the owner to accept or change:

- 200 µs is not a preference. It is what `industry-cam.hal` already assumes.
- The ratio and the 15 µs floor together keep noise from failing a good kernel
  (a 40 → 52 µs move is 30 % but 12 µs) while catching a real regression.
- Bookworm, under the same protocol, is the baseline. 74097 ns is recorded beside
  it for history and is not used in the verdict.
- One run per workload is the minimum. If any verdict is REVIEW, repeat that run
  once on the same OS before deciding, and record both.

Alternatives considered: a flat absolute threshold only (simple, but ignores that
the comparison is the point of S1); a ratio only (fails on tiny absolute moves).

## 6. What this does not establish

Passing L1–L5 does not show motion is fit for purpose. It shows the platform meets
its timing margin with drives isolated. Following-error behaviour under motion
belongs to the post-migration gate session, not to 7.6.
