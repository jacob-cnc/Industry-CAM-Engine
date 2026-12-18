# Gate queue reconciliation

Checked 18 December 2026, 06:50 UTC, against the remote. **Software reconciliation
only. No machine result is recorded here.**

## 1. Heads (Verified)

| Order | What | Branch | Head | Packet on `agent-sync` (blob) |
|---|---|---|---|---|
| 1 | Z1 | `claude/debug-campaign` | `d2294654287e4d39ae85a672bf3f4f499097711a` | `claude-machine-test-2026-12-09.md` (`80eed648bcfa`) |
| 2 | Packet 12-09 | `gate/2026-12-09` | `1412915ba7cc354e3bd2786e59f619dc969a0a4e` | `kiro-gate-packet-2026-12-09.md` (`6b854276351f`) |
| 3 | Packet 12-14 | `gate/2026-12-14` | `bfb6b23bded31e7565bf91ee71b47547c3e62c55` | `kiro-gate-packet-2026-12-14.md` (`86ec14fa7977`, corrected at `3f06f67` + `d2ce5b3`) |
| 4 | Packet 12-16 | `gate/2026-12-16` | `6a22c79b49f5c34012d41b73ba12308e91105ddb` | `kiro-gate-packet-2026-12-16.md` (`3a10e428f79b`, corrected at `06da012`) |

`main` is `b8b538108aafacb0c1aa2fd320f77eb07fad438f`, as in the brief. All four
heads match the brief and `docs/migration/blockers.md` B1.

The blob column lets the Gate confirm, on the day, that a packet has not changed
since this reconciliation:

~~~sh
git fetch origin agent-sync
git rev-parse origin/agent-sync:docs/coordination/kiro-gate-packet-2026-12-14.md | cut -c1-12
~~~

A different blob is not wrong, but it means this page is stale for that packet.

## 2. All 29 open `needs-gate` PRs (Verified)

Command (REST, page 1 of 1 holds all 42 open PRs):

~~~sh
gh api 'repos/jacob-cnc/Industry-CAM-Engine/pulls?state=open&per_page=100' \
  --jq '.[] | select(any(.labels[]; .name=="needs-gate")) | .number' | wc -l     # 29
~~~

"In branch" was checked with `git merge-base --is-ancestor <PR head> origin/<gate
branch>` on every row. Every PR's reviewed head is contained, unchanged, in its
packet's gate branch and in every later one. **None is in `claude/debug-campaign`**,
so Z1 tests none of them. No PR carries `gate-pass` or `gate-fail`.

| PR | Head | Class | Packet | Machine steps |
|---|---|---|---|---|
| #18 | `c4bfa15` | motion | 12-09 | own section (18.x) |
| #19 | `5a26ad9` | motion | 12-09 | own section (19.x) |
| #20 | `d67327f` | motion | 12-09 | own section (20.x) |
| #21 | `c9cb374` | motion | 12-09 | own section (21.x) |
| #27 | `ed31b6e` | motion | 12-09 | own section (27.x) |
| #28 | `c19eddf` | motion | 12-14 | folded into #36 → #39 (39.6–39.9, 39.12–39.13) |
| #29 | `dbb9808` | motion | 12-14 | folded into #36 → #39 (39.10–39.11) |
| #30 | `f27d227` | motion | 12-14 | own section (30.x), **corrected for the live T4** |
| #32 | `60de68f` | motion | 12-14 | own section (32.x), **corrected for the live T4** |
| #33 | `6832b2d` | motion | 12-14 | own section (33.x) |
| #34 | `df82c0a` | machine-control | 12-14 | folded into #39 (39.1–39.4) |
| #35 | `2923a1e` | motion | 12-14 | folded into #39 (39.5) |
| #36 | `8e2086c` | motion | 12-14 | folded into #39 (39.6–39.13) |
| #38 | `d96006e` | motion | 12-14 | folded into #39 (39.14–39.15) |
| #39 | `0b803cb` | motion + machine-control | 12-14 | own section (39.x) |
| #40 | `305d90b` | motion | 12-14 | own section (40.x) |
| #41 | `3ad4999` | motion | 12-14 | folded into #48 (48.1–48.3) |
| #42 | `18a145e` | software | 12-14 | folded into #47 → #48 (48.9) |
| #43 | `443e74c` | software | 12-14 | folded into #47 → #48 (48.10) |
| #44 | `9486e95` | software | 12-14 | folded into #47 → #48 (48.7–48.8) |
| #46 | `6750289` | motion | 12-14 | folded into #47 → #48 (48.4–48.6), **corrected for the live T4** |
| #47 | `be9c035` | motion | 12-14 | folded into #48 |
| #48 | `bfb6b23` | motion | 12-14 | own section (48.x), **corrected for the live T4** |
| #50 | `4a7732f` | motion | 12-16 | own section (50.x); **50.8 unverified** |
| #51 | `19d1272` | software | 12-16 | none at the machine (51.1) |
| #52 | `2d2976e` | software (docs) | 12-16 | none at the machine (52.1) |
| #53 | `c22199b` | software | 12-16 | own section (53.1) |
| #54 | `f055e72` | software | 12-16 | none at the machine (54.1) |
| #55 | `5be99e3` | motion | 12-16 | own section (55.x), **corrected for the live T4** |

