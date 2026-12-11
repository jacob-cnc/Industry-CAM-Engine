"""One tool-capability policy, enforced in the pipeline (audit 2026-12-10 item 1.3).

Before it, the tool-suitability refusals lived only in the Program tab:
pipeline.execute on an OD profile with a Q3 boring bar, or with a Q2 tool
with no edge angles, returned SUCCESS with no error. These tests hold:

- any caller of pipeline.execute gets the refusal, before anything is planned
  (profile and facing-only blocks);
- the policy gives exactly the Program tab's accept / refuse results and
  messages on 8e2086c, for every Tools-tab type x Q1-Q9 x five tool-table
  geometries x every block kind (tests/fixtures/tool_policy_table_8e2086c.json,
  captured with scripts/regression/tool_policy_table.py);
- the Program tab itself still gives that table.
"""

import json
from dataclasses import replace

import pytest
from PyQt5.QtWidgets import QApplication

import tests.integration.tool_policy_cases as cases
from models.profile import MachiningMode
from models.tool_policy import (
    check_drill_tool,
    check_facing_only_tool,
    check_groove_tool,
    check_profile_tool,
    check_thread_tool,
)
from models.validation import PipelineStatus
from pipeline.model_builder import build_from_fields
from pipeline.pipeline import execute
from tests.fixture_paths import TESTS_DIR
from tests.integration.test_tool_reach import BAR, CNMG, _rows
from tools.tool_card_data import TOOL_TYPES

_app = QApplication.instance() or QApplication([])
TABLE = f"{TESTS_DIR}/fixtures/tool_policy_table_8e2086c.json"


def _table():
    with open(TABLE, encoding="utf-8") as f:
        t = json.load(f)
    flat = [t["results"][i] for row in t["cases"] for i in row]
    return t, dict(zip(map(cases.key_text, cases.case_keys()), flat, strict=True))


_NO_SIZE = "refused: T7 has no insert shape/size on its tool card"


def _expected_now(key, value):
    """The 8e2086c table with the one rule audit 1.2 removed (owner ruling
    2026-12-11): a facing-only block's tool without an insert size is no
    longer refused for that alone - its body is the edge-angle envelope
    (validation/tool_body). Those cases get the next rule's answer, the
    profile-tool check; every other case is unchanged."""
    if not value.startswith(_NO_SIZE):
        return value
    mode = MachiningMode.ID if key[3] == "id_facing" else MachiningMode.OD
    check = check_profile_tool(cases.tool_def(*key[:3]), mode, cases.LABEL, "roughing")
    return "planned" if check.ok else f"refused: {check.text}"


def test_audit_12_changes_only_the_no_size_facing_rule():
    _t, expected = _table()
    keys = {cases.key_text(k): k for k in cases.case_keys()}
    changed = [k for k, v in expected.items() if _expected_now(keys[k], v) != v]
    assert changed and all(k.endswith(("|od_facing", "|id_facing")) for k in changed)
    assert len(changed) == sum(1 for v in expected.values() if v.startswith(_NO_SIZE))


def test_the_table_covers_every_tools_tab_type_and_block_kind():
    t, expected = _table()
    assert t["axes"] == {"types": list(TOOL_TYPES), "qs": list(range(1, 10)),
                         "geometries": list(cases.GEOMETRIES), "kinds": list(cases.BLOCKS)}
    assert len(expected) == len(cases.case_keys()) == 6750
    # every rule fires somewhere, and some of every block kind is accepted
    for kind in cases.BLOCKS:
        got = [v for k, v in expected.items() if k.endswith("|" + kind)]
        assert "planned" in got and any(v.startswith("refused: ") for v in got), kind


def _groove_width(kind):
    p = cases.BLOCKS[kind][1]
    return abs(float(p["z_start"]) - float(p["z_end"]))


