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
| "Move each axis by hand **or at the MPG** and read the DRO" — written as a check that commands no motion | MPGs are `encoder.02`/`.03` and feed `jog-counts`. **They are a command source.** Linear scales are `encoder.00`/`.01` and are feedback. | `grep -n 'jog-counts\|motor-pos-fb' industry-cam.hal` |
| "`hostmot2-firmware-all` supplies `7i96s_7i85sd.bin`, so it is not optional" | The package holds **documentation only**, depends on nine older boards with no 7i96S, and is **not in either trixie index**. The bitfile is an unowned file from 2022. | `dpkg -L hostmot2-firmware-all` and `dpkg -S 7i96s_7i85sd.bin` |
| "`sserial_port_0=00000000` means sserial is **disabled**" | `0` is **mode 0**, i.e. enabled. Only `x` disables. | `man 9 hostmot2`, the `sserial_port_0` paragraph |
| Then, over-correcting: "so the 7i85s **does** enumerate over SSERIAL" | The digits prove the channels are in mode 0. They prove neither eight physical channels nor that a remote answers. Surplus characters are ignored. | the same paragraph, read to the end |
| "`dd … conv=fsync \| gzip`" given as the rollback-image command | `fsync` on a pipe returns `EINVAL`; `dd` exits 1; the pipeline returns **0** without `pipefail`; `gzip -t` passes on the result. | `( dd if=/tmp/f conv=fsync \| gzip > /tmp/f.gz ); echo $?` |
| "All 23 corpus programs byte-identical" | The comparator strips timing comments and line numbers — that is **equivalence**. And `corpus.txt` is 14 repository paths **plus 9 absolute Desktop paths**, so CI only ever compared 14. | `wc -l scripts/regression/corpus.txt` and read it |
| "20 PRs are labelled `needs-gate`" | 29. | `gh pr list --label needs-gate --state open --json number --jq length` |
| A decision recorded as "**Owner decision**" | The owner had not been asked yet. It later went that way, which is luck, not method. | ask, or write it as a proposal until they answer |

## The shape they share

Six of the eight are the same failure: **a plausible inference written in the
voice of a verified fact.** Not one of them needed research. Each needed one
command, and the command was skipped because the claim felt obvious.

Two more are a different shape, worth naming separately: **a tool reporting
success without doing the job.** `dd` into a pipe, and `mesanet.com` answering a
missing path with its homepage and HTTP 200 so `curl -f` succeeds and hands you
HTML named `.pdf`. When a step matters, check the artifact, not the exit status.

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
