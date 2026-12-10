"""Model builder for Industry CAM Engine.

Converts raw UI field values into typed dataclasses.
This is the ONLY place where string→enum conversion and field validation happens.
No Qt imports — testable without a display.

Imports from: models/
"""

from typing import List, Tuple, Optional

from models.profile import (
    ClosedProfile, ProfileMove, SegmentType, MachiningMode,
    CornerBreak, CornerBreakType,
)
from models.stock import StockDef, legacy_facing, on_face_side
from models.params import RoughingParams, FinishingParams, RoughingStrategy, FacingParams
from models.tool import ToolDef


def build_from_fields(
    segments: List[dict],
    stock_dia: float,
    x_start: float,
    z_start: float,
    z_end: float,
    mode: str,
    pilot_hole_dia: float,
    doc_dia: float,
    feed: float,
    strategy: str,
    fin_allowance: float,
    peck_enabled: bool,
    peck_length: Optional[float],
    spindle_rpm: float,
    finish_passes: int,
    finish_doc_dia: float,
    finish_feed: float,
    tool_def: ToolDef,
    x_park: float = 3.0,
    z_park: float = 3.0,
    corner_breaks: Optional[List[Optional[dict]]] = None,
    stock_back_z: Optional[float] = None,
    finish_spring_pass: bool = False,
    facing: Optional[FacingParams] = None,
) -> Tuple[ClosedProfile, StockDef, RoughingParams, FinishingParams]:
    """Convert raw UI field values into typed dataclasses.

    Args:
        segments: List of segment dicts [{"type": "line", "x": 1.0, "z": -0.5}, ...]
        stock_dia: Stock diameter (inches)
        x_start: X approach position (diameter)
        z_start: Z approach position (inches, positive)
        z_end: Legacy argument retained for callers; contour geometry determines depth.
        stock_back_z: Optional physical stock back face, separate from operation depth.
        mode: "od" or "id"
        pilot_hole_dia: Pilot hole diameter (0 if none)
        doc_dia: Depth of cut (diameter)
        feed: Feed rate (inches/rev)
        strategy: "staircase" or "offset_contour"
        fin_allowance: Finish allowance (diameter)
        peck_enabled: Whether peck roughing is active
        peck_length: Peck interval (inches) or None
        spindle_rpm: Spindle speed
        finish_passes: Number of finish passes
        finish_doc_dia: Finish DOC (diameter)
        finish_feed: Finish feed rate
        tool_def: ToolDef from tool table
        x_park: X park position (diameter)
        z_park: Z park position (inches)
        corner_breaks: Optional list of corner break dicts
        facing: The block's facing settings (issue #26). None: derived from
            x_start / z_start as a program saved before issue #26 meant them
            (models.stock.legacy_facing); otherwise x_start / z_start are unused.

    Returns:
        Tuple of (ClosedProfile, StockDef, RoughingParams, FinishingParams)

    Raises:
        ValueError: If required fields are missing or invalid
    """
    # Validate required fields
    facing_only = facing is not None and not facing.profile
    if not segments and not facing_only:
        raise ValueError(
            "This block has no profile segments, so there is no shape to cut. "
            "Add at least one segment.")
    if stock_dia <= 0:
        raise ValueError(f"Stock diameter must be positive. Got: {stock_dia}")
    if doc_dia <= 0:
        raise ValueError(f"DOC must be positive. Got: {doc_dia}")
    if feed <= 0:
        raise ValueError(f"Feed rate must be positive. Got: {feed}")

    # Convert mode string to enum
    try:
        machining_mode = MachiningMode(mode.lower())
    except ValueError:
        raise ValueError(f"Invalid mode: '{mode}'. Must be 'od' or 'id'.")

    # Convert strategy string to enum
    try:
        roughing_strategy = RoughingStrategy(strategy.lower())
    except ValueError:
        raise ValueError(f"Invalid strategy: '{strategy}'. Must be 'staircase' or 'offset_contour'.")

    if facing_only:
        return _facing_only_fields(
            facing, machining_mode, stock_dia, pilot_hole_dia, stock_back_z, doc_dia, feed,
            roughing_strategy, fin_allowance, spindle_rpm, finish_passes, finish_feed,
            finish_spring_pass, x_park, z_park, tool_def)

    profile = profile_from_fields(segments, mode, corner_breaks)
    from geometry.zone_builder import contour_z_end
    from dataclasses import replace
    operation_z_end = contour_z_end(profile)
    profile = replace(profile, z_end=operation_z_end)

    from math import isfinite
    from models.constants import TOLERANCE
    if stock_back_z is not None and not isfinite(stock_back_z):
        raise ValueError(f"Stock back face must be a real number. Got: {stock_back_z}")
    if stock_back_z is not None and stock_back_z > operation_z_end + TOLERANCE:
        raise ValueError(
            f"The stock back face (Z{stock_back_z:+.4f}) is in front of where this "
            f"operation cuts to (Z{operation_z_end:+.4f}), so the profile would run "
            "off the end of the material. Set the stock back face to "
            f"Z{operation_z_end:+.4f} or deeper, or shorten the profile.")
    if machining_mode_is_id(mode) and not (pilot_hole_dia > 0):
        # campaign A5a (2026-12-08): with no pilot the planners bored from solid
        # (the bar fed axially into the core) and "retracted" to the centreline.
        raise ValueError(
            "An ID (boring) profile needs a pilot hole: enter the drilled hole's "
            "diameter in Stock > Pilot Hole. A boring bar can't cut from solid - "
            "drill first.")
    _check_stock_size(profile, stock_dia, pilot_hole_dia, fin_allowance)

    if facing is None:
        # No facing settings (a program saved before issue #26, or a caller
        # that only knows X Start / Z Start): what they meant then.
        facing = legacy_facing(machining_mode, x_start, z_start, fin_allowance,
                               stock_dia, pilot_hole_dia, profile.segments[0].x)
    _check_facing(facing, profile, machining_mode, stock_dia, pilot_hole_dia,
                  fin_allowance, doc_dia)
    stock_x_start, stock_z_start, face_at_z0 = engine_start(facing, fin_allowance)

    stock = StockDef(
        diameter=stock_dia,
        x_start=stock_x_start,
        z_start=stock_z_start,
        face_at_z0=face_at_z0,
        z_end=operation_z_end,
        back_face_z=stock_back_z,
        mode=machining_mode,
        x_park=x_park,
        z_park=z_park,
        pilot_hole_dia=pilot_hole_dia,
        facing=facing,
    )

    roughing = RoughingParams(
        doc_dia=doc_dia,
        feed=feed,
        strategy=roughing_strategy,
        fin_allowance=fin_allowance,
        peck_enabled=peck_enabled,
        peck_length=peck_length,
        spindle_rpm=spindle_rpm,
    )

    finishing = FinishingParams(
        passes=finish_passes,
        doc_dia=FinishingParams.doc_from_allowance(fin_allowance, finish_passes),
        feed=finish_feed,
        spring_pass=finish_spring_pass,
    )

    return profile, stock, roughing, finishing