def _policy(tool, kind):
    """What the policy says for this block kind, as the Program tab shows it."""
    label = cases.LABEL
    if kind in ("od_profile", "id_profile"):
        mode = MachiningMode.ID if kind == "id_profile" else MachiningMode.OD
        check = check_profile_tool(tool, mode, label, "roughing")
    elif kind in ("od_facing", "id_facing"):
        mode = MachiningMode.ID if kind == "id_facing" else MachiningMode.OD
        check = check_facing_only_tool(tool, mode)
        if check.ok:
            check = check_profile_tool(tool, mode, label, "roughing")
    elif kind in ("od_groove", "parting", "id_groove"):
        check = check_groove_tool(tool, label, kind == "id_groove", _groove_width(kind))
    elif kind in ("od_thread", "id_thread"):
        check = check_thread_tool(tool, label, kind == "id_thread")
    else:
        check = check_drill_tool(tool)
        return "planned" if check.ok else f"refused: Drilling block '{label}': {check.text}"
    return "planned" if check.ok else f"refused: {check.text}"


def test_the_policy_gives_the_8e2086c_program_tab_table():
    _t, expected = _table()
    wrong = []
    for key in cases.case_keys():
        got = _policy(cases.tool_def(*key[:3]), key[3])
        want = _expected_now(key, expected[cases.key_text(key)])
        if got != want:
            wrong.append((cases.key_text(key), want[:120], got[:120]))
    assert not wrong, f"{len(wrong)} cases differ, e.g. {wrong[:3]}"


def test_the_program_tab_still_gives_the_8e2086c_table(monkeypatch):
    from gui.program_tab import ProgramTab
    for obj, name, value in cases.planning_stubs():
        monkeypatch.setattr(obj, name, value)
    _t, expected = _table()
    tab = ProgramTab()
    try:
        wrong = [(cases.key_text(k), want[:120], got[:120])
                 for k in cases.case_keys()
                 if (got := cases.gui_result(tab, k))
                 != (want := _expected_now(k, expected[cases.key_text(k)]))]
    finally:
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    assert not wrong, f"{len(wrong)} cases differ, e.g. {wrong[:3]}"


# --------------------------------------------------------------------------
# The planners' own entries, no GUI (PR #38 review): every groove, thread and
# drilling case of the table, called straight into the planner entry the
# Program tab uses. A refused tool raises the table's message before any
# planning; an accepted one reaches planning (a sentinel).
# --------------------------------------------------------------------------

_DIRECT_KINDS = ("od_groove", "id_groove", "parting", "od_thread", "id_thread", "drilling")
_DRILL_PREFIX = f"refused: Drilling block '{cases.LABEL}': "


def _direct(monkeypatch, key):
    """What the planner entry does with this case: "planned" (it reached
    planning) or "refused: <message>" (ValueError before planning)."""
    import copy

    import planners.drilling_planner as dp
    import planners.grooving_planner as gp
    import planners.threading_planner as tp
    from models import thread_data
    from models.program import DrillingParams, GroovingParams
    for obj, name in ((gp.GroovingPlanner, "corner_plunge_positions"), (tp, "ThreadPlan"),
                      (dp.DrillingPlanner, "_validate")):
        monkeypatch.setattr(obj, name, cases._reached)
    tool = cases.tool_def(*key[:3])
    kind = key[3]
    data = copy.deepcopy(cases.BLOCKS[kind][1])
    try:
        if kind in ("od_groove", "id_groove", "parting"):
            params = GroovingParams(
                groove_type=data["groove_type"], is_internal=kind == "id_groove",
                z_start=data["z_start"], z_end=data["z_end"], groove_depth=data["groove_depth"],
                start_diameter=data["start_diameter"], peck_enabled=data["peck_enabled"],
                peck_depth=data["peck_depth"], peck_retract=data["peck_retract"],
                feed=data["feed"], spindle_rpm=data["spindle_rpm"], tool_number=cases.TOOL_N,
                blade_width=tool.blade_width)
            gp.groove_plunges(params, tool, cases.LABEL)
        elif kind in ("od_thread", "id_thread"):
            internal = kind == "id_thread"
            fields, _notes = thread_data.from_saved(data, internal)
            params = thread_data.params_from_fields(fields, internal)
            tp.ThreadingPlanner().plan_thread(params, 1.0, 10.0, tool=tool,
                                              block_label=cases.LABEL)
        else:
            dp.DrillingPlanner().plan(DrillingParams.from_saved(data, cases.TOOL_N), tool)
    except cases.Reached:
        return "planned"
    except ValueError as exc:
        return (_DRILL_PREFIX if kind == "drilling" else "refused: ") + str(exc)
    return "planned"


