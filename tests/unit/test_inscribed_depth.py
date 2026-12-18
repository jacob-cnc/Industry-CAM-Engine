"""The rapid gate's depth verdict is proven, not estimated (PR #73 review,
2026-12-18).

GEOS's maximum_inscribed_circle stops at a tolerance: at the gate's 1e-5 GEOS
3.13.1 read a triangular hit .0030017 deep as .0029951 and a rapid past
HIT_ERROR (.003) passed as "harmless"; GEOS 3.14.1 is exact for a triangle
only when the ring has exactly three vertices. The verdict
(validation/inscribed_depth) is ABOVE only on a circle that fits, AT_OR_BELOW
only on a proven upper bound, and UNRESOLVED otherwise - which stops Generate
without claiming a measured exceedance.

The independent oracle: a triangle's inscribed diameter is exactly 4A/P; a
regular hexagon's is twice its apothem.
"""
import math
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shapely  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

import validation.inscribed_depth as idp  # noqa: E402
import validation.rapid_collision as rc  # noqa: E402
from validation.inscribed_depth import ABOVE, AT_OR_BELOW, UNRESOLVED, depth_verdict  # noqa: E402

BOX = shapely.box(0, -1, .5, .05)
# The same stock with extra vertices on its edges (Codex, PR #73): topologically
# equal, but the hit's ring is no longer three points, so GEOS 3.14.1's exact
# triangle shortcut does not apply.
BOX_EXTRA = Polygon([(0, -1), (.5, -1), (.5, .048), (.5, .05), (.497, .05), (0, .05)])
# A notch in the top face inside the hit, far from its incircle: a 6-vertex hit
# (the search path on both GEOS versions) whose depth is still the triangle's.
BOX_NOTCH = Polygon([(0, -1), (.5, -1), (.5, .05), (.4945, .05), (.494, .0499),
                     (.4935, .05), (0, .05)])


@pytest.fixture(scope="module")
def t2():
    """The frozen fixture table's T2 (envelope body: size not on its card)."""
    from tests.integration.test_multiblock_program import _resolver
    return _resolver()(2)


def _rapid(t2, z, end_r, stock):
    mv = SimpleNamespace(tool=2, pts=[(.525, z), (end_r, z)], section="other", rapid=True)
    reports = rc._replay([mv], {2: t2}, stock)
    assert len(reports) == 1
    return reports[0]


def _exact(g):
    tri = shapely.simplify(g, 0.0, preserve_topology=False)
    assert len(tri.exterior.coords) == 4 and not tri.interiors, tri.wkt
    return 4.0 * tri.area / tri.length


# (z, end r, exact inscribed diameter): A and B cross HIT_ERROR (Codex's
# reproducers), the third is just below it.
CROSSING = [(.0495, .48205, 0.0030017144), (.05, .48118, 0.0030034160)]
BELOW = [(.0495, .48210, 0.0029806156)]


@pytest.mark.parametrize("stock", [BOX, BOX_EXTRA], ids=["box", "extra_vertices"])
@pytest.mark.parametrize("z,end_r,exact", CROSSING)
def test_a_hit_just_past_hit_error_is_refused(t2, stock, z, end_r, exact):
    r = _rapid(t2, z, end_r, stock)
    assert _exact(r.hit_geom) == pytest.approx(exact, abs=1e-9)
    assert r.collides and r.exceeds == ABOVE and r.error
    assert r.hit_depth == pytest.approx(exact, abs=1e-9)      # the magnitude, both stacks
    errors, notes = rc.operator_findings([r])
    assert len(errors) == 1 and not notes, (errors, notes)
    assert "runs 0.0030 into material that is still there" in errors[0]