FACING_ONLY_DEPTH = 0.25   # bar modelled behind Z end when no stock back face is given


def _facing_only_fields(facing, mode, stock_dia, pilot_hole_dia, stock_back_z, doc_dia, feed,
                        strategy, fin_allowance, spindle_rpm, finish_passes, finish_feed,
                        finish_spring_pass, x_park, z_park, tool):
    """A facing-only block (Profile Off; owner ruling 2026-12-10 on issue #26):
    no segments. It faces the rectangle X start..X end (diameter) by Z start
    (the raw face, where cutting begins) .. Z end (the finished face), starting
    at (X start, Z start). Returns the same four objects as build_from_fields
    (pipeline._execute_facing_only plans it; no zones are built).

    The engine's model of the work (the cut-region and rapid checks,
    validation/cut_regions.stock_polygon): the bar behind Z end, and from
    X end out to the stock OD (OD) / from the pilot out to X end (ID) up to
    Z start. Beyond X end the face is taken as at Z end or open; the passes
    never cross X end (they are uncompensated, the nose on the rectangle's
    side). The profile is the finished part's outline: the face at Z end and
    the bar's edge behind it."""
    from math import isfinite
    from models.constants import TOLERANCE
    is_id = mode == MachiningMode.ID
    xs, xe = facing.rect_x_start, facing.rect_x_end
    zs, ze = facing.rect_z_start, facing.rect_z_end
    if any(v is None or not isfinite(v) for v in (xs, xe, zs, ze)):
        raise ValueError(
            "A facing-only block needs X start, X end, Z start and Z end as numbers. Got: "
            f"X start {xs!r}, X end {xe!r}, Z start {zs!r}, Z end {ze!r}.")
    if min(xs, xe) < 0:
        raise ValueError(
            f"X start (\u00d8{xs:.4f}) and X end (\u00d8{xe:.4f}) are diameters and can't be "
            "negative.")
    if is_id and not (pilot_hole_dia > 0):
        raise ValueError(
            "An ID facing block needs a pilot hole: enter the drilled hole's diameter in "
            "Stock > Pilot Hole.")
    if abs(xs - xe) < TOLERANCE * 2:
        raise ValueError(
            f"X start and X end are the same (\u00d8{xs:.4f}), so the face to cut has no "
            f"width. Set X start to where the cut begins and X end to where it stops.")
    if is_id and xs > xe:
        raise ValueError(
            f"On an ID facing block the passes go from the bore out, so X start must be "
            f"smaller than X end. X start is \u00d8{xs:.4f} and X end \u00d8{xe:.4f}: swap them, "
            "or make this an OD block.")
    if not is_id and xs < xe:
        raise ValueError(
            f"On an OD facing block the passes go from the outside in, so X start must be "
            f"larger than X end. X start is \u00d8{xs:.4f} and X end \u00d8{xe:.4f}: swap them, "
            "or make this an ID block.")
    if ze >= zs - TOLERANCE:
        raise ValueError(
            f"Z end ({ze:+.4f}) is at or above Z start ({zs:+.4f}). Z start is the raw face, "
            "where cutting begins; Z end is the finished face below it (normally 0). Set Z "
            "end below Z start.")
    fin_r = fin_allowance / 2.0
    if not facing.face_roughing and zs - ze > fin_r + 0.001:
        raise ValueError(
            f"Face roughing is off, so the finish face pass at Z end would take the whole "
            f"{zs - ze:.4f} from Z start ({zs:+.4f}) to Z end ({ze:+.4f}) in one cut at the "
            f"finish feed (it takes the allowance, {fin_r:.4f}). Turn on Face roughing, or set "
            "Z start to the actual bar end.")
    back = stock_back_z if stock_back_z is not None else ze - FACING_ONLY_DEPTH
    if not isfinite(back) or back >= ze - TOLERANCE:
        raise ValueError(
            f"The stock back face (Z{back:+.4f}) must be behind Z end ({ze:+.4f}).")
    # The finished part: the bar behind Z end, and (when X start is inside the
    # bar) the ring beyond X start up to Z start, which this block leaves - the
    # gouge check then sees a nose crossing X start (PR #33 re-review).
    edge = pilot_hole_dia if is_id else stock_dia
    _check_facing_tool(tool, mode, xs, xe, edge)
    beyond = (xs > edge + TOLERANCE) if is_id else (xs < edge - TOLERANCE)
    pts = ([(xe, ze), (xs, ze), (xs, zs), (edge, zs), (edge, back)] if beyond
           else [(xe, ze), (edge, ze), (edge, back)])
    profile = ClosedProfile(
        segments=[ProfileMove(segment_type=SegmentType.LINE, x=x, z=z) for x, z in pts],
        corner_breaks=[None] * (len(pts) - 1), mode=mode, z_start=ze, z_end=back)
    # x_start: where the finish face pass starts (X end); z_start: the raw face.
    stock = StockDef(diameter=stock_dia, x_start=xe, z_start=zs, face_at_z0=False,
                     z_end=back, back_face_z=stock_back_z, mode=mode, x_park=x_park,
                     z_park=z_park, pilot_hole_dia=pilot_hole_dia, facing=facing)
    roughing = RoughingParams(doc_dia=doc_dia, feed=feed, strategy=strategy,
                              fin_allowance=fin_allowance, peck_enabled=False, peck_length=None,
                              spindle_rpm=spindle_rpm)
    finishing = FinishingParams(
        passes=finish_passes,
        doc_dia=FinishingParams.doc_from_allowance(fin_allowance, finish_passes),
        feed=finish_feed, spring_pass=finish_spring_pass)
    return profile, stock, roughing, finishing