def test_planner_entries_refuse_every_refused_tool_before_planning(monkeypatch):
    _t, expected = _table()
    keys = [k for k in cases.case_keys() if k[3] in _DIRECT_KINDS]
    assert len(keys) == 4050
    wrong = [(cases.key_text(k), expected[cases.key_text(k)][:120], got[:120])
             for k in keys if (got := _direct(monkeypatch, k)) != expected[cases.key_text(k)]]
    assert not wrong, f"{len(wrong)} cases differ, e.g. {wrong[:3]}"
    refused = sum(1 for k in keys if expected[cases.key_text(k)] != "planned")
    assert refused > 3000          # every refused tool type of every kind is in it


def test_no_planner_entry_plans_without_a_tool(monkeypatch):
    """PR #38 re-review: the only groove, thread and drilling planning entries
    are groove_plunges, plan_thread and DrillingPlanner.plan; each needs a tool
    (plan_thread's is keyword-only, with no default) and refuses None before
    planning. The tool-less GroovingPlanner.plan / ThreadingPlanner.plan are
    gone."""
    import copy

    import planners.drilling_planner as dp
    import planners.grooving_planner as gp
    import planners.threading_planner as tp
    from models import thread_data
    from models.program import DrillingParams, GroovingParams
    for obj, name in ((gp.GroovingPlanner, "corner_plunge_positions"), (tp, "ThreadPlan"),
                      (dp.DrillingPlanner, "_validate")):
        monkeypatch.setattr(obj, name, cases._reached)
    assert not hasattr(gp.GroovingPlanner, "plan") and not hasattr(tp.ThreadingPlanner, "plan")
    g = copy.deepcopy(cases.BLOCKS["od_groove"][1])
    groove = GroovingParams(
        groove_type=g["groove_type"], is_internal=False, z_start=g["z_start"],
        z_end=g["z_end"], groove_depth=g["groove_depth"], start_diameter=g["start_diameter"],
        peck_enabled=False, peck_depth=0.03, peck_retract=0.01, feed=0.002, spindle_rpm=600,
        tool_number=cases.TOOL_N, blade_width=0.05)
    fields, _n = thread_data.from_saved(copy.deepcopy(cases.BLOCKS["od_thread"][1]), False)
    thread = thread_data.params_from_fields(fields, False)
    drill = DrillingParams.from_saved(cases.BLOCKS["drilling"][1], cases.TOOL_N)
    with pytest.raises(TypeError, match="tool"):
        tp.ThreadingPlanner().plan_thread(thread)          # no tool argument at all
    for call in (lambda: gp.groove_plunges(groove, None),
                 lambda: tp.ThreadingPlanner().plan_thread(thread, tool=None),
                 lambda: dp.DrillingPlanner().plan(drill, None)):
        with pytest.raises(ValueError, match="can't be planned without a tool"):
            call()


def test_drilling_planner_refuses_a_handed_turning_tool():
    """The reviewer's probe: at 69230c8 this planned three moves."""
    from models.program import DrillingParams
    from planners.drilling_planner import DrillingPlanner
    tool = cases.tool_def("Turning RH", 2, "full")
    params = DrillingParams.from_saved(cases.BLOCKS["drilling"][1], cases.TOOL_N)
    with pytest.raises(ValueError, match=r"^T7 is a turning tool and can't drill on center"):
        DrillingPlanner().plan(params, tool)


