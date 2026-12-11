"""The tool's body for every feed and rapid check (audit 2026-12-10 item 1.2,
owner ruling 2026-12-11).

Before this, the general gouge-shading and rapid checks modelled every tool as
a fixed .25" wedge whose frame came from the block side and hand, not from Q;
only F22's facing-only check used the true insert, and it refused a tool with
no insert size. Many of the shop's tools are custom (ground, brazed, form
tools), not inserts, so the size is often not on the card. One Q-aware model
in three tiers:

1. OUTLINE - the card gives the size (ISO code or IC for an insert, the width
   across its edges for a custom tool, the blade length for a grooving
   blade): the true-scale outline, geometry/tool_outline.
2. ENVELOPE - the size is not known but the edge angles are (tool table I / J
   with Q and the nose radius): the region between the two edge lines
   leaving the nose, run out past everything the check can meet (`reach`).
   A grooving blade with a width but no length: the blade strip, run out the
   same way. This is more than the real tool, so it can refuse a move a small
   real tool would clear; it never misses material inside the edge lines.
   Every refusal a tier-2 body makes carries `note` (what was assumed, and
   that entering the size gives the check the real shape; PR #40 review).
   NOMINAL_IC (geometry/tool_outline) is never used here: it is the screen
   graphic's guess only.
3. NOSE - no edge angles and no blade (a Custom card with I0 J0): the nose
   circle only, as before. models.tool_policy.sweep_geometry_known and the
   D8 refusal (check_profile_tool) are unchanged.

Contact and removal are separate shapes, in every replay (cut regions, the
rapid check, the facing-only check: `cut` / `cut_outline` for feeds, `contact`
/ `outline` for rapids). `contact` is what a rapid may hit.
`cut` is what a feed takes off besides the nose: tier 1, the outline (the
insert removes what it sweeps); tier 2, the same envelope (the same two
nose-tangent edge lines) cut off CUT_REACH from the nose. Removal and contact
share their edge lines, as the true outline does (2026-12-11 CI probe on
kiro/probe-id-ring: with the old wedge's centre-line edges as removal, a
cleanup feed left a .006-.008 strip between the two lines, one nose radius
wide, and the next rapid's tangent edge hit it; a real C insert of IC .375 or
.250 cleared all 50 cases). shortcut: how far a tier-2 tool's edge cuts is not
known, so a feed is counted as removing only CUT_REACH of it; enter the
tool's size to have the true shape remove what it really sweeps.

Frame: the controlled point (rs274's imaginary tip) at (0, 0), (r, z) inches,
the frame of geometry/tool_outline and validation/material_sweep.

Imports from: models/, geometry/, validation/
"""

from dataclasses import dataclass, replace
from typing import Iterable, Optional

from shapely.affinity import rotate
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

OUTLINE, ENVELOPE, NOSE = 1, 2, 3
CUT_REACH = 0.25          # in: edge length counted as cutting for a tier-2 tool (removal only)
QUAD_SEGS = 64            # circle segments per quarter (validation/cut_regions.NOSE_QUAD_SEGS)


@dataclass(frozen=True)
class ToolBody:
    """One tool's body for the checks, controlled point at (0, 0)."""
    tier: int
    contact: Polygon          # what a rapid may hit (empty for NOSE: the nose alone)
    cut: Polygon              # what a feed removes besides the nose
    outline: object = None    # geometry.tool_outline.ToolOutline of `contact` (material_sweep)
    note: str = ""            # tier 2: what the check assumed, and how to give it the real shape
    cut_outline: object = None   # ToolOutline of `cut`: what a material_sweep FEED removes


def _heading(deg: float):
    """Unit vector (r, z) at a kernel heading (0 = +Z, 90 = +r), by Shapely."""
    p = rotate(Point(1.0, 0.0), deg, origin=(0.0, 0.0))      # (z, r)
    return (p.y, p.x)


def _edges(tool):
    """(nose centre, front edge direction, back edge direction), (r, z), in
    the frame geometry/tool_outline turns the insert into."""
    from geometry.tool_outline import q_frame
    from models.tool import nose_centre_offset
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    feed, sense = q_frame(q)
    return (nose_centre_offset(tool), _heading(feed + sense * tool.front_angle),
            _heading(feed + sense * tool.back_angle))


def _disk(c, r: float) -> Polygon:
    return Point(c).buffer(max(r, 1e-6), QUAD_SEGS)


def edge_envelope(tool, reach: float) -> Polygon:
    """The region between the tool's two edge lines, nose rounded, run out
    `reach` from the nose: the nose circle swept along both edges (the
    Minkowski sum of the circle and the edge triangle), so the edge lines are
    the true tangent lines of the nose."""
    c, uf, ub = _edges(tool)
    R = tool.nose_radius
    far = [(c[0] + reach * u[0], c[1] + reach * u[1]) for u in (uf, ub)]
    return unary_union([_disk(c, R)] + [_disk(p, R) for p in far]).convex_hull


