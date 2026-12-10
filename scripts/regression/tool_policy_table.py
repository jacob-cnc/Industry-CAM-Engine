"""Capture the Program tab's tool accept / refuse table (audit 2026-12-10, 1.3).

    tool_policy_table.py --repo REPO --out TABLE.json [--cases CASES.py]

Runs tests/integration/tool_policy_cases.py (from this checkout, or --cases)
against REPO's code: every Tools-tab type x Q1-Q9 x tool-table geometry x
block kind through the Program tab's own per-block Generate code, planning
replaced by a sentinel. The table records "planned" or the exact refusal
message. tests/fixtures/tool_policy_table_8e2086c.json is this run on
8e2086c (before the tool policy); run it on a later commit and compare the
two files to see any accept / refuse or message change through the GUI.

Format: the four axes (types, qs, geometries, kinds), the distinct results
("planned" first), and one index into them per case in case_keys() order.
"""

import argparse
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cases", default=os.path.join(HERE, "..", "..", "tests", "integration",
                                                    "tool_policy_cases.py"))
    args = ap.parse_args()
    repo = os.path.abspath(args.repo)
    cases_path = os.path.abspath(args.cases)
    sys.path.insert(0, repo)
    os.chdir(repo)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import logging
    logging.disable(logging.CRITICAL)
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    spec = importlib.util.spec_from_file_location("tool_policy_cases", cases_path)
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    for obj, name, value in cases.planning_stubs():
        setattr(obj, name, value)
    from gui.program_tab import ProgramTab
    tab = ProgramTab()
    results, index = ["planned"], {"planned": 0}
    out = []
    for key in cases.case_keys():
        r = cases.gui_result(tab, key)
        out.append(index.setdefault(r, len(results)))
        if out[-1] == len(results):
            results.append(r)
    tab.close()
    tab.deleteLater()
    app.processEvents()
    commit = subprocess.run(["git", "-C", repo, "describe", "--always", "--dirty"],
                            capture_output=True, text=True).stdout.strip()
    table = {"commit": commit,
             "axes": {"types": list(cases.TOOL_TYPES), "qs": list(range(1, 10)),
                      "geometries": list(cases.GEOMETRIES), "kinds": list(cases.BLOCKS)},
             "results": results, "cases": out}
    # one line per (type, Q): its geometries x kinds
    row = len(cases.GEOMETRIES) * len(cases.BLOCKS)
    rows = ",\n".join("  " + json.dumps(out[i:i + row]) for i in range(0, len(out), row))
    head = json.dumps({k: v for k, v in table.items() if k != "cases"}, indent=1,
                      ensure_ascii=False)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(head[:-2] + ',\n "cases": [\n' + rows + "\n ]\n}\n")
    planned = sum(1 for i in out if i == 0)
    print(f"{commit}: {len(out)} cases, {planned} planned, {len(out) - planned} refused, "
          f"{len(results)} distinct results")
    return 0


if __name__ == "__main__":
    sys.exit(main())