# --------------------------------------------------------------------------
# The reviewer's probe: pipeline.execute, no GUI
# --------------------------------------------------------------------------

@pytest.fixture
def no_planning(monkeypatch):
    """Fail the test if the pipeline starts planning (zones or face passes)."""
    import pipeline.pipeline as pp

    def _planned(*_a, **_k):
        raise AssertionError("planning ran before the tool was refused")
    monkeypatch.setattr(pp, "build_zones", _planned)
    monkeypatch.setattr(pp.FacePlanner, "plan_rect", _planned)
    monkeypatch.setattr(pp, "validate_profile", _planned)


def _od_inputs(tool):
    return build_from_fields(
        segments=_rows(0.6, (0.6, -0.4), (1.0, -0.4), (1.0, -1.0)), stock_dia=1.4,
        x_start=1.4, z_start=0.05, z_end=-1.0, stock_back_z=None, mode="od",
        pilot_hole_dia=0.0, doc_dia=0.06, feed=0.008, strategy="staircase",
        fin_allowance=0.004, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False,
        tool_def=tool, x_park=3.0, z_park=1.0, corner_breaks=[])


def _refusal(result):
    assert result.status == PipelineStatus.BLOCKED_BY_ERROR
    assert result.plan_result is None
    errors = [v for v in result.validations if v.severity.value == "error"]
    assert len(errors) == 1 and errors[0].category == "safety"
    return f"{errors[0].message} {errors[0].recommendation}"


def test_pipeline_refuses_a_boring_bar_on_an_od_profile(no_planning):
    p, s, r, f = _od_inputs(BAR)
    msg = _refusal(execute(p, s, BAR, r, f, block_label="OD shaft"))
    assert msg == ("T1 (roughing) is an inside/boring tool (Q3) but block 'OD shaft' is an "
                   "OD profile. Choose an OD turning tool.")


def test_pipeline_refuses_a_tool_without_edge_angles(no_planning):
    flat = replace(CNMG, front_angle=0.0, back_angle=0.0)
    p, s, r, f = _od_inputs(flat)
    msg = _refusal(execute(p, s, flat, r, f))
    assert msg.startswith("T4 (roughing) has no edge angles in the tool table (I and J are 0)")
    assert "block 'profile'" in msg      # the default block label


def test_pipeline_checks_the_finishing_tool_too(no_planning):
    p, s, r, f = _od_inputs(CNMG)
    msg = _refusal(execute(p, s, CNMG, r, f, finish_tool=replace(BAR, tool_number=9)))
    assert msg.startswith("T9 (finishing) is an inside/boring tool (Q3)")


def test_pipeline_refuses_an_od_tool_in_an_id_profile(no_planning):
    p, s, r, f = build_from_fields(
        segments=_rows(0.8, (0.8, -0.3), (0.6, -0.3), (0.6, -0.8)), stock_dia=1.5,
        x_start=0.4, z_start=0.05, z_end=-0.8, stock_back_z=None, mode="id",
        pilot_hole_dia=0.4, doc_dia=0.06, feed=0.008, strategy="staircase",
        fin_allowance=0.004, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False,
        tool_def=BAR, x_park=3.0, z_park=1.0, corner_breaks=[])
    msg = _refusal(execute(p, s, CNMG, r, f))
    assert msg.startswith("T4 (roughing) is an OD tool: its orientation Q2")


