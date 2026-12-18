#!/usr/bin/env python3
"""Required check: the architecture ERROR findings are the known ones, by identity.

    check_architecture.py [--baseline ci/architecture-findings.json] [--write] [--summary FILE]

The ratchet test (tests/architecture/test_architecture_ratchet.py) pins the error
COUNT per category. A count can stay at 15 while one violation is fixed and a new
one is introduced, so this compares *which* findings they are. A finding's identity
is (severity, category, file, message). The line number is deliberately left out:
an unrelated edit above a finding moves it without changing it. The checker's
messages name the function or import involved, so identity survives such edits.
Identical findings in one file are counted (a multiset), so a second copy of a
known violation is still caught.

Errors: any new identity fails, and so does any baseline identity that has gone
(fix it, then remove it from the baseline in the same change, as the ratchet asks
for the count). Warnings are recorded and diffed in the report but never fail:
the checker's warning heuristics have known false positives.

--write regenerates the baseline from the current tree (review the diff!).

Imports the repository, so run it with the platform interpreter from the repo root:
`python -s ci/verify/check_architecture.py`.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def identities(violations, repo: Path) -> dict[str, Counter]:
    out: dict[str, Counter] = {"error": Counter(), "warning": Counter()}
    for v in violations:
        p = Path(v.file_path)
        try:
            rel = p.resolve().relative_to(repo).as_posix() if p.is_absolute() else p.as_posix()
        except ValueError:
            rel = p.as_posix()
        out.setdefault(v.severity, Counter())[f"{v.category} | {rel} | {v.message}"] += 1
    return out


def to_json(ids: dict[str, Counter]) -> dict:
    return {sev: [{"id": k, "count": n} for k, n in sorted(c.items())] for sev, c in sorted(ids.items())}


def from_json(data: dict) -> dict[str, Counter]:
    return {sev: Counter({e["id"]: e["count"] for e in data.get(sev, [])}) for sev in ("error", "warning")}


def compare(base: Counter, now: Counter) -> tuple[list[str], list[str]]:
    added = [f"{k} (x{n})" for k, n in sorted((now - base).items())]
    gone = [f"{k} (x{n})" for k, n in sorted((base - now).items())]
    return added, gone


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", default=str(REPO / "ci" / "architecture-findings.json"))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--summary")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(REPO))
    from validation.architecture_check import run_all_checks
    now = identities(run_all_checks(REPO), REPO)
    path = Path(a.baseline)
    if a.write:
        doc = {"_comment": ("Architecture findings by identity for ci/verify/check_architecture.py. "
                            "Errors must match exactly; warnings are informational. "
                            "Regenerate with --write and review the diff."),
               **to_json(now)}
        path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {path}: {sum(now['error'].values())} errors, {sum(now['warning'].values())} warnings")
        return 0
    if not path.is_file():
        print(f"FAIL: no baseline at {path}", file=sys.stderr)
        return 1
    base = from_json(json.loads(path.read_text()))
    e_add, e_gone = compare(base["error"], now["error"])
    w_add, w_gone = compare(base["warning"], now["warning"])
    lines = [f"**Architecture:** {sum(now['error'].values())} errors "
             f"(baseline {sum(base['error'].values())}), {len(e_add)} new, {len(e_gone)} gone; "
             f"warnings {sum(now['warning'].values())} (baseline {sum(base['warning'].values())}, informational)"]
    for title, items in (("NEW architecture error", e_add), ("GONE from baseline (remove it there)", e_gone),
                         ("new warning (informational)", w_add), ("warning gone (informational)", w_gone)):
        lines += [f"- {title}: `{i}`" for i in items]
    text = "\n".join(lines)
    print(text)
    if a.summary:
        with open(a.summary, "a") as f:
            f.write(text + "\n\n")
    return 1 if (e_add or e_gone) else 0


if __name__ == "__main__":
    sys.exit(main())
