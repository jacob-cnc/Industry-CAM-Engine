"""Compare a Windows-twin pytest run with the twin's expected failures.

Called by scripts/twin.ps1:  twin_compare.py <junit.xml> <baseline.txt> <save 0|1> <whole 0|1>
Exit 1 only for failures that are not in the baseline.
"""
import sys
import xml.etree.ElementTree as ET


def failed_ids(junit):
    out = set()
    for case in ET.parse(junit).iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            out.add(case.get("classname", "") + "::" + case.get("name", ""))
    return out


def main(junit, baseline, save, whole):
    failed = failed_ids(junit)
    if save:
        with open(baseline, "w", encoding="utf-8") as f:
            f.write("".join(n + "\n" for n in sorted(failed)))
        print(f"twin baseline saved: {len(failed)} expected failures -> {baseline}")
        return 0
    try:
        with open(baseline, encoding="utf-8") as f:
            known = {line.strip() for line in f if line.strip()}
    except FileNotFoundError:
        print("twin: no baseline yet (scripts\\twin.ps1 -SaveBaseline); every failure counts")
        known = set()
    new = sorted(failed - known)
    print(f"twin: {len(failed)} failed, {len(failed & known)} expected on this twin, {len(new)} new")
    for n in new:
        print("  NEW FAILURE:", n)
    fixed = known - failed
    if whole and fixed:
        print(f"twin: {len(fixed)} baseline failures now pass (refresh with -SaveBaseline)")
    return 1 if new else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    sys.exit(main(a[0], a[1], a[2] == "1", a[3] == "1"))