def facing_orientations(mode: MachiningMode) -> list:
    """Orientations (Q) that can face a facing-only block (issue #26, PR #33
    re-review), from models.tool.Q_TIP_DIRECTION: the cutting corner points
    toward the chuck or straight in toward the part (tip direction Z <= 0) and
    not away from this side (OD radial <= 0, ID >= 0), and there is a corner
    (not Q9). A corner pointing toward the tailstock (OD Q1/Q5, ID Q4/Q5) puts
    the insert behind the face it would cut."""
    from models.tool import Q_TIP_DIRECTION
    is_id = mode == MachiningMode.ID
    return sorted(q for q, (dr, dz) in Q_TIP_DIRECTION.items()
                  if dz <= 0 and (dr, dz) != (0, 0) and (dr >= 0 if is_id else dr <= 0))


def _check_facing_tool(tool, mode: MachiningMode, x_start: float, x_end: float,
                       bar_edge: float) -> None:
    """Refuse, before planning, a tool a facing-only block can't face with:
    an orientation outside facing_orientations, or a nose too wide for the
    rectangle (its nose must fit between X start and X end without crossing
    either)."""
    from models.constants import TOLERANCE
    from planners.face_planner import rect_nose_limits
    q = int(getattr(tool.orientation, "value", tool.orientation) or 0)
    ok = facing_orientations(mode)
    side = "ID" if mode == MachiningMode.ID else "OD"
    if q not in ok:
        why = ("it has no orientation set" if q == 0 else
               "a round / centre orientation, with no cutting corner" if q == 9 else
               "its cutting corner points toward the tailstock (+Z), so its insert sits "
               "behind the face it would cut" if q in (1, 4, 5) else
               "its cutting corner points away from this side of the part")
        raise ValueError(
            f"T{tool.tool_number} is Q{q}: {why}. A facing-only {side} block faces with the "
            f"corner pointing toward the chuck or straight in: Q{', Q'.join(map(str, ok))}. "
            f"Choose a tool with one of those orientations.")
    from models.tool import insert_size_known, insert_size_refusal
    if not insert_size_known(tool):
        # The whole-insert check (validation/facing_only_body) needs the real
        # body: no nominal size (PR #33 re-review).
        raise ValueError(insert_size_refusal(tool))
    c_xs, c_xe = rect_nose_limits(tool, mode, x_start, x_end, bar_edge)
    away = -1.0 if mode == MachiningMode.ID else 1.0
    if (c_xs - c_xe) * away <= TOLERANCE:
        raise ValueError(
            f"X start \u00d8{x_start:.4f} to X end \u00d8{x_end:.4f} is too narrow for "
            f"T{tool.tool_number}'s nose (R{tool.nose_radius:.4f}): the nose can't fit between "
            f"them without crossing one (it needs more than Ø{4.0 * tool.nose_radius:.4f} "
            "between them, or more than its own diameter from the centreline). Widen the "
            "rectangle, or use a tool with a smaller nose radius.")


