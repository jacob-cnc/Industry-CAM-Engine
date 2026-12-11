"""The one Q-aware tool body of every feed / rapid check (audit 1.2, owner
ruling 2026-12-11: validation/tool_body). Invariants, no rs274:

- tier 1 (the size is on the card) is the true-scale outline; tier 2 (edge
  angles but no size) is the edge-angle envelope; tier 3 is the nose alone;
- the true outline of any insert with the tool's angles lies inside its
  envelope (so tier 2 never misses what a real tool of that kind would hit);
- the envelope holds the old .25" wedge wherever the old wedge's side / hand
  frame agreed with Q, and the old wedge's nose region for every Q;
- what a tier-2 feed removes (its `cut`) is inside what it may hit
  (`contact`), holds the old wedge, and shares the contact's edge lines;
- a Q4 body hit the old wedge missed is now refused, and the refusal says
  what the check assumed.
"""

import math
from dataclasses import replace

import pytest
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from geometry.tool_outline import tool_outline
from models.tool import (ID_ORIENTATIONS, ToolDef, ToolDirection, ToolOrientation, ToolType,
                         nose_centre_offset, tool_insert)
from validation.cut_regions import CanonMove
from validation.material_sweep import outline_polygon
from validation.rapid_collision import HIT_ERROR, _replay, operator_findings
from validation.tool_body import (CUT_REACH, ENVELOPE, NOSE, OUTLINE, edge_envelope,
                                  reach_over, tool_body)

TOL = 2e-5        # polygonisation of the circles and the outline's arc samples


def _tool(q=2, front=95.0, back=175.0, nose=0.016, shape="", ic=0.0, hand=ToolDirection.RIGHT,
          **kw):
    return ToolDef(4, nose, back - front, 0.5, ToolOrientation(q), hand, ToolType.TURNING,
                   front_angle=front, back_angle=back, insert_shape=shape, insert_ic=ic, **kw)


def _old_wedge(tool, mode_id):
    """The deleted validation/cut_regions._wedge, in the tip frame: its side
    came from the block (OD / ID) and its hand from the tool, not from Q."""
    sr = -1.0 if mode_id else 1.0
    sz = -1.0 if tool.direction == ToolDirection.LEFT else 1.0
    c = nose_centre_offset(tool)
    far = [(c[0] + sr * math.sin(math.radians(a)) * 0.25,
            c[1] - sz * math.cos(math.radians(a)) * 0.25)
           for a in (tool.front_angle, tool.back_angle)]
    return unary_union([Point(c).buffer(max(tool.nose_radius, 1e-6), 64),
                        Polygon([c] + far)]).convex_hull


# Inserts whose included angle is the tool table's J - I (shape, I, J)
INSERTS = [("C", 95.0, 175.0), ("C", 5.0, 85.0), ("D", 93.0, 148.0), ("V", 72.5, 107.5),
           ("T", 90.0, 150.0), ("S", 45.0, 135.0), ("custom", 60.0, 120.0)]


def test_tiers():
    assert tool_body(_tool(shape="C", ic=0.5)).tier == OUTLINE
    assert tool_body(_tool(shape="custom", ic=0.25)).tier == OUTLINE    # a custom tool's width
    assert tool_body(_tool(shape="C")).tier == ENVELOPE                  # no size
    assert tool_body(_tool(shape="")).tier == ENVELOPE
    assert tool_body(_tool(front=0.0, back=0.0)).tier == NOSE            # D8 refuses it elsewhere
    assert tool_body(_tool(front=0.0, back=0.0, shape="C", ic=0.5)).tier == NOSE
    blade = _tool(front=0.0, back=0.0, shape="groove", blade_width=0.05)
    assert tool_body(blade).tier == ENVELOPE                             # strip, no length
    assert tool_body(replace(blade, insert_ic=0.4)).tier == OUTLINE
    assert tool_body(replace(blade, blade_width=0.0)).tier == NOSE


@pytest.mark.parametrize("q", range(1, 10))
@pytest.mark.parametrize("shape,front,back", INSERTS)
@pytest.mark.parametrize("ic,nose", [(0.25, 0.008), (0.375, 0.016), (0.5, 0.031)])
def test_the_true_outline_is_inside_the_envelope(q, shape, front, back, ic, nose):
    tool = _tool(q, front, back, nose, shape, ic)
    true = outline_polygon(tool_outline(tool_insert(tool)))
    env = edge_envelope(tool, 5.0 * ic)     # a V's far corner is 3.3 IC out
    assert true.difference(env.buffer(TOL)).area < 1e-10, (q, shape)
    assert tool_body(replace(tool, insert_ic=0.0), 5.0 * ic).contact.equals(env)


@pytest.mark.parametrize("front,back", [(95.0, 175.0), (72.5, 107.5), (60.0, 120.0)])
@pytest.mark.parametrize("q,mode_id,hand", [
    (1, False, ToolDirection.LEFT), (2, False, ToolDirection.RIGHT),
    (6, False, ToolDirection.RIGHT), (3, True, ToolDirection.RIGHT),
    (4, True, ToolDirection.LEFT), (8, True, ToolDirection.RIGHT)])
