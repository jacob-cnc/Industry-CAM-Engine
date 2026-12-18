#!/usr/bin/python3 -I
"""REHEARSAL VM ONLY: apply the 'copy' rows of a lathe_backup.py restore plan.

WP4's tooling stops at a dry-run plan (restore-plan); the migration procedure
(phases 5 and 6.1) restores by hand. This helper does that hand step in the
rehearsal so the plan, the copy and the post-restore comparison can be timed
and checked. It is not reviewed migration tooling.

Policy (the rehearsal's reading of qualification inventory-and-rollback.md I3/I4):
files TRACKED by git in the target checkout stay at the approved commit (D2), so
the Bookworm-era copies of the INI, HAL, custom.hal and launchers are NOT copied
over it. The one exception is tool.tbl: the live table is restored (I1, I4).
Every row is reported, with the decision, as JSON.

    restore_apply.py PLAN.json EXTRACTED_ARCHIVE_ROOT CONFIG_DIR OUT.json
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

plan_path, root, config, out = (Path(a) for a in sys.argv[1:5])
plan = json.loads(plan_path.read_text())
if not plan.get("verified"):
    sys.exit("restore_apply: plan is for an unverified archive; refusing")
tracked = set(subprocess.run(["git", "-C", str(config), "ls-files", "-z"], check=True,
                             capture_output=True).stdout.decode().split("\0")) - {""}
home = Path(plan["targets"]["home"])
report = []
for e in plan["entries"]:
    row = {k: e.get(k) for k in ("item", "restore", "action", "target", "critical")}
    tgt = Path(e["target"])
    if e["restore"] != "copy":
        row["decision"] = f"not copied ({e['restore']})"
    elif e["action"] == "identical":
        row["decision"] = "already identical"
    elif e["action"] not in ("create", "differs"):
        row["decision"] = f"REFUSED: {e['action']}"
    else:
        rel = os.path.relpath(tgt, config) if tgt.is_relative_to(config) else None
        if rel in tracked and e["item"] != "config.tool-table":
            row["decision"] = "kept approved-commit version (tracked in D2; I3)"
        elif not tgt.is_relative_to(home) and not tgt.is_relative_to(config):
            row["decision"] = "REFUSED: outside home"
        else:
            src = root / e["archive_path"]
            tgt.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, tgt)
            row["decision"] = "copied"
    report.append(row)
out.write_text(json.dumps(report, indent=1) + "\n")
counts = {}
for r in report:
    counts[r["decision"]] = counts.get(r["decision"], 0) + 1
for k, v in sorted(counts.items()):
    print(f"{v:4d}  {k}")
refused = [r for r in report if r["decision"].startswith("REFUSED")]
for r in report:
    if r["decision"].startswith(("kept", "REFUSED")):
        print(f"  {r['decision']}: {r['target']}")
sys.exit(1 if refused else 0)
