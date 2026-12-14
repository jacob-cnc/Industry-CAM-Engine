"""scripts/gate_packet.py: the parts that decide what the Gate is handed.

Pure functions only; nothing here calls GitHub or git.
"""
import importlib.util
import os

import pytest

_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "gate_packet.py")
_spec = importlib.util.spec_from_file_location("gate_packet", _PATH)
gp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gp)

BODY = """## Summary

Faster red button.

## Team Protocol (r2)

- Issue: #12

Machine checklist for the Gate (steps, expected result, abort condition):

1. Start LinuxCNC; the GUI opens.
- [ ] Press red during an MDI move: it pauses.
* Green resumes.
<!-- template hint the author left in -->
Abort if the axis keeps moving.

## Safety Impact

Pause path only.
"""


def test_checklist_is_the_block_under_the_heading():
    items = gp.extract_checklist(BODY)
    assert items == ["Start LinuxCNC; the GUI opens.",
                     "Press red during an MDI move: it pauses.",
                     "Green resumes.",
                     "Abort if the axis keeps moving."]


@pytest.mark.parametrize("body", ["", "## Summary\n\nno checklist here\n",
                                  "Machine checklist for the Gate (steps):\n\n## Safety Impact\n"])
def test_no_checklist_gives_no_items(body):
    assert gp.extract_checklist(body) == []


def test_checklist_runs_to_the_end_without_a_next_heading():
    assert gp.extract_checklist("Machine checklist for the Gate\r\n- one\r\n- two\r\n") == ["one", "two"]


def _c(body, association="OWNER"):
    return {"body": body, "association": association}


def test_reviews_count_only_at_the_head_commit():
    head = "abc1234def5678"
    current, stale = gp.reviews_at([_c("Reviewed: codex @ abc1234"), _c("Reviewed: claude @ 9999999"),
                                    _c("looks fine"), _c("reviewed: KIRO @ abc1234def")], head)
    assert current == ["codex", "kiro"]
    assert stale == ["claude"]


def test_independent_kiro_reviewer_signature_is_read_whole():
    current, _ = gp.reviews_at([_c("no blockers\n\nReviewed: kiro-review @ abc1234")], "abc1234ff")
    assert current == ["kiro-review"]


HEAD = "bfb6b23bded31e7565bf91ee71b47547c3e62c55"


@pytest.mark.parametrize("line", [
    # Every form read live on the signed PRs, 2026-12-14 (#30 ... #48).
    f"Reviewed: kiro-review @ {HEAD}",                    # #30, #32, #33, #39, #40, #44, #46 (canonical)
    f"Reviewed: kiro-review @ {HEAD} (gpt-5.6-sol)",      # #41
    "Reviewed: kiro-review (gpt-5.6-sol) @ bfb6b23",      # #42 (short SHA)
    f"Reviewed: kiro-review, gpt-5.6-sol @ {HEAD}",       # #43
    f"Reviewed: kiro-review (gpt-5.6-sol) @ {HEAD}",      # #47, #48
])
def test_every_signature_form_in_use_is_read(line):
    body = f"[NOTE] fine.\n\n{line}\nModel: gpt-5.6-sol\n"
    assert gp.signatures(body) == [("kiro-review", HEAD[:len(line.split("@")[1].split()[0])])]
    current, stale = gp.reviews_at([_c(body)], HEAD)
    assert current == ["kiro-review"] and stale == []
    assert gp.review_links([dict(_c(body), url="u")], HEAD) == [("kiro-review", "u")]


