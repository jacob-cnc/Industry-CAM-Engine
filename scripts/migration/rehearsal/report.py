"""Summarise a WP6 rehearsal run: phase timings, gaps, and the checks that compare.

    python3 -I report.py EVIDENCE_DIR > report.md
"""
import json
import sys
from pathlib import Path

ev = Path(sys.argv[1])


def read(rel, limit=40):
    p = ev / rel
    if not p.exists():
        return "(missing)"
    lines = p.read_text(errors="replace").splitlines()
    return "\n".join(lines[:limit])


rows = [json.loads(line) for line in (ev / "timings.jsonl").read_text().splitlines() if line.strip()] \
    if (ev / "timings.jsonl").exists() else []
print("# WP6 migration rehearsal run\n")
print("VM and container evidence only: not realtime, latency, HAL-on-hardware, Mesa or machine qualification.\n")
print("## Source\n\n```\n" + read("source.txt") + "\n```\n")
print("## Phase timings (runner wall clock)\n")
print("| Phase | Seconds | Minutes | Status |\n|---|---:|---:|---|")
for r in rows:
    print(f"| {r['phase']} | {r['seconds']:.0f} | {r['seconds'] / 60:.1f} | {'ok' if r['status'] == 0 else 'FAIL ' + str(r['status'])} |")
gaps = []
for g in sorted(ev.rglob("gaps.txt")):
    gaps += [f"{g.parent.name}: {line}" for line in g.read_text().splitlines() if line.strip()]
print("\n## Gaps the scripts detected\n")
print("\n".join(f"- {g}" for g in gaps) if gaps else "- none flagged by the scripts (see rehearsal.md for reviewed gaps)")
for title, rel in [
    ("Fresh Debian 13 netinst, before the kit", "trixie/fresh-netinst.txt"),
    ("After reboot (3.4, 7.1-7.4)", "trixie/after-reboot.txt"),
    ("Restore (phases 5, 6.1)", "trixie/restore-apply.txt"),
    ("Kit interruption and recovery", "failures/kit-interrupt.txt"),
    ("Venv interruption", "failures/venv-interrupt.txt"),
    ("Suite (6.4 / 7.13)", "trixie/phase-notes.txt"),
    ("HAL smoke (VM, not machine)", "trixie/hal-smoke.txt"),
    ("Inventory before (Bookworm)", "inventory-before.txt"),
    ("Inventory after (Trixie)", "trixie/inventory-after.txt"),
    ("Inventory after rollback", "inventory-rollback.txt"),
    ("Raw image (1.3)", "image.txt"),
    ("Source identity record (1.4 EXPECT_BYTES)", "source-identity.txt"),
    ("Restore refusals (1.4, target hashed before/after)", "restore-refusals.txt"),
    ("Raw restore to a larger spare (1.4)", "restore.txt"),
    ("Phase 0 tarball (3.3)", "phase0-tarball.txt"),
    ("Checkout staging (3.3)", "trixie/stage-checkout.txt"),
    ("Post-kit git checks (3.3)", "trixie/checkout-verify.txt"),
    ("Post-kit git check refusals (3.3)", "trixie/checkout-refusals.txt"),
    ("3.1 checks", "trixie/checks31.txt"),
    ("Phase 4 checks", "trixie/phase4-checks.txt"),
    ("Phase 5 items (SSH host keys)", "trixie/phase5-items.txt"),
]:
    print(f"\n### {title}\n\n```\n{read(rel)}\n```")
