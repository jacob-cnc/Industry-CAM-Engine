#!/usr/bin/python3 -I
"""REHEARSAL VM ONLY: write a dispositions file for every difference that
lathe_backup.py restore-plan --qualify says needs one (manual differences,
live files D2 differs from, uncaptured symlinks), each tied to the exact
current target hash. In the rehearsal nobody reviews them: every entry says
so in "by". On the lathe each one is an owner decision (procedure 6.1).

    make_dispositions.py PLAN.json OUT.json
    make_dispositions.py --expected-existing R6_PLAN.json OUT.json
        (R6 lathe_restore.py: the files a fresh install already holds that the
        apply refused as "unexpected existing content", same format)
"""
import json
import re
import sys

BY = "WP6 rehearsal (VM, not owner review)"
if sys.argv[1] == "--expected-existing":
    r6 = json.load(open(sys.argv[2], encoding="utf-8"))
    out = []
    for r in r6["apply_plan"]["refused"]:
        m = re.search(r"unexpected existing content at (.+) \(sha256 ([0-9a-f]{64})\)", r)
        if m:
            out.append({"target": m.group(1), "target_sha256": m.group(2),
                        "reason": "rehearsal: present on the fresh Debian 13 install, replaced by the capture", "by": BY})
    json.dump(out, open(sys.argv[3], "w", encoding="utf-8"), indent=1)
    print(f"{len(out)} expected-existing entries written (rehearsal, not owner review)")
    for d in out:
        print(f"  {d['target']}")
    sys.exit(0)
plan = json.load(open(sys.argv[1], encoding="utf-8"))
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
