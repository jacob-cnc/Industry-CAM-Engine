# `docs/context/` — the reference an agent should read before asserting anything

This folder exists because of a specific, repeated failure: plausible inferences
written in the voice of verified facts. The record is in
[pitfalls.md](pitfalls.md); the corrections are in
[machine-facts.md](machine-facts.md).

**Read in this order:**

| File | What it is | When |
|---|---|---|
| [machine-facts.md](machine-facts.md) | Facts about **this** machine, each with the command that re-proves it | Before asserting anything about encoders, stepgens, scales, firmware, packages or the network |
| [pitfalls.md](pitfalls.md) | What has actually been got wrong here, and the check that would have caught it | At the start of a session; when adding a new one |
| `linuxcnc/*.txt` | Man pages rendered from the LinuxCNC **installed on this PC** | When a HAL component's semantics matter |
| `mesa/*.pdf` | Mesa's own 7i96S and 7i85S manuals | For pinouts, connectors and card capability |

## What this folder is not

It is **not authority over the machine.** The machine is. `industry-cam.ini` and
`industry-cam.hal` in the live checkout are the source of truth for every number;
this folder tells you which command to run and what the answer means. A snapshot
that disagrees with the machine is a stale snapshot, and the fix is to re-run
`scripts/context/refresh-context.sh` and commit the diff.

It is also **not a substitute for running the command.** Most of the errors in
`pitfalls.md` would have survived a folder like this one, because the facts were
already written down elsewhere — in `CLAUDE.md`, in the HAL file, in a man page
on this disk. What was missing was the habit of checking. The folder lowers the
cost of checking; it does not replace it.

## The man pages are version-stamped on purpose

They are rendered from the installed package, so they describe **the version this
machine runs** — currently LinuxCNC 1:2.9.6, recorded in each file's header.

That matters right now: the Debian 13 migration moves to **2.9.10**, so after it
lands these pages are stale until refreshed, and the refresh diff is itself
evidence of what changed underneath us. `docs/migration/` governs that work, and
`upstream.md` there is the 2.9.6 → 2.9.10 review.

## Refreshing

~~~sh
scripts/context/refresh-context.sh      # on the lathe PC
~~~

Read-only with respect to the machine; writes only inside `docs/context/`. It
re-renders the man pages from the installed packages, re-fetches the Mesa
manuals, and rewrites `SHA256SUMS`. It checks that a fetched PDF really is a PDF,
because mesanet.com answers an unknown path with its homepage and HTTP 200.

## Provenance

| What | Source | Licence |
|---|---|---|
| `linuxcnc/*.txt` | Rendered from `linuxcnc-uspace` installed on this PC | LinuxCNC documentation, GPLv2+ / GFDL as upstream |
| `mesa/*.pdf` | `mesanet.com/pdf/parallel/`, unmodified | © Mesa Electronics; vendor documentation, kept for reference |

Both are third-party and unmodified. `SHA256SUMS` records what was fetched, so a
changed upstream document is visible as a checksum change rather than a silent
edit.
