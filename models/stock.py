"""Stock material definition for Industry CAM Engine.

Defines the raw material dimensions and approach/park positions.
Zero external dependencies.
"""

from dataclasses import dataclass
from models.profile import MachiningMode
from models.params import FacingParams, FaceFeed
from models.constants import TOLERANCE


@dataclass(frozen=True)
class StockDef:
    """Stock material definition and approach/park positions.

    Coordinates:
        diameter: Stock OD in DIAMETER (inches)
        x_start: where the cleanup / finish contours start (DIAMETER): Face
            limit X with Finish with Facing on, else the approach X
        z_start: approach Z (positive); the stock face when stock stands in
            front of Z0 (pipeline.model_builder)
        z_end: Derived operation cutting depth (inches, negative)
        back_face_z: Physical stock back face; None retains legacy operation extent.
        x_park: X park position (DIAMETER, safe retract)
        z_park: Z park position (inches, safe retract)
        pilot_hole_dia: ID mode pilot hole diameter. 0 = no pilot hole.
        facing: the block's facing settings (issue #26). None: a StockDef built
            directly (tests, tools) - X start / Z start mean what they meant
            before issue #26 (legacy_facing reads them the same way).
    """
    diameter: float
    x_start: float
    z_start: float
    z_end: float
    mode: MachiningMode = MachiningMode.OD
    x_park: float = 3.0
    z_park: float = 3.0
    pilot_hole_dia: float = 0.0
    back_face_z: float | None = None  # Physical stock back face; z_end is operation depth.
    # True when no stock stands in front of Z0 (the face is already at Z0);
    # z_start is then only approach clearance (model_builder._safe_z_start).
    face_at_z0: bool = False
    facing: FacingParams | None = None

    @property
    def physical_z_end(self) -> float:
        return self.z_end if self.back_face_z is None else self.back_face_z


def stock_front_z(stock) -> float:
    """Z of the bar's raw front face, where the material really ends (audit
    1.6). `StockDef.z_start` is the APPROACH Z only (motion clearance, never
    below the bar's front), so it is not read for material except by a
    StockDef built without facing settings, where Z start is the face:

    - the face is already at Z0 (face_at_z0: both face operations off, or
      Stock face Z at or below the allowance): 0;
    - a facing-only block: its rectangle's Z start (the raw face);
    - a profile block's facing settings: Stock face Z (owner F19 ruling,
      issue #23: no face pass in the air between Stock face Z and a higher
      Approach Z);
    - no facing settings (a StockDef built directly): Z start.

    One definition for the face planner, the material model
    (initial_material_rect), the cut-region and rapid checks, the graph, the
    DXF and the program header. Read with getattr so the checks' light-weight
    stand-ins work too."""
    if getattr(stock, "face_at_z0", False):
        return 0.0
    rect = facing_rect(stock)
    if rect is not None:
        return rect[2]
    facing = getattr(stock, "facing", None)
    if facing is not None:
        return max(facing.stock_face_z, 0.0)
    return max(stock.z_start, 0.0)


def initial_material_rect(stock, mode_id: bool):
    """The bar before the block runs, (r_in, r_out, z_back, z_front), radius
    space, inches: from the axis (OD) or the pilot hole (ID) to the stock OD,
    from Z end (behind it the bar goes on to the chuck; retained stock behind
    the operation is the finished part's) to the raw front face
    (stock_front_z). Owner ruling 2026-12-11 (audit 1.6): the WHOLE bar is raw
    up to Stock face Z - superseding the 2026-11-12 rule that only the face
    band stood in front of Z0. Material is then removed only by replaying the
    program's feeds. The one initial-material model of the facing-only check,
    the cut regions, the rapid checks, the graph, the DXF and the header."""
    r_in = stock.pilot_hole_dia / 2.0 if mode_id else 0.0
    return (r_in, stock.diameter / 2.0, stock.z_end, max(stock_front_z(stock), 0.0))


def face_band(stock, mode_id: bool):
    """(r_lo, r_hi, z_lo) of what this block faces in front of the finished
    face, radius space, or None when it faces nothing: a facing-only block's
    rectangle (z_lo its Z end); a profile block with Face roughing or Finish
    with Facing, from Face limit X out to the stock OD (OD) / from the pilot
    out to Face limit X (ID) (z_lo 0); a StockDef without facing settings, the
    same with X start. Owner ruling 2026-12-11: the operator chooses how much
    of the face to machine; material in front of the face outside this band
    is legitimate leftover (leftover_face_rects), never an error, but it is
    material for every collision check."""
    if stock_front_z(stock) <= 0.0:
        return None
    r_pilot = stock.pilot_hole_dia / 2.0 if mode_id else 0.0
    R = stock.diameter / 2.0
    rect = facing_rect(stock)
    if rect is not None:
        xs, xe, _zs, ze = rect
        lo, hi = sorted((xs / 2.0, xe / 2.0))
        return (max(lo, r_pilot), min(hi, R), ze)
    facing = getattr(stock, "facing", None)
    if facing is not None and not (facing.face_roughing or facing.finish_with_facing):
        return None
    inner = face_inner_x(stock) / 2.0
    lo, hi = (r_pilot, min(inner, R)) if mode_id else (max(inner, 0.0), R)
    return (lo, hi, 0.0) if hi > lo else None


