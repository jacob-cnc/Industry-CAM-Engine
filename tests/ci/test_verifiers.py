"""The required CI checks in ci/verify/ must FAIL on each condition they exist for.

These are synthetic fixtures, no environment needed: each test builds the broken
input (a drifted lock, an unexpected skip, a truncated report, a new architecture
finding, a changed G-code line, a missing fixture...) and asserts the checker
reports it. A checker that passes everything would pass a green workflow that
verified nothing, which is the failure this file guards against.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
VERIFY = REPO / "ci" / "verify"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ci_verify_{name}", VERIFY / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


env = _load("check_env")
junit = _load("check_junit")
arch = _load("check_architecture")
regr = _load("check_regression")


# ---------------------------------------------------------------- lock drift ---

def test_pins_normalise_names():
    assert env.parse_pins("ocp_gordon==0.2.2\nPygments==2.21.0 # c\n\n") == {
        "ocp-gordon": "0.2.2", "pygments": "2.21.0"}


@pytest.mark.parametrize("bad", ["numpy>=2", "numpy", "a==1\nA==2", "git+https://x/y"])
def test_a_lock_that_is_not_exact_pins_is_rejected(bad):
    with pytest.raises(ValueError):
        env.parse_pins(bad)


def test_lock_drift_reports_missing_extra_and_version():
    problems = env.diff_pins({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "2.1", "d": "4"})
    assert any(p.startswith("missing: c") for p in problems)
    assert any(p.startswith("extra: d") for p in problems)
    assert any(p.startswith("version: b") for p in problems)
    assert env.diff_pins({"a": "1"}, {"a": "1"}) == []


@pytest.mark.parametrize("lock,count", [("requirements-lathe.txt", "bookworm"),
                                        ("requirements-lathe-trixie.txt", "trixie")])
def test_platform_records_match_their_locks(lock, count):
    rec = json.loads((REPO / "ci" / "platforms" / f"{count}.json").read_text())
    assert rec["lockfile"] == lock
    assert len(env.parse_pins((REPO / lock).read_text())) == rec["lock_pin_count"]


def test_foreign_interpreters_are_recognised():
    for p in ("/home/jacob/miniforge3/bin/python", "/opt/conda/lib/python3.13", "/root/.pyenv/versions/3.13"):
        assert env.FOREIGN_PYTHON.search(p)
    assert not env.FOREIGN_PYTHON.search("/home/jacob/.venvs/industry-cam/bin/python")


# --------------------------------------------------------------- suite gate ---

def _junit(tmp_path, cases, tests=None, errors=0):
    body = "".join(cases)
    n = tests if tests is not None else len(cases)
    p = tmp_path / "j.xml"
    p.write_text(f'<testsuites><testsuite tests="{n}" errors="{errors}">{body}</testsuite></testsuites>')
    return junit.read_junit(p)


PASS = '<testcase classname="tests.t" name="ok"/>'
SKIP = '<testcase classname="tests.t" name="sk"><skipped message="needs X"/></testcase>'
XFAIL = '<testcase classname="tests.t" name="xf"><skipped type="pytest.xfail" message="known"/></testcase>'
FAIL = '<testcase classname="tests.t" name="bad"><failure message="boom"/></testcase>'


def test_suite_gate_passes_a_clean_run(tmp_path):
    problems, counts = junit.evaluate(_junit(tmp_path, [PASS, SKIP]), {"tests.t::sk": "needs X"})
    assert problems == [] and counts["passed"] == 1 and counts["skipped"] == 1


def test_unexpected_skip_and_xfail_fail(tmp_path):
    problems, _ = junit.evaluate(_junit(tmp_path, [PASS, SKIP, XFAIL]), {})
    assert any("UNEXPECTED SKIPPED tests.t::sk" in p for p in problems)
    assert any("UNEXPECTED XFAILED tests.t::xf" in p for p in problems)


def test_stale_allowlist_entry_fails(tmp_path):
    problems, _ = junit.evaluate(_junit(tmp_path, [PASS]), {"tests.t::ok": "was skipped once"})
    assert any(p.startswith("STALE") for p in problems)


def test_failure_empty_and_truncated_reports_fail(tmp_path):
    assert any(p.startswith("FAILED") for p in junit.evaluate(_junit(tmp_path, [PASS, FAIL]), {})[0])
    assert junit.evaluate(_junit(tmp_path, []), {})[0]
    assert any("truncated" in p for p in junit.evaluate(_junit(tmp_path, [PASS], tests=5), {})[0])
    assert junit.evaluate(_junit(tmp_path, [PASS], errors=1), {})[0]


def test_missing_report_fails(tmp_path):
    rec = tmp_path / "p.json"
    rec.write_text(json.dumps({"name": "x", "expected_skips": {}}))
    assert junit.main([str(rec), str(tmp_path / "absent.xml")]) == 1


# ------------------------------------------------------- architecture identity ---

def _v(cat, path, msg, sev="error", line=1):
    return SimpleNamespace(category=cat, file_path=path, message=msg, severity=sev, line_number=line)


def test_identity_ignores_line_numbers_but_not_files_or_messages(tmp_path):
    a = arch.identities([_v("hand_math", "geometry/a.py", "Function 'f' ...", line=10)], tmp_path)
    b = arch.identities([_v("hand_math", "geometry/a.py", "Function 'f' ...", line=99)], tmp_path)
    assert a == b
    c = arch.identities([_v("hand_math", "geometry/a.py", "Function 'g' ...")], tmp_path)
    assert arch.compare(a["error"], c["error"]) == (
        ["hand_math | geometry/a.py | Function 'g' ... (x1)"], ["hand_math | geometry/a.py | Function 'f' ... (x1)"])


def test_same_count_different_finding_is_caught(tmp_path):
    """The point of identity: 15 errors before and after is not 'no regression'."""
    base = Counter({"x | a.py | m1": 1, "x | b.py | m2": 1})
    now = Counter({"x | a.py | m1": 1, "x | c.py | m3": 1})
    added, gone = arch.compare(base, now)
    assert sum(base.values()) == sum(now.values()) and added and gone


def test_a_second_copy_of_a_known_finding_is_caught():
    added, _ = arch.compare(Counter({"x | a.py | m": 1}), Counter({"x | a.py | m": 2}))
    assert added == ["x | a.py | m (x1)"]


def test_committed_architecture_baseline_matches_the_tree():
    sys.path.insert(0, str(REPO))
    from validation.architecture_check import run_all_checks
    now = arch.identities(run_all_checks(REPO), REPO)
    base = arch.from_json(json.loads((REPO / "ci" / "architecture-findings.json").read_text()))
    assert arch.compare(base["error"], now["error"]) == ([], [])


# ------------------------------------------------------------- regression ---

@pytest.fixture
def fake_repo(tmp_path):
    (tmp_path / "progs").mkdir()
    for n in ("A", "B"):
        (tmp_path / "progs" / f"{n}.json").write_text("{}")
    (tmp_path / "tool.tbl").write_text("T1 P1\n")
    (tmp_path / "corpus.txt").write_text("progs/A.json\nprogs/B.json\n/home/x/Desktop/C.json\n")
    exp = tmp_path / "ci" / "regression" / "expected"
    exp.mkdir(parents=True)
    (exp / "A.ngc").write_bytes(b"G21\n; Generation time: 12.3 ms\nG01 X1.0000 Z0.0000\nM30\n")
    a_res = {"generated": True, "status": "Program ready", "dialogs": [], "notes": ["n"],
             "rapids": {"collisions": 0}, "areas": {"gouge": 0.0}, "wkt": {"gouge": None}}
    b_res = {"generated": False, "status": "Ready", "dialogs": ["[warning] x: T1 is a boring bar"], "notes": [],
             "rapids": None, "areas": {}, "wkt": {}}
    (exp / "A.meta.json").write_text(json.dumps(a_res))
    (exp / "B.meta.json").write_text(json.dumps(b_res))
    manifest = {"corpus": "corpus.txt", "tool_table": "tool.tbl", "machine_only_count": 1,
                "cases": {"A": {"path": "progs/A.json", "expect": "generated", "timing_lines": 1},
                          "B": {"path": "progs/B.json", "expect": "refused", "reason_contains": "T1 is a boring bar"}}}
    manifest["tool_table_sha256"] = regr.sha256(tmp_path / "tool.tbl")
    for c in manifest["cases"].values():
        c["sha256"] = regr.sha256(tmp_path / c["path"])
    (tmp_path / "ci" / "regression" / "manifest.json").write_text(json.dumps(manifest))
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.ngc").write_bytes(b"G21\n; Generation time: 97.0 ms\nG01 X1.0000 Z0.0000\nM30\n")
    (out / "A.result.json").write_text(json.dumps({**a_res, "seconds": 9.9, "program": "/x/A.json"}))
    (out / "B.ngc").write_bytes(b"")
    (out / "B.result.json").write_text(json.dumps({**b_res, "seconds": 0.1}))
    return tmp_path


def test_regression_passes_when_only_the_timing_comment_moves(fake_repo):
    assert regr.compare(fake_repo / "out", fake_repo) == []


def test_changed_gcode_fails(fake_repo):
    p = fake_repo / "out" / "A.ngc"
    p.write_bytes(p.read_bytes().replace(b"X1.0000", b"X1.0001"))
    assert any("differs at line 3" in x for x in regr.compare(fake_repo / "out", fake_repo))


def test_timing_mask_is_strict(fake_repo):
    p = fake_repo / "out" / "A.ngc"
    p.write_bytes(p.read_bytes().replace(b"; Generation time: 97.0 ms", b"; Generation time: 97.0 ms G01 X9"))
    assert regr.compare(fake_repo / "out", fake_repo)
    p.write_bytes(b"G21\n; Generation time: 1.0 ms\n; Generation time: 2.0 ms\nG01 X1.0000 Z0.0000\nM30\n")
    assert regr.compare(fake_repo / "out", fake_repo)
    p.write_bytes(b"G21\nN10 ; Generation time: 1.0 ms\nG01 X1.0000 Z0.0000\nM30\n")   # N-word added
    assert regr.compare(fake_repo / "out", fake_repo)


@pytest.mark.parametrize("field,value", [("status", "other"), ("notes", []), ("rapids", {"collisions": 1}),
                                         ("areas", {"gouge": 1e-12}), ("wkt", {"gouge": "POLYGON EMPTY"}),
                                         ("dialogs", ["[question] new confirmation"])])
def test_diagnostic_difference_fails_even_when_bytes_match(fake_repo, field, value):
    p = fake_repo / "out" / "A.result.json"
    r = json.loads(p.read_text())
    r[field] = value
    p.write_text(json.dumps(r))
    assert any(f"DIAGNOSTIC {field}" in x for x in regr.compare(fake_repo / "out", fake_repo))


def test_changed_fixture_or_tool_table_fails(fake_repo):
    assert regr.plan(fake_repo)[0] == []
    (fake_repo / "progs" / "A.json").write_text('{"changed": 1}')
    (fake_repo / "tool.tbl").write_text("T1 P1 D0.064\n")
    problems = regr.plan(fake_repo)[0]
    assert any("fixture progs/A.json changed" in p for p in problems)
    assert any("tool table" in p for p in problems)


@pytest.mark.parametrize("drop", ["tool_table_sha256", "case", "malformed"])
def test_missing_or_malformed_hashes_fail(fake_repo, drop):
    mp = fake_repo / "ci" / "regression" / "manifest.json"
    m = json.loads(mp.read_text())
    if drop == "tool_table_sha256":
        del m["tool_table_sha256"]
    elif drop == "case":
        del m["cases"]["A"]["sha256"]
    else:
        m["cases"]["B"]["sha256"] = "abc"
    mp.write_text(json.dumps(m))
    assert any("sha256" in p for p in regr.plan(fake_repo)[0])

def test_refusal_that_generates_or_changes_reason_fails(fake_repo):
    out = fake_repo / "out"
    (out / "B.result.json").write_text(json.dumps({"generated": True, "dialogs": []}))
    (out / "B.ngc").write_bytes(b"G21\n")
    problems = regr.compare(out, fake_repo)
    assert any("GENERATED" in p for p in problems) and any("does not name" in p for p in problems)


def test_program_that_refuses_fails(fake_repo):
    out = fake_repo / "out"
    (out / "A.result.json").write_text(json.dumps({"generated": False, "dialogs": ["nope"]}))
    (out / "A.ngc").write_bytes(b"")
    assert any("REFUSED" in p for p in regr.compare(out, fake_repo))


def test_regen_crash_on_a_case_fails(fake_repo):
    (fake_repo / "out" / "A.result.json").unlink()
    assert any("no result" in p for p in regr.compare(fake_repo / "out", fake_repo))


def test_refusal_named_in_the_status_line_counts(fake_repo):
    exp = fake_repo / "ci" / "regression" / "expected" / "B.meta.json"
    rec = {**json.loads(exp.read_text()), "dialogs": [], "status": "Error (block_1): T1 is a boring bar"}
    exp.write_text(json.dumps(rec))
    (fake_repo / "out" / "B.result.json").write_text(json.dumps({**rec, "seconds": 0.2}))
    assert regr.compare(fake_repo / "out", fake_repo) == []


def test_refusal_with_empty_dialogs_fails(fake_repo):
    p = fake_repo / "out" / "B.result.json"
    p.write_text(json.dumps({"generated": False, "dialogs": [], "status": ""}))
    assert any("does not name" in x for x in regr.compare(fake_repo / "out", fake_repo))


def test_missing_fixture_and_inventory_drift_fail(fake_repo):
    (fake_repo / "progs" / "A.json").unlink()
    assert any("MISSING fixture" in p for p in regr.plan(fake_repo)[0])
    (fake_repo / "corpus.txt").write_text("progs/A.json\nprogs/B.json\nprogs/D.json\n")
    problems = regr.plan(fake_repo)[0]
    assert any("machine-only" in p for p in problems)
    assert any("no case" in p for p in problems)


def test_missing_recorded_output_fails(fake_repo):
    (fake_repo / "ci" / "regression" / "expected" / "A.ngc").unlink()
    assert any("MISSING recorded output" in p for p in regr.plan(fake_repo)[0])


def test_real_manifest_covers_the_real_corpus():
    problems, local = regr.plan(REPO)
    assert problems == []
    assert len(local) == 14


def test_bless_refuses_to_record_an_empty_program(fake_repo):
    out = fake_repo / "out"
    (out / "A.result.json").write_text(json.dumps({"generated": False}))
    before = sorted(p.name for p in (fake_repo / "ci" / "regression" / "expected").iterdir())
    with pytest.raises(SystemExit):
        regr.bless(out, fake_repo)
    assert sorted(p.name for p in (fake_repo / "ci" / "regression" / "expected").iterdir()) == before
    shutil.rmtree(out)


def test_tracebacks_are_stripped_but_the_refusal_message_is_not():
    a = "X | T1 is a boring bar | Traceback (most recent call last):   File \"/a/x.py\", line 1 ValueError: T1 (rejected, headless)"
    b = "X | T1 is a boring bar | Traceback (most recent call last):   File \"/b/x.py\", line 9 ValueError: T1 (rejected, headless)"
    assert regr.strip_tracebacks(a) == regr.strip_tracebacks(b)
    assert regr.strip_tracebacks(a.replace("T1 is", "T2 is")) != regr.strip_tracebacks(b)


def test_subset_run_ignores_allowlist_entries_it_never_collected_but_checks_its_count(tmp_path):
    rep = _junit(tmp_path, [PASS])
    assert junit.evaluate(rep, {"tests.other::x": "elsewhere"}, subset=True) == ([], junit.evaluate(rep, {})[1])
    problems, _ = junit.evaluate(rep, {}, subset=True, expect_tests=2)
    assert any("requires exactly 2" in p for p in problems)


# --- Codex review of bead662: incomplete or inconsistent artifacts must fail ---

def test_complete_matching_refusal_passes_and_is_classed(fake_repo):
    problems, classes = regr.compare_classes(fake_repo / "out", fake_repo)
    assert problems == [] and classes == {"A": "timing-only", "B": "expected-refusal"}


def test_byte_identical_is_classed_apart_from_timing_only(fake_repo):
    exp = (fake_repo / "ci" / "regression" / "expected" / "A.ngc").read_bytes()
    (fake_repo / "out" / "A.ngc").write_bytes(exp)
    assert regr.compare_classes(fake_repo / "out", fake_repo)[1]["A"] == "byte-identical"


def test_missing_refusal_ngc_fails(fake_repo):
    (fake_repo / "out" / "B.ngc").unlink()
    assert any("MISSING B.ngc" in p for p in regr.compare(fake_repo / "out", fake_repo))


@pytest.mark.parametrize("value", [0, None, "false"])
def test_generated_must_be_a_boolean(fake_repo, value):
    p = fake_repo / "out" / "B.result.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "generated": value}))
    assert any("not a boolean" in x for x in regr.compare(fake_repo / "out", fake_repo))


def test_meta_copied_as_result_without_output_fails(fake_repo):
    """Codex probe: the recorded meta copied as the run's result, .ngc omitted."""
    exp = fake_repo / "ci" / "regression" / "expected"
    out = fake_repo / "out"
    for n in ("A", "B"):
        (out / f"{n}.result.json").write_text((exp / f"{n}.meta.json").read_text())
        (out / f"{n}.ngc").unlink()
    problems = regr.compare(out, fake_repo)
    assert any("MISSING A.ngc" in p for p in problems) and any("MISSING B.ngc" in p for p in problems)


