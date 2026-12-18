#!/usr/bin/env python3
"""Judge an apt-get transaction from its exit status and full output.

    apt_check.py --status N --output FILE [--expect-noop]

Used by install-offline.sh for both the simulation (``apt-get -s``) and the
real run, so neither can report success on a solver failure. FAIL when:

* the exit status is not 0;
* the output has no ``N upgraded, N newly installed, N to remove`` summary
  (apt stopped before deciding anything);
* anything would be or was removed (``Remv`` lines or a non-zero remove count);
* ``--expect-noop`` is given and anything would be installed or upgraded.

Prints a one-line summary. Exit 0 PASS, 1 FAIL, 2 usage.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SUMMARY = re.compile(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove and (\d+) not upgraded\.", re.M)


def judge(status: int, text: str, expect_noop: bool = False) -> tuple[bool, str]:
    if status != 0:
        tail = " | ".join(l for l in text.strip().splitlines()[-3:])
        return False, f"apt-get exited {status}: {tail}"
    found = SUMMARY.findall(text)
    if len(found) != 1:
        return False, f"expected one transaction summary, found {len(found)}"
    upgraded, new, remove, held_back = map(int, found[0])
    removals = re.findall(r"^Remv (\S+)", text, re.M)
    if remove or removals:
        return False, f"transaction removes {remove} package(s): {' '.join(removals) or 'see output'}"
    inst = len(re.findall(r"^Inst ", text, re.M))
    if expect_noop and (upgraded or new or inst):
        return False, f"expected no change, got {upgraded} upgraded, {new} new"
    return True, f"{upgraded} upgraded, {new} newly installed, 0 to remove, {held_back} not upgraded"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", type=int, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--expect-noop", action="store_true")
    args = ap.parse_args(argv)
    try:
        text = args.output.read_text(errors="replace")
    except OSError as exc:
        print(f"apt_check: FAIL cannot read {args.output}: {exc}")
        return 1
    ok, msg = judge(args.status, text, args.expect_noop)
    print(f"apt_check: {'PASS' if ok else 'FAIL'} {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