@pytest.mark.parametrize("stock", [BOX, BOX_EXTRA], ids=["box", "extra_vertices"])
@pytest.mark.parametrize("z,end_r,exact", BELOW)
def test_a_hit_just_under_hit_error_is_a_brush(t2, stock, z, end_r, exact):
    r = _rapid(t2, z, end_r, stock)
    assert _exact(r.hit_geom) == pytest.approx(exact, abs=1e-9)
    assert r.collides and r.exceeds == AT_OR_BELOW and not r.error
    errors, notes = rc.operator_findings([r])
    assert not errors and len(notes) == 1 and "harmless" in notes[0]


@pytest.mark.parametrize("end_r,verdict", [(.48205, ABOVE), (.48210, AT_OR_BELOW)])
def test_a_non_triangular_hit_is_proven_either_way(t2, end_r, verdict):
    """Six vertices: the branch-and-bound proves the verdict (no shortcut)."""
    r = _rapid(t2, .0495, end_r, BOX_NOTCH)
    assert len(shapely.simplify(r.hit_geom, 0.0).exterior.coords) > 4
    assert r.exceeds == verdict


def test_forced_budget_exhaustion_is_an_error_without_a_measured_depth(t2, monkeypatch):
    """No proof either way: Generate stops, the text says it is unproven and
    never that the rapid runs a measured depth past the allowance; the hit
    is hatched like any error (pipeline/program.py uses r.error)."""
    monkeypatch.setattr(idp, "SEARCH_BUDGET", 0)
    monkeypatch.setattr(idp, "_mic_lower", lambda g, tolerance=idp.MIC_TOLERANCE: 0.0029)
    r = _rapid(t2, .0495, .48205, BOX_NOTCH)
    assert r.exceeds == UNRESOLVED and r.collides and r.error
    errors, notes = rc.operator_findings([r])
    assert len(errors) == 1 and not notes
    assert "could not prove whether it is deeper than the 0.0030 allowed" in errors[0]
    assert " runs 0.0" not in errors[0]
    assert rc.summary([r])["unresolved"] == 1


def _hexagon(dia, rot=0.12, cx=.3, cz=.01):
    R = dia / 2.0 / math.cos(math.pi / 6)
    return Polygon([(cx + R * math.cos(rot + k * math.pi / 3), cz + R * math.sin(rot + k * math.pi / 3))
                    for k in range(6)])


@pytest.mark.parametrize("dia", [0.0030017144, 0.0119551, 0.0002])
def test_hexagon_below_above_and_equality(dia):
    hexa = _hexagon(dia)
    assert depth_verdict(hexa, dia - 1e-8).verdict == ABOVE
    assert depth_verdict(hexa, dia + 1e-8).verdict == AT_OR_BELOW
    # Equality: the bound can approach but never reach the floor, so there is
    # no proof of "at or below" - unresolved, which fails closed.
    assert depth_verdict(hexa, dia, budget=2000).verdict == UNRESOLVED


@pytest.mark.parametrize("z,end_r,exact", CROSSING + BELOW)
def test_triangle_equality_is_unresolved(t2, z, end_r, exact):
    g = _rapid(t2, z, end_r, BOX).hit_geom
    d = _exact(g)
    assert depth_verdict(g, d).verdict == UNRESOLVED
    assert depth_verdict(g, d - 1e-9).verdict == ABOVE
    assert depth_verdict(g, d + 1e-9).verdict == AT_OR_BELOW


def test_the_lower_bound_is_a_circle_that_fits():
    """best_depth never exceeds the true depth (it is shown, and a too-large
    magnitude would overstate a hit)."""
    for dia in (0.003, 0.01, 0.05):
        assert idp.best_depth(_hexagon(dia)) <= dia + 1e-12


def test_long_narrow_contact_is_decided_quickly():
    """A long strip just thinner / thicker than the floor: the box bound or the
    search decides it (runtime recorded on PR review, not asserted here)."""
    strip = Polygon([(0, 0), (2, 0), (2, .0031), (0, .0030)])
    assert depth_verdict(strip, .0029).verdict == ABOVE
    assert depth_verdict(strip, .0032).verdict == AT_OR_BELOW
    assert depth_verdict(strip, .00305).verdict == ABOVE
    # bent, so neither the box bound nor the turned frame alone decides it:
    # the search has to prove it (about 1 s, PR review)
    bent = Polygon([(0, 0), (2, .01), (4, 0), (4, .00301), (2, .01301), (0, .00301)])
    assert depth_verdict(bent, .0029).verdict == ABOVE
    assert depth_verdict(bent, .00305).verdict == AT_OR_BELOW