@pytest.mark.parametrize("field", ["status", "rapids", "areas", "wkt", "notes", "dialogs", "generated"])
def test_a_field_missing_from_the_result_fails(fake_repo, field):
    p = fake_repo / "out" / "A.result.json"
    r = json.loads(p.read_text())
    del r[field]
    p.write_text(json.dumps(r))
    assert regr.compare(fake_repo / "out", fake_repo)


@pytest.mark.parametrize("field,value", [("refusal", {"reason": "T1 is a boring bar"}),
                                         ("errors", ["T1 is a boring bar", "another"])])
def test_structured_refusal_fields_are_compared(fake_repo, field, value):
    exp = fake_repo / "ci" / "regression" / "expected" / "B.meta.json"
    out = fake_repo / "out" / "B.result.json"
    rec = {**json.loads(exp.read_text()), field: value}
    exp.write_text(json.dumps(rec))
    out.write_text(json.dumps(rec))
    assert regr.compare(out.parent, fake_repo) == []
    changed = {**rec, field: {"reason": "other"} if field == "refusal" else ["T1 is a boring bar"]}
    out.write_text(json.dumps(changed))
    assert any(f"DIAGNOSTIC {field}" in p for p in regr.compare(out.parent, fake_repo))
    out.write_text(json.dumps({k: v for k, v in rec.items() if k != field}))
    assert any(f"lacks recorded field {field!r}" in p for p in regr.compare(out.parent, fake_repo))