def test_pipeline_refuses_a_facing_only_tool_before_planning(no_planning):
    """A facing-only block built for a good tool, executed with one whose
    corner points at the tailstock (Q1): refused by the pipeline itself."""
    from models.params import FacingParams
    from tools.tool_card_data import tool_card_to_tool_def
    good = tool_card_to_tool_def(cases.card("Turning RH", 2, "full"))
    facing = FacingParams(face_roughing=True, finish_with_facing=True, stock_face_z=0.05,
                          face_limit_x=0.0, approach_x=1.0, approach_z=0.1, profile=False,
                          rect_x_start=1.0, rect_x_end=0.0, rect_z_start=0.05, rect_z_end=0.0)
    p, s, r, f = build_from_fields(
        segments=[], stock_dia=1.0, x_start=1.0, z_start=0.1, z_end=0.0, stock_back_z=None,
        mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006, strategy="staircase",
        fin_allowance=0.004, peck_enabled=False, peck_length=None, spindle_rpm=1000.0,
        finish_passes=1, finish_feed=0.003, finish_spring_pass=False,
        tool_def=good, x_park=3.0, z_park=1.0, corner_breaks=[], facing=facing)
    bad = tool_card_to_tool_def(cases.card("Turning LH", 1, "full"))
    msg = _refusal(execute(p, s, bad, r, f))
    assert msg.startswith("T7 is Q1: its cutting corner points toward the tailstock (+Z)")
    flat = replace(good, front_angle=0.0, back_angle=0.0)
    assert "no edge angles" in _refusal(execute(p, s, flat, r, f))


def test_an_invalid_profile_is_a_pipeline_result_not_an_exception():
    """PR #38 review: an unequal-leg quadrant arc reached tool reach before the
    validator's refusal was returned and raised there. With a real tool (CNMG,
    I/J 95/175) the pipeline returns the validator's refusal."""
    p, s, r, f = _od_inputs(CNMG)
    from models.profile import ClosedProfile, ProfileMove, SegmentType
    bad = ClosedProfile(
        segments=[ProfileMove(SegmentType.LINE, x=1.0, z=0.0),
                  ProfileMove(SegmentType.LINE, x=1.0, z=-0.5),
                  ProfileMove(SegmentType.ARC, x=1.4, z=-1.0, quadrant=True),
                  ProfileMove(SegmentType.LINE, x=1.4, z=-1.5)],
        corner_breaks=[None, None, None], mode=MachiningMode.OD, z_start=0.0, z_end=-1.5)
    res = execute(bad, replace(s, z_end=-1.5), CNMG, r, f)
    assert res.status == PipelineStatus.BLOCKED_BY_ERROR and res.plan_result is None
    errors = [v.message for v in res.validations if v.severity.value == "error"]
    assert errors and "true quarter circle" in errors[0], errors


def test_edit_tab_conversational_refusal_gives_the_fix(monkeypatch, tmp_path):
    """PR #38 review: the Edit tab showed the refusal's cause only. It now
    shows the cause and the fix, worded as the Program tab words a refusal,
    and says its default T1 is not the tool table."""
    import gui.edit_tab as et
    shown = []
    monkeypatch.setattr(et.QMessageBox, "warning",
                        staticmethod(lambda _parent, _title, text, *a, **k: shown.append(text)))
    path = tmp_path / "conv.json"
    path.write_text(json.dumps({
        "stock": {"diameter": 1.4, "z_start": 0.05, "z_end": -1.0, "mode": "od"},
        "roughing": {}, "finishing": {},
        "segments": _rows(0.6, (0.6, -0.4), (1.0, -0.4), (1.0, -1.0))}))
    tab = et.EditTab()
    try:
        tab._open_conversational_in_editor(str(path))
    finally:
        tab.close()
        tab.deleteLater()
        _app.processEvents()
    assert len(shown) == 1, shown
    flat = replace(CNMG, tool_number=1, front_angle=0.0, back_angle=0.0)
    expected = check_profile_tool(flat, MachiningMode.OD, "profile", "roughing").text
    assert expected in shown[0], shown[0]
    assert "Enter the insert's front and back angles for T1 in the Tools tab." in shown[0]
    assert et.CONVERSATIONAL_TOOL_NOTE in shown[0]


def test_pipeline_still_plans_a_suitable_tool():
    p, s, r, f = _od_inputs(CNMG)
    assert execute(p, s, CNMG, r, f).status in (PipelineStatus.SUCCESS,
                                                PipelineStatus.SUCCESS_WITH_WARNINGS)
