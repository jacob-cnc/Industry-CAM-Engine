# Mistakes actually made here, and the check that would have caught each

A record, not a lecture. Every entry is something an agent on this project got
wrong, in a commit message or a document, and someone else had to catch. The
third column is the point: in almost every case the correction was **one command
away** and was not run.

Add to this file when a mistake is caught. Do not remove entries — an old one
still describes a trap that is still there.

## 2026-12-17 / 18 — the Debian 13 migration plan

| What was asserted | What is true | The check that was one command away |
|---|---|---|
| "Move each axis by hand **or at the MPG** and read the DRO" — written as a check that commands no motion | MPGs are `encoder.02`/`.03` and feed `jog-counts`. While running or paused, X controls feed override and Z controls rapid override. **They are a command source.** Linear scales are `encoder.00`/`.01` and are feedback. | `grep -n 'jog-counts\|motor-pos-fb\|program-active\|override.count' industry-cam.hal` |
| "`hostmot2-firmware-all` supplies `7i96s_7i85sd.bin`, so it is not optional" | The package holds **documentation only**, depends on nine older boards with no 7i96S, and is **not in either trixie index**. The bitfile is an unowned file from 2022. | `dpkg -L hostmot2-firmware-all` and `dpkg -S 7i96s_7i85sd.bin` |
| "`sserial_port_0=00000000` means sserial is **disabled**" | `0` is **mode 0**, i.e. enabled. Only `x` disables. | `man 9 hostmot2`, the `sserial_port_0` paragraph |
| Then, over-correcting: "so the 7i85s **does** enumerate over SSERIAL" | The digits prove the channels are in mode 0. They prove neither eight physical channels nor that a remote answers. Surplus characters are ignored. | the same paragraph, read to the end |
| "`dd … conv=fsync \| gzip`" given as the rollback-image command | `fsync` on a pipe returns `EINVAL`; `dd` exits 1; the pipeline returns **0** without `pipefail`; `gzip -t` passes on the result. | `( dd if=/tmp/f conv=fsync \| gzip > /tmp/f.gz ); echo $?` |
| "All 23 corpus programs byte-identical" | The comparator strips timing comments and line numbers — that is **equivalence**. And `corpus.txt` is 14 repository paths **plus 9 absolute Desktop paths**, so CI only ever compared 14. | `wc -l scripts/regression/corpus.txt` and read it |
| "20 PRs are labelled `needs-gate`" | 29. | `gh pr list --label needs-gate --state open --json number --jq length` |
| D3 was recorded before the owner chose a Python environment | The owner explicitly chose the dedicated venv and requested a CI probe and PR update before [71fb7df](https://github.com/jacob-cnc/Industry-CAM-Engine/commit/71fb7df). D2 remained deferred. | Check the owner instruction and [the PR clarification](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/65#issuecomment-7831419831) before inferring what another agent was told. |

## 2026-12-18 — machine qualification preparation

| What was asserted | What is true | The check that was one command away |
|---|---|---|
| "Acceptance is a comparison against `~/.latency` = 74097 ns" (`blockers.md` S1, `procedure.md` 7.6) | `latency-test` writes the **maximum of this run and the old file** back to `~/.latency`, over a default 25 µs base thread plus 1 ms servo thread. The number is an all-time maximum of unknown period and load, and restoring the file onto Trixie would stop any lower reading from ever showing. See `docs/migration/qualification/latency.md`. | read `latexit.sh` in `scripts/latency-test` (identical in v2.9.6 and v2.9.10) |

## What to check

Trace hardware claims to the actual nets and package claims to package records.
For decisions made in another session, check the handoff and ask when the
record is incomplete.

**Check for false success.** A successful gzip exit can mask an upstream
read failure. A missing Mesa manual can return an HTML page with HTTP 200.
Check the resulting artifact as well as the exit status.

## Standing rules that follow

1. **Before asserting a machine fact, run the command.** `machine-facts.md` has
   the command for each one worth asserting.
2. **Quote the evidence in the commit message**, not the conclusion alone. It is
   cheap, and it is what let these be caught.
3. **Over-correction is a second error, not a fix.** Having been wrong about
   sserial once, the right move was to read the paragraph to the end, not to
   assert the opposite with the same confidence.
4. **Package provenance is `dpkg`, not inference from a package's name.**
5. **Do not record an owner's decision until the owner has made it.** Write it as
   a proposal and say so.