@pytest.mark.parametrize("body,stale", [
    (f"Reviewed: kiro-review (gpt-5.6-sol) @ {'0' * 40}", ["kiro-review"]),   # another commit
    ("Reviewed: kiro-review, gpt-5.6-sol @ bfb6b24", ["kiro-review"]),        # short, not a prefix
    ("Reviewed: kiro-review @ bfb6b2", []),                                   # prefix under 7 digits
    (f"Reviewed: kiro-review @ {HEAD}0", []),                                 # 41 digits
    (f"```\nReviewed: kiro-review @ {HEAD}\n```", []),                        # shown in a code block
    (f"~~~~text\nReviewed: kiro-review @ {HEAD}\n~~~\n~~~~", []),             # a shorter fence does not close it
    (f"> Reviewed: kiro-review (gpt-5.6-sol) @ {HEAD}", []),                  # quoted
    (f"- Reviewed: kiro-review @ {HEAD}", []),                                # list item
    (f"    Reviewed: kiro-review @ {HEAD}", []),                              # indented code
    (f"<!--\nReviewed: kiro-review @ {HEAD}\n-->", []),                       # HTML comment
    (f"The line `Reviewed: kiro-review @ {HEAD}` is what you post.", []),     # mentioned in prose
    (f"Reviewed: kiro-review @ {HEAD} looks fine", []),                       # trailing text
])
def test_a_line_that_is_not_a_signature_at_the_head_does_not_count(body, stale):
    current, old = gp.reviews_at([_c(body)], HEAD)
    assert current == [] and old == stale
    assert gp.review_links([dict(_c(body), url="u")], HEAD) == []


SIG = f"Reviewed: kiro-review @ {HEAD}"
# Each renders the signature as code, hidden, quoted, nested, or not as a paragraph of
# its own (checked against GitHub's Markdown API, gfm mode, 2026-12-14).
HIDDEN_OR_NESTED = {
    "list item fence (re-review of 2d96706)": f"- ```text\n  {SIG}\n  ```",
    "unclosed HTML comment (re-review of 2d96706)": f"<!--\n{SIG}\n",
    "ordered list fence": f"1. ```\n   {SIG}\n   ```",
    "nested list fence": f"- a\n\n  - ~~~ text\n    {SIG}\n    ~~~",
    "list fence across a blank line": f"- ```\n\n  {SIG}\n  ```",
    "quote fence": f"> ```\n> {SIG}\n> ```",
    "list in a quote fence": f"> - ```\n>   {SIG}",
    "fence closed only by a longer run": f"````\n```\n\n{SIG}\n````",
    "fence after an empty list item": f"-\n\n  ```\n\n{SIG}",
    "lazy line in a list item": f"- looks fine\n{SIG}",
    "lazy line in a quote": f"> looks fine\n{SIG}",
    "indented in a list item": f"- note\n\n  {SIG}",
    "comment opened in a list item": f"- <!--\n{SIG}\n",
    "details block": f"<details>\n\n{SIG}\n\n</details>",
    "pre block": f"<pre>\n\n{SIG}\n\n</pre>",
    "div block": f"<div>\n{SIG}\n</div>",
    "setext heading": f"{SIG}\n---",
    "table header": f"{SIG}\n|-|",
    "continues a paragraph": f"Looks good.\n{SIG}",
}


@pytest.mark.parametrize("body", HIDDEN_OR_NESTED.values(), ids=HIDDEN_OR_NESTED.keys())
def test_a_signature_github_does_not_show_as_a_top_level_paragraph_does_not_count(body):
    assert gp.signatures(body) == []
    assert gp.reviews_at([_c(body)], HEAD) == ([], [])
    assert gp.review_links([dict(_c(body), url="u")], HEAD) == []


@pytest.mark.parametrize("body", [
    f"```\nReviewed: codex @ {HEAD}\n```\n\n{SIG}\n",
    f"- a list\n- of notes\n\n{SIG}\n",
    f"> quoted\n\n{SIG}\n",
    f"## Verdict\n{SIG}\nModel: gpt-5.6-sol\n",
    # The commit-author line on #39, #40, #43, #44 and #46: '<' inside a same-line code span.
    f"- Commits are authored `jacob-cnc <jacob-cnc@users.noreply.github.com>`.\n\n{SIG}\r\n",
    f"```\n\nx `<details>` y\n```\n\n{SIG}\n",              # same-line span inside a fence
    f"`` a`<b ``, `<c>`\n\n{SIG}\n",                       # several spans, double-backtick run
    f"`a x\n\nb`\n\n{SIG}\n",                              # unclosed run, no '<': still counts
    f"{SIG}\n\n<details>\n",                               # '<' only below the signature
])
def test_a_signature_after_closed_blocks_counts(body):
    assert gp.reviews_at([_c(body)], HEAD) == (["kiro-review"], [])


