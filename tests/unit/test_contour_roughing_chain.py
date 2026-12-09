"""Contour roughing edge chaining (debug campaign D1/D2, 2026-12-08)."""

import pytest

from planners.contour_roughing_planner import ContourRoughingPlanner


def _line(a, b):
    return (a, b, "LINE", None, 0.0)


def test_tiny_kernel_edge_is_kept_in_order():
    """Real case (NX corner-break, offset roughing): a .0008 edge between two
    longer ones. First-match-within-.001 stepped over it and dropped it."""
    edges = [_line((0.538, -0.553), (0.4471, -0.6437)),
             _line((0.4479, -0.6437), (0.4471, -0.6437)),     # tiny, stored backwards
             _line((0.4479, -0.6437), (0.585, -0.6721))]
    out = ContourRoughingPlanner()._order(edges)
    pts = [o[0] for o in out] + [out[-1][1]]
    assert pts == [(0.538, -0.553), (0.4471, -0.6437), (0.4479, -0.6437), (0.585, -0.6721)]


def test_a_real_gap_raises_instead_of_truncating():
    edges = [_line((1.0, 0.0), (1.0, -0.5)), _line((1.0, -0.6), (1.0, -1.0))]
    with pytest.raises(RuntimeError, match="gap"):
        ContourRoughingPlanner()._order(edges)
