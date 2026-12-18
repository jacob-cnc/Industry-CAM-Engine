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
- a dialog or note text that differs from the recorded one.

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
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CI = REPO / "ci" / "regression"
TIMING = re.compile(rb"(?:N[0-9]+[ \t]+)?; Generation time: [0-9]+\.[0-9] ms")
TIMING_MASK = b"; Generation time: <masked> ms"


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
    for name, e in names.items():
        if name not in cases:
            problems.append(f"corpus entry {e} has no case in ci/regression/manifest.json")
        elif cases[name]["path"] != e:
            problems.append(f"case {name!r}: manifest path {cases[name]['path']!r} != corpus {e!r}")
    for name in cases:
        if name not in names:
            problems.append(f"manifest case {name!r} is not in the corpus")
    for name, c in cases.items():
        if c["expect"] == "generated" and not (repo / "ci" / "regression" / "expected" / f"{name}.ngc").is_file():
            problems.append(f"MISSING recorded output ci/regression/expected/{name}.ngc")
        if c["expect"] not in ("generated", "refused"):
            problems.append(f"case {name!r}: expect must be generated or refused")
    return problems, local


def mask(data: bytes) -> tuple[list[bytes], list[int]]:
    lines = data.split(b"\n")
    hits = []
    for i, line in enumerate(lines):
        if TIMING.fullmatch(line):
            prefix = line.split(b";", 1)[0]
            lines[i] = prefix + TIMING_MASK
            hits.append(i)
    return lines, hits


def compare_case(name: str, case: dict, out: Path, expected_dir: Path) -> list[str]:
    ngc, res = out / f"{name}.ngc", out / f"{name}.result.json"
    if not res.is_file():
        return [f"{name}: no result from regen.py (it crashed or was not run on this case)"]
    result = json.loads(res.read_text())
    got = ngc.read_bytes() if ngc.is_file() else b""
    problems = []
    if case["expect"] == "refused":
        if result.get("generated") or got:
            problems.append(f"{name}: expected a refusal but it GENERATED")
        reason = case["reason_contains"]
        if not any(reason in d for d in result.get("dialogs", [])):
            problems.append(f"{name}: refusal no longer names {reason!r}; dialogs: {result.get('dialogs')}")
        return problems
    if not result.get("generated") or not got:
        return [f"{name}: expected G-code but it REFUSED: {result.get('dialogs')} {result.get('status')!r}"]
    want = (expected_dir / f"{name}.ngc").read_bytes()
    a, ha = mask(want)
    b, hb = mask(got)
    if ha != hb or len(ha) != case.get("timing_lines", 1):
        problems.append(f"{name}: generation-time comment at lines {[i + 1 for i in hb]}, recorded "
                        f"{[i + 1 for i in ha]} (expected exactly {case.get('timing_lines', 1)})")
    if a != b:
        if len(a) != len(b):
            problems.append(f"{name}: G-code has {len(b)} lines, recorded {len(a)}")
        for i, (x, y) in enumerate(zip(a, b), 1):
            if x != y:
                problems.append(f"{name}: G-code differs at line {i}: recorded {x[:120]!r} got {y[:120]!r}")
                break
    meta = expected_dir / f"{name}.meta.json"
    if meta.is_file():
        want_meta = json.loads(meta.read_text())
        for key in ("dialogs", "notes"):
            if want_meta.get(key) != result.get(key):
                problems.append(f"{name}: {key} differ: recorded {want_meta.get(key)} got {result.get(key)}")
    return problems


def compare(out: Path, repo: Path = REPO) -> list[str]:
    m = load_manifest(repo)
    problems, _ = plan(repo, m)
    for name, case in sorted(m["cases"].items()):
        problems += compare_case(name, case, out, repo / "ci" / "regression" / "expected")
    return problems


def bless(out: Path, repo: Path = REPO) -> None:
    m = load_manifest(repo)
    dest = repo / "ci" / "regression" / "expected"
    dest.mkdir(parents=True, exist_ok=True)
    for name, case in sorted(m["cases"].items()):
        result = json.loads((out / f"{name}.result.json").read_text())
        if case["expect"] == "generated":
            if not result["generated"]:
                raise SystemExit(f"{name} did not generate; refusing to record an empty program")
            shutil.copyfile(out / f"{name}.ngc", dest / f"{name}.ngc")
            (dest / f"{name}.meta.json").write_text(json.dumps(
                {"dialogs": result.get("dialogs"), "notes": result.get("notes")}, indent=1) + "\n")
        print(f"recorded {name} ({case['expect']})")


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
