"""scripts/twin_compare.py: a Windows-twin run may hide no regression behind the baseline."""
import importlib.util
import os

import pytest

_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "twin_compare.py")
_spec = importlib.util.spec_from_file_location("twin_compare", _PATH)
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)


def _junit(path, cases):
    """cases: {(classname, name): message or None for a pass}."""
    rows = []
    for (cls, name), msg in cases.items():
        if msg is None:
            rows.append(f'<testcase classname="{cls}" name="{name}"/>')
        else:
            esc = msg.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
            rows.append(f'<testcase classname="{cls}" name="{name}"><failure message="{esc}">'
                        f'traceback for {name}</failure></testcase>')
    path.write_text('<?xml version="1.0"?><testsuites><testsuite name="pytest">'
                    + "".join(rows) + "</testsuite></testsuites>", encoding="utf-8")
    return str(path)


RS274 = "AssertionError: LinuxCNC's rs274 interpreter is not installed"
BASE = {("t.a", "test_one"): RS274, ("t.a", "test_two"): RS274, ("t.b", "test_ok"): None}


@pytest.fixture
def baseline(tmp_path):
    b = str(tmp_path / "base.txt")
    assert tc.main(_junit(tmp_path / "r0.xml", BASE), b, True, True) == 0
    return b


def test_the_same_failures_pass(tmp_path, baseline):
    assert tc.main(_junit(tmp_path / "r1.xml", BASE), baseline, False, True) == 0


def test_a_new_failure_fails(tmp_path, baseline):
    run = {**BASE, ("t.b", "test_ok"): "AssertionError: 1 != 2"}
    assert tc.main(_junit(tmp_path / "r1.xml", run), baseline, False, True) == 1


def test_an_expected_test_failing_differently_fails(tmp_path, baseline):
    run = {**BASE, ("t.a", "test_one"): "ZeroDivisionError: division by zero"}
    assert tc.main(_junit(tmp_path / "r1.xml", run), baseline, False, True) == 1


@pytest.mark.parametrize("cut", [300, 1000, 5000])
def test_a_change_far_into_a_long_message_still_fails(tmp_path, cut):
    long = "AssertionError: " + "x" * cut
    b = str(tmp_path / "b.txt")
    tc.main(_junit(tmp_path / "r0.xml", {("t", "t1"): long + " A"}), b, True, True)
    assert tc.main(_junit(tmp_path / "r1.xml", {("t", "t1"): long + " B"}), b, False, True) == 1


def test_run_to_run_noise_is_ignored(tmp_path):
    b = str(tmp_path / "b.txt")
    m1 = r"FileNotFoundError: C:\tmp\pytest-of-j\pytest-3\test_edit_after_0\part.ngc at 0x7f3a1c2b"
    m2 = r"FileNotFoundError: C:\tmp\pytest-of-j\pytest-11\test_edit_after_4\part.ngc at 0x1d1674e3"
    tc.main(_junit(tmp_path / "r0.xml", {("t", "t1"): m1}), b, True, True)
    assert tc.main(_junit(tmp_path / "r1.xml", {("t", "t1"): m2}), b, False, True) == 0


def test_the_temp_root_location_is_ignored(tmp_path):
    """Another session puts pytest's temp root somewhere else; that is not a new failure."""
    b = str(tmp_path / "b.txt")
    m1 = r"FileNotFoundError: 'C:\\Users\\j\\AppData\\Local\\Temp\\pytest-of-j\\pytest-0\\test_x0\\part.ngc'"
    m2 = r"FileNotFoundError: 'C:\\Users\\j\\.kiro\\crew\\scratch\\39859bb4\\pytest-of-j\\pytest-4\\test_x2\\part.ngc'"
    tc.main(_junit(tmp_path / "r0.xml", {("t", "t1"): m1}), b, True, True)
    assert tc.main(_junit(tmp_path / "r1.xml", {("t", "t1"): m2}), b, False, True) == 0
    m3 = r"FileNotFoundError: 'C:\\x\\pytest-of-j\\pytest-4\\test_x2\\other.ngc'"
    assert tc.main(_junit(tmp_path / "r2.xml", {("t", "t1"): m3}), b, False, True) == 1


def test_an_old_id_only_baseline_is_refused(tmp_path):
    old = tmp_path / "old.txt"
    old.write_text("t.a::test_one\nt.a::test_two\n", encoding="utf-8")
    assert tc.main(_junit(tmp_path / "r1.xml", BASE), str(old), False, True) == 1


def test_no_baseline_counts_every_failure(tmp_path):
    assert tc.main(_junit(tmp_path / "r1.xml", BASE), str(tmp_path / "missing.txt"), False, True) == 1
    assert tc.main(_junit(tmp_path / "r2.xml", {("t", "ok"): None}), str(tmp_path / "missing.txt"),
                   False, True) == 0


def test_a_fixed_failure_does_not_fail_the_run(tmp_path, baseline):
    run = {**BASE, ("t.a", "test_two"): None}
    assert tc.main(_junit(tmp_path / "r1.xml", run), baseline, False, True) == 0