# '<' above the signature outside a same-line code span blocks it (re-review of 807262e).
LT_ABOVE = {
    "multiline details tag (re-review of 807262e)": f"<details\nopen>\n\n{SIG}",
    "multiline div tag (re-review of 807262e)": f"<div\nclass=x>\n\n{SIG}",
    "tag name then newline then '>'": f"<details open\n>\n\n{SIG}",
    "indented attribute line": f"<details\n open>\n\n{SIG}",
    "closed details block": f"<details>\n\nlog\n\n</details>\n\n{SIG}",
    "closed HTML comment": f"<!-- note -->\n\n{SIG}",
    "'<' outside a span": f"Use a < b here.\n\n{SIG}",
    "escaped '<' still counts as '<'": f"\\<details>\n\n{SIG}",
    "autolink": f"<https://example.com>\n\n{SIG}",
    "span that does not close on its line": f"`jacob-cnc <jacob\n-cnc>`\n\n{SIG}",
    "mismatched backtick-run lengths": f"``jacob-cnc <jacob-cnc@x>`\n\n{SIG}",
    "span '<details' then a real multiline tag": f"`<details`\n<details\nopen>\n\n{SIG}",
    "dangling run then '<' in a later span": f"a ``\n`<details open>` ``\n\n{SIG}",
    "escaped backtick does not open a span": f"\\`<details open>`\n\n{SIG}",
    "'<' in a fence outside a span": f"```\n<details\nopen>\n```\n\n{SIG}",
    # The fence's own ``` is an unclosed run, so a span on the next line is not trusted.
    "span on the line after a fence opener": f"```\nx `<details>` y\n```\n\n{SIG}",
}


@pytest.mark.parametrize("body", LT_ABOVE.values(), ids=LT_ABOVE.keys())
def test_a_lt_above_the_signature_outside_a_same_line_code_span_blocks_it(body):
    assert gp.signatures(body) == []
    assert gp.reviews_at([_c(body)], HEAD) == ([], [])
    assert gp.review_links([dict(_c(body), url="u")], HEAD) == []


def test_only_signatures_above_the_first_unsafe_lt_count():
    body = f"{SIG}\n\n<details\nopen>\n\nReviewed: codex @ {HEAD}\n"
    assert gp.signatures(body) == [("kiro-review", HEAD)]


def test_a_comment_left_open_anywhere_stops_counting():
    """GitHub shows this one (an unclosed inline `<!--` is literal text), but the
    scanner does not model when a browser would hide the rest, so it fails closed."""
    assert gp.signatures(f"text <!--\n\n{SIG}") == []


def test_a_tab_in_the_body_stops_counting_from_there():
    """Tab stops are not modelled, so the scanner fails closed after the first tab."""
    assert gp.signatures(f"{SIG}\n\nx\ty\n\n{SIG}\n") == [("kiro-review", HEAD)]


@pytest.mark.parametrize("line", [f"Reviewed: kiro (gpt-5.6-sol) @ {HEAD}",
                                  f"Reviewed: kiro, gpt-5.6-sol @ {HEAD}",
                                  f"Reviewed: kiro @ {HEAD}"])
def test_a_builder_signing_its_own_pr_does_not_make_it_ready(line):
    """A model tag does not turn the Kiro builder into kiro-review (r2.1)."""
    current, _ = gp.reviews_at([_c(line)], HEAD)
    assert current == ["kiro"]
    why = gp.readiness(_pr(author="kiro", reviewed=current))
    assert len(why) == 1 and "another agent" in why[0]


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None])
def test_reviews_from_people_without_write_access_do_not_count(association):
    current, stale = gp.reviews_at([_c("Reviewed: codex @ abc1234", association)], "abc1234")
    assert current == [] and stale == []


