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
from models.tool import ToolDef, nose_centre_offset
from models.params import RoughingParams, FaceFeed
from models.stock import StockDef, stock_front_z, face_inner_x
from models.profile import MachiningMode
from models.constants import TOLERANCE

if TYPE_CHECKING:
    from geometry.zone_query import ZoneQueryAPI

# Feed in Z columns (issue #26): each starts this far in front of the stock face
# (the roughing first-approach clearance, planners/rough_links.FIRST_Z_CLEAR),
# and pulls off 45 deg by this much (radius, inches) toward the cleared side.
# A facing-only block's clearance is raised to Z start + FACE_Z_CLEAR, and its
# finish pass pulls off by FACE_PULL (pipeline._execute_facing_only).
FACE_Z_CLEAR = 0.050
FACE_PULL = 0.010
# Facing-only Feed in X: the first level rapids down to this far in front of
# Z start, then feeds (issue #26). A clearance closer than this to Z start is
# raised to FACE_Z_CLEAR (pipeline._execute_facing_only).
RECT_ENTRY = 0.010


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

    def plan_rect(self, tool: ToolDef, params: RoughingParams, mode: MachiningMode,
                  feed_direction: FaceFeed, x_start: float, x_end: float, z_start: float,
                  z_end: float, z_clear: float, bar_lo: float, bar_hi: float) -> List[TurningPass]:
        """Face roughing of a facing-only block's rectangle (owner ruling
        2026-12-10, issue #26): X start..X end (DIAMETER) by Z start..Z end,
        down to Z end + the allowance, planned on the PHYSICAL NOSE (PR #33
        re-review): the nose circle never crosses X start, X end, Z start (below
        the clearance) or Z end, and each nose-centre position is programmed as
        the tool's imaginary tip (``rect_tip``; uncompensated, G40). Pass order
        follows the side: from X start toward X end (OD outside in, ID bore out).

        Feed in X: nose-bottom levels from Z start down to Z end + the
        allowance by the DOC (radius), the last exactly on it. Each comes in at
        the clearance over X start, rapids down over the level above (the first
        .010 in front of Z start), feeds down at X start, cuts to X end, pulls
        off 45 deg toward X start and leaves at the clearance.
        Feed in Z: nose-centre columns from X start (the nose tangent to it)
        toward X end by the DOC (radius), the last exactly on X end (tangent);
        each plunges from the clearance to Z end + the allowance, pulls off 45
        deg toward X start (straight up at X start itself) and leaves at the
        clearance. A column whose nose is wholly outside the bar is dropped.

        ``z_clear``: the clearance as the nose's lowest Z. ``bar_lo`` /
        ``bar_hi``: the bar's radial extent (DIAMETER).
        """
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the deepest level zb = Z end + the allowance (radius), nose-centre
        #     positions from nose-bottom levels (z + R, zb + R, the clearance + R), the 45
        #     deg pull-offs (c + away * p, z + R + p) and the column air test (c - R >= the
        #     bar OD / c + R <= the pilot: nose wholly off the bar).
        #   Kernel equivalent: the top of offset_face of the part below Z end by the
        #     allowance; the lowest Z of the kernel nose disk at each centre; the kernel
        #     boolean of that disk with the bar (empty = air).
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_plan_rect_nose_levels_and_air_vs_kernel
        #   To remove: place each centre from the offset of its level line by R on the kernel
        #     and drop columns whose nose disk misses the bar face.
        R = tool.nose_radius
        c_xs, c_xe = rect_nose_limits(tool, mode, x_start, x_end,
                                      bar_hi if mode == MachiningMode.OD else bar_lo)
        away = 1.0 if mode == MachiningMode.OD else -1.0      # toward X start
        zb = z_end + params.fin_allowance / 2.0
        if z_start - zb <= TOLERANCE:
            return []
        clr = z_clear + R

        def mv(kind, r, z, i):
            x, zt = rect_tip(tool, r, z)
            return ToolMove(move_type=kind, x=x, z=zt, pass_type=PassType.FACE, pass_index=i,
                            feed=params.feed if kind == MoveType.FEED else 0.0)

        def pull_from(r):                       # toward X start, never past it
            return min(FACE_PULL, abs(c_xs - r))

        passes = []
        if feed_direction == FaceFeed.Z:
            step = params.doc_dia / 2.0
            cols, k = [], 0
            while True:
                c = c_xs - away * k * step
                if (c - c_xe) * away <= TOLERANCE:
                    c = c_xe
                air = (c - R >= bar_hi / 2.0 - 1e-9) if away > 0 else (c + R <= bar_lo / 2.0 + 1e-9)
                if not air:
                    cols.append(c)
                if c == c_xe:
                    break
                k += 1
            for i, c in enumerate(cols):
                p = pull_from(c)
                moves = [mv(MoveType.RAPID, c, clr, i), mv(MoveType.FEED, c, zb + R, i)]
                if p > 1e-9:
                    moves.append(mv(MoveType.RAPID, c + away * p, zb + R + p, i))
                moves.append(mv(MoveType.RAPID, c + away * p, clr, i))
                passes.append(self._rect_pass(moves, i, x_start, x_end, z_start, zb))
            return passes

        levels = self._levels(z_start, zb, params.doc_dia / 2.0, z_start + 1.0)
        for i, z in enumerate(levels):
            above = levels[i - 1] if i else min(z_start + RECT_ENTRY, z_clear)
            p = pull_from(c_xe)
            moves = [mv(MoveType.RAPID, c_xs, clr, i), mv(MoveType.RAPID, c_xs, above + R, i),
                     mv(MoveType.FEED, c_xs, z + R, i), mv(MoveType.FEED, c_xe, z + R, i),
                     mv(MoveType.RAPID, c_xe + away * p, z + R + p, i),
                     mv(MoveType.RAPID, c_xe + away * p, clr, i)]
            passes.append(self._rect_pass(moves, i, x_start, x_end,
                                          levels[i - 1] if i else z_start, z))
        return passes

    @staticmethod
    def _rect_pass(moves, i, x_start, x_end, z_top, z_bottom) -> TurningPass:
        return TurningPass(
            x_level=moves[0].x, z_start=moves[0].z, z_end=min(m.z for m in moves),
            pass_index=i, pass_type=PassType.FACE, moves=moves,
            swept_region=SweptRegion(x_min=min(x_start, x_end), x_max=max(x_start, x_end),
                                     z_start=z_top, z_end=z_bottom))

    @staticmethod
    def _columns(stock: StockDef, params: RoughingParams, mode: MachiningMode,
                 x_from_dia: float, x_to_dia: float, band_lo: float, band_hi: float,
                 z_top: float, z_bottom: float) -> List[TurningPass]:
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
        z_clear = z_top + FACE_Z_CLEAR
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
            # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
            #   Computes: each Feed in Z column's 45 deg pull-off (X by FACE_PULL on the
            #     radius toward the cleared side, Z up by FACE_PULL); move arithmetic.
            #   Kernel equivalent: the pull-off edge at 45 deg to the axis (gp_Dir2d.Angle),
            #     ending in the region the columns have cleared (Shapely).
            #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_face_columns_pull_off_vs_kernel
            #   To remove: build the pull-off from the kernel direction and clip it to the
            #     cleared region.
            pull_x = max(0.0, x + away * 2.0 * FACE_PULL)
            moves = [
                ToolMove(move_type=MoveType.RAPID, x=x, z=z_clear,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.FEED, x=x, z=z_bottom, feed=params.feed,
                         pass_type=PassType.FACE, pass_index=i),
                ToolMove(move_type=MoveType.RAPID, x=pull_x, z=z_bottom + FACE_PULL,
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


def rect_nose_limits(tool: ToolDef, mode: MachiningMode, x_start: float, x_end: float,
                     bar_edge: float):
    """(X start limit, X end limit) of a facing-only block as NOSE-CENTRE radii
    (issue #26, PR #33 re-review): the nose circle tangent to X start and to
    X end, never across them. ``bar_edge``: the stock OD (OD) / pilot hole
    (ID), DIAMETER.

    Two exceptions, both where the far side is air or the same face:
    - X start at or beyond the bar edge (nothing stands beyond it): the nose
      starts wholly outside the bar (OD) / inside the pilot (ID), or tangent
      inside X start it would leave a lip the nose radius high at the edge;
    - an OD X end on the centreline: the nose centre goes to the axis (the far
      side is the same face, already cut), or it would leave a nib there."""
    R = tool.nose_radius
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the nose-centre X limits of a facing-only rectangle: X start, X end and the
    #     bar edge moved by the nose radius (axis-aligned), with the two clamps above.
    #   Kernel equivalent: the X extents of geometry.kernel_offset.offset_face of the rectangle
    #     by -R (reflected across the axis for an OD X end on it) and of the bar by +R.
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_rect_nose_limits_vs_offset_face
    #   To remove: take the limits from those offset_face extents here (callers: plan_rect,
    #     pipeline's facing-only finish, model_builder._check_facing_tool).
    xs_r, xe_r, edge_r = x_start / 2.0, x_end / 2.0, bar_edge / 2.0
    if mode == MachiningMode.OD:
        c_xs = max(xs_r - R, edge_r + R) if xs_r >= edge_r - TOLERANCE / 2.0 else xs_r - R
        return c_xs, (0.0 if xe_r <= TOLERANCE / 2.0 else xe_r + R)
    c_xs = min(xs_r + R, edge_r - R) if xs_r <= edge_r + TOLERANCE / 2.0 else xs_r + R
    return c_xs, xe_r - R


def rect_tip(tool: ToolDef, centre_r: float, centre_z: float):
    """The programmed point (X DIAMETER, Z) that puts this tool's nose centre at
    (centre_r, centre_z): the imaginary tip of its orientation, G40
    (models.tool.nose_centre_offset - the rule the rapid check and the comp
    planner use)."""
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the imaginary tip of a nose centre: the centre moved by
    #     models.tool.nose_centre_offset (axis-aligned, +/-R or 0 per axis).
    #   Kernel equivalent: the point of the kernel nose disk's bounding box the
    #     orientation names (a corner Q1-Q4, an edge midpoint Q5-Q8, the centre Q9).
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_rect_tip_puts_the_tip_on_the_nose_box
    #   To remove: take the tip from that bounding box.
    off_r, off_z = nose_centre_offset(tool)
    return 2.0 * (centre_r - off_r), centre_z - off_z


def rect_nose(tool: ToolDef, x_dia: float, z: float):
    """The nose centre (radius, Z) of a programmed point (rect_tip's inverse)."""
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: the nose centre of a programmed tip (rect_tip's inverse): the tip moved
    #     back by models.tool.nose_centre_offset.
    #   Kernel equivalent: the centre of the kernel disk whose bounding box has the tip at
    #     the orientation's point.
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_rect_tip_puts_the_tip_on_the_nose_box
    #   To remove: with rect_tip, from the kernel disk.
    off_r, off_z = nose_centre_offset(tool)
    return x_dia / 2.0 + off_r, z + off_z
