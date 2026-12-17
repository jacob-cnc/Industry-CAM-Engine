"""Compare a Windows-twin pytest run with the twin's expected failures.

Called by scripts/twin.ps1:  twin_compare.py <junit.xml> <baseline.txt> <save 0|1> <whole 0|1>

The baseline records each expected failure with a fingerprint of its whole
normalized failure message, one per line: `<test id>\t<sha256>\t<preview>`.
A run fails (exit 1) when
  * a test fails that is not in the baseline,
  * a baseline test now fails differently (another fingerprint), or
  * the baseline has entries without a fingerprint (an old format): it cannot
    tell a changed failure from an expected one, so it is refused until it is
    saved again with -SaveBaseline.
"""
import hashlib
import re
import sys
import xml.etree.ElementTree as ET

# Parts of a failure message that change from run to run without meaning anything.
_VOLATILE = [
    (re.compile(r"0x[0-9a-fA-F]+"), "0x?"),                              # object addresses
    # Where pytest's temp root lives depends on the session (TEMP, a sandbox scratch
    # folder, another worktree): drop everything before "pytest-of-<user>".
    (re.compile(r"""[^\s'"]*?(?=pytest-of-)"""), "<tmp>/"),
    (re.compile(r"pytest-\d+"), "pytest-N"),                             # pytest tmp root
    (re.compile(r"(test_[A-Za-z0-9_]{0,40}?)\d+(?=[\\/'\"])"), r"\1N"),  # tmp_path leaf
    (re.compile(r"\d+\.\d+s\b"), "Ts"),                                  # durations
    (re.compile(r"\s+"), " "),
]


def normalize(message: str) -> str:
    s = (message or "").strip()
    for pattern, repl in _VOLATILE:
        s = pattern.sub(repl, s)
    return s


def fingerprint(message: str) -> str:
    """sha256 of the whole normalized message; nothing is truncated before hashing."""
    return hashlib.sha256(normalize(message).encode("utf-8")).hexdigest()


def failures(junit):
    """{test id: normalized message} for every failed or errored test case."""
    out = {}
    for case in ET.parse(junit).iter("testcase"):
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is not None:
            tid = case.get("classname", "") + "::" + case.get("name", "")
            # message= is pytest's whole exception message (reprcrash), without the
            # traceback, so moving code or running from another worktree does not
            # change it. Fall back to the report's last line when it is empty.
            msg = bad.get("message") or (bad.text or "").strip().split("\n")[-1]
            out[tid] = normalize(msg)
    return out


def load_baseline(path):
    """{test id: fingerprint or None for an old id-only line}."""
    known = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            parts = line.split("\t")
            fp = parts[1] if len(parts) > 1 and re.fullmatch(r"[0-9a-f]{64}", parts[1]) else None
            known[parts[0].strip()] = fp
    return known


def compare(failed, known):
    """(new, changed, unsigned) test ids."""
    prints = {t: fingerprint(m) for t, m in failed.items()}
    new = sorted(t for t in failed if t not in known)
    changed = sorted(t for t in failed if known.get(t) and known[t] != prints[t])
    unsigned = sorted(t for t, fp in known.items() if fp is None)
    return new, changed, unsigned


def main(junit, baseline, save, whole):
    failed = failures(junit)
    if save:
        with open(baseline, "w", encoding="utf-8") as f:
            for t in sorted(failed):
                f.write(f"{t}\t{fingerprint(failed[t])}\t{failed[t][:160]}\n")
        print(f"twin baseline saved: {len(failed)} expected failures -> {baseline}")
        return 0
    try:
        known = load_baseline(baseline)
    except FileNotFoundError:
        print("twin: no baseline yet (scripts\\twin.ps1 -SaveBaseline); every failure counts")
        known = {}
    new, changed, unsigned = compare(failed, known)
    expected = len(failed) - len(new) - len(changed)
    print(f"twin: {len(failed)} failed, {expected} expected on this twin, "
          f"{len(new)} new, {len(changed)} failing differently")
    for t in new:
        print("  NEW FAILURE:", t)
        print("      ", failed[t][:200])
    for t in changed:
        print("  FAILS DIFFERENTLY:", t)
        print("       now:", failed[t][:200])
    if unsigned:
        print(f"twin: the baseline has {len(unsigned)} entries without a fingerprint, so a changed "
              "failure cannot be told apart. Run scripts\\twin.ps1 -SaveBaseline on a known-good commit.")
    fixed = set(known) - set(failed)
    if whole and fixed:
        print(f"twin: {len(fixed)} baseline failures now pass (refresh with -SaveBaseline)")
    return 1 if new or changed or unsigned else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    sys.exit(main(a[0], a[1], a[2] == "1", a[3] == "1"))