Count: 5 + 18 + 6 = **29**. The 12 "folded" PRs are listed in the 12-14 packet's
"Superseded" table and are not gated separately. **Gate one verdict per folded PR**
on the PR itself when its integrating section passes or fails, so that no PR is left
without a recorded result.

## 3. Packet corrections already made (do not regenerate)

From the Gate's 17 December pre-check (PR comments are the durable copy):

| PR | Comment | Effect |
|---|---|---|
| #30 | [7792956246](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/30#issuecomment-7792956246), [7793081111](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/30#issuecomment-7793081111) | 30.3–30.11 re-derived for VNMG R.032. 30.5's old abort fired on correct behaviour. |
| #32 | [7792956631](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/32#issuecomment-7792956631), [7793081431](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/32#issuecomment-7793081431) | 32.11, 32.15, 32.16 corrected; 32.10 and the .194 bore steps are correct as written. |
| #48 | [7792956965](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/48#issuecomment-7792956965) | 48.2, 48.4, 48.6 corrected. |
| #50 | [7792957261](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/50#issuecomment-7792957261) | 50.2/50.3 confirmed; **50.8 did not reproduce**. |
| #55 | [7792957527](https://github.com/jacob-cnc/Industry-CAM-Engine/pull/55#issuecomment-7792957527) | 55.2 carries the live-table feed coordinates. |

## 4. Findings for the Gate and the owner

**Q1 · OWNER DECISION REQUIRED · Which commit is Z1?** The Z1 guide and all three
packets say `b7a7a1c`; the agreed queue says `d229465`. Verified:
`git diff --name-only b7a7a1c d229465` lists only `.github/`, `AGENTS.md`,
`CLAUDE.md`, `docs/REVIEW_CHECKLIST.md`, `docs/WORKFLOW.md`, `scripts/gate_packet.py`,
`scripts/twin.ps1`, `scripts/twin_compare.py` and two unit tests. **No runtime file
differs**, so the machine behaviour under test is the same. Recommendation: deploy
`d229465` (the head the status file and blockers name) and record both SHAs.

