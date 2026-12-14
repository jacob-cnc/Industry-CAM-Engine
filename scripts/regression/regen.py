#!/usr/bin/env python3
"""Regenerate saved programs exactly as the GUI's Generate button does, headless.

For every program (.json saved by the Program tab) this loads it into a real
ProgramTab (Qt offscreen: a saved file becomes blocks through the tab's
fields), resolves tools from a tool table, runs what Generate runs,
`pipeline.program.generate_program(**tab.program_inputs())` (a checkout
before audit 3.1: `_on_generate_clicked()`), and records what came out:

    OUT/<name>.ngc            the program handed on to Edit/Run, byte for byte the GUI's
    OUT/<name>.result.json    outcome, notes, check errors, and the cut sections that the
                              GUI shades (face / rough / cleanup / finish / finished /
                              uncut / gouge / not_removed) as rings in (z, r), plus areas

The cut sections come from LinuxCNC's own interpreter (rs274) through
validation/cut_regions.py: the nose circle and insert wedge swept along the path
LinuxCNC will really run. That is the machinist-level record compare.py uses.

Nothing here talks to the machine. Refuses to run while LinuxCNC is up (the
test-suite rule: heavy work next to the realtime thread froze the PC).

usage: regen.py [--repo DIR] --tool-table TBL --out DIR prog.json [prog.json ...]
       --repo: the checkout whose code generates (default: this one), e.g. a
               detached worktree of main for the baseline.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _refuse_if_linuxcnc_up() -> None:
    for name in ("milltask", "rtapi_app", "linuxcncsvr"):
        if subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0:
            sys.exit(f"LinuxCNC is running ({name}): shut it down first.")


def _tool_resolver(table_path: str):
    # The tool modules moved pipeline/ -> tools/ on 2026-11-12; this script must also
    # regenerate baselines from checkouts before the move, so use whichever exists.
    import importlib.util
    pkg = "tools" if importlib.util.find_spec("tools.tool_card_data") else "pipeline"
    tool_card_to_tool_def = importlib.import_module(f"{pkg}.tool_card_data").tool_card_to_tool_def
    load_tool_table = importlib.import_module(f"{pkg}.tool_table_io").load_tool_table
    cards = {c.tool_number: c for c in load_tool_table(table_path)}
    return lambda n: tool_card_to_tool_def(cards[n]) if n in cards else None


SECTION_KEYS = ("face", "rough", "cleanup", "finish", "finished", "uncut", "gouge", "not_removed")


def _sections(section_inputs) -> dict:
    """Union per section over all profile blocks, exactly as the GUI shades them,
    from validation/cut_regions.compute_sections. Geometry in radius space (r, z)."""
    # cut_regions moved outputs/ -> validation/ on 2026-11-12; support both checkouts.
    import importlib, importlib.util
    mod = importlib.import_module("validation.cut_regions" if importlib.util.find_spec("validation.cut_regions")
                                  else "outputs.cut_regions")
    compute_sections, CutRegionsUnavailable = mod.compute_sections, mod.CutRegionsUnavailable
    from shapely.ops import unary_union
    parts = {k: [] for k in SECTION_KEYS}
    notes = []
    for gcode_text, plan_result, outlines in section_inputs:
        try:
            sec = compute_sections(gcode_text, plan_result, outlines)
        except CutRegionsUnavailable as exc:
            notes.append(f"sections unavailable: {exc}")
            continue
        for k in SECTION_KEYS:
            parts[k].append(getattr(sec, k))
    return {k: unary_union(v) if v else None for k, v in parts.items()}, notes


def _rapids(section_inputs) -> dict:
    """Rapid-collision summary over all profile blocks (validation/rapid_collision.py,
    loaded from THIS script's checkout so a baseline checkout without it can be checked)."""
    import importlib.util
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "validation", "rapid_collision.py")
    if not os.path.exists(here):
        return {}
    spec = importlib.util.spec_from_file_location("rapid_collision_tool", here)
    rc = importlib.util.module_from_spec(spec)
    sys.modules["rapid_collision_tool"] = rc        # dataclasses look their module up
    spec.loader.exec_module(rc)
    reports = []
    for gcode_text, plan_result, _outlines in section_inputs:
        try:
            reports += rc.check_rapids(gcode_text, plan_result)
        except Exception as exc:                     # report, never hide
            return {"error": f"{type(exc).__name__}: {exc}"}
    return rc.summary(reports)


def _rapid_text(rp) -> str:
    if not rp:
        return "rapids=-"
    if "error" in rp:
        return f"rapids=ERROR({rp['error'][:60]})"
    mc = rp.get("min_clearance")
    return (f"rapid_hits={rp['collisions']}/{rp['rapids']} depth={rp.get('max_depth', 0):.4f} "
            f"min_clear={'-' if mc is None else f'{mc:.4f}'}")


_DIALOGS: list = []