def test_tracebacks_are_kept_in_generated_cases(fake_repo):
    tb = "n | Traceback (most recent call last):   File \"/a.py\", line 1 X"
    exp = fake_repo / "ci" / "regression" / "expected" / "A.meta.json"
    exp.write_text(json.dumps({**json.loads(exp.read_text()), "notes": [tb]}))
    p = fake_repo / "out" / "A.result.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "notes": [tb.replace("/a.py", "/b.py")]}))
    assert any("DIAGNOSTIC notes" in x for x in regr.compare(fake_repo / "out", fake_repo))


@pytest.mark.parametrize("breakage", ["no_ngc", "not_generated", "no_result"])
def test_bless_writes_nothing_unless_the_whole_run_is_complete(fake_repo, breakage):
    exp = fake_repo / "ci" / "regression" / "expected"
    out = fake_repo / "out"
    (out / "A.ngc").write_bytes(b"G21\n; Generation time: 1.0 ms\nG01 X2.0000\nM30\n")
    before = {p.name: p.read_bytes() for p in exp.iterdir()}
    manifest_before = (fake_repo / "ci" / "regression" / "manifest.json").read_bytes()
    if breakage == "no_ngc":
        (out / "B.ngc").unlink()
    elif breakage == "not_generated":
        (out / "A.result.json").write_text(json.dumps({"generated": False}))
    else:
        (out / "B.result.json").unlink()
    with pytest.raises(SystemExit):
        regr.bless(out, fake_repo)
    assert {p.name: p.read_bytes() for p in exp.iterdir()} == before
    assert (fake_repo / "ci" / "regression" / "manifest.json").read_bytes() == manifest_before


def test_skip_only_run_fails(tmp_path):
    """Codex probe: one allowlisted skip, nothing else, used to exit 0."""
    rep = _junit(tmp_path, [SKIP])
    problems, _ = junit.evaluate(rep, {"tests.t::sk": "unrelated"})
    assert any("no test passed" in p for p in problems)


def test_partial_but_consistent_report_fails(tmp_path):
    rep = _junit(tmp_path, [PASS])
    assert any("partial collection" in p for p in junit.evaluate(rep, {}, min_collected=1500)[0])
    problems, _ = junit.evaluate(rep, {}, required_modules=["tests.integration.test_cut_regions"])
    assert any("REQUIRED module" in p for p in problems)


def test_required_module_that_only_skips_fails(tmp_path):
    rep = _junit(tmp_path, [PASS, SKIP])
    problems, _ = junit.evaluate(rep, {"tests.t::sk": "x"}, required_modules=["tests.t"])
    assert problems == []
    rep = _junit(tmp_path, [SKIP, '<testcase classname="tests.u" name="ok"/>'])
    problems, _ = junit.evaluate(rep, {"tests.t::sk": "x"}, required_modules=["tests.t"])
    assert any("REQUIRED module tests.t" in p for p in problems)