def test_contact_and_leftover_feed_fail_closed(monkeypatch):
    """contact() and leftover_feed_refused treat UNRESOLVED as deeper."""
    region = _hexagon(.0031)
    monkeypatch.setattr(rc, "_verdict", lambda g, floor: idp.Depth(UNRESOLVED, 0.0, floor))
    assert not rc.contact(region, region).is_empty
    refused, _t = rc.leftover_feed_refused(region, Polygon(), .016, 0.0,
                                           [(.3, .02), (.3, 0.0)], lambda seg: region)
    assert refused


def test_a_report_needs_its_verdicts():
    with pytest.raises(ValueError):
        rc.RapidReport(0, "x", (0, 0), (0, 0), 0.0, 0.004, 0.0)


# --- The geometry contract (PR #76 review) -----------------------------------

DEEP = shapely.box(0, 0, .01, .01)            # .01 deep: ABOVE HIT_ERROR
THIN = shapely.box(1, 0, 1.001, .01)          # .001 deep: AT_OR_BELOW


@pytest.mark.parametrize("geom,verdict", [
    (shapely.GeometryCollection([shapely.MultiPolygon([THIN, DEEP])]), ABOVE),   # nested
    (shapely.GeometryCollection([shapely.LineString([(0, 0), (1, 1)]),
                                 shapely.Point(2, 2), DEEP]), ABOVE),            # mixed
    (shapely.GeometryCollection([shapely.GeometryCollection([THIN])]), AT_OR_BELOW),
    (shapely.MultiPolygon([THIN]), AT_OR_BELOW),
    (Polygon(), AT_OR_BELOW),                                                    # known empty
    (shapely.GeometryCollection(), AT_OR_BELOW),
    (shapely.LineString([(0, 0), (1, 0)]), AT_OR_BELOW),                         # a touch
    (shapely.MultiLineString([[(0, 0), (1, 0)]]), AT_OR_BELOW),
    (shapely.Point(0, 0), AT_OR_BELOW),
    (None, UNRESOLVED),                                                          # missing
    (Polygon([(0, 0), (.01, .01), (.01, 0), (0, .01)]), UNRESOLVED),             # invalid bow-tie
    (shapely.GeometryCollection([THIN, Polygon([(0, 0), (.01, .01), (.01, 0), (0, .01)])]),
     UNRESOLVED),                                                                # invalid inside
    ("not a geometry", UNRESOLVED),
])
def test_every_areal_part_is_examined_or_the_verdict_is_unresolved(geom, verdict):
    assert depth_verdict(geom, rc.HIT_ERROR).verdict == verdict


def test_nested_deep_part_is_a_contact():
    region = shapely.GeometryCollection([shapely.MultiPolygon([THIN, DEEP])])
    assert not rc.contact(region, shapely.box(-1, -1, 2, 2)).is_empty


def test_unexaminable_hit_stops_the_handoff(t2, monkeypatch):
    """At the handoff boundary: a hit the verdict can't examine is a report
    that is an error (Generate keeps the program from Edit / Run and hatches
    it), said as unproven."""
    def unexaminable(geom):
        raise idp.Unexaminable("forced")
    monkeypatch.setattr(idp, "_areal_parts", unexaminable)
    r = _rapid(t2, .0495, .48205, BOX)
    assert r.contact == UNRESOLVED and r.exceeds == UNRESOLVED and r.error
    errors, _notes = rc.operator_findings([r])
    assert len(errors) == 1 and "could not prove" in errors[0]