**Q2 · CODEX REVIEW REQUEST · The Z1 deploy block is not fail-closed.** Unlike the
three packets, `claude-machine-test-2026-12-09.md` §1 does `git switch
claude/debug-campaign` with no SHA check (a stale local branch would deploy
silently), backs up `tool.tbl` but not `industry-cam.var`, and has no dirty-tree
refusal. Codex found no documented reason (PR #70 review, 18 Dec). Recommendation: at the
machine, a pinned deploy that (a) checks out the owner-selected **full** SHA and
refuses any other HEAD, (b) backs up both `tool.tbl` and `industry-cam.var`, (c)
records the original branch and SHA, and (d) verifies the rollback lands on that SHA.
Do **not** copy the packets' dirty check literally: its `grep ... || true` pipeline
also swallows a failing `git status`. Collect `git status --porcelain` on its own,
stop if that command fails, and only then filter the expected `tool.tbl` /
`industry-cam.var` modifications. This is a proposed change to how Z1 is run, not an
edit to the guide; Jacob keeps the SHA choice (Q1).

**Q3 · Deploying the packets after Z1 goes sideways, not forward (Verified).**
`gate/2026-12-09` contains `b7a7a1c` and `cca4831` but **not** `0796119` or
`d229465`. Moving from Z1 to packet 12-09 therefore removes the tooling and docs
commits listed in Q1 and adds the packet's runtime changes. Expected, harmless for
the machine, and worth knowing when `git log` looks shorter after the deploy.

**Q4 · `blockers.md` S7 leaves out where the live commit already is (Verified).**
S7 says the live commit `cca4831` "is on no pull request and is not an ancestor of
`main`". Both halves hold literally. What it does not say: `cca4831` **is** an
ancestor of `claude/debug-campaign` and of all three gate branches
(`git branch -r --contains cca4831`), so the red-button change is carried by Z1 and
by every packet, and Z1 §C exercises it. What exists nowhere but the lathe is the
modified live `tool.tbl` and the untracked `scripts/xvernier/*.ngc`. Suggested
addition for whoever next edits `blockers.md`.

**Q5 · Two records disagree about `Hemisphere Test (T4 derived)`.** The 12-16 packet's
"Notes for the Gate" says it never generates under the tool policy (#38) and tells
the Gate to fix its tool first. The Gate's 17 December status says all four
`(T4 derived)` copies generate with the live table and only the originals refuse.
The two were probably run against different tool tables. 48.4/48.5 depend on it.
**Before the 12-14 session**, run `regen.py` on `gate/2026-12-14` with the captured
live table on that one program (LinuxCNC down) and record which record is right.

**Q6 · 50.8 remains unverified.** Known open Gate item: find a park position that
refuses for the 50.1 block, or reword the step. It is a no-motion check, so it can
be settled before the 12-16 session.

**Q7 · Nothing gates the migration's own motion-affecting PRs.** #58, #60, #62 and
#63 are in no packet. See §5.

## 5. Which machine steps the migration stack must re-run

The combined integration candidate (work package 1) adds #58 → #60 → #62 → #63 to
`gate/2026-12-16`. Three of the four touch files that the gate branches also
changed. A textually clean merge is not evidence that the gated behaviour survived,
so the steps that exercise those files have to be repeated **on the candidate**,
on Bookworm, before the candidate is considered for D2.

Overlap (Verified with `git log origin/main..origin/gate/2026-12-16 -- <file>`):

| Migration PR | File | Gate commits on the same file | Gate steps to repeat on the candidate |
|---|---|---|---|
| #58 `fb77df6` | `geometry/tool_outline.py` | 5 after `main`: Q-aware tool body (#40), F6 pilot / groove blade (#29, #36), hand-math flags (#43), Tools-tab drill support (#20) | 40.1–40.6 (tier and envelope, no motion); 39.10–39.11 (pilot depth, no motion); 48.4–48.6 (dome cleanup, air cut); 20.1–20.8 (drill tool entry, one drilling air cut) with 20.13–20.14 (record, rollback) |
| #60 `df01007` | `geometry/corner_breaks_od.py`, `zone_builder.py` | 0 on `corner_breaks_od.py`; 3 on `zone_builder.py` | No packet step exercises corner breaks. Requires the four NX corner-break Desktop programs and `Corner Break Test (T4)` in the corpus, plus one air cut of `Corner Break Test (T4)` |
| #62 `a6f4898` | `geometry/zone_builder.py` | 3: material model (#41), facing clearances, deepest-Z closure | 33.1–33.11 and 33.13 (setup, facing in profile blocks, record); 33.12 (a real part) only if Jacob chooses it; 48.1–48.3 (material model, no motion); 55.1–55.5 (face inside unfaced centre, no motion) |
| #63 `956cd8a` | `planners/comp_contour.py` | **12** after `main`, including one-pass (#21), the chamfer-entry work of #30/#32 and #49/#55 | 30.1–30.8, 30.14–30.16 and 32.1–32.19, 32.23–32.24 (post, read and air cut), with the live T4 corrections; 21.1–21.14 (one-pass post and air cut) with 21.18 (record, rollback); 55.1–55.5. This is the substantive conflict WP1 is resolving: its machine test is these steps, not a new one |

Packet 12-09 is in the table because two of its PRs touch these files (#20
`tool_outline.py`, #21 `comp_contour.py`; checked per PR with `git diff --name-only
$(git merge-base <head> origin/kiro/lathe-twin) <head> -- <files>`). #18, #19 and #27
touch none of them.

Every range in the table is **no-motion or air cut only**. The material cuts inside
the same sections are deliberately left out of it and listed below.

**Material cuts: each a separate OWNER DECISION.** None is part of the air-only B5.
If Jacob selects one, it runs with its section's setup, prerequisites, aborts and
recording exactly as the signed packet states them (setup steps such as 30.10, 33.1
and the abort steps 30.12, 32.22 included).

| Group | Steps (12-14 packet) | What stays unverified on the candidate if it is not cut |
|---|---|---|
| M1 · OD face chamfer, cut and measure | 30.9–30.13 | 30.11: the measured chamfer, wall Ø1.200 and the face/chamfer sliver against the Generate `; NOTE:` prediction (0.0020 on the live T4); 30.13: cleanup and finish entries with a .010 allowance on material |
| M2 · .194 bore at allowance 0 | 32.20–32.22 | 32.21: one-pass chip and the bore size Ø.194 with the roughing tool and feed |
| M3 · Real part, Finish with Facing on | 33.12 | Facing-in-profile behaviour on material; only air paths are seen in 33.3–33.11 |

Also excluded from the ranges above, for the same reason: 20.12 (drilling soft
material) and 21.15–21.17 (cutting the .194 bore with the .001 allowance). They are
not proposed for B5; the signed 12-09 session covers them on the gate branch.

In an air-only B5, 30.16 and 32.24 record what was seen in air and state which
measurements were not taken, so no record implies a cut that did not happen.

**These ranges are a minimum coverage list, not the candidate's packet.** The
separate candidate packet must carry, for every section it draws on, that section's
setup, abort conditions, recording and rollback provisions, even where only part of
the section is re-run. The signed packets stay untouched; the candidate packet is a
new file.

**The #30/#32 steps cover the comp-contour conflict only once WP1 shows it offline.**
Before those steps are claimed as the conflict's machine test, WP1 must produce
offline evidence (generated G-code and `rs274` output) on a case that combines the
collinear chamfer entry with a zero-length straight move, on the live table, and
show which step would expose a regression there. Until then the steps are
necessary but not shown to be sufficient.

*Status 18 Dec (reported by WP1, not yet reviewed here):* draft PR #73 @ `5c598a3`
adds `tests/integration/test_live_t4_chamfer_zero_length.py` (commit `61cdc2c`) on a
T4 VNMG R.032 **fixture** written from the recorded values, not the live file. WP1
names 30.3, 30.5/30.7 and 30.11 as the steps that would expose a regression. Its
`rs274` cases need the lathe-twin run on #73 as evidence of record, and a 2.9.10 run
needs WP3's workflow. Before B5, confirm the fixture against the captured live
`tool.tbl`. WP1 also fixed a merge-exposed gouge (`e1e5c74`, roughing into a
tool-reach-bridged dip). It is motion-affecting, so it must be listed in the B5
packet even though WP1 reports it restores `gate/2026-12-16`'s output.

What the migration stack does **not** need: Z1 §A–C (HAL, E-stop, jogging,
buttons), threading, or grooving cuts. HAL and I/O are re-checked by the
migration's own phase 7. Generated G-code for everything else is covered by the
regression corpus.

**Consequence for ordering.** Run the four Bookworm sessions on the signed gate
branches first, unchanged. Then run the steps above once more on the combined
candidate (still Bookworm) as a fifth, shorter session, with its own packet and
the live table. Only that candidate's result, plus the 23-program comparison in
[regression-evidence.md](regression-evidence.md), says the candidate is fit to be
D2. It needs owner approval as a session and is listed in
[operator-checklist.md](operator-checklist.md) as stage B5.
