"""Face planner for Industry CAM Engine.

Plans face passes to remove the True Face Zone.
OD: Feed from Stock OD toward X_start, stepping Z by DOC from Z_start toward Z=0+fin_allowance
ID: Feed from Pilot Hole toward X_start, stepping Z by DOC from Z_start toward Z=0+fin_allowance
A pass is planned only where it removes stock (models.stock.stock_front_z).

Imports from: models/, intervals/ (Fiber not needed — face is rectangular)
"""

from typing import List, TYPE_CHECKING

from models.results import TurningPass, SweptRegion
from models.moves import ToolMove, MoveType, PassType
from models.tool import ToolDef
from models.params import RoughingParams, FaceFeed
from models.stock import StockDef, stock_front_z, face_inner_x
from models.profile import MachiningMode
from models.constants import TOLERANCE

if TYPE_CHECKING:
    from geometry.zone_query import ZoneQueryAPI

# Feed in Z columns (issue #26): each starts this far in front of the stock face
# (the roughing first-approach clearance, planners/rough_links.FIRST_Z_CLEAR),
# and pulls off 45 deg by this much (radius, inches) toward the cleared side.
_COLUMN_Z_CLEAR = 0.050
_COLUMN_PULL = 0.010
# Facing-only Feed in X: the first level rapids down to this far in front of
# Z start, then feeds (issue #26).
_RECT_ENTRY = 0.010