def _record_dialogs() -> None:
    """Headless runs can't click: every QMessageBox the GUI would show is recorded
    (title + text go into the program's notes) and answered with the dialog's own
    default button (No/Cancel-style for questions), never a choice the GUI
    wouldn't make by default. Any other modal dialog is rejected and recorded."""
    from PyQt5.QtWidgets import QMessageBox, QDialog

    def make(kind, fallback):
        def fake(parent, title, text, buttons=None, default=None, *a, **k):
            default = k.get("defaultButton", default)
            _DIALOGS.append(f"[{kind}] {title}: {text}")
            return default if default not in (None, QMessageBox.NoButton) else fallback
        return staticmethod(fake)
    QMessageBox.information = make("information", QMessageBox.Ok)
    QMessageBox.warning = make("warning", QMessageBox.Ok)
    QMessageBox.critical = make("critical", QMessageBox.Ok)
    QMessageBox.question = make("question", QMessageBox.No)

    def reject(self, *a, **k):
        from PyQt5.QtWidgets import QLabel, QTextEdit, QPlainTextEdit
        texts = [w.text() for w in self.findChildren(QLabel) if w.text().strip()]
        texts += [w.toPlainText() for w in self.findChildren((QTextEdit, QPlainTextEdit))
                  if w.toPlainText().strip()]
        body = " | ".join(t.strip().replace("\n", " ") for t in texts)[:1500]
        _DIALOGS.append(f"[dialog] {type(self).__name__} {self.windowTitle()}: {body} (rejected, headless)")
        return QDialog.Rejected
    QDialog.exec_ = reject
    QDialog.exec = reject


def _status(r) -> str:
    """generate_program's outcome in one line (the Program tab words its own)."""
    if r.exception is not None:
        return f"Error ({r.stage}): {r.exception}"
    if r.refusal:
        return r.refusal
    if r.errors:
        return f"Program NOT sent to Edit/Run - {len(r.errors)} problem(s)"
    return f"Program ready - {len(r.blocks)} block(s), {len(r.notes)} note(s)"


def regenerate(program_path: str, resolver, out_dir: str) -> dict:
    from gui.program_tab import ProgramTab, ProgramState
    try:
        from pipeline.program import generate_program
    except ImportError:          # a checkout before audit 3.1: Generate is the button
        generate_program = None
    name = os.path.splitext(os.path.basename(program_path))[0]
    tab = ProgramTab()
    _DIALOGS.clear()
    try:
        tab.set_tool_resolver(resolver)
        with open(program_path) as f:
            tab._load_program_data(json.load(f))
        t0 = time.time()
        if generate_program is not None:
            # The tab only loads the file: a saved program becomes blocks through
            # its fields (that round trip changes the shown block's values).
            r = generate_program(**tab.program_inputs())
            dt = time.time() - t0
            code = r.gcode if r.ready else ""
            section_inputs = r.section_inputs
            outcome = {"status": _status(r), "notes": list(r.notes),
                       "errors": list(r.errors), "refusal": r.refusal or (
                           f"{type(r.exception).__name__}: {r.exception}"
                           if r.exception is not None else "")}
        else:
            tab.set_state(ProgramState.READY)
            tab._on_generate_clicked()
            dt = time.time() - t0
            code = getattr(tab, "_last_gcode_text", None) or ""
            section_inputs = getattr(tab, "_section_inputs", [])
            outcome = {"status": tab._status_label.text(),
                       "notes": list(getattr(tab, "_generate_notes", []))}
        sections, sec_notes = _sections(section_inputs)
        outcome["notes"] += sec_notes
        result = {
            "program": program_path,
            **outcome,
            "dialogs": list(_DIALOGS),
            "generated": bool(code),
            "seconds": round(dt, 2),
            "rapids": _rapids(section_inputs),
            "areas": {k: (g.area if g is not None else None) for k, g in sections.items()},
            "wkt": {k: (g.wkt if g is not None else None) for k, g in sections.items()},
        }
    finally:
        tab.close()
        tab.deleteLater()
    with open(os.path.join(out_dir, name + ".ngc"), "w") as f:
        f.write(code)
    with open(os.path.join(out_dir, name + ".result.json"), "w") as f:
        json.dump(result, f, indent=1, default=lambda o: list(o) if isinstance(o, tuple) else str(o))
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=REPO, help="checkout whose code generates")
    ap.add_argument("--tool-table", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("programs", nargs="+")
    a = ap.parse_args()
    _refuse_if_linuxcnc_up()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_FONT_DPI", "96")
    repo = os.path.abspath(a.repo)
    programs = [os.path.abspath(p) for p in a.programs]
    out = os.path.abspath(a.out)
    table = os.path.abspath(a.tool_table)
    sys.path.insert(0, repo)
    os.chdir(repo)
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])          # noqa: F841 (keeps Qt alive)
    _record_dialogs()
    os.makedirs(out, exist_ok=True)
    resolver = _tool_resolver(table)
    import gui.program_tab as _pt
    print(f"generating with {os.path.dirname(os.path.dirname(_pt.__file__))}")
    bad = 0
    for p in programs:
        r = regenerate(p, resolver, out)
        flag = "OK " if r["generated"] else "BAD"
        bad += not r["generated"]
        a_ = {k: (v or 0.0) for k, v in r["areas"].items()}
        print(f"{flag} {os.path.basename(p)}: {r['seconds']}s  gouge={a_.get('gouge', 0):.2e} "
              f"not_removed={a_.get('not_removed', 0):.2e}  {_rapid_text(r.get('rapids'))}  "
              f"notes={len(r['notes'])} dialogs={len(r['dialogs'])}  | {r['status'][:90]}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