def _pr(**kw):
    pr = {"draft": False, "labels": ["needs-gate", "motion-affecting"], "ci": "success",
          "reviewed": ["codex"], "author": "kiro", "checklist": ["air cut"], "number": 7,
          "head": "kiro/f1-drilling", "base": "kiro/lathe-twin", "class": "motion-affecting",
          "machine_files": []}
    pr.update(kw)
    return pr


def test_a_complete_pr_is_ready():
    assert gp.readiness(_pr()) == []


@pytest.mark.parametrize("change,reason", [
    ({"draft": True}, "draft"),
    ({"labels": ["motion-affecting"]}, "needs-gate"),
    ({"ci": "failure"}, "CI"),
    ({"reviewed": ["kiro"]}, "another agent"),      # the author's own review does not count
    ({"reviewed": []}, "another agent"),
    ({"checklist": []}, "checklist"),
    ({"base": "feat/somewhere"}, "integration branch"),
    ({"class": "software-only"}, "change class"),
    ({"class": "unclassified"}, "change class"),
    ({"head": "safe;echo-PWNED"}, "not safe"),
    ({"head": "kiro/$(touch x)"}, "not safe"),
    ({"head": "kiro/../main"}, "not safe"),
])
def test_each_missing_step_blocks_the_gate(change, reason):
    why = gp.readiness(_pr(**change))
    assert len(why) == 1 and reason in why[0]


def test_report_block_numbers_every_checklist_item():
    prs = [_pr(number=7, checklist=["a", "b", "c"]), _pr(number=9, checklist=["x"])]
    block = gp.report_block(prs)
    for p in prs:
        for i in range(1, len(p["checklist"]) + 1):
            assert f"{p['number']}.{i} __" in block


@pytest.mark.parametrize("path,machine", [
    ("industry-cam.hal", True), ("industry-cam.ini", True), ("postgui.hal", True),
    ("hal/live_backend.py", True), ("tool.tbl", True),
    ("planners/finish_planner.py", False), ("docs/industry-cam.hal.md", False),
    # review #12 (Claude): offsets, RT component, jog/compound routing, launchers
    ("industry-cam.var", True), ("rtcomp/xvernier.comp", True), ("hal/compound_router.py", True),
    ("hal/compound_logic.py", True), ("x-vernier-close.hal", True), ("display_gui.sh", True),
    ("set-cpu-performance.sh", True), ("hal/mock_backend.py", False),
    ("archive/industry-cam-commissioning.hal", False), ("scripts/xvernier/fit.sh", False),
])
def test_machine_files(path, machine):
    assert bool(gp.MACHINE_FILES.match(path)) is machine


@pytest.mark.parametrize("branch,agent", [("kiro/x", "kiro"), ("codex/y", "codex"),
                                          ("claude/debug-campaign", "claude"), ("feat/z", "owner")])
def test_author_from_branch(branch, agent):
    assert gp.author_agent(branch) == agent


def test_kiro_review_counts_for_a_kiro_pr():
    assert gp.readiness(_pr(author="kiro", reviewed=["kiro-review"])) == []


def test_machine_files_under_a_lighter_label_block_the_gate():
    why = gp.readiness(_pr(class_="x", machine_files=["industry-cam.hal"]))
    assert any("relabel machine-control" in w for w in why)
    assert gp.readiness(_pr(**{"class": "machine-control", "machine_files": ["industry-cam.hal"]})) == []


def test_software_only_pr_touching_hal_is_not_ready():
    why = gp.readiness(_pr(**{"class": "software-only", "machine_files": ["industry-cam.hal"]}))
    assert any("change class" in w for w in why) and any("relabel" in w for w in why)


def test_rendered_deploy_command_quotes_the_branch():
    pr = _pr(head="kiro/f1-drilling", sha="a" * 40, title="t", url="u", reviewed=["codex"],
             stale_reviews=[], not_ready=[])
    text = gp.render([pr], "claude/debug-campaign", None, None, [], "2026-12-09")
    assert f"git switch -C kiro/f1-drilling {'a' * 40}" in text
    weird = dict(pr, head="kiro/odd name")
    assert "git switch -C 'kiro/odd name'" in gp.render([weird], "claude/debug-campaign", None, None, [], "2026-12-09")