def leftover_face_rects(stock, mode_id: bool):
    """The material in front of the finished face that this block does not
    face, [(r_lo, r_hi, z_lo, z_front)], radius space: the bar's front
    (initial_material_rect) outside face_band. Leftover by the operator's
    choice (owner ruling 2026-12-11); the collision checks name it when a
    rapid or feed would run into it."""
    r_in, R, _back, front = initial_material_rect(stock, mode_id)
    band = face_band(stock, mode_id)
    rect = facing_rect(stock)
    z_lo = rect[3] if rect is not None else 0.0
    if front <= z_lo:
        return []
    if band is None:
        return [(r_in, R, z_lo, front)]
    lo, hi, _z = band
    out = []
    if lo > r_in:
        out.append((r_in, lo, z_lo, front))
    if hi < R:
        out.append((hi, R, z_lo, front))
    return out


def face_inner_x(stock) -> float:
    """Where the stock in front of Z0 stops on the part side (DIAMETER): the
    block's Face limit X, or X start for a StockDef built without facing
    settings. Read with getattr for the checks' light-weight stand-ins."""
    facing = getattr(stock, "facing", None)
    return facing.face_limit_x if facing is not None else stock.x_start


def facing_rect(stock):
    """(X start, X end, Z start, Z end) of a facing-only block (Profile Off,
    X in DIAMETER), or None for any other block. Read with getattr for the
    checks' light-weight stand-ins."""
    facing = getattr(stock, "facing", None)
    if facing is None or facing.profile or facing.rect_x_start is None:
        return None
    return (facing.rect_x_start, facing.rect_x_end, facing.rect_z_start, facing.rect_z_end)


def on_face_side(mode: MachiningMode, x_dia: float, first_x_dia: float) -> bool:
    """Is X (diameter) on the face side of the profile's first point?

    OD: inside it (smaller X), or at the centre when the profile starts there
    (a dome or point: the face has no width). ID: outside it (larger X), on the
    annulus between the bore mouth and the OD. The rule the finish and cleanup
    planners have used since 2026-11-11 to decide that the contour starts on
    the face (planners/finish_planner.py).
    """
    if mode == MachiningMode.ID:
        return x_dia > first_x_dia + TOLERANCE
    return x_dia < first_x_dia - TOLERANCE or (first_x_dia <= TOLERANCE and x_dia <= TOLERANCE)


def legacy_facing(mode: MachiningMode, x_start: float, z_start: float, fin_allowance: float,
                  stock_dia: float, pilot_dia: float, first_x_dia: float) -> FacingParams:
    """The facing settings a program saved before issue #26 meant, from its
    X Start / Z Start (owner ruling 2026-12-10: every saved program must
    generate byte-identical G-code).

    - Face roughing: the old face planner planned passes - Z Start above the
      allowance (the face not at Z0) AND its X band from the stock OD (OD) /
      pilot (ID) to X Start overlapping the bar, and for an ID X Start not at
      the bore's first point. X Start AT the stock (the old way to say "no
      facing") is Face roughing off, not on with nothing to face.
    - Feed in X (the only direction there was).
    - Stock face Z = Z Start; Face limit X = X Start = approach X.
    - Finish with Facing: X Start on the face side of the first point (OD).
      An ID block is off: before issue #26 an ID cleanup always came from the
      pilot hole and the finish's lead across the face was treated as air
      (planners/comp_contour.py), so no ID program finished along its face.
    - Approach Z = Z Start (raised to the allowance + .050 when at or below
      the allowance, exactly as before).
    """
    fin_r = fin_allowance / 2.0
    is_id = mode == MachiningMode.ID
    in_front = z_start > fin_r + 0.001          # model_builder._safe_z_start threshold
    edge = pilot_dia if is_id else stock_dia
    band_lo = max(min(edge, x_start), pilot_dia if is_id else 0.0)
    band_hi = min(max(edge, x_start), stock_dia)
    band = abs(edge - x_start) >= TOLERANCE * 2 and band_hi - band_lo >= TOLERANCE * 2
    id_at_first = is_id and abs(x_start - first_x_dia) < TOLERANCE
    return FacingParams(
        face_roughing=bool(in_front and band and not id_at_first),
        finish_with_facing=not is_id and on_face_side(mode, x_start, first_x_dia),
        stock_face_z=z_start,
        face_limit_x=x_start,
        approach_x=x_start,
        approach_z=z_start,
        feed_direction=FaceFeed.X,
    )