def stock_in_front(facing: FacingParams, fin_allowance: float) -> bool:
    """Does stock stand in front of Z0 that this block faces? Only when a face
    operation is on (Face roughing or Finish with Facing) and Stock face Z is
    above the allowance (the threshold Z Start always used). With both off the
    face is at Z0: Z is touched off on the faced end (owner 2026-12-10)."""
    return ((facing.face_roughing or facing.finish_with_facing)
            and facing.stock_face_z > fin_allowance / 2.0 + 0.001)


def engine_start(facing: FacingParams, fin_allowance: float):
    """(x_start, z_start, face_at_z0) for StockDef from the facing settings.

    x_start is where the cleanup / finish contours start: Face limit X when
    Finish with Facing is on (they run out along the face into the profile),
    else the approach X. z_start is the approach Z, never below the stock face
    when stock stands in front of Z0. For a program saved before issue #26
    (legacy_facing) these are exactly its old X Start, _safe_z_start(Z Start)
    and face_at_z0, so it generates the same G-code.
    """
    x_start = facing.face_limit_x if facing.finish_with_facing else facing.approach_x
    approach = _safe_z_start(facing.approach_z, fin_allowance)
    if stock_in_front(facing, fin_allowance):
        return x_start, max(facing.stock_face_z, approach), False
    return x_start, approach, True


