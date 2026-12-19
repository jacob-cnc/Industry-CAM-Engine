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

**L1–L4:** LinuxCNC **not** running, **no pytest** on the machine, owner present.
**L5** is the only run with LinuxCNC up, and it has its own preconditions below.
The 2026-11-09 note records that a latency test running alongside the test suite
froze this PC, and the coordination rules forbid background pollers. So each load
is a single bounded foreground job, and a freeze is a result to record, not a
reason to retry.

| Run | Tool | Duration | Load |
|---|---|---|---|
| L1 | `latency-histogram --nobase --servo 2000000 --sbinsize 2500 --sbins 200 --text "L1 idle <OS>"` | 20 min | Logged-in desktop, nothing else open |
| L2 | same, note "L2 GUI" | 20 min | Industry CAM GUI open via the offline launcher, preview visible, no generation |
| L3 | same, note "L3 CAM" | the job's length | A **fixed workload**: `K` consecutive passes of `scripts/regression/regen.py` over the 14 repository corpus programs, as one foreground command under `timeout 45m`, into a scratch directory, with the captured live table. `K` is set on Bookworm so the job lasts at least 15 min, recorded, and reused unchanged on Trixie |
| L4 | `latency-test 2ms` (one 2 ms thread) | 10 min | Idle. A `latency-test` figure at the machine's own period, for the record. Move `~/.latency` aside first and restore it afterwards |
| L5 | LinuxCNC up, no program | 30 min | See below |

**L3 duration.** The workload, not the clock, is what must match. Record the job's
wall time on both systems. On Bookworm, a job shorter than 15 min means `K` was too
small: raise it and repeat before the baseline is accepted. On Trixie, the same `K`
finishing sooner is expected on a faster stack and is valid; the histogram covers
the whole job either way. A job ended by the `timeout` is **incomplete**, not a
result.

**L3 completeness.** Before `K` is accepted, record a reviewed **L3 outcome list** on
Bookworm: one pass of the 14 cases with the same checkout and the same captured live
table (input and table SHA-256 recorded), giving for each case generated or refused
and, for each refusal, its exact non-empty reason. The number of refusals on the live
table is not assumed in advance; the four refusals in
[regression-evidence.md](regression-evidence.md) §1 belong to the repository table.
The job counts only with evidence that all 14 × K cases ran: one `.ngc` and one
`.result.json` per case per pass (each pass in its own scratch directory), and every
pass, on both platforms, matching that outcome list case by case. The exit status
cannot show this: `regen.py` returns 1 whenever any case refuses
(`scripts/regression/regen.py`, `return 1 if bad else 0`), so a completed run with
expected refusals and a crash both exit nonzero. Fewer results, any outcome that
differs from the list (a newly refused case included), or a changed program list,
hash or K make the run INCOMPLETE. A shorter Trixie job counts as faster only when its results are
complete.

L1–L3 use `latency-histogram` because it reports the servo thread alone at the real
period and keeps the distribution, not just one maximum. Save a screenshot of the
histogram window at the end of each run and copy the max/min/sdev figures into the
evidence record.

Bin settings: `histobins` compiles in at most 200 bins (`availablebins = 200` in
`src/hal/components/histobins.comp`, v2.9.6). The default 100 ns bins span 20 µs in
total; 2.5 µs bins span 500 µs, so a 200 µs excursion lands in a bin instead of the
undisplayed overflow. The reported maximum is what goes in the verdict either way.
If the tool refuses the setting, reduce `--sbins` and record what was used.

### L5 · controller soak, and what it can and cannot show

**Precondition on Trixie:** run L5 only after 7.7 (board, route and bitfile, LinuxCNC
down) and the 7.8 prerequisites (owner reconfirms independent physical inhibition;
startup logs and active HAL inspected) have passed. L5 must never be the first
controller start on the new platform. On Bookworm (B6) the controller is already
commissioned; the same inhibition applies. Drives isolated, machine OFF or E-stopped,
no program loaded.

Record the start and end times. At start and end, one-shot only:
`halcmd show pin hm2_7i96s.0 | grep -i error` (packet-error, packet-error-level,
packet-error-exceeded and the board's io-error pin; use the names listed). After the
end: `journalctl -k --since "<start>" --until "<end>" --no-pager`, and the LinuxCNC
print and GUI log files for this session, each confirmed readable and covering the
interval.

`hm2_eth(9)` describes these pins as **current values**: `packet-error` is true only
in the cycle that saw an error, and `packet-error-level` decays in error-free
cycles. So start and end samples **cannot** establish that no transient packet loss
occurred in between, and L5 does not claim that. What L5 can establish:

- no error observed at either sample: `packet-error` false, `packet-error-level`
  **zero**, `packet-error-exceeded` false, io-error false. A nonzero level or a true
  `packet-error` in a sample is a directly observed error and REJECTs, even though a
  zero reading could not have proved the absence of transients;
- no hm2 error message (for example `error finishing read`) in logs that were
  readable and covered the whole interval;
- no watchdog bite or controller fault.

A missing, unreadable or incomplete log, or a required pin that cannot be read at
either sample, makes L5 **INCOMPLETE**. Neither is ever read as zero errors. Proving zero transient loss would need a HAL counter latched over the
interval, which this protocol does not add (and which would be a HAL change); the
no-polling rule stands.

**Run the whole set on Bookworm first**, during the last Bookworm session (stage
B6 in [operator-checklist.md](operator-checklist.md)), so the baseline exists under
this protocol before anything is erased. On Trixie, L1–L4 run at 7.6 and L5 after
7.8's prerequisites, as above.

## 5. Proposed acceptance criteria · OWNER DECISION REQUIRED

Per run, compare Trixie's servo max jitter `T` with Bookworm's `B` for the same run.

**Two decision points.** At 7.6, a **preliminary verdict** from L1–L4: REJECT stops
there; PASS or an owner-accepted REVIEW allows 7.7 and 7.8. After 7.8, L5 runs and
the **final verdict** is taken over L1–L5 before 7.9.

| Verdict | Condition | Action |
|---|---|---|
| **REJECT** | Any of L1–L4 `T ≥ 200 µs` (the DPLL margin, §2); or in L5, at either sample, `packet-error` true, `packet-error-level` nonzero, `packet-error-exceeded` or io-error true, or any logged hm2 error in the interval, a watchdog bite or controller fault; or the machine freezes; or §3 shows the RT thread not on CPU 2–3 | Stop (at 7.6 for L1–L4, before 7.9 for L5). Rollback per [inventory-and-rollback.md](inventory-and-rollback.md) |
| **REVIEW** | No REJECT, and some run has `T > 1.25 × B` **and** `T − B > 15 µs` | Owner decides with the histograms. Default is rollback unless the owner accepts in writing |
| **INCOMPLETE** | A run ended by its timeout; L3 without 14 × K completed case results; an L5 pin or log missing or unreadable; or §3 conditions not matched | Not a PASS. Repeat that run once; still incomplete means stop |
| **PASS** | No REJECT, REVIEW or INCOMPLETE | Continue (7.7 after the preliminary verdict; 7.9 after the final) |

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