class FacePlanner:
    """Plans face passes to remove the True Face Zone.

    Face passes cut along the X axis (radial direction) at constant Z levels,
    stepping Z from Z_start toward Z=0+fin_allowance.

    OD mode: Feed from Stock OD → X_start (decreasing X)
    ID mode: Feed from Pilot Hole → X_start (increasing X)
    """

    def plan(
        self,
        stock: StockDef,
        tool: ToolDef,
        params: RoughingParams,
        mode: MachiningMode,
        zone_query: 'ZoneQueryAPI',
    ) -> List[TurningPass]:
        """Generate face passes.

        Returns:
            List of TurningPass objects for the face zone, ordered from Z_start toward Z=0.
        """
        facing = stock.facing
        if facing is not None and not facing.face_roughing:
            return []                     # Face roughing off (issue #26)
        doc_radius = params.doc_dia / 2.0
        fin_allowance_radius = params.fin_allowance / 2.0
        # Where facing stops: the block's Face limit X (issue #26), which is
        # X start for a StockDef built without facing settings.
        face_limit_dia = face_inner_x(stock)

        # Face zone Z boundaries
        z_top = stock.z_start  # Start cutting from here (positive Z)
        z_bottom = fin_allowance_radius  # Stop here — leave fin_allowance for finish pass

        # Check if there's actually a face zone to cut
        if z_top - z_bottom < TOLERANCE:
            return []  # No face material to remove

        # Determine X boundaries for face passes
        if mode == MachiningMode.OD:
            # OD: cut from stock OD inward to Face limit X
            x_feed_start_dia = stock.diameter  # Start at stock OD
            x_feed_end_dia = face_limit_dia
        else:
            # ID: cut from pilot hole outward to Face limit X
            x_feed_start_dia = stock.pilot_hole_dia  # Start at pilot hole
            x_feed_end_dia = face_limit_dia

        # Check if there's X travel for face passes
        if abs(x_feed_start_dia - x_feed_end_dia) < TOLERANCE * 2:
            return []  # No face zone (X_start == stock boundary)

        # A face pass exists only if it removes material (owner ruling
        # 2026-12-09, issue #23), as the stock model reads it: the bar spans
        # the axis (OD) / pilot hole (ID) to the stock OD in X and runs up to
        # stock_front_z in Z - the same model the cut-region and rapid checks
        # use. Its X band must overlap the bar (an OD X start outside the stock
        # OD, or an ID X start inside the pilot, faces only air) ...
        bar_lo = stock.pilot_hole_dia if mode == MachiningMode.ID else 0.0
        band_lo = max(min(x_feed_start_dia, x_feed_end_dia), bar_lo)
        band_hi = min(max(x_feed_start_dia, x_feed_end_dia), stock.diameter)
        if band_hi - band_lo < TOLERANCE * 2:
            return []
        # ... and its level must be below the bar's front (Z start at or below
        # the allowance means the face is already at Z0: no stock in front).
        z_front = stock_front_z(stock)

        if facing is not None and facing.feed_direction == FaceFeed.Z:
            return self._columns(stock, params, mode, x_feed_start_dia, x_feed_end_dia,
                                 band_lo, band_hi, min(z_top, z_front), z_bottom)

        # Generate Z levels for face passes (stepping from Z_start toward Z=0+fin_allowance)
        z_levels = self._levels(z_top, z_bottom, doc_radius, z_front)

        # Create passes
        passes = []
        for i, z_level in enumerate(z_levels):
            moves = []

            # Move 1: Feed Z step-down at stock OD (approach to this Z level)
            moves.append(ToolMove(
                move_type=MoveType.FEED,
                x=x_feed_start_dia,
                z=z_level,
                feed=params.feed,
                pass_type=PassType.FACE,
                pass_index=i,
            ))

            # Move 2: Feed X across the face (the actual face cut)
            moves.append(ToolMove(
                move_type=MoveType.FEED,
                x=x_feed_end_dia,
                z=z_level,
                feed=params.feed,
                pass_type=PassType.FACE,
                pass_index=i,
            ))

            # Swept region for this face pass
            prev_z = z_levels[i - 1] if i > 0 else min(z_top, z_front)
            swept = SweptRegion(
                x_min=min(x_feed_start_dia, x_feed_end_dia),
                x_max=max(x_feed_start_dia, x_feed_end_dia),
                z_start=prev_z,
                z_end=z_level,
            )

            turning_pass = TurningPass(
                x_level=z_level,
                z_start=z_level,
                z_end=z_level,
                pass_index=i,
                pass_type=PassType.FACE,
                moves=moves,
                swept_region=swept,
            )
            passes.append(turning_pass)

        return passes

    @staticmethod
    def _levels(z_top: float, z_bottom: float, doc_radius: float, z_front: float) -> List[float]:
        """Feed in X levels from z_top down to z_bottom by the DOC (radius).
        The last level lands exactly on z_bottom (issue #26), never past it: one
        a hair above it (DOC dividing the depth in floating point) is that
        level, not a sliver left on the face. Levels at or above z_front (the
        bar's front) remove nothing and are dropped (issue #23)."""
        z_levels = []
        z_current = z_top
        while z_current - z_bottom > TOLERANCE:
            z_current -= doc_radius
            if z_current < z_bottom + TOLERANCE:
                z_current = z_bottom
            if z_current < z_front - TOLERANCE:
                z_levels.append(z_current)
        return z_levels

    def plan_rect(self, params: RoughingParams, mode: MachiningMode, feed_direction: FaceFeed,
                  x_start: float, x_end: float, z_start: float, z_end: float, z_clear: float,
                  bar_lo: float, bar_hi: float) -> List[TurningPass]:
        """Face roughing of a facing-only block's rectangle (owner ruling
        2026-12-10, issue #26): X start..X end (DIAMETER) by Z start..Z end,
        down to Z end + the allowance. Pass order follows the side: from
        X start toward X end (OD outside in, ID bore out).

        Feed in X: levels step from Z start down to Z end + the allowance by
        the DOC (radius), the last exactly on it. Each comes in at the
        clearance Z over X start, down to the level above it (or just in
        front of Z start), feeds down to its level at X start, cuts to X end,
        pulls off 45 deg toward X start and leaves at the clearance Z.
        Feed in Z: columns step from X start toward X end (self._columns), the
        last exactly on X end, each from the clearance Z. Columns over no bar
        (X start outside the stock) are dropped.

        Uncompensated, like all roughing: the nose stays on the rectangle's
        side of X end (it never cuts past X end). Every move of a pass is in
        its ``moves``; the writer emits them as they are.
        """
        doc_radius = params.doc_dia / 2.0
        z_bottom = z_end + params.fin_allowance / 2.0
        if z_start - z_bottom <= TOLERANCE:
            return []
        lo, hi = min(x_start, x_end), max(x_start, x_end)
        if feed_direction == FaceFeed.Z:
            return self._columns(None, params, mode, x_start, x_end,
                                 max(lo, bar_lo), min(hi, bar_hi), z_start, z_bottom,
                                 z_clear=z_clear)
        away = 1.0 if mode == MachiningMode.OD else -1.0     # toward X start
        levels = self._levels(z_start, z_bottom, doc_radius, z_start + 1.0)
        passes = []
        for i, z in enumerate(levels):
            above = levels[i - 1] if i else min(z_start + _RECT_ENTRY, z_clear)
            pull_x = max(0.0, x_end + away * 2.0 * _COLUMN_PULL)
            moves = [
                ToolMove(move_type=MoveType.RAPID, x=x_start, z=z_clear,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=x_start, z=above,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.FEED, x=x_start, z=z, feed=params.feed,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.FEED, x=x_end, z=z, feed=params.feed,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=pull_x, z=z + _COLUMN_PULL,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=pull_x, z=z_clear,
                         pass_type=PassType.FACE, pass_index=i),
            ]
            passes.append(TurningPass(
                x_level=x_start, z_start=z_clear, z_end=z, pass_index=i,
                pass_type=PassType.FACE, moves=moves,
                swept_region=SweptRegion(x_min=lo, x_max=hi,
                                         z_start=levels[i - 1] if i else z_start, z_end=z)))
        return passes

    @staticmethod
    def _columns(stock: StockDef, params: RoughingParams, mode: MachiningMode,
                 x_from_dia: float, x_to_dia: float, band_lo: float, band_hi: float,
                 z_top: float, z_bottom: float, z_clear: float = None) -> List[TurningPass]:
        """Feed in Z face roughing (issue #26): axial columns at constant X.

        Pass order is fixed by the side: OD columns progress X+ toward X- (the
        first one DOC in from the stock OD), ID columns X- toward X+ (the first
        one DOC out from the pilot). X steps by the roughing DOC on the radius;
        the last column lands exactly on Face limit X, never past it, and a DOC
        at least the face band gives one column. Each column plunges from in
        front of the stock face to Z0 + the allowance, then pulls off 45 deg
        toward the side it has just cleared and rapids back out in front of the
        face, so the next column starts from the air. A column that removes no
        stock (its ring outside the bar) is dropped, as for levels (issue #23).

        Every move of the column is in ``moves`` (approach included): the
        pipeline plans no transition between columns and the writer emits the
        moves as they are, so the motion validated is the motion emitted.
        """
        if z_top - z_bottom <= TOLERANCE:
            return []
        step = params.doc_dia                      # DOC on the radius = doc_dia on X
        away = 1.0 if mode == MachiningMode.OD else -1.0   # toward the cleared side
        if z_clear is None:
            z_clear = z_top + _COLUMN_Z_CLEAR
        columns = []
        prev = x_from_dia
        k = 1
        while True:
            x = x_from_dia - away * k * step
            if (x - x_to_dia) * away <= TOLERANCE:  # reached (or passed) the limit
                x = x_to_dia
            lo, hi = max(min(prev, x), band_lo), min(max(prev, x), band_hi)
            if hi - lo >= TOLERANCE * 2:
                columns.append(x)
            if x == x_to_dia:
                break
            prev = x
            k += 1
        passes = []
        for i, x in enumerate(columns):
            pull_x = max(0.0, x + away * 2.0 * _COLUMN_PULL)
            moves = [
                ToolMove(move_type=MoveType.RAPID, x=x, z=z_clear,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.FEED, x=x, z=z_bottom, feed=params.feed,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=pull_x, z=z_bottom + _COLUMN_PULL,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=pull_x, z=z_clear,
                         pass_type=PassType.FACE, pass_index=i),
            ]
            outer = columns[i - 1] if i > 0 else x_from_dia
            passes.append(TurningPass(
                x_level=x, z_start=z_clear, z_end=z_bottom, pass_index=i,
                pass_type=PassType.FACE, moves=moves,
                swept_region=SweptRegion(x_min=min(x, outer), x_max=max(x, outer),
                                         z_start=z_top, z_end=z_bottom),
            ))
        return passes