def _check_facing(facing: FacingParams, profile: ClosedProfile, mode: MachiningMode,
                  stock_dia: float, pilot_hole_dia: float, fin_allowance: float,
                  doc_dia: float) -> None:
    """Plain refusals for facing settings that cannot be cut (issue #26), before
    planning. Raises ValueError naming the numbers and the fix."""
    from math import isfinite
    from models.constants import TOLERANCE
    for name, v in (("Stock face Z", facing.stock_face_z), ("Face limit X", facing.face_limit_x),
                    ("Approach X", facing.approach_x), ("Approach Z", facing.approach_z)):
        if not isfinite(v):
            raise ValueError(f"{name} must be a real number. Got: {v!r}")
    is_id = mode == MachiningMode.ID
    fx = profile.segments[0].x
    fl = facing.face_limit_x
    # Finish with Facing starts the finishing contour on the face at Face limit
    # X, so Face limit X must be on the face side of the first point. Face
    # roughing alone with Face limit X at or outside it faces only the ring
    # outside Face limit X: allowed, with a Generate note (pipeline
    # _facing_notes) - that is what every program saved with Z Start above the
    # allowance and X Start at or outside the first point did, including the
    # 2026-12-10 chamfer-entry cases (X start at / outside the chamfer start).
    if facing.finish_with_facing and not on_face_side(mode, fl, fx):
        if is_id:
            raise ValueError(
                f"Face limit X (\u00d8{fl:.4f}) is at or inside the bore's first point "
                f"(\u00d8{fx:.4f}). With Finish with Facing on, the cleanup and finish start "
                f"on the face at Face limit X and run in along it into the bore, so Face "
                f"limit X must be larger than \u00d8{fx:.4f}. Set it there, or turn Finish "
                f"with Facing off.")
        raise ValueError(
            f"Face limit X (\u00d8{fl:.4f}) is at or outside the profile's first point "
            f"(\u00d8{fx:.4f}). With Finish with Facing on, the cleanup and finish start on "
            f"the face at Face limit X, the face's inner diameter (0 for the whole end), "
            f"and run out along it into the profile, so Face limit X must be smaller than "
            f"\u00d8{fx:.4f}. Set it there, or turn Finish with Facing off.")
    # OD only: an ID cleanup / finish without the face leg comes in from the
    # pilot hole whatever the approach X (its lead across the face is air).
    ax = facing.approach_x
    if not facing.finish_with_facing and not is_id and ax < fx - TOLERANCE:
        raise ValueError(
            f"Approach X (\u00d8{ax:.4f}) is inside the profile's first point (\u00d8{fx:.4f}). "
            f"With Finish with Facing off the cleanup and finish come in at or outside the "
            f"first point and leave the face alone. Set Approach X to \u00d8{fx:.4f} or larger "
            "(the stock diameter), or turn Finish with Facing on.")
    fin_r = fin_allowance / 2.0
    if facing.finish_with_facing and not facing.face_roughing and stock_in_front(facing, fin_allowance):
        face_stock = facing.stock_face_z - fin_r
        step = doc_dia / 2.0
        if face_stock > step + TOLERANCE:
            raise ValueError(
                f"The face has {face_stock:.4f} of stock (Stock face Z "
                f"{facing.stock_face_z:+.4f} down to Z0 + the allowance {fin_r:.4f}). With "
                f"Face roughing off the cleanup takes it in one cut, and it can take up to "
                f"one roughing step, {step:.4f} (half the roughing DOC {doc_dia:.4f}, the "
                f"depth a face pass takes). Turn on Face roughing, or set Stock face Z to "
                f"the actual bar end.")


def _safe_z_start(z_start: float, fin_allowance: float) -> float:
    """Ensure Z_start provides a safe approach without unnecessary face passes.

    If Z_start is at or below the finish allowance threshold (Z=0 + fin_allowance),
    there's no meaningful face material to remove. In that case, bump Z_start to
    fin_allowance + 0.050" to provide a safe rapid approach clearance without
    generating TFZ face passes.

    This lets the user set Z_start=0 to skip face passes while still getting
    a safe approach distance.

    Args:
        z_start: User-specified Z start (positive = above face)
        fin_allowance: Finish allowance in DIAMETER

    Returns:
        Adjusted z_start value
    """
    fin_allowance_radius = fin_allowance / 2.0
    threshold = fin_allowance_radius + 0.001  # Slightly above fin_allowance

    if z_start <= threshold:
        # No face material — provide safe approach clearance only
        return fin_allowance_radius + 0.050

    return z_start


def machining_mode_is_id(mode) -> bool:
    return str(getattr(mode, "value", mode)).lower() == "id"


