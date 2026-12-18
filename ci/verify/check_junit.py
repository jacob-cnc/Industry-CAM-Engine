#!/usr/bin/env python3
"""Required check: did the suite really pass, and was every skip expected?

    check_junit.py ci/platforms/<name>.json suite-junit.xml [--summary FILE]

pytest's own exit status already fails on a failing test. This adds what it does
not: a run that collected nothing or passed nothing, a partial collection (fewer
tests than the record's `suite.min_collected`, or a `suite.required_modules`
module without a passing test - e.g. the rs274-backed integration tests), a
report that is missing or truncated, and a
test that was *skipped* (or xfailed) without being on the platform's allowlist,
`expected_skips` in the platform record, keyed `classname::name` with a reason.

An allowlisted skip that no longer skips is also a failure: remove it from the
allowlist in the same change, so a later regression to skipping is caught again.

Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def read_junit(path: Path) -> dict:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        raise ValueError(f"{path}: no <testsuite>")
    cases = []
    for c in root.iter("testcase"):
        key = f"{c.get('classname', '')}::{c.get('name', '')}"
        if c.find("failure") is not None or c.find("error") is not None:
            outcome = "failed"
        elif c.find("skipped") is not None:
            sk = c.find("skipped")
            outcome = "xfailed" if (sk.get("type") or "") == "pytest.xfail" else "skipped"
        else:
            outcome = "passed"
        msg = ""
        for tag in ("failure", "error", "skipped"):
            el = c.find(tag)
            if el is not None:
                text = (el.text or "").strip()
                msg = el.get("message") or (text.splitlines()[0] if text else "")
                break
        cases.append({"key": key, "outcome": outcome, "message": msg or ""})
    # Suite-level errors (collection errors) are reported on <testsuite errors=...>
    # and as <testcase> elements with <error>; both counted.
    declared_errors = sum(int(s.get("errors", 0)) for s in suites)
    declared_tests = sum(int(s.get("tests", 0)) for s in suites)
    return {"cases": cases, "declared_errors": declared_errors, "declared_tests": declared_tests}


def evaluate(report: dict, allow: dict[str, str], subset: bool = False,
             expect_tests: int | None = None, min_collected: int = 0,
             required_modules: list[str] = ()) -> tuple[list[str], dict]:
    problems: list[str] = []
    cases = report["cases"]
    counts = {k: sum(1 for c in cases if c["outcome"] == k) for k in ("passed", "failed", "skipped", "xfailed")}
    if not cases:
        problems.append("the report holds no test cases: the suite did not run")
    if cases and counts["passed"] == 0:
        problems.append("no test passed: a run of only skips/xfails/failures verifies nothing")
    if len(cases) < min_collected:
        problems.append(f"only {len(cases)} tests in the report, the record requires at least {min_collected}: "
                        "partial collection (lower min_collected only with a reason)")
    for mod in required_modules:
        mine = [c for c in cases if c["key"].split("::")[0] == mod]
        if not any(c["outcome"] == "passed" for c in mine):
            problems.append(f"REQUIRED module {mod} has no passing test in the report "
                            f"({len(mine)} collected): it was not collected or did not run")
    if report["declared_tests"] != len(cases):
        problems.append(f"report declares {report['declared_tests']} tests but lists {len(cases)}: truncated report")
    for c in cases:
        if c["outcome"] == "failed":
            problems.append(f"FAILED {c['key']}: {c['message'][:200]}")
    if report["declared_errors"] and not counts["failed"]:
        problems.append(f"{report['declared_errors']} suite-level error(s) with no failing case listed")
    seen_skips = {c["key"]: c for c in cases if c["outcome"] in ("skipped", "xfailed")}
    for key, c in sorted(seen_skips.items()):
        if key not in allow:
            problems.append(f"UNEXPECTED {c['outcome'].upper()} {key}: {c['message'][:200]}")
    ran = {c["key"] for c in cases}
    if expect_tests is not None and len(cases) != expect_tests:
        problems.append(f"{len(cases)} tests in the report, the record requires exactly {expect_tests}")
    for key in sorted(allow):
        if subset and key not in ran:
            continue          # a subset run does not collect the rest of the allowlist
        if key not in seen_skips:
            state = "passed" if key in ran else "was not collected"
            problems.append(f"STALE allowlist entry {key}: it {state}; remove it from expected_skips")
    return problems, counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("platform")
    ap.add_argument("junit")
    ap.add_argument("--summary")
    ap.add_argument("--subset", help="name of a required_subsets entry in the record")
    a = ap.parse_args(argv)
    platform = json.loads(Path(a.platform).read_text())
    allow = platform.get("expected_skips", {})
    junit = Path(a.junit)
    if not junit.is_file():
        print(f"FAIL: no test report at {junit}: the suite did not run", file=sys.stderr)
        problems, counts = [f"no test report at {junit}"], {}
    else:
        try:
            sub = platform.get("required_subsets", {}).get(a.subset, {}) if a.subset else {}
            if a.subset and not sub:
                raise ValueError(f"no required_subsets entry {a.subset!r} in the record")
            full = {} if a.subset else platform.get("suite", {})
            problems, counts = evaluate(read_junit(junit), allow, subset=bool(a.subset),
                                        expect_tests=sub.get("tests"),
                                        min_collected=full.get("min_collected", 0),
                                        required_modules=full.get("required_modules", []))
        except (ET.ParseError, ValueError) as e:
            problems, counts = [f"unreadable report: {e}"], {}
    for p in problems:
        print(p)
    label = f"subset {a.subset}" if a.subset else "Suite"
    line = (f"**{label} ({platform['name']}):** {counts.get('passed', 0)} passed, {counts.get('failed', 0)} failed, "
            f"{counts.get('skipped', 0)} skipped, {counts.get('xfailed', 0)} xfailed; "
            f"{len(allow)} skips allowlisted")
    print(line)
    if a.summary:
        with open(a.summary, "a") as f:
            f.write(line + "\n\n")
            if problems:
                f.write("<details open><summary>Suite gate problems</summary>\n\n")
                f.write("\n".join(f"- `{p[:300]}`" for p in problems[:200]) + "\n\n</details>\n\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