# --- build_branch against a throwaway local origin ------------------------------

import subprocess


def _run(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    _run(tmp_path, "init", "-q", "--bare", str(origin))
    work = tmp_path / "work"
    _run(tmp_path, "clone", "-q", str(origin), str(work))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _run(work, "config", k, v)
    _run(work, "switch", "-q", "-c", "base")
    (work / "f.txt").write_text("base\n")
    _run(work, "add", "f.txt")
    _run(work, "commit", "-q", "-m", "base")
    _run(work, "push", "-q", "origin", "base")
    heads = {}
    for name, fname, text in (("kiro/a", "a.txt", "a\n"), ("kiro/b", "b.txt", "b\n"),
                              ("kiro/c", "a.txt", "conflicts with a\n")):
        _run(work, "switch", "-q", "-c", name, "base")
        (work / fname).write_text(text)
        _run(work, "add", fname)
        _run(work, "commit", "-q", "-m", name)
        _run(work, "push", "-q", "origin", name)
        heads[name] = _run(work, "rev-parse", "HEAD")
    _run(work, "switch", "-q", "base")
    monkeypatch.chdir(work)
    return work, heads


def _p(n, head, heads):
    return {"number": n, "head": head, "sha": heads[head]}


def test_clean_prs_give_one_deployable_branch(repo):
    work, heads = repo
    sha, notes = gp.build_branch([_p(1, "kiro/a", heads), _p(2, "kiro/b", heads)], "base", "gate/t", False)
    assert sha and notes == []
    for h in ("kiro/a", "kiro/b"):
        assert _run(work, "merge-base", "--is-ancestor", heads[h], sha) == ""
    assert _run(work, "rev-parse", "--abbrev-ref", "HEAD") == "base"


def test_a_conflict_builds_no_branch_at_all(repo):
    work, heads = repo
    sha, notes = gp.build_branch([_p(1, "kiro/a", heads), _p(3, "kiro/c", heads)], "base", "gate/t", False)
    assert sha is None
    assert any("PR #3" in n and "no gate branch" in n for n in notes)
    assert subprocess.run(["git", "rev-parse", "--verify", "-q", "gate/t"], cwd=work).returncode != 0
    assert _run(work, "rev-parse", "--abbrev-ref", "HEAD") == "base"
    assert _run(work, "status", "--porcelain") == ""


def _rendered_pr(**kw):
    return _pr(sha="b" * 40, title="t", url="u", stale_reviews=[], not_ready=[], **kw)


def test_a_failed_gate_build_renders_no_deploy_command():
    """re-review #12: a single ready PR must not fall back to `git switch <PR branch>`
    when the requested combined build failed."""
    text = gp.render([_rendered_pr()], "claude/debug-campaign", "gate/2026-12-09", None,
                     ["PR #7 does not merge cleanly"], "2026-12-09", build_failed=True)
    assert "git switch" not in text.split("**Rollback**")[0]
    assert "STOP" in text


def test_review_links_point_at_the_signing_comment():
    links = gp.review_links([{"body": "Reviewed: kiro-review @ abc1234", "association": "OWNER",
                              "url": "https://example/c/1"},
                             {"body": "Reviewed: codex @ abc1234", "association": "NONE",
                              "url": "https://example/c/2"}], "abc1234ff")
    assert links == [("kiro-review", "https://example/c/1")]


@pytest.mark.parametrize("heading", ["## Machine checklist for the Gate (steps, expected result, abort condition):",
                                     "### Machine checklist for the Gate",
                                     "**Machine checklist for the Gate**"])
def test_checklist_written_as_a_heading_is_found(heading):
    body = f"## Summary\n\nx\n\n{heading}\n\n1. Air cut.\n2. Soft metal.\n\n## Safety Impact\n\nnone\n"
    assert gp.extract_checklist(body) == ["Air cut.", "Soft metal."]


# --- review #12 (Claude, the Gate) ------------------------------------------------

def _run_(conclusion, status="completed", name="suite"):
    return {"name": name, "status": status, "conclusion": conclusion}


@pytest.mark.parametrize("runs,verdict", [
    ([], "not run"),
    ([_run_("success", name="lint")], "not run"),
    ([_run_("success")], "success"),
    ([_run_("success"), _run_("success")], "success"),
    ([_run_("success"), _run_("failure")], "failure"),      # push run green, merge run red
    ([_run_("failure"), _run_("success")], "failure"),
    ([_run_("success"), _run_(None, status="in_progress")], "pending"),
    ([_run_("failure"), _run_(None, status="queued")], "failure"),
    ([_run_("cancelled")], "cancelled"),
])
def test_every_ci_run_on_the_head_must_pass(runs, verdict):
    assert gp.ci_conclusion(runs) == verdict


def test_level3_checklist_stops_at_the_next_level3_heading():
    body = ("## Summary\nx\n### Machine checklist for the Gate\n- air cut A\n"
            "### Rollback\n- revert 2 commits\n## Other\n")
    assert gp.extract_checklist(body) == ["air cut A"]


def test_plain_checklist_line_stops_at_any_heading():
    body = "Machine checklist for the Gate:\n1. Air cut.\n### Rollback\n- revert\n"
    assert gp.extract_checklist(body) == ["Air cut."]


def test_deploy_resets_a_stale_local_branch_and_checks_the_commit():
    sha = "c" * 40
    text = gp.render([_rendered_pr()], "claude/debug-campaign", "gate/2026-12-09", sha, [], "2026-12-09")
    deploy = text.split("**Rollback**")[0]
    assert f"git switch -C gate/2026-12-09 {sha}" in deploy
    assert f'if [ "$(git rev-parse HEAD)" != {sha} ]' in deploy and "WRONG COMMIT - STOP" in deploy
    assert "set -euo pipefail" in deploy and "DEPLOY STOPPED" in deploy
    assert "Deploy (the Gate, with the owner present)" in text


# --- The deploy and rollback blocks, run for real in bash (kiro-review of 5f97d88) ----

import shutil as _shutil

_BASH = _shutil.which("bash") or next(
    (p for p in (r"C:\Program Files\Git\bin\bash.exe",
                 os.path.expandvars(r"%LOCALAPPDATA%\Programs\Git\bin\bash.exe")) if os.path.exists(p)), None)


@pytest.fixture
def live(tmp_path):
    """A fake lathe: $HOME/linuxcnc/configs/industry-cam cloned from a local origin."""
    if not _BASH:
        pytest.skip("bash not available")
    home = tmp_path / "home"
    origin = tmp_path / "origin.git"
    _run(tmp_path, "init", "-q", "--bare", str(origin))
    seed = tmp_path / "seed"
    _run(tmp_path, "clone", "-q", str(origin), str(seed))
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        _run(seed, "config", k, v)
    _run(seed, "switch", "-q", "-c", "work")
    for name, text in (("tool.tbl", "T1 P1\n"), ("industry-cam.var", "5221 0\n"), ("app.py", "v1\n")):
        (seed / name).write_text(text)
    _run(seed, "add", ".")
    _run(seed, "commit", "-q", "-m", "base")
    _run(seed, "push", "-q", "origin", "work")
    base = _run(seed, "rev-parse", "HEAD")
    _run(seed, "switch", "-q", "-c", "gate/t")
    (seed / "app.py").write_text("v2\n")
    _run(seed, "commit", "-q", "-am", "gate")
    _run(seed, "push", "-q", "origin", "gate/t")
    gate = _run(seed, "rev-parse", "HEAD")
    livedir = home / "linuxcnc" / "configs" / "industry-cam"
    livedir.parent.mkdir(parents=True)
    _run(tmp_path, "clone", "-q", "-b", "work", str(origin), str(livedir))
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        _run(livedir, "config", k, v)
    return home, livedir, base, gate


def _bash(home, lines):
    env = dict(os.environ, HOME=str(home))
    r = subprocess.run([_BASH, "-c", "\n".join(lines)], capture_output=True, text=True, env=env)
    return r.stdout + r.stderr


def test_deploy_then_rollback_restores_the_exact_commit(live):
    home, livedir, base, gate = live
    (livedir / "tool.tbl").write_text("T1 P1 Z-1.2\n")          # machine-local edit carries over
    out = _bash(home, gp.deploy_lines("gate/t", gate, "2026-12-09"))
    assert f"OK: at {gate[:7]}" in out, out
    assert _run(livedir, "rev-parse", "HEAD") == gate
    assert (livedir / "tool.tbl").read_text() == "T1 P1 Z-1.2\n"
    out = _bash(home, gp.rollback_lines("2026-12-09"))
    assert "ROLLED BACK" in out, out
    assert _run(livedir, "rev-parse", "HEAD") == base
    assert _run(livedir, "rev-parse", "--abbrev-ref", "HEAD") == "work"


def test_a_dirty_tree_stops_the_deploy(live):
    home, livedir, base, gate = live
    (livedir / "app.py").write_text("hand edit\n")
    out = _bash(home, gp.deploy_lines("gate/t", gate, "2026-12-09"))
    assert "DIRTY TREE - STOP" in out and "DEPLOY STOPPED" in out, out
    assert _run(livedir, "rev-parse", "HEAD") == base


def test_a_failing_middle_step_stops_the_deploy(live):
    """kiro-review of d9cf7d9: `( set -e; ... ) || echo` ignores set -e. A failed
    backup copy (industry-cam.var missing) must stop before the switch."""
    home, livedir, base, gate = live
    _run(livedir, "rm", "-q", "industry-cam.var")
    _run(livedir, "commit", "-q", "-m", "drop var")
    moved = _run(livedir, "rev-parse", "HEAD")
    out = _bash(home, gp.deploy_lines("gate/t", gate, "2026-12-09"))
    assert "DEPLOY STOPPED" in out and "OK: at" not in out, out
    assert _run(livedir, "rev-parse", "HEAD") == moved


def test_a_wrong_commit_stops_the_deploy(live):
    home, livedir, base, gate = live
    out = _bash(home, gp.deploy_lines("gate/t", "f" * 40, "2026-12-09"))
    assert "DEPLOY STOPPED" in out and "OK: at" not in out, out
    assert _run(livedir, "rev-parse", "HEAD") == base


def test_a_same_day_regate_still_rolls_back_to_the_first_record(live):
    home, livedir, base, gate = live
    _bash(home, gp.deploy_lines("gate/t", gate, "2026-12-09"))
    out = _bash(home, gp.deploy_lines("gate/t", gate, "2026-12-09"))      # re-gate: new record, -HHMMSS
    assert f"OK: at {gate[:7]}" in out, out
    out = _bash(home, gp.rollback_lines("2026-12-09"))
    assert "ROLLED BACK" in out and _run(livedir, "rev-parse", "HEAD") == base, out


def test_a_refused_push_gives_no_deployable_sha(repo):
    work, heads = repo
    sha, _ = gp.build_branch([_p(1, "kiro/a", heads)], "base", "gate/t", True)
    assert sha                                            # first build pushed
    _run(work, "branch", "-D", "gate/t")
    sha2, notes = gp.build_branch([_p(2, "kiro/b", heads)], "base", "gate/t", True)
    assert sha2 is None                                   # remote differs: no traceback, no deploy
    assert any("refused" in n and "gate/t-2" in n for n in notes)
    assert _run(work, "rev-parse", "--abbrev-ref", "HEAD") == "base"


def test_the_gate_may_sign_its_own_pr():
    """Protocol r2.2 (owner): Claude on the lathe PC may review its own work."""
    assert gp.readiness(_pr(author="claude", head="claude/x", reviewed=["claude"])) == []
    why = gp.readiness(_pr(author="codex", head="codex/x", reviewed=["codex"]))
    assert any("another agent" in w for w in why)
