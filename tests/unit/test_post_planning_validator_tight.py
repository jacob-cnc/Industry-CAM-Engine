"""Post-planning validator gaps closed 2026-12-08 (debug campaign A4a / A4e).

Part: OD dia 1.0 from Z0 to Z-1 (radius box). Each case is a gouge the legacy
settings (boundary_tol=.001, reset_at_phase_change=True, no overlap check)
let through, and the new defaults catch.
"""

from shapely.geometry import box

from models.moves import MoveType, PassType, ToolMove
from models.profile import MachiningMode
from validation.polygon_builder import ValidationPolygons
from validation.post_planning_validator import validate_all_moves

LEGACY = dict(boundary_tol=0.001, reset_at_phase_change=True, contour_overlap_check=False)


def _polys(allowance_r=0.0005):
    part = box(0.0, -1.0, 0.5, 0.0)
    band = box(0.5, -1.0, 0.5 + allowance_r, 0.0).union(box(0.0, 0.0, 0.5 + allowance_r, allowance_r))
    return ValidationPolygons(part, band, box(0.0, -1.0, 0.6, 0.05))


def _mv(t, x, z, p):
    return ToolMove(move_type=t, x=x, z=z, feed=0.0 if t == MoveType.RAPID else 0.003, pass_type=p)


def _errors(moves, polys, **kw):
    return [r for r in validate_all_moves(moves, polys, MachiningMode.OD, **kw)
            if r.severity.value == "error"]


def test_finish_path_0008_dia_inside_the_part():
    """A finish move .0004 radius (.0008 dia) inside the part along its length."""
    moves = [_mv(MoveType.FEED, 0.9992, 0.0, PassType.FINISH),
             _mv(MoveType.FEED, 0.9992, -0.5, PassType.FINISH)]
    assert not _errors(moves, _polys(), **LEGACY)
    assert _errors(moves, _polys())


def test_rough_feed_path_after_a_transition():
    """First move of a ROUGH run after a TRANSITION: its path goes through the
    part, both ends outside. The legacy reset skipped exactly this segment."""
    moves = [_mv(MoveType.RAPID, 1.2, -0.5, PassType.TRANSITION),
             _mv(MoveType.FEED, 0.4, 0.1, PassType.ROUGH)]
    assert not _errors(moves, _polys(), **LEGACY)
    assert _errors(moves, _polys())


def test_cleanup_into_a_001_dia_allowance():
    """Allowance .001 dia (.0005 radius): the legacy .001 inward buffer emptied
    the band, so the cleanup-into-allowance check was skipped entirely."""
    moves = [_mv(MoveType.FEED, 1.002, -0.2, PassType.CLEANUP),
             _mv(MoveType.FEED, 1.0002, -0.6, PassType.CLEANUP)]
    assert not _errors(moves, _polys(), **LEGACY)
    assert _errors(moves, _polys())


def test_tracing_the_boundary_is_not_a_gouge():
    """Finish exactly on the part surface, cleanup on the allowance surface."""
    moves = [_mv(MoveType.RAPID, 1.2, 0.05, PassType.TRANSITION),
             _mv(MoveType.FEED, 1.0, 0.0, PassType.FINISH),
             _mv(MoveType.FEED, 1.0, -0.8, PassType.FINISH),
             _mv(MoveType.RAPID, 1.2, -0.8, PassType.TRANSITION),
             _mv(MoveType.RAPID, 1.2, 0.05, PassType.TRANSITION),
             _mv(MoveType.FEED, 1.001, 0.0, PassType.CLEANUP),
             _mv(MoveType.FEED, 1.001, -0.8, PassType.CLEANUP)]
    assert not _errors(moves, _polys())


# --- comp-off roughing: tip vs nose (2026-12-08, Hemisphere + VNMG) ---------
from shapely.geometry import Point as _Pt  # noqa: E402
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType  # noqa: E402

VNMG = ToolDef(4, 0.032, 35.0, 0.375, ToolOrientation.OD_FRONT_LEFT, ToolDirection.RIGHT,
               ToolType.TURNING)


def _ball():
    """A part whose top is a 45-degree slope: the region below z = -(r - .1)."""
    from shapely.geometry import Polygon
    part = Polygon([(0.0, 0.1), (0.1, 0.0), (0.6, -0.5), (0.6, -1.0), (0.0, -1.0)])
    return ValidationPolygons(part, part.buffer(0.0025).difference(part),
                              box(0.0, -1.0, 0.7, 0.1))


def test_tip_inside_a_slope_but_nose_clear_is_not_a_gouge():
    # tip .006 inside the 45 deg surface: an R.032 nose (centre +R,+R) is
    # well clear - comp is off, the nose cuts
    tip_r, tip_z = 0.35, -0.25 - 0.006
    moves = [_mv(MoveType.RAPID, 2 * 0.65, 0.05, PassType.TRANSITION),
             _mv(MoveType.FEED, 2 * tip_r, 0.05, PassType.ROUGH),
             _mv(MoveType.FEED, 2 * tip_r, tip_z, PassType.ROUGH)]
    assert _errors(moves, _ball())                                  # point model
    assert not _errors(moves, _ball(), rough_tool=VNMG)            # nose model: clear


def test_nose_into_the_part_is_still_a_gouge():
    tip_r, tip_z = 0.35, -0.25 - 0.08                               # deep: nose inside too
    moves = [_mv(MoveType.RAPID, 2 * 0.65, 0.05, PassType.TRANSITION),
             _mv(MoveType.FEED, 2 * tip_r, 0.05, PassType.ROUGH),
             _mv(MoveType.FEED, 2 * tip_r, tip_z, PassType.ROUGH)]
    assert _errors(moves, _ball(), rough_tool=VNMG)


def test_finish_moves_never_waived():
    moves = [_mv(MoveType.FEED, 0.9992, 0.0, PassType.FINISH),
             _mv(MoveType.FEED, 0.9992, -0.5, PassType.FINISH)]
    assert _errors(moves, _polys(), rough_tool=VNMG, finish_tool=VNMG)
