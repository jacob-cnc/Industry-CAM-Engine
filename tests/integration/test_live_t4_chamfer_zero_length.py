"""Gate packet 30.x on the LIVE T4, with zero-length moves in the contour.

The case Codex asked for before packet steps 30.x / 32.x may count as machine
coverage of the comp_contour.py integration (WP7, gate-queue.md section 5):
the collinear chamfer entry together with a straight move that goes nowhere.

* The live T4 is a VNMG, D0.064000 (nose R.032), I93 J128, Q2 - NOT the
  repository's CNMG R.016 (docs/migration/machine-state.md; session note
  2026-11-19; PR #30 comment 7792956246). On it the 45 deg face chamfer of 30.1
  predicts a .0020 face-edge sliver, so the pass takes the COLLINEAR fallback.
  This row is written out here from those records; it is a fixture, not a copy
  of the lathe's file, and it does not replace the live table at the Gate.
* build123d 0.11 hands back duplicated points (FEEDs ~3e-10" long). They are
  injected into every contour pass the comp planner sees, exactly duplicated
  and 3e-10 off.

Expected (PR #30 comment 7792956246, regenerated on the live table):

    G01 X0.9520 Z0.0740  ; Contour approach: feed in to entry X (comp off)
    G42  ; Cutter comp on (TNR=0.0320)
    G01 X1.1000 Z0.0000  ; Comp entry move (in air, in line with the first cut)

plus the Generate note naming the .0020 sliver. With the duplicates the program
must be the same, byte for byte apart from generation-time comments, and
LinuxCNC's rs274 must run it to the end with no gouge and nothing left.

A regression here shows at the lathe in packet steps 30.3 (the comp-off feed
in to X0.9520 Z0.0740), 30.5 / 30.7 (the entry runs X0.9520 -> X1.1000 along
the chamfer line, as corrected), and 30.11 (the ~.002 face-edge sliver).
"""
import re

import pytest

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from tests.unit.test_comp_chamfer_entry_zero_length import _with_dups

LIVE_T4 = ToolDef(4, 0.032, 35.0, 0.0, ToolOrientation(2), ToolDirection.RIGHT,
                  ToolType.TURNING, description="VNMG", front_angle=93.0, back_angle=128.0)
ENTRY = ["G01 X0.9520 Z0.0740  ; Contour approach: feed in to entry X (comp off)",
         "G42  ; Cutter comp on (TNR=0.0320)",
         "G01 X1.1000 Z0.0000  ; Comp entry move (in air, in line with the first cut)"]


def _generate(allow, inject, monkeypatch):
    import planners.comp_contour as comp
    from outputs.gcode_writer import GCodeWriter
    from pipeline.model_builder import build_from_fields
    from pipeline.pipeline import execute

    real = comp.plan_comp_contour
    if inject is not None:
        def with_dups(moves, start, *a, **k):
            return real(_with_dups(list(moves), "all", inject), start, *a, **k)
        monkeypatch.setattr(comp, "plan_comp_contour", with_dups)
    else:
        monkeypatch.setattr(comp, "plan_comp_contour", real)
    seg = lambda x, z: {"type": "line", "x": x, "z": z}
    # Packet 30.1: stock 1.4, X1.1 Z0 -> X1.2 Z-.05 -> X1.2 Z-.6, Z start .05.
    p, s, r, f = build_from_fields(
        segments=[seg(1.1, 0.0), seg(1.2, -0.05), seg(1.2, -0.6)], stock_dia=1.4,
        x_start=1.4, z_start=0.05, z_end=-0.6, mode="od", pilot_hole_dia=0.0,
        doc_dia=0.04, feed=0.006, strategy="staircase", fin_allowance=allow,
        peck_enabled=False, peck_length=None, spindle_rpm=800, finish_passes=1,
        finish_feed=0.003, tool_def=LIVE_T4)
    res = execute(p, s, LIVE_T4, r, f)
    assert res.plan_result is not None, [v.message for v in res.validations]
    writer = GCodeWriter()
    code = writer.write(res.plan_result)
    return res, code, writer.notes


class _FixedClock:
    """outputs.engine_version's datetime with now() pinned: the two generations
    compared must not straddle a minute in the Engine header. The writer and
    its branch@sha identity stay real (PR #73 review)."""
    class datetime:
        @staticmethod
        def now():
            import datetime as _dt
            return _dt.datetime(2026, 1, 1, 12, 0, 0)


# The one comment allowed to differ between two generations: the time taken.
_GENERATION_TIME = re.compile(r"; Generation time: \d+\.\d ms")


def _body(code):
    """The program without line numbers, less the generation-time comment."""
    lines = [ln.split("N", 1)[-1].split(" ", 1)[-1] if ln.startswith("N") else ln
             for ln in code.splitlines()]
    return [ln for ln in lines if not _GENERATION_TIME.fullmatch(ln)]


@pytest.mark.parametrize("allow", (0.0, 0.010))          # 30.1 and 30.13
@pytest.mark.parametrize("eps", (0.0, 3.0e-10))
def test_live_t4_collinear_entry_is_unchanged_by_zero_length_moves(allow, eps, monkeypatch):
    import outputs.engine_version as ev
    monkeypatch.setattr(ev, "datetime", _FixedClock)
    res, clean, notes = _generate(allow, None, monkeypatch)
    _r, dup, dup_notes = _generate(allow, eps, monkeypatch)
    assert _body(dup) == _body(clean)
    assert dup_notes == notes
    passes = list(res.plan_result.cleanup_passes) + list(res.plan_result.finish_passes)
    assert passes and all(p.comp_contour.collinear for p in passes)
    assert sum("0.0020 sliver at the face edge" in n for n in notes) == len(passes)
    if allow == 0.0:
        body = _body(clean)
        i = body.index(ENTRY[0])
        assert body[i:i + 3] == ENTRY


@pytest.mark.needs_rs274
@pytest.mark.parametrize("allow", (0.0, 0.010))
@pytest.mark.parametrize("eps", (None, 0.0, 3.0e-10))
def test_live_t4_with_zero_length_moves_runs_clean_in_linuxcnc(allow, eps, monkeypatch):
    from validation.cut_regions import compute_sections, run_rs274
    from validation.rapid_collision import check_rapids, operator_findings

    res, code, _notes = _generate(allow, eps, monkeypatch)
    out = run_rs274(code, [LIVE_T4])
    assert "PROGRAM_END" in out
    assert "cannot be reached" not in out
    errors, _ = operator_findings(check_rapids(code, res.plan_result))
    assert errors == [], errors
    sections = compute_sections(code, res.plan_result)
    assert sections.gouge.is_empty, sections.notes
    assert sections.not_removed.is_empty, sections.notes
    assert sections.ok, sections.notes