def _check_stock_size(profile: ClosedProfile, stock_dia: float, pilot_hole_dia: float,
                      fin_allowance: float) -> None:
    """The stock must leave room for the finish allowance around the profile.

    OD: stock diameter > largest finished diameter + finish allowance (dia).
    ID: pilot hole (if any) < smallest finished bore - finish allowance.
    Otherwise the cleanup/finish contour, which runs one finish allowance
    outside the profile, falls outside the stock where the profile meets it,
    gets clipped into separate pieces, and generation fails with a kernel-
    level error ("Cleanup clipping did not produce one connected contour").
    Checked on the profile END POINTS (segment end diameters).
    """
    from models.constants import TOLERANCE
    pts = [(m.x, m.z) for m in profile.segments]
    if len(pts) < 2:
        return
    od = profile.mode == MachiningMode.OD
    if not od and pilot_hole_dia <= 0:
        return
    limit = stock_dia if od else pilot_hole_dia
    name = "stock diameter" if od else "pilot hole"
    fix = ("Increase Stock > Diameter" if od else "Reduce the pilot hole diameter")

    def outside(d):          # beyond the stock surface (no material there)
        return d > limit + TOLERANCE if od else d < limit - TOLERANCE

    def no_room(d):          # closer to the stock surface than the allowance
        return d >= limit - fin_allowance - TOLERANCE if od \
            else d <= limit + fin_allowance + TOLERANCE

    for d, z in pts:
        if outside(d):
            raise ValueError(
                f"The profile goes outside the stock: Ø{d:.4f} at Z {z:.4f} is beyond "
                f"the {name} Ø{limit:.4f}. {fix}, or check that point.")
    # A stretch running along the stock surface with more profile after it.
    # (Ending on the stock surface, e.g. a step out to the bar, is fine.)
    for k in range(1, len(pts) - 1):
        (d0, z0), (d1, z1) = pts[k - 1], pts[k]
        if no_room(d0) and no_room(d1):
            need = (f"larger than Ø{max(d0, d1) + fin_allowance:.4f}" if od
                    else f"smaller than Ø{min(d0, d1) - fin_allowance:.4f}")
            raise ValueError(
                f"The {name} is too {'small' if od else 'large'}. The profile runs along "
                f"Ø{d1:.4f} from Z {z0:.4f} to Z {z1:.4f}, within the finish allowance "
                f"({fin_allowance:.4f} on the diameter) of the {name} Ø{limit:.4f}, and "
                f"continues after it, so the finish/cleanup pass cannot follow it. "
                f"{fix}: it must be {need}.")


def profile_from_fields(segments: List[dict], mode: str, corner_breaks=None) -> ClosedProfile:
    """Parse a contour identically for preview, depth calculation, and generation."""
    machining_mode = MachiningMode(mode.lower())
    # Convert segment dicts to ProfileMove objects
    profile_moves = []
    for i, seg in enumerate(segments):
        seg_type_str = seg.get("type", "line").lower()
        try:
            seg_type = SegmentType(seg_type_str)
        except ValueError:
            raise ValueError(f"Segment {i+1}: invalid type '{seg_type_str}'. Must be 'line' or 'arc'.")

        x = seg.get("x", seg.get("x_dia", 0.0))
        z = seg.get("z", 0.0)
        radius = seg.get("radius", 0.0)

        # Detect quadrant arc: "Q" (convex) or "-Q" (concave)
        radius_str = str(radius).strip().upper() if not isinstance(radius, (int, float)) else ""
        is_quadrant = radius_str in ("Q", "-Q")
        quadrant_sign = -1 if radius_str == "-Q" else 1
        if is_quadrant:
            radius_val = 0.0
        else:
            radius_val = float(radius)

        profile_moves.append(ProfileMove(
            segment_type=seg_type,
            x=float(x),
            z=float(z),
            radius=radius_val,
            quadrant=is_quadrant,
            quadrant_sign=quadrant_sign,
        ))

    # Convert corner breaks
    breaks: List[Optional[CornerBreak]] = []
    if corner_breaks and len(corner_breaks) == len(profile_moves) - 1:
        for cb in corner_breaks:
            if cb is None or cb.get("type", "none") == "none":
                breaks.append(None)
            else:
                cb_type = CornerBreakType(cb["type"])
                breaks.append(CornerBreak(
                    break_type=cb_type,
                    radius=cb.get("radius", 0.0),
                    size=cb.get("size", 0.0),
                    angle=cb.get("angle", 45.0),
                    trim=cb.get("trim", "nx"),
                ))
    else:
        # Default: no corner breaks
        breaks = [None] * max(0, len(profile_moves) - 1)

    profile = ClosedProfile(
        segments=profile_moves,
        corner_breaks=breaks,
        mode=machining_mode,
        z_start=0.0,  # Always 0 (finished face)
        z_end=min(float(seg.get("z", 0.0)) for seg in segments),
    )

    # Same-X arcs and arcs past their own X extreme are two pieces
    # (geometry/arc_entry.py, owner decision 2026-11-11).
    from geometry.arc_entry import normalize_profile
    return normalize_profile(profile)
