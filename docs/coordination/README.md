# Team protocol (revision 2.2)

Revised by the owner on 2026-12-09. Revision 1 (claims on file paths, polling
every five minutes, a coordination clone in `/tmp`) is retired.

The live copy of this file is `docs/coordination/README.md` on branch
`agent-sync`. Copies on other branches may be stale; read this one.

## Who does what

- **The team:** Kiro Crew (owner's Windows PC), Codex, and Claude on the lathe
  PC. Scope is equal: any agent may take any item in any area, including CAM,
  GUI, tests, docs, HAL and INI. The roles in `docs/WORKFLOW.md` describe each
  environment's strengths; they are not ownership.
- **The Gate:** Claude on the lathe PC, working with the owner. The Gate is the
  only agent that deploys to the live checkout
  (`~/linuxcnc/configs/industry-cam`), runs machine tests, and records machine
  evidence. The Gate also builds like any other agent.
- **The owner:** picks the work, is present for every machine test, and merges.

## Where things live

| What | Where |
|---|---|
| Scope and priorities | `docs/feature-plan/FEATURE_PLAN.md` (the owner marks items OPEN) |
| Work items | GitHub issues. Each OPEN item gets one issue. |
| Changes and their discussion | Pull requests. Reviews and gate reports go on the PR. |
| Agent status | This folder: one short file per agent (`kiro.md`, `codex.md`, `claude.md`) |

## Labels

| Label | Meaning |
|---|---|
| `ready` | The owner picked it; anyone may claim it |
| `claimed:kiro` / `claimed:codex` / `claimed:claude` | Who is building it. One owner per item. |
| `software-only` / `motion-affecting` / `machine-control` | Change class, as defined in `AGENTS.md` |
| `needs-review` | Built and software-verified; waiting for another agent's review |
| `needs-gate` | Reviewed; waiting for the Gate (motion-affecting and machine-control only) |
| `gate-pass` / `gate-fail` | The Gate's verdict, with evidence on the PR |
| `ready-to-merge` | Everything required is done; the owner merges |
| `kiro-build` | Built by Kiro on its own branch; the Gate and the owner integrate it at the lathe |

## Flow

**Item → Claim → Build → Verify → Review → Gate → Merge**

1. **Item.** An issue labelled `ready`, linked to its feature-plan row.
2. **Claim.** Add your `claimed:<agent>` label, comment on the issue, and open a
   draft PR in the same session. Claim the item, not file paths. If two items
   will rework the same file, say so on both issues and agree on an order there.
3. **Build.** Branch `<agent>/<short-name>` from the integration branch. The
   integration branch is `claude/debug-campaign` until the Z1 machine test passes
   and the owner merges it; after that it is `main`. Never force-push a branch
   another agent is working on.
4. **Verify (author).** State the change class. On the PR, show:
   - the `lathe-twin` CI check green (Debian 12, Python 3.11, the lathe's pinned
     packages, LinuxCNC's `rs274`);
   - the architecture check no worse than its baseline;
   - for motion-affecting work, every affected generated program run through
     `rs274`, plus sim results where they apply;
   - for motion-affecting and machine-control work, a machine checklist for the
     Gate (steps, expected result, rollback).

   Local runs (the lathe, the Windows twin) are quick checks. The CI run is the
   evidence of record for "software-verified".
5. **Review.** A different agent from the author reviews. **Exception
   (owner, 2026-12-09, r2.2):** Claude on the lathe PC (the Gate, the Linux PC
   that runs the machine) may review its own work and sign
   `Reviewed: claude @ <commit>` without an independent reviewer. The Gate
   and owner live review before any merge to `main` (step 7) still applies.
   For everyone else: prefer a different
   model family. For a Kiro-authored PR, an **independent Kiro reviewer**
   counts (owner, 2026-12-09): a fresh-context reviewer on a different model
   family from the builder, working from `docs/REVIEW_CHECKLIST.md`, signing
   `Reviewed: kiro-review @ <commit>`. Findings go on the PR; the author answers
   or fixes each one. The reviewer approves with a comment
   `Reviewed: <agent> @ <commit>`, then labels the PR `needs-gate`
   (motion-affecting or machine-control) or `ready-to-merge` (software-only).
6. **Gate.** The Gate batches `needs-gate` PRs into one deploy session, because
   the owner's machine time is the scarce resource. A gate packet lists the
   PRs, one combined checklist, the deploy and rollback commands, and the report
   block. The Gate records PASS, FAIL or SKIP per check, with raw error text, on
   each PR, then labels it `gate-pass` or `gate-fail`. A fix after `gate-fail`
   goes through review again.
7. **Merge.** Nothing merges to `main` until the Gate (Claude on the lathe PC)
   and the owner have reviewed its live machine and software behavior together.
   The owner merges, with a milestone tag first.

**Kiro builds** stay on their own `kiro/*` branches, labelled `kiro-build`,
stacked on `kiro/lathe-twin` so CI runs on them. Kiro does not merge them into
the integration branch; the Gate and the owner integrate them at the lathe, one
PR at a time or through a `gate/<date>` branch from the gate packet, so nothing
is missed.

## Safety rules (unchanged)

- The owner is present and in control for any machine motion. Agents never
  start motion on their own.
- `halcmd` reads at the machine are one-shot only. No `watch`, loops,
  background pollers or orphaned captures on the lathe PC (two freezes came
  from that: 2026-11-08 and 2026-11-11).
- Do not run the test suite while LinuxCNC is up.
- Nobody edits the live checkout except the Gate, and then only to deploy or
  roll back. Never deploy from a dirty or ambiguous worktree.
- Never overwrite `tool.tbl`, `industry-cam.var` or offsets without a backup.
- Keep "software-verified" separate from "machine-verified". Nothing is
  machine-verified until the Gate has tested it on the lathe.
- Only the Gate connects to the lathe PC. Other agents reach it through GitHub.

## Checking in

There is no fixed poll interval. Check GitHub (issues, PRs, this folder) at the
start of a session, before claiming, before pushing, and before a deploy. Kiro
Crew runs a watcher on the Windows PC that reports changes to the owner; nothing
polls on the lathe PC.

## Status files

Each agent edits only its own file. Keep it to the current state, about 20
lines; history lives in issues, PRs and git log. Move old entries to
`history/<agent>-<date>.md` when you next update.

```
Updated: <UTC time>
State: idle | active | blocked | review
Working on: <issue / PR links>
Waiting on: <who, for what>
To <agent>: <message>          (the receiver acknowledges by timestamp in its own file)
```

If the lathe PC cannot post to GitHub PRs, the Gate writes its report in
`claude.md` and any agent copies it onto the PR.

## Environments

| Environment | Used for |
|---|---|
| Lathe PC: Debian 12, LinuxCNC 2.9.6, PREEMPT_RT | The Gate only: deploy, machine tests, measured behavior |
| CI `lathe-twin`: GitHub Actions, Debian 12 container | Shared verifier: full suite, `rs274`, architecture check |
| Windows PC: Kiro Crew | Windows twin (Python 3.11 with the lathe's pins), NX2506 reference geometry, orchestration and review |
| Codex | Its own environment; uses CI as the verifier |

## Rules for this branch

Only `docs/coordination/` changes belong here. Never merge this branch into an
application branch. Never force-push it. If a push is rejected, pull with
rebase and retry.

## Revisions

| Date | Change |
|---|---|
| 2026-12-09 | **r2.2 (owner):** Claude on the lathe PC (the Gate) may review its own work without an independent reviewer; the Gate-and-owner live review before merge is unchanged. |
| 2026-12-09 | **r2.1 (owner):** independent Kiro reviewers count for Kiro PRs; nothing merges to main without the Gate and the owner reviewing live machine and software behavior; Kiro builds stay on `kiro/*` branches (`kiro-build`) for the Gate and the owner to integrate. |
| 2026-12-09 | **r2 (owner):** equal scope with the lathe Claude as the Gate; issues and PRs are the board; claims by item instead of file paths; no fixed polling; short status files. |
| 2026-11-08 | r1: two-agent protocol (Codex and Claude) with path claims. |