def _outline_of(polygon: Polygon, tool, note: str):
    """A ToolOutline (material_sweep's input) for an envelope: the whole
    boundary counts as cutting edge, since where the real edge stops is not
    known (so no rub is judged on it)."""
    from geometry.tool_outline import ToolOutline
    from models.tool import nose_centre_offset
    ring = [tuple(p) for p in polygon.exterior.coords]
    return ToolOutline(ring, nose_centre_offset(tool), tool.nose_radius, [ring], 0.0, False, [note])


def _q(tool) -> int:
    return int(getattr(tool.orientation, "value", tool.orientation) or 0)


def envelope_note(tool) -> str:
    """Operator text for a tier-2 tool: what the check assumed and the fix."""
    n = tool.tool_number
    if tool.insert_shape == "groove" and tool.blade_width > 0:
        return (f"T{n}'s blade length is not on its tool card, so the check took its "
                f"{tool.blade_width:.4f} blade as running all the way back. Enter the blade's "
                f"length in the IC field of T{n}'s Tools-tab card and the check uses its real "
                "shape.")
    return (f"T{n}'s size is not on its tool card, so the check took the tool as filling its "
            f"edge angles (I{tool.front_angle:g} J{tool.back_angle:g}) all the way back. Enter "
            f"its size on T{n}'s Tools-tab card (the ISO code or IC for an insert; for a custom "
            "tool, its width across its edges in the IC field) and the check uses its real "
            "shape.")


def tool_body(tool, reach: float = CUT_REACH) -> ToolBody:
    """The body of `tool` (a ToolDef) for the checks; `reach` (inches) is how
    far a tier-2 envelope runs out from the nose (reach_over). Never raises
    for a tool the checks can sweep; a tool with no geometry at all is tier 3
    (the callers' sweep_geometry_known refusal covers it)."""
    from geometry.tool_outline import tool_outline
    from models.tool import insert_size_known, tool_insert
    from models.tool_policy import edge_angles_known
    from validation.material_sweep import outline_polygon
    spec = tool_insert(tool)
    groove = spec.shape == "groove"
    # tool_outline draws a cornered insert only from edge angles that make a
    # corner (J > I, less than 180 apart); a blade needs its width.
    drawable = (spec.blade_width > 0 if groove else spec.shape in ("R", "drill")
                or (edge_angles_known(tool) and spec.back_angle - spec.front_angle < 180.0))
    if insert_size_known(tool) and drawable:
        outline = tool_outline(spec)
        body = outline_polygon(outline)
        return ToolBody(OUTLINE, body, body, outline, "", outline)
    reach = max(reach, CUT_REACH)
    if groove and spec.blade_width > 0:
        note = envelope_note(tool)
        strip = tool_outline(replace(spec, ic=reach))
        cut = tool_outline(replace(spec, ic=CUT_REACH))
        return ToolBody(ENVELOPE, outline_polygon(strip), outline_polygon(cut), strip, note, cut)
    if edge_angles_known(tool):
        note = envelope_note(tool)
        contact = edge_envelope(tool, reach)
        cut = edge_envelope(tool, CUT_REACH)
        return ToolBody(ENVELOPE, contact, cut, _outline_of(contact, tool, note), note,
                        _outline_of(cut, tool, note))
    return ToolBody(NOSE, Polygon(), Polygon())


def reach_over(material, point_lists: Iterable) -> float:
    """How far a tier-2 envelope must run out to meet anything the check can:
    the diagonal of the box around the material and every point the
    controlled point visits, plus CUT_REACH."""
    xs, ys = [], []
    if material is not None and not material.is_empty:
        b = material.bounds
        xs += [b[0], b[2]]
        ys += [b[1], b[3]]
    for pts in point_lists:
        for r, z in pts:
            xs.append(r)
            ys.append(z)
    if not xs:
        return CUT_REACH
    return Point(min(xs), min(ys)).distance(Point(max(xs), max(ys))) + CUT_REACH


def tool_name(tool, body: Optional[ToolBody] = None) -> str:
    """How refusals name the tool: T4 (Q2, C IC .5000) for a known size,
    T4 (Q2, size not on its card) otherwise."""
    body = body or tool_body(tool)
    if body.tier == OUTLINE:
        return f"T{tool.tool_number} (Q{_q(tool)}, {tool.insert_shape} IC {tool.insert_ic:.4f})"
    return f"T{tool.tool_number} (Q{_q(tool)}, size not on its card)"
