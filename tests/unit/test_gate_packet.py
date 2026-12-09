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


def test_reviews_count_only_at_the_head_commit():
    head = "abc1234def5678"
    current, stale = gp.reviews_at(["Reviewed: codex @ abc1234", "Reviewed: claude @ 9999999",
                                    "looks fine", "reviewed: KIRO @ abc1234def"], head)
    assert current == ["codex", "kiro"]
    assert stale == ["claude"]


def _pr(**kw):
    pr = {"draft": False, "labels": ["needs-gate", "motion-affecting"], "ci": "success",
          "reviewed": ["codex"], "author": "kiro", "checklist": ["air cut"], "number": 7}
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
])
def test_machine_files(path, machine):
    assert bool(gp.MACHINE_FILES.match(path)) is machine


@pytest.mark.parametrize("branch,agent", [("kiro/x", "kiro"), ("codex/y", "codex"),
                                          ("claude/debug-campaign", "claude"), ("feat/z", "owner")])
def test_author_from_branch(branch, agent):
    assert gp.author_agent(branch) == agent
