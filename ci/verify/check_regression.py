#!/usr/bin/env python3
"""Required check: the regression corpus is complete, and every program generates
exactly the G-code (or exactly the refusal) recorded in ci/regression/.

    check_regression.py plan    [--list FILE]          # fixture inventory; FILE gets the repo programs
    check_regression.py compare --out DIR [--summary FILE]
    check_regression.py bless   --out DIR             # copy DIR into ci/regression/expected/ (review the diff)

`--out DIR` is what scripts/regression/regen.py wrote (NAME.ngc, NAME.result.json),
run with the platform interpreter and the repository's tool.tbl.

What fails:
- a corpus entry that is missing on disk, a corpus entry the manifest does not
  describe, a manifest case that is no longer in the corpus, or a change in the
  number of machine-only (absolute, lathe Desktop) entries;
- a generated program whose bytes differ from the recorded file anywhere except
  the one generation-time comment (masked by a strict full-line pattern, at the
  same line, never anywhere else);
- a refusal that generated, a program that refused, or a refusal whose dialog no
  longer names the recorded reason;
- any recorded result field that differs (generated, status, dialogs, notes,
  rapids, areas, wkt), even when the bytes match; only wall time and the input
  path are ignored;
- a fixture or the tool table whose sha256 differs from the manifest.

The rules follow docs/migration/qualification/regression-evidence.md section 4
(byte rule and diagnostic rule). scripts/regression/compare.py is a machinist's
review tool and is NOT used here: it normalises N-numbers and any line containing
"Generation time", so its SAME cannot prove timing-only.

This is NOT compare.py's machinist verdict (which normalises and also compares the
cut sections): it is a byte-level tripwire, so any G-code change must arrive with
its recorded output updated in the same commit, where a reviewer can read it.
The nine Desktop programs cannot run here; they are counted, never silently
dropped, and must be compared on the lathe (docs/migration/ phase 7.14).

Uses the REPOSITORY tool table, not the lathe's live table: a pass here says
nothing about the live T4 (VNMG R.032) or any machine result.

Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import hashlib
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CI = REPO / "ci" / "regression"
# The writer's standalone summary line (outputs/gcode_writer.py). Only its number
# may differ, and only as a whole line: a motion word on the same line is a difference.
TIMING = re.compile(rb"; Generation time: [0-9]+\.[0-9] ms")
TIMING_MASK = b"; Generation time: <masked> ms"
# result.json fields compared exactly (docs/migration/qualification/regression-evidence.md
# section 4, diagnostic rule). Only `seconds` (wall time) and `program` (input path) may differ.
RESULT_FIELDS = ("generated", "status", "dialogs", "notes", "rapids", "areas", "wkt")
# A refusal dialog carries the Python traceback, whose paths, line numbers and
# caret markers depend on the checkout and the interpreter, not on the program.
# It is replaced, never the message before it (spec: "identical after the
# traceback is stripped").
TRACEBACK = re.compile(r"Traceback \(most recent call last\):.*?(?= \(rejected, headless\)|$)", re.S)


def strip_tracebacks(value):
    if isinstance(value, str):
        return TRACEBACK.sub("Traceback <stripped>", value)
    if isinstance(value, list):
        return [strip_tracebacks(v) for v in value]
    return value


def load_manifest(repo: Path = REPO) -> dict:
    return json.loads((repo / "ci" / "regression" / "manifest.json").read_text())


def plan(repo: Path = REPO, manifest: dict | None = None) -> tuple[list[str], list[str]]:
    """Return (problems, repo program paths in corpus order)."""
    m = manifest or load_manifest(repo)
    corpus = (repo / m["corpus"]).read_text().splitlines()
    entries = [e for e in (c.strip() for c in corpus) if e and not e.startswith("#")]
    machine = [e for e in entries if e.startswith("/")]
    local = [e for e in entries if not e.startswith("/")]
    problems = []
    if len(machine) != m["machine_only_count"]:
        problems.append(f"corpus has {len(machine)} machine-only (absolute) entries, manifest says "
                        f"{m['machine_only_count']}: update both deliberately")
    names: dict[str, str] = {}
    for e in local:
        name = Path(e).stem
        if name in names:
            problems.append(f"two corpus entries share the name {name!r}: {names[name]} and {e}")
        names[name] = e
        if not (repo / e).is_file():
            problems.append(f"MISSING fixture: {e}")
    cases = m["cases"]
    table = repo / m["tool_table"]
    if not table.is_file():
        problems.append(f"MISSING tool table {m['tool_table']}")
    elif m.get("tool_table_sha256") and sha256(table) != m["tool_table_sha256"]:
        problems.append(f"tool table {m['tool_table']} changed (sha256 {sha256(table)}, recorded "
                        f"{m['tool_table_sha256']}): re-record deliberately")
    for name, e in names.items():
        if name not in cases:
            problems.append(f"corpus entry {e} has no case in ci/regression/manifest.json")
        elif cases[name]["path"] != e:
            problems.append(f"case {name!r}: manifest path {cases[name]['path']!r} != corpus {e!r}")
        elif (repo / e).is_file() and cases[name].get("sha256") and sha256(repo / e) != cases[name]["sha256"]:
            problems.append(f"fixture {e} changed (sha256 differs from the manifest): re-record deliberately")
    for name in cases:
        if name not in names:
            problems.append(f"manifest case {name!r} is not in the corpus")
    for name, c in cases.items():
        exp = repo / "ci" / "regression" / "expected"
        if c["expect"] == "generated" and not (exp / f"{name}.ngc").is_file():
            problems.append(f"MISSING recorded output ci/regression/expected/{name}.ngc")
        if not (exp / f"{name}.meta.json").is_file():
            problems.append(f"MISSING recorded result ci/regression/expected/{name}.meta.json")
        if c["expect"] == "refused" and not c.get("reason_contains"):
            problems.append(f"case {name!r}: a refusal needs non-empty reason_contains")
        if c["expect"] not in ("generated", "refused"):
            problems.append(f"case {name!r}: expect must be generated or refused")
    return problems, local


def mask(data: bytes) -> tuple[list[bytes], list[int]]:
    lines = data.split(b"\n")
    hits = []
    for i, line in enumerate(lines):
        if TIMING.fullmatch(line):
            lines[i] = TIMING_MASK
            hits.append(i)
    return lines, hits


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare_case(name: str, case: dict, out: Path, expected_dir: Path) -> list[str]:
    ngc, res = out / f"{name}.ngc", out / f"{name}.result.json"
    meta_path = expected_dir / f"{name}.meta.json"
    if not res.is_file():
        return [f"{name}: no result from regen.py (it crashed or was not run on this case)"]
    if not meta_path.is_file():
        return [f"{name}: MISSING recorded result ci/regression/expected/{name}.meta.json"]
    result = json.loads(res.read_text())
    want_meta = json.loads(meta_path.read_text())
    got = ngc.read_bytes() if ngc.is_file() else b""
    problems = []
    if case["expect"] == "refused":
        if result.get("generated") or got:
            problems.append(f"{name}: expected a refusal but it GENERATED")
        reason = case["reason_contains"]
        texts = list(result.get("dialogs") or []) + [result.get("status") or ""]
        if not reason or not any(reason in t for t in texts):
            problems.append(f"{name}: refusal does not name {reason!r}; dialogs/status: {texts}")
    elif not result.get("generated") or not got:
        return [f"{name}: expected G-code but it REFUSED: {result.get('dialogs')} {result.get('status')!r}"]
    else:
        want = (expected_dir / f"{name}.ngc").read_bytes()
        a, ha = mask(want)
        b, hb = mask(got)
        if ha != hb or len(ha) != case.get("timing_lines", 1):
            problems.append(f"{name}: generation-time line at {[i + 1 for i in hb]}, recorded "
                            f"{[i + 1 for i in ha]} (expected exactly {case.get('timing_lines', 1)})")
        if a != b:
            if len(a) != len(b):
                problems.append(f"{name}: G-code has {len(b)} lines, recorded {len(a)}")
            for i, (x, y) in enumerate(zip(a, b), 1):
                if x != y:
                    problems.append(f"{name}: G-code differs at line {i}: recorded {x[:120]!r} got {y[:120]!r}")
                    break
    for key in RESULT_FIELDS:
        if key not in want_meta:
            problems.append(f"{name}: recorded result lacks {key!r}; re-record it")
        elif strip_tracebacks(want_meta[key]) != strip_tracebacks(result.get(key)):
            w, g = json.dumps(want_meta[key])[:160], json.dumps(result.get(key))[:160]
            problems.append(f"{name}: DIAGNOSTIC {key} differs: recorded {w} got {g}")
    return problems


def compare(out: Path, repo: Path = REPO) -> list[str]:
    m = load_manifest(repo)
    problems, _ = plan(repo, m)
    for name, case in sorted(m["cases"].items()):
        problems += compare_case(name, case, out, repo / "ci" / "regression" / "expected")
    return problems


def bless(out: Path, repo: Path = REPO) -> None:
    """Record OUT as the expected results, and the fixture and tool-table hashes in
    the manifest. Run on Bookworm output only; review the diff before committing.
    Every case is validated before anything is written, so a refused bless
    leaves the recorded set untouched."""
    mpath = repo / "ci" / "regression" / "manifest.json"
    m = json.loads(mpath.read_text())
    dest = repo / "ci" / "regression" / "expected"
    dest.mkdir(parents=True, exist_ok=True)
    for name, case in sorted(m["cases"].items()):
        result = json.loads((out / f"{name}.result.json").read_text())
        texts = list(result.get("dialogs") or []) + [result.get("status") or ""]
        if case["expect"] == "generated" and not result.get("generated"):
            raise SystemExit(f"{name} did not generate; refusing to record an empty program")
        if case["expect"] == "refused" and (result.get("generated")
                                            or not any(case["reason_contains"] in t for t in texts)):
            raise SystemExit(f"{name} is an expected refusal but did not refuse naming {case['reason_contains']!r}")
    for name, case in sorted(m["cases"].items()):
        result = json.loads((out / f"{name}.result.json").read_text())
        if case["expect"] == "generated":
            if not result.get("generated"):
                raise SystemExit(f"{name} did not generate; refusing to record an empty program")
            shutil.copyfile(out / f"{name}.ngc", dest / f"{name}.ngc")
        elif result.get("generated") or not any(case["reason_contains"] in t for t in
                                                 list(result.get("dialogs") or []) + [result.get("status") or ""]):
            raise SystemExit(f"{name} is an expected refusal but did not refuse naming {case['reason_contains']!r}")
        (dest / f"{name}.meta.json").write_text(
            json.dumps({k: strip_tracebacks(result.get(k)) for k in RESULT_FIELDS}, indent=1, ensure_ascii=False) + "\n")
        case["sha256"] = sha256(repo / case["path"])
        print(f"recorded {name} ({case['expect']})")
    m["tool_table_sha256"] = sha256(repo / m["tool_table"])
    mpath.write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("plan", "compare", "bless"))
    ap.add_argument("--out")
    ap.add_argument("--list")
    ap.add_argument("--summary")
    a = ap.parse_args(argv)
    if a.mode == "plan":
        problems, local = plan()
        if a.list:
            Path(a.list).write_text("\n".join(local) + "\n")
        m = load_manifest()
        print(f"corpus: {len(local)} repository programs, {m['machine_only_count']} machine-only (lathe Desktop, not run here)")
    elif a.mode == "compare":
        problems = compare(Path(a.out))
    else:
        bless(Path(a.out))
        return 0
    for p in problems:
        print(p)
    if a.summary:
        m = load_manifest()
        gen = sum(c["expect"] == "generated" for c in m["cases"].values())
        with open(a.summary, "a") as f:
            f.write(f"**Regression ({a.mode}):** {gen} generated + {len(m['cases']) - gen} refusals recorded, "
                    f"{m['machine_only_count']} machine-only not run here; "
                    f"{'no differences' if not problems else f'{len(problems)} problem(s)'}\n\n")
            f.write("".join(f"- `{p[:300]}`\n" for p in problems[:100]) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