def test_the_envelope_holds_the_old_wedge_where_its_frame_was_right(q, mode_id, hand,
                                                                    front, back):
    tool = _tool(q, front, back, hand=hand)
    body = tool_body(tool, 1.0)
    old = _old_wedge(tool, mode_id)
    assert old.difference(body.contact.buffer(TOL)).area < 1e-10
    # removal holds the old wedge too (it is the envelope cut off at .25)
    assert old.difference(body.cut.buffer(TOL)).area < 1e-10
    assert body.cut.difference(body.contact.buffer(TOL)).area < 1e-10


@pytest.mark.parametrize("q", range(1, 9))
@pytest.mark.parametrize("front,back", [(95.0, 175.0), (72.5, 107.5), (60.0, 120.0), (5.0, 85.0)])
@pytest.mark.parametrize("nose", [0.0, 0.008, 0.031])
def test_tier2_removal_and_contact_share_the_edge_lines(q, front, back, nose):
    """CI probe 2026-12-11 (kiro/probe-id-ring): a removal shape whose edges
    ran from the nose centre left a strip one nose radius wide between them
    and the contact's tangent edges, which the next rapid hit. Removal is now
    the contact cut off at CUT_REACH: along both edges, out to CUT_REACH, every
    point of the removal's edge line is on the contact's edge line."""
    from validation.tool_body import _edges
    tool = _tool(q, front, back, nose)
    body = tool_body(tool, 2.0)
    assert body.tier == ENVELOPE
    c, uf, ub = _edges(tool)
    for u, other in ((uf, ub), (ub, uf)):
        n = (u[1], -u[0])                        # unit normal, pointed away from the other edge
        if n[0] * other[0] + n[1] * other[1] > 0:
            n = (-n[0], -n[1])
        for s in (0.02, 0.1, 0.2, CUT_REACH - 0.01):
            p = Point(c[0] + s * u[0] + nose * n[0], c[1] + s * u[1] + nose * n[1])
            assert body.cut.exterior.distance(p) < TOL, (s, "cut")
            assert body.contact.exterior.distance(p) < TOL, (s, "contact")
    assert body.cut.difference(body.contact.buffer(TOL)).area < 1e-10


@pytest.mark.parametrize("q", range(1, 10))
@pytest.mark.parametrize("mode_id", [False, True])
@pytest.mark.parametrize("hand", [ToolDirection.RIGHT, ToolDirection.LEFT])
def test_the_envelope_holds_the_old_wedges_nose_region_for_every_q(q, mode_id, hand):
    tool = _tool(q, hand=hand)
    c = nose_centre_offset(tool)
    near = _old_wedge(tool, mode_id).intersection(Point(c).buffer(tool.nose_radius, 64))
    assert near.difference(tool_body(tool, 1.0).contact.buffer(TOL)).area < 1e-10


def test_reach_covers_the_material_and_the_path():
    mat = box(0.0, -2.0, 0.75, 0.1)
    reach = reach_over(mat, [[(1.5, 3.0), (0.4, -1.0)]])
    assert reach >= Point(0.0, -2.0).distance(Point(1.5, 3.0))


def _q4_case(tool):
    """A Q4 back-boring corner (tip toward the bore wall and the tailstock)
    with a shoulder of material toward the chuck and the centre, between its
    edges but past the .25 the old wedge (and a tier-2 feed) counts as
    cutting; a rapid at the tip's level."""
    material = box(0.30, -0.60, 0.38, -0.35)
    move = CanonMove("rough", tool.tool_number, True, [(0.45, 0.0), (0.45, 0.05)], "id_profile")
    return material, move


def test_a_q4_body_hit_the_old_wedge_missed_is_refused():
    tool = _tool(4, hand=ToolDirection.RIGHT)       # a boring bar set up as Q4
    material, move = _q4_case(tool)
    old = unary_union([Polygon([(x + a, z + b) for x, z in _old_wedge(tool, True).exterior.coords])
                       for a, b in move.pts]).convex_hull
    assert not old.intersects(material)             # the old wedge (ID, RH frame) missed it
    reports = _replay([move], {tool.tool_number: tool}, material)
    assert reports[0].collides and reports[0].hit_depth > HIT_ERROR
    errors, _notes = operator_findings(reports)
    assert len(errors) == 1
    assert "took the tool as filling its edge angles (I95 J175) all the way back" in errors[0]
    # a real CNMG .500 in that holder reaches it too: no "assumed" text then
    real = replace(tool, insert_shape="C", insert_ic=0.5)
    reports = _replay([move], {4: real}, material)
    assert reports[0].hit_depth > HIT_ERROR and not reports[0].assumed


def test_feeds_remove_the_cut_and_rapids_hit_with_the_contact():
    """A tier-2 feed takes off only the old wedge's worth (its cut); a later
    rapid is judged with the whole envelope against what is left, so the
    material carried forward never shrinks more than the old model let it."""
    tool = _tool(2)
    material = box(0.0, -1.0, 0.5, 0.0)
    feed = CanonMove("rough", 4, False, [(0.45, 0.05), (0.45, -0.5)], "od_profile")
    back = CanonMove("rough", 4, True, [(0.47, -0.5), (0.47, 0.05)], "od_profile")
    out = tool_body(tool, reach_over(material, [feed.pts, back.pts]))
    reports = _replay([feed, back], {4: tool}, material)
    assert len(reports) == 1
    assert out.cut.area < out.contact.area
    assert CUT_REACH == 0.25
