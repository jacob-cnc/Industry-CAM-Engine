"""The whole-program rapid check models a drill as a drill (F1, issue #13).

validation/rapid_collision replays the program's moves: feeds remove what the
tool sweeps, rapids are tested against what remains. A drill (Q9, nose_radius
= D/2) used to be swept as a nose circle of radius D/2 about its tip, which
reaches D/2 AHEAD of the point: a rapid to a clearance plane closer than D/2
to the face was a false collision. These replay hand-built canon moves (no
rs274 needed).
"""

from shapely.geometry import box

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from validation.cut_regions import CanonMove
from validation.rapid_collision import _replay


def _drill(dia=0.5, point=118.0):
    return ToolDef(tool_number=6, nose_radius=dia / 2.0, tip_angle=point, edge_length=0.0,
                   orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
                   tool_type=ToolType.DRILLING, description="drill")


BAR = box(0.0, -2.0, 0.5, 0.0)          # 1.0 dia bar, face at Z0, (r, z)


def _run(moves, tool):
    return _replay([CanonMove("other", 6, rapid, pts) for rapid, pts in moves],
                   {6: tool}, BAR, lambda mv: False)


def test_approach_to_a_close_clearance_plane_is_not_a_collision():
    # .5 drill, clearance plane .05 in front of the face (< D/2 = .25)
    reports = _run([(True, [(1.5, 3.0), (0.0, 3.0)]),
                    (True, [(0.0, 3.0), (0.0, 0.05)])], _drill())
    assert not any(r.collides for r in reports)


def test_rapid_past_the_face_into_solid_bar_is_a_collision():
    reports = _run([(True, [(0.0, 3.0), (0.0, -0.1)])], _drill())
    assert reports[-1].collides and reports[-1].hit_depth > 0.003


def test_rapid_back_into_the_drilled_hole_is_clear_but_not_past_its_bottom():
    hole = [(True, [(0.0, 3.0), (0.0, 0.05)]),
            (False, [(0.0, 0.05), (0.0, -0.3)]),          # peck 1 to Z-.3
            (True, [(0.0, -0.3), (0.0, 0.05)])]           # full retract
    ok = _run(hole + [(True, [(0.0, 0.05), (0.0, -0.28)])], _drill())
    assert not any(r.collides for r in ok)
    deep = _run(hole + [(True, [(0.0, 0.05), (0.0, -0.4)])], _drill())
    assert deep[-1].collides
