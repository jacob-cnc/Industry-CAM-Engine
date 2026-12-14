#!/usr/bin/env python3
"""Gate packet: one deploy session's worth of PRs for the Gate (team protocol r2).

The Gate (Claude on the lathe PC, with the owner) batches `needs-gate` PRs into a
single machine-test session. This script gathers them and writes one Markdown
packet: which PRs are ready, the deploy and rollback commands, the standing
rules at the machine, one combined checklist and the report block.

It only reads GitHub. With --build-branch it also creates a local
`gate/<date>` branch that merges every ready PR into the integration branch, so
the Gate deploys one commit; it never pushes unless --push is given, and it
never touches the live checkout.

    python3 scripts/gate_packet.py                      # every open needs-gate PR
    python3 scripts/gate_packet.py --pr 12 --pr 14      # these PRs, gated or not
    python3 scripts/gate_packet.py --build-branch       # also build gate/<date> locally
    python3 scripts/gate_packet.py --build-branch --push

GitHub access: the `gh` CLI when it is installed and signed in, otherwise the
public REST API without a token (the repository is public; 60 requests an hour).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.request

REPO = "jacob-cnc/Industry-CAM-Engine"
CI_CHECK = "suite"                    # job name in .github/workflows/lathe-twin.yml
CI_WORKFLOW = "lathe-twin"
# Files whose change makes a PR machine-control whatever its label says.
# HAL/INI/offsets/tool table, every hal/ module except the mock backend (jog and
# compound routing live there), RT components, and the root shell scripts (launchers, CPU/RT tuning).
MACHINE_FILES = re.compile(
    r"^(?:[^/]+\.hal|industry-cam\.(?:ini|var)|tool\.tbl"
    r"|hal/(?!mock_backend\.py$)[^/]+\.py|rtcomp/.+"
    r"|[^/]+\.sh)$")
# r2.1: "kiro-review" is an independent Kiro reviewer and counts for a kiro-authored PR.
# One whole line (at most 3 spaces of indent, so not a quote, list item or indented code):
#   Reviewed: <agent> @ <sha>                      canonical (docs/REVIEW_CHECKLIST.md)
#   Reviewed: <agent> (<model>) @ <sha>            older forms, still in use on signed PRs
#   Reviewed: <agent>, <model> @ <sha>
#   Reviewed: <agent> @ <sha> (<model>)
# <sha> is 7-40 hex digits; reviews_at / review_links require it to be a prefix of the head.
REVIEWED = re.compile(
    r" {0,3}Reviewed:[ \t]*(kiro-review|kiro|codex|claude)"
    r"(?:[ \t]*\([^()\n]*\)|[ \t]*,[ \t]*[\w.\-]+)?"
    r"[ \t]*@[ \t]*([0-9a-f]{7,40})"
    r"(?:[ \t]+\([^()\n]*\))?[ \t]*", re.I)
# A fenced code block opens and closes with 3+ backticks or tildes (CommonMark).
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
# Only comments from people with write access count. Every agent posts through the
# owner's account, so this keeps outsiders out; it cannot tell the agents apart,
# which is why each one signs its own name in the Reviewed line.
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
# Branch names that are safe to print into shell commands for the Gate.
SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
GATE_CLASSES = ("motion-affecting", "machine-control")
DEFAULT_BASES = ("claude/debug-campaign", "kiro/lathe-twin", "main")
# The PR template writes it as a plain line; authors often make it a heading.
CHECKLIST_HEADING = re.compile(r"^(?:#{1,6}\s*)?\**machine checklist for the gate\b.*$", re.I | re.M)

STANDING_RULES = """\
1. The owner is present and in control of the machine. Agents never start motion.
2. One-shot reads only (`halcmd show pin ...`, `pgrep -c halcmd`). No `watch`, loops,
   background pollers or orphaned captures; kill any background job when a check is done.
3. Do not run the test suite while LinuxCNC is up.
4. Low speed, air cuts above or in front of the part first, feed override low on the
   first run of anything new.
5. No edits on the live checkout (`~/linuxcnc/configs/industry-cam`) except deploy or
   rollback. Fixes go on the PR's branch, then a new packet.
6. Record PASS, FAIL or SKIP for every item, with the exact error text copied raw. On a
   failure note the time, so the `/tmp/lcnc_gui.log` lines can be found.
