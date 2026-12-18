"""A straight move that goes nowhere must not shape the comp rules.

build123d 0.11 hands back a duplicated tangent point where 0.10 returned one,
so the contour arrives at the same place twice with a FEED about 3e-10" long
(measured 2.8e-10 .. 4.0e-10 on the concave-fillet fixtures). It cuts nothing,
but it leaves a VERTEX, and the comp rules read vertices:
`sharpen_small_concave_arcs` retargets only the last move arriving at a corner
it sharpens, so the first copy is stranded a hair short of it, and
`check_concave_corners` then measures the approach from the stranded point.

On the Ø.500 -> Ø1.000 step with a R.010 fillet that turned a clean 0.495"
straight run into an 0.005" one and the engine refused a program it had always
produced:

    Cleanup move: the move to X0.5100 Z-0.4950 is 0.0050" long but cutter comp
    needs 0.0160" before that concave corner

A false refusal: the contour is geometrically identical either way.
"""
import math

import pytest

from models.moves import MoveType, PassType, ToolMove
from planners.comp_contour import (check_concave_corners,
                                   drop_zero_length_straight_moves)


def _feed(x, z):
    return ToolMove(move_type=MoveType.FEED, x=x, z=z, feed=0.005)


def test_a_straight_move_that_goes_nowhere_is_dropped():
    moves = [_feed(0.51, -0.49), _feed(0.51, -0.49), _feed(1.01, -0.49)]
    out = drop_zero_length_straight_moves(moves, (0.51, 0.0))
    assert [(m.x, m.z) for m in out] == [(0.51, -0.49), (1.01, -0.49)]


def test_a_move_shorter_than_the_tolerance_is_dropped():
    """The duplicate is not bit-identical: it came back 2.8e-10 .. 4.0e-10 off."""
    moves = [_feed(0.51, -0.49), _feed(0.51, -0.49 - 3.0e-10), _feed(1.01, -0.49)]
    out = drop_zero_length_straight_moves(moves, (0.51, 0.0))
    assert len(out) == 2


def test_a_real_move_is_kept_however_short():
    """.0005" is a thousandth of a turn on the dial, not a rounding artefact."""
    moves = [_feed(0.51, -0.49), _feed(0.51, -0.4905), _feed(1.01, -0.4905)]
    out = drop_zero_length_straight_moves(moves, (0.51, 0.0))
    assert len(out) == 3


def test_a_zero_length_ARC_is_kept():
    """A zero-length arc is a FULL CIRCLE, not a no-op. Dropping it would
    silently delete a cut."""
    circle = ToolMove(move_type=MoveType.ARC_CCW, x=0.5, z=-0.2, feed=0.005,
                      center_i=0.05, center_k=0.0)
    out = drop_zero_length_straight_moves([circle], (0.5, -0.2))
    assert out == [circle]


def test_the_concave_rule_is_what_a_stranded_vertex_trips():
    """Why the drop has to happen before the rules run: an extra vertex part
    way along a straight run changes the verdict, though not the geometry.
    Both of these describe the same path down X.510 to the corner."""
    clean = [(0.51, 0.005), (0.51, 0.0), (0.51, -0.495), (1.01, -0.495)]
    stranded = [(0.51, 0.005), (0.51, 0.0), (0.51, -0.49), (0.51, -0.495),
                (1.01, -0.495)]
    check_concave_corners(clean, 0.016, "G42", "clean")        # must not raise
    with pytest.raises(ValueError, match="cutter comp needs"):
        check_concave_corners(stranded, 0.016, "G42", "stranded")


def test_the_run_up_to_a_corner_survives_a_duplicated_arrival():
    """End to end on the shape that failed: the duplicate is dropped and the
    approach is the whole straight run again, not the stub after it."""
    moves = [_feed(0.51, 0.0), _feed(0.51, -0.49), _feed(0.51, -0.49),
             _feed(0.51, -0.495), _feed(1.01, -0.495)]
    kept = drop_zero_length_straight_moves(moves, (0.51, 0.005))
    assert len(kept) == 4
    assert [(m.x, m.z) for m in kept].count((0.51, -0.49)) == 1
