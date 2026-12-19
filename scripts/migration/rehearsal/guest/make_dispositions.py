#!/usr/bin/python3 -I
"""REHEARSAL VM ONLY: write a dispositions file for every difference that
lathe_backup.py restore-plan --qualify says needs one (manual differences,
live files D2 differs from, uncaptured symlinks), each tied to the exact
current target hash. In the rehearsal nobody reviews them: every entry says
so in "by". On the lathe each one is an owner decision (procedure 6.1).

    make_dispositions.py PLAN.json OUT.json
"""
import json
import sys

plan = json.load(open(sys.argv[1], encoding="utf-8"))
BY = "WP6 rehearsal (VM, not owner review)"
out = []
for e in plan["entries"]:
    mode, act = e.get("restore"), e.get("action", "")
    need = None
    if mode == "evidence" or e.get("ownership_unverified"):
        continue
    if act == "symlink-not-captured":
        need = "recorded symlink not captured"
    elif mode == "deploy" and act == "matches-deploy" and e.get("live_differs_from_deploy"):
        need = "live file differs from D2; D2 version kept"
    elif mode == "manual" and act != "identical" and not act.startswith("conflict") and act != "unreadable":
        need = f"manual item {act}"
    if need:
        out.append({"target": e["target"], "target_sha256": e.get("target_sha256"),
                    "reason": f"rehearsal: {need} ({e.get('item')})", "by": BY})
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
print(f"{len(out)} dispositions written (rehearsal, not owner review)")
for d in out:
    print(f"  {d['target']}  {d['reason']}")
