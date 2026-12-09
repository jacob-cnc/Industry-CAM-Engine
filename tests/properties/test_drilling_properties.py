"""Property tests for DrillingPlanner, per peck style (owner rulings 2026-12-09).

For any valid input the planned cycle is a canned cycle's motion on center:
every move at X0, the first move a rapid to Z start, feeds never deeper than
Z end and each deeper than the last, the last feed exactly on Z end, peck
returns to Z start (full retract, then to G83_RAPID_DELTA above the last depth)
or up by the retract amount (chip break), a dwell only when > 0, and the cycle
ends with a rapid to Z start.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from models.moves import MoveType
from models.program import DrillingParams
from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from planners.drilling_planner import G83_RAPID_DELTA, DrillingPlanner

TOOL = ToolDef(tool_number=6, nose_radius=0.125, tip_angle=118.0, edge_length=0.0,
               orientation=ToolOrientation.CENTER, direction=ToolDirection.NEUTRAL,
               tool_type=ToolType.DRILLING, description="drill")


@st.composite
def cycle(draw, style):
    z_start = draw(st.floats(-2.0, 1.0))
    depth = draw(st.floats(0.001, 3.0))
    return DrillingParams(
        tool_number=6, spindle_rpm=draw(st.floats(50, 3000)),
        feed=draw(st.floats(0.0005, 0.02)), z_start=z_start, z_end=z_start - depth,
        peck_style=style, peck_amount=draw(st.floats(0.005, 1.0)),
        retract_amount=draw(st.floats(0.001, 0.2)),
        dwell=draw(st.sampled_from([0.0, 0.0, 0.25, 1.0])))


def _check_common(p, moves):
    assert all(m.x == 0.0 for m in moves), "every move on center"
    assert moves[0].move_type == MoveType.RAPID and moves[0].z == p.z_start
    assert moves[-1].move_type == MoveType.RAPID and moves[-1].z == p.z_start
    assert all(p.z_end - 1e-12 <= m.z <= p.z_start + 1e-12 for m in moves), \
        "never deeper than Z end, never above Z start"
    feeds = [m.z for m in moves if m.move_type == MoveType.FEED]
    assert feeds[-1] == p.z_end, "last feed lands on Z end"
    assert all(b < a for a, b in zip(feeds, feeds[1:], strict=False)), "depths monotonic"
    dwells = [i for i, m in enumerate(moves) if m.move_type == MoveType.DWELL]
    if p.dwell > 0:
        assert len(dwells) == 1 and moves[dwells[0] - 1].z == p.z_end
        assert moves[dwells[0]].feed == p.dwell
    else:
        assert not dwells
    return feeds


def _rapids_between_feeds(moves):
    """[[rapid z, ...] after feed k] for every feed but the last."""
    groups, cur, seen = [], None, False
    for m in moves:
        if m.move_type == MoveType.FEED:
            if seen:
                groups.append(cur)
            cur, seen = [], True
        elif m.move_type == MoveType.RAPID and seen:
            cur.append(m.z)
    return groups                          # the last group (after the last feed) is dropped


@settings(max_examples=300, deadline=None)
@given(cycle("none"))
def test_no_peck_is_one_feed_to_z_end(p):
    moves = DrillingPlanner().plan(p, TOOL)
    feeds = _check_common(p, moves)
    assert feeds == [p.z_end]
    assert [m.move_type for m in moves if m.move_type != MoveType.DWELL] == \
        [MoveType.RAPID, MoveType.FEED, MoveType.RAPID]


@settings(max_examples=300, deadline=None)
@given(cycle("full_retract"))
def test_full_retract_returns_to_z_start_then_just_above_the_last_depth(p):
    moves = DrillingPlanner().plan(p, TOOL)
    feeds = _check_common(p, moves)
    steps = [a - b for a, b in zip([p.z_start] + feeds, feeds, strict=False)]
    assert all(0 < s <= p.peck_amount + 1e-9 for s in steps)
    for depth, rapids in zip(feeds, _rapids_between_feeds(moves), strict=False):
        expect = [p.z_start, min(depth + G83_RAPID_DELTA, p.z_start)]
        assert rapids == pytest.approx(expect)


@settings(max_examples=300, deadline=None)
@given(cycle("chip_break"))
def test_chip_break_backs_off_the_retract_amount(p):
    moves = DrillingPlanner().plan(p, TOOL)
    feeds = _check_common(p, moves)
    steps = [a - b for a, b in zip([p.z_start] + feeds, feeds, strict=False)]
    assert all(0 < s <= p.peck_amount + 1e-9 for s in steps)
    for depth, rapids in zip(feeds, _rapids_between_feeds(moves), strict=False):
        assert rapids == pytest.approx([min(depth + p.retract_amount, p.z_start)])
