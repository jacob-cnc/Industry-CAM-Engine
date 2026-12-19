"""REHEARSAL ONLY: judge the Trixie I1-I6 rows against the phase 1 rows, by the
rules of qualification/inventory-and-rollback.md (I3 = D2, I4 = HEAD D2 with
git status exit 0 and at most ' M tool.tbl' and '?? commissioning_state.json',
tool.tbl hash = I1).   compare_inventory.py BEFORE AFTER"""
import sys

def rows(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        k, _, v = line.rstrip("\n").partition(" ")
        if k[:1] == "I" and k[1:].isdigit():
            out[k] = v
    return out

b, a = rows(sys.argv[1]), rows(sys.argv[2])
bad = 0
def verdict(k, ok, why):
    global bad
    bad += not ok
    print(f"{k} {'PASS' if ok else 'FAIL'} {why}")

for k in ("I1", "I2", "I5", "I6"):
    verdict(k, k in a and a.get(k) == b.get(k), "equal to phase 1" if a.get(k) == b.get(k) else f"before={b.get(k)!r} after={a.get(k)!r}")
verdict("I3", "worktree =D2" in a.get("I3", ""), a.get("I3", "missing"))
i4 = a.get("I4", "")
st = i4.split(" status: ", 1)[1].rsplit(" tool.tbl ", 1)[0] if " status: " in i4 else "?"
lines = [x for x in st.split("|") if x]
tool_ok = i4.rsplit(" tool.tbl ", 1)[-1] == b.get("I1", "").split()[1] if b.get("I1") else False
ok = "status-exit 0" in i4 and all(x in (" M tool.tbl", "?? commissioning_state.json") for x in lines) and tool_ok
verdict("I4", ok, f"status lines {lines}, tool.tbl hash = I1: {tool_ok}")
sys.exit(1 if bad else 0)
