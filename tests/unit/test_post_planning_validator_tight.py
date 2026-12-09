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
