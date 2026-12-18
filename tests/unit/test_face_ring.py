"""The ring handed to build123d's Face() is a simple closed curve.

`_compute_closure_coords` closes a profile with
profile_end -> (closure_x, z_end) -> (closure_x, 0) -> profile_start. When the
profile's own last segment is a radial face that already reaches the closure
line, that first closure leg runs back along it, so the ring travels one span
twice and encloses no area there. It describes the same region either way, but
it is not a simple curve.

build123d 0.10 built a Face from it anyway; 0.11 rejects it ("Face can only be
created with closed wires"), since Wire.combine merges the doubled span and
returns an open wire. OCCT 7.8 and 7.9 return the same open wire, so the ring
was always malformed - only the check is new. Four of the nineteen closed face
builds across the saved-program corpus retraced (2026-12-17).

These pin the invariant - closed and simple - not how it is reached.
"""
import math

import pytest
from shapely.geometry import Polygon

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType
from pipeline.model_builder import build_from_fields

TOOL = ToolDef(4, 0.016, 80, 0.4, ToolOrientation.OD_FRONT_LEFT, ToolDirection.RIGHT,
               ToolType.TURNING)

# Last segment is a RADIAL face at the terminal Z, so the closure's first leg
# runs back along it and the ring doubles back. Reaching the stock OD is not
# what matters - any radial last segment does it, since the closure leaves from
# the profile's end at that same Z.
STEP_TO_STOCK = [dict(type="line", x=0.8, z=0.0), dict(type="line", x=0.8, z=-0.5),
                 dict(type="line", x=1.0, z=-0.5)]
STEP_SHORT_OF_STOCK = [dict(type="line", x=0.8, z=0.0), dict(type="line", x=0.8, z=-0.5),
                       dict(type="line", x=0.9, z=-0.5)]
# Last segment is AXIAL, so the closure leg at that Z is square to it and
# nothing is travelled twice. The control: it must come through untouched.
ENDS_AXIAL = [dict(type="line", x=0.8, z=0.0), dict(type="line", x=0.8, z=-0.5)]


def _fields(segments, stock_dia=1.0):
    return build_from_fields(
        segments=segments, stock_dia=stock_dia, x_start=0.0, z_start=0.05, z_end=-1.0,
        stock_back_z=-2.0, mode="od", pilot_hole_dia=0.0, doc_dia=0.04, feed=0.006,
        strategy="staircase", fin_allowance=0.01, peck_enabled=False, peck_length=None,
        spindle_rpm=1000, finish_passes=1, finish_doc_dia=0.002, finish_feed=0.003,
        tool_def=TOOL)


def _ring(segments, stock_dia=1.0):
    """The (r, z) ring zone_builder hands to Face() for these fields."""
    from geometry.zone_builder import (_collapse_retraced_spans, _compute_closure_coords,
                                       profile_to_radius_coords)
    profile, stock, _r, _f = _fields(segments, stock_dia)
    coords = profile_to_radius_coords(profile)
    coords = coords + _compute_closure_coords(profile, stock, coords)
    return [(c["x_radius"], c["z"]) for c in _collapse_retraced_spans(coords)]


@pytest.mark.parametrize("name, segments", [("step_to_stock", STEP_TO_STOCK),
                                            ("step_short_of_stock", STEP_SHORT_OF_STOCK),
                                            ("ends_axial", ENDS_AXIAL)])
def test_face_ring_is_a_simple_closed_curve(name, segments):
    ring = _ring(segments)
    poly = Polygon(ring)
    assert poly.is_valid, f"{name}: ring is not simple - {ring}"
    assert poly.exterior.is_simple, f"{name}: ring crosses or doubles back - {ring}"
    assert poly.area > 0.0


@pytest.mark.parametrize("name, segments", [("step_to_stock", STEP_TO_STOCK),
                                            ("step_short_of_stock", STEP_SHORT_OF_STOCK),
                                            ("ends_axial", ENDS_AXIAL)])
def test_zones_build_to_one_whole_face(name, segments):
    """The regression, stated without reference to how the ring is built: these
    raised 'Face can only be created with closed wires' on build123d 0.11, and
    on 0.10 leaned on OCCT making a face from a wire that was not closed.

    0.4 radius x 0.5 long spigot (0.20) + stock OD out to Z end (0.25) +
    retained stock behind it (0.50) = 0.95 for this fixture.
    """
    from geometry.zone_builder import build_zones
    profile, stock, rough, _f = _fields(segments)
    zones = build_zones(profile, stock, TOOL, rough)
    assert len(zones.finished_part.faces()) == 1, f"{name}: not one whole face"
    assert zones.finished_part.area == pytest.approx(0.95, abs=1e-9)


def test_the_region_the_ring_encloses_is_unchanged():
    """Collapsing removes a span of zero width, so the area must not move: the
    0.8 dia spigot from Z0 to Z-0.5 is 0.4 radius x 0.5 long."""
    assert Polygon(_ring(STEP_TO_STOCK)).area == pytest.approx(0.4 * 0.5, abs=1e-12)


def test_a_closure_that_does_not_double_back_keeps_every_vertex():
    """Only a span travelled twice is collapsed; an ordinary closure is left be."""
    from geometry.zone_builder import (_collapse_retraced_spans, _compute_closure_coords,
                                       profile_to_radius_coords)
    profile, stock, _r, _f = _fields(ENDS_AXIAL)
    coords = profile_to_radius_coords(profile)
    coords = coords + _compute_closure_coords(profile, stock, coords)
    assert len(_collapse_retraced_spans(coords)) == len(coords)


def test_the_doubled_span_is_what_gets_removed():
    """The step-to-stock ring loses exactly the vertex at the stock OD, and
    keeps the corner the profile actually turns."""
    ring = _ring(STEP_TO_STOCK)
    assert (0.5, -0.5) not in ring          # the tip of the doubled span
    assert (0.4, -0.5) in ring              # the real corner
    assert (0.4, 0.0) in ring and (0.0, 0.0) in ring