7. Stop at the first FAIL that affects safety and report it; do not work around it."""


# --- GitHub access ---------------------------------------------------------------

class GitHub:
    def __init__(self, repo: str):
        self.repo = repo
        self.gh = shutil.which("gh")
        if self.gh and subprocess.run([self.gh, "auth", "status"], capture_output=True).returncode:
            self.gh = None

    def get(self, path: str):
        path = path.replace("{repo}", self.repo)
        if self.gh:
            out = subprocess.run([self.gh, "api", path], capture_output=True, text=True,
                                 encoding="utf-8")
            if out.returncode:
                raise RuntimeError(f"gh api {path}: {out.stderr.strip()}")
            return json.loads(out.stdout)
        req = urllib.request.Request(f"https://api.github.com/{path.lstrip('/')}",
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "gate-packet"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))


# --- Parsing (pure; covered by tests/unit/test_gate_packet.py) --------------------

def extract_checklist(body: str) -> list[str]:
    """The PR template's 'Machine checklist for the Gate' block, as item lines.

    Everything after the heading line up to the next heading of the same or a
    higher level (any heading, when the checklist line is not a heading itself). Bullets and
    numbered lines become items; other non-empty lines are kept as items too, so
    nothing the author wrote is dropped. HTML comments are removed."""
    if not body:
        return []
    body = re.sub(r"<!--.*?-->", "", body.replace("\r\n", "\n"), flags=re.S)
    m = CHECKLIST_HEADING.search(body)
    if not m:
        return []
    rest = body[m.end():]
    level = len(re.match(r"#*", m.group(0)).group(0)) or 6
    end = re.search(r"^#{1,%d}\s" % level, rest, re.M)
    block = rest[:end.start()] if end else rest
    items = []
    for line in block.split("\n"):
        s = line.strip()
        if not s:
            continue
        s = re.sub(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)", "", s)
        if s:
            items.append(s)
    return items


def signatures(body: str) -> list[tuple[str, str]]:
    """(agent, sha) for each Reviewed line in a comment body (see REVIEWED).

    A line inside a fenced code block or an HTML comment, or quoted with `>`, is
    someone showing or quoting a signature, not signing, so it does not count."""
    body = re.sub(r"<!--.*?-->", "", (body or "").replace("\r\n", "\n"), flags=re.S)
    out, fence = [], None
    for line in body.split("\n"):
        f = FENCE.match(line)
        if fence:
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) and not line[f.end():].strip():
                fence = None
            continue
        if f:
            fence = f.group(1)
            continue
        m = REVIEWED.fullmatch(line)
        if m:
            out.append((m.group(1).lower(), m.group(2).lower()))
    return out


def reviews_at(comments: list[dict], head_sha: str) -> tuple[list[str], list[str]]:
    """(agents that reviewed the head commit, agents whose review is older).

    `comments` are {"body", "association"} dicts; a comment whose author has no
    write access to the repository (author_association outside
    TRUSTED_ASSOCIATIONS) is ignored, so a passer-by cannot sign a review."""
    current, stale = [], []
    for c in comments:
        if (c.get("association") or "").upper() not in TRUSTED_ASSOCIATIONS:
            continue
        for agent, sha in signatures(c.get("body") or ""):
            if head_sha.lower().startswith(sha):
                if agent not in current:
                    current.append(agent)
            elif agent not in stale:
                stale.append(agent)
    return current, [a for a in stale if a not in current]


def review_links(comments: list[dict], head_sha: str) -> list[tuple[str, str]]:
    """(agent, comment url) for each trusted Reviewed line at the head commit."""
    out = []
    for c in comments:
        if (c.get("association") or "").upper() not in TRUSTED_ASSOCIATIONS:
            continue
        for agent, sha in signatures(c.get("body") or ""):
            if head_sha.lower().startswith(sha):
                out.append((agent, c.get("url") or ""))
    return out


def ci_conclusion(runs: list[dict]) -> str:
    """One verdict over every CI_CHECK run on the head commit.

    A PR has several runs of the same job on one SHA (the push run and the
    pull_request run, which tests the merge with the base); they can differ, so
    all of them must pass. Any failure wins over pending; pending over success."""
    mine = [r for r in runs if r.get("name") == CI_CHECK]
    if not mine:
        return "not run"
    bad = [r.get("conclusion") for r in mine
           if r.get("status") == "completed" and r.get("conclusion") != "success"]
    if bad:
        return bad[0] or "failure"
    if any(r.get("status") != "completed" for r in mine):
        return "pending"
    return "success"


BACKUPS = "~/linuxcnc/configs/backups"
# Machine-local files the live checkout may carry modified across a deploy.
LOCAL_MACHINE_FILES = r"tool\.tbl|industry-cam\.var"


def deploy_lines(ref: str, sha: str, today: str) -> list[str]:
    """One fail-closed subshell for the live checkout (kiro-review of 5f97d88).

    * The pre-deploy branch and commit are written to files first, so the
      rollback restores that exact commit even if `switch -C` later moves a
      branch of the same name (a re-gate on the same day).
    * A modified tracked file other than tool.tbl / industry-cam.var -> STOP.
    * Any failing step, or HEAD not at `sha`, exits the subshell non-zero and
      prints DEPLOY STOPPED; the operator's terminal stays open.
    """
    q = shlex.quote(ref)
    return [
        "cd ~/linuxcnc/configs/industry-cam",
        "( set -euo pipefail",
        f"  mkdir -p {BACKUPS}",
        f"  B={BACKUPS}/pre-gate-{today}",
        '  if [ -e "$B.sha" ]; then B="$B-$(date +%H%M%S)"; fi     # never overwrite an earlier record',
        '  git rev-parse --abbrev-ref HEAD > "$B.branch"',
        '  git rev-parse HEAD > "$B.sha"',
        '  cp tool.tbl "$B.tool.tbl"; cp industry-cam.var "$B.industry-cam.var"',
        f"  dirty=$(git status --porcelain --untracked-files=no | grep -vxE ' M ({LOCAL_MACHINE_FILES})' || true)",
        '  if [ -n "$dirty" ]; then echo "DIRTY TREE - STOP:"; echo "$dirty"; exit 1; fi',
        f"  git fetch origin {q}",
        f"  git switch -C {q} {sha}",
        f'  if [ "$(git rev-parse HEAD)" != {sha} ]; then echo "WRONG COMMIT - STOP"; exit 1; fi',
        f'  echo "OK: at {sha[:7]}. Rollback record: $B.branch / $B.sha"',
        # Not `( ... ) || echo`: bash ignores `set -e` inside a command on the left
        # of `||` (kiro-review of d9cf7d9), so the status is tested afterwards.
        ")",
        'if [ $? -ne 0 ]; then echo "DEPLOY STOPPED - do not start LinuxCNC; nothing below applies"; fi',
    ]


def rollback_lines(today: str) -> list[str]:
    """Restore the exact pre-deploy commit from the record deploy_lines wrote."""
    return [
        "cd ~/linuxcnc/configs/industry-cam",
        "( set -euo pipefail",
        f"  B={BACKUPS}/pre-gate-{today}     # or the -HHMMSS record the deploy printed",
        '  sha=$(cat "$B.sha"); br=$(cat "$B.branch")',
        '  if [ "$br" = HEAD ]; then git switch --detach "$sha"; else git switch -C "$br" "$sha"; fi',
        '  if [ "$(git rev-parse HEAD)" != "$sha" ]; then echo "ROLLBACK FAILED - STOP"; exit 1; fi',
        '  echo "ROLLED BACK to $br @ $sha"',
        ")",
        'if [ $? -ne 0 ]; then echo "ROLLBACK STOPPED - ask before doing anything else"; fi',
        "# Then restore tool.tbl / industry-cam.var from $B.tool.tbl / $B.industry-cam.var only if they changed.",
    ]


def author_agent(branch: str) -> str:
    head = branch.split("/", 1)[0].lower()
    return head if head in ("kiro", "codex", "claude") else "owner"


def readiness(pr: dict, bases=DEFAULT_BASES) -> list[str]:
    """Reasons a PR is not ready for the Gate; empty means ready."""
    why = []
    if not SAFE_REF.match(pr.get("head", "")) or ".." in pr.get("head", ""):
        why.append(f"branch name {pr.get('head')!r} is not safe to put in a deploy command")
    if pr.get("base") not in bases:
        why.append(f"base {pr.get('base')!r} is not an integration branch ({', '.join(bases)})")
    if pr["draft"]:
        why.append("draft")
    if "needs-gate" not in pr["labels"]:
        why.append("not labelled needs-gate")
    if pr.get("class") not in GATE_CLASSES:
        why.append(f"change class {pr.get('class')!r}: only motion-affecting or machine-control go to the Gate")
    if pr.get("machine_files") and pr.get("class") != "machine-control":
        why.append("changes machine files (" + ", ".join(pr["machine_files"]) +
                   f") but is labelled {pr.get('class')}; relabel machine-control")
    if pr["ci"] != "success":
        why.append(f"lathe-twin CI on the head commit: {pr['ci']}")
    # r2.2 (owner): Claude on the lathe PC (the Gate) may review its own work.
    others = [a for a in pr["reviewed"] if a != pr["author"] or a == "claude"]
    if not others:
        why.append("no review by another agent at the head commit")
    if not pr["checklist"]:
        why.append("no machine checklist in the PR body")
    return why


def report_block(prs: list[dict]) -> str:
    lines = ["Deploy: commit ____  started OK? Y/N  (error text if N)"]
    for pr in prs:
        ids = [f"{pr['number']}.{i}" for i in range(1, len(pr["checklist"]) + 1)]
        lines.append(f"PR #{pr['number']}: " + ("  ".join(f"{i} __" for i in ids) or "(no items)"))
    lines.append("Failures: item, what happened, exact message, time (for /tmp/lcnc_gui.log)")
    return "\n".join(lines)


# --- Gathering ---------------------------------------------------------------------

def gather(gh: GitHub, numbers: list[int], bases=DEFAULT_BASES) -> list[dict]:
    if not numbers:
        found = gh.get("repos/{repo}/issues?state=open&labels=needs-gate&per_page=100")
        numbers = sorted(i["number"] for i in found if "pull_request" in i)
    prs = []
    for n in numbers:
        p = gh.get(f"repos/{{repo}}/pulls/{n}")
        sha = p["head"]["sha"]
        files = [f["filename"] for f in gh.get(f"repos/{{repo}}/pulls/{n}/files?per_page=100")]
        comments = [{"body": c.get("body") or "", "association": c.get("author_association"), "url": c.get("html_url")}
                    for c in gh.get(f"repos/{{repo}}/issues/{n}/comments?per_page=100")]
        comments += [{"body": r.get("body") or "", "association": r.get("author_association"), "url": r.get("html_url")}
                     for r in gh.get(f"repos/{{repo}}/pulls/{n}/reviews?per_page=100")]
        runs = gh.get(f"repos/{{repo}}/commits/{sha}/check-runs?per_page=100").get("check_runs", [])
        ci = ci_conclusion(runs)
        reviewed, stale = reviews_at(comments, sha)
        links = review_links(comments, sha)
        labels = [lab["name"] for lab in p["labels"]]
        prs.append({
            "number": n, "title": p["title"], "url": p["html_url"], "draft": p["draft"],
            "head": p["head"]["ref"], "sha": sha, "base": p["base"]["ref"],
            "labels": labels, "author": author_agent(p["head"]["ref"]),
            "class": next((c for c in ("machine-control", "motion-affecting", "software-only")
                           if c in labels), "unclassified"),
            "machine_files": [f for f in files if MACHINE_FILES.match(f)],
            "ci": ci, "reviewed": reviewed, "stale_reviews": stale, "review_links": links,
            "checklist": extract_checklist(p.get("body") or ""),
        })
    for pr in prs:
        pr["not_ready"] = readiness(pr, bases)
    return prs


# --- Local gate branch -------------------------------------------------------------

def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check)


def build_branch(prs: list[dict], base: str, name: str, push: bool) -> tuple[str | None, list[str]]:
    """Merge every PR head into origin/<base> on a new local branch. Returns (sha, notes)."""
    notes = []
    if git("status", "--porcelain").stdout.strip():
        return None, ["working tree is not clean; gate branch not built"]
    start = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    git("fetch", "-q", "origin", base, *[p["head"] for p in prs])
    if git("rev-parse", "--verify", "-q", name, check=False).returncode == 0:
        return None, [f"local branch {name} already exists; delete it or pass a PR list"]
    git("switch", "-q", "-c", name, f"origin/{base}")
    conflicts = []
    try:
        for p in prs:
            r = git("merge", "--no-ff", "-q", "-m", f"gate: merge PR #{p['number']} ({p['head']} {p['sha'][:7]})",
                    p["sha"], check=False)
            if r.returncode:
                git("merge", "--abort", check=False)
                conflicts.append(p["number"])
                break                       # a partial branch is never deployable
        sha = None if conflicts else git("rev-parse", "HEAD").stdout.strip()
        if sha and push:
            r = git("push", "-q", "origin", f"{name}:{name}", check=False)
            if r.returncode:
                notes.append(f"push of {name} was refused ({r.stderr.strip() or 'no message'}); "
                             f"the remote branch probably exists from an earlier build. The local "
                             f"branch is kept; rebuild under a new name (e.g. {name}-2). Nothing to deploy.")
                sha = None
            else:
                notes.append(f"pushed {name}")
    finally:
        git("switch", "-q", start, check=False)
    if conflicts:
        git("branch", "-D", name, check=False)
        notes.append(f"PR #{conflicts[0]} does not merge cleanly with the PRs before it; no gate branch "
                     "was built. Resolve the conflict on a PR branch (or pass a smaller --pr list) and rerun.")
    return sha, notes


# --- Rendering ---------------------------------------------------------------------

def render(prs: list[dict], base: str, branch: str | None, branch_sha: str | None,
           notes: list[str], today: str, build_failed: bool = False) -> str:
    ready = [p for p in prs if not p["not_ready"]]
    out = [f"# Gate packet {today}", "",
           f"Integration branch: `{base}`. PRs: {len(prs)} considered, {len(ready)} ready.", ""]
    out += ["## PRs", "", "| PR | Class | Author | Reviewed at head | CI | Machine files | Ready |",
            "|---|---|---|---|---|---|---|"]
    for p in prs:
        status = "yes" if not p["not_ready"] else "no: " + "; ".join(p["not_ready"])
        out.append(f"| [#{p['number']}]({p['url']}) {p['title']} | {p['class']} | {p['author']} | "
                   f"{', '.join(f'[{a}]({u})' for a, u in p.get('review_links', [])) or ', '.join(p['reviewed']) or '-'} | {p['ci']} | "
                   f"{', '.join(f'`{f}`' for f in p['machine_files']) or '-'} | {status} |")
    flagged = [p for p in prs if p["machine_files"] and p["class"] != "machine-control"]
    for p in flagged:
        out.append(f"\n> PR #{p['number']} changes machine files but is labelled {p['class']}.")
    out += ["", "> Review identity is self-declared: every agent posts through the owner's GitHub "
            "account, so the tool can only check that a reviewer with write access signed the head "
            "commit with a name other than the author's. Open each review link before deploying.",
            "", "## Rules at the machine", "", STANDING_RULES, ""]

    out += ["## Deploy (the Gate, with the owner present), with LinuxCNC closed", ""]
    if build_failed:
        out += ["**STOP: the combined gate branch was not built** (see Notes below). "
                "Do not deploy any PR from this packet; fix the build and make a new packet.", ""]
    elif (branch and branch_sha) or len(ready) == 1:
        ref, sha = (branch, branch_sha) if branch and branch_sha else (ready[0]["head"], ready[0]["sha"])
        if branch and branch_sha:
            out += [f"`{branch}` must be on GitHub (built with `--push`).", ""]
        out += ["Paste the whole block. It records the rollback point, backs up the machine files, "
                "refuses a dirty tree, and stops unless the checkout ends at exactly the commit below.", "",
                "```bash", *deploy_lines(ref, sha, today), "```", ""]
    else:
        out += ["Several PRs: build the combined branch first "
                "(`python3 scripts/gate_packet.py --build-branch --push`), then make a new packet.", ""]
    out += ["**Rollback**, with LinuxCNC closed:", "", "```bash", *rollback_lines(today), "```", ""]
    if notes:
        out += ["Notes:", *[f"- {n}" for n in notes], ""]

    out += ["## Checklist", ""]
    for p in ready or prs:
        out.append(f"### PR #{p['number']}: {p['title']}")
        if not p["checklist"]:
            out.append("- (no machine checklist in the PR body)")
        for i, item in enumerate(p["checklist"], 1):
            out.append(f"- **{p['number']}.{i}** {item}")
        out.append("")
    out += ["## Report back", "", "Copy this block onto each PR (or into `claude.md` on agent-sync), "
            "then label the PR `gate-pass` or `gate-fail`.", "", "```",
            report_block(ready or prs), "```", ""]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pr", type=int, action="append", default=[], help="PR number (repeatable)")
    ap.add_argument("--base", default="claude/debug-campaign", help="integration branch")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--out", help="write the packet here (default: stdout)")
    ap.add_argument("--json", action="store_true", help="print the gathered data as JSON")
    ap.add_argument("--build-branch", action="store_true", help="build gate/<date> locally from ready PRs")
    ap.add_argument("--push", action="store_true", help="push the gate branch (with --build-branch)")
    a = ap.parse_args(argv)

    today = dt.date.today().isoformat()
    prs = gather(GitHub(a.repo), a.pr, tuple(dict.fromkeys((a.base, *DEFAULT_BASES))))
    if a.json:
        print(json.dumps(prs, indent=2))
        return 0
    branch = branch_sha = None
    notes: list[str] = []
    ready = [p for p in prs if not p["not_ready"]]
    if a.build_branch:
        if len(ready) < 1:
            notes.append("no ready PRs; gate branch not built")
        else:
            branch = f"gate/{today}"
            branch_sha, notes = build_branch(ready, a.base, branch, a.push)
    text = render(prs, a.base, branch, branch_sha, notes, today,
                  build_failed=bool(a.build_branch and not branch_sha))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"gate packet: {len(ready)}/{len(prs)} ready -> {a.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
