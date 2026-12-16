"""Cleanup planner for Industry CAM Engine.

Plans the cleanup pass (semi-finish) that traces the profile contour offset
by fin_allowance. This is the roughing boundary — the same shape as the profile
but shifted outward by the finish allowance amount.

The cleanup contour is computed by offsetting the user's profile segments using
Build123d's offset operation (same kernel used for zone construction). This
guarantees the cleanup pass matches the roughing boundary exactly.

Only used with staircase strategy — offset-contour's last pass IS the cleanup.

Imports from: models/, geometry/ (for offset computation)
"""

from typing import List, TYPE_CHECKING

from models.results import TurningPass
from models.moves import ToolMove, MoveType, PassType
from models.tool import ToolDef
from models.params import RoughingParams
from models.stock import StockDef
from models.profile import ClosedProfile, MachiningMode
from models.constants import TOLERANCE

# Shortest inward face leg the cleanup emits (diameter, inches), issue #24.
_INWARD_LEG_MIN = 1e-6

# Smallest Z departure from the face level the program can show (half the
# writer's .0001 in), issue #45: a first line ending lower leaves the face.
_FACE_VISIBLE = 5e-5

if TYPE_CHECKING:
    from geometry.zone_query import ZoneQueryAPI, EdgeData


class CleanupPlanner:
    """Plans the cleanup pass following the profile contour offset by fin_allowance.

    The cleanup pass traces the profile shape shifted outward by fin_allowance.
    For OD mode: X increases, arc radii increase (same center, larger radius).
    The offset is computed by Build123d's geometry kernel — no hand math.
    """

    def plan(
        self,
        zone_query: 'ZoneQueryAPI',
        tool: ToolDef,
        params: RoughingParams,
        stock: StockDef,
        mode: MachiningMode,
        profile: ClosedProfile = None,
        *,
        edges=None,
    ) -> List[TurningPass]:
        """Generate cleanup at the finish-allowance boundary.

        ``edges``: the offset contour to lead into, instead of the clipped
        kernel offset at the allowance (the finish planner's intermediate
        Finish with Facing passes, issue #26: the same face lead on the
        finish pass's own contour).

        OD and ID both use the kernel's open profile offset
        (ZoneQueryAPI.profile_offset_edges) with wire clipping, preserving
        authored shoulders. (The old OD face-offset route had no callers and was
        removed 2026-11-12.)

        Cleanup pass = Finished Part offset equidistant by fin_allowance,
        clipped at Z0+fin, Z_end, X_start+fin.

        Approach sequence:
          1. [Rapid to X_start+fin, Z0+fin — handled by G-code writer]
          2. Feed along face at Z0+fin from X_start+fin to offset profile X
          3. Continue along clipped offset wire to Z_end

        Args:
            zone_query: ZoneQueryAPI instance
            tool: Tool definition
            params: Roughing parameters (for feed rate, fin_allowance)
            stock: Stock definition
            mode: OD or ID
            profile: The user's ClosedProfile

        Returns:
            List containing one TurningPass (the cleanup contour pass).
        """
        if profile is None:
            return []

        segments = profile.segments
        if len(segments) < 2:
            return []

        # The cleanup only runs ahead of a finish pass (issue #31): with no
        # allowance the finish planner cuts the final contour itself, so a call
        # here with allowance 0 is a pipeline fault, never a route to the part.
        if not params.fin_allowance > 0:
            raise RuntimeError(
                f"Cleanup pass requested with a finish allowance of "
                f"{params.fin_allowance!r}: with no allowance the finish pass cuts the "
                "final contour. This is an engine fault - report it with this "
                "program's inputs.")

        fin_allowance_radius = params.fin_allowance / 2.0
        fin_allowance_dia = params.fin_allowance

        # Z start for cleanup pass:
        # OD: Z0 + fin (face passes cleared above this)
        # ID with no TFZ (X_start = first segment X): Z_start (no face passes)
        # ID with TFZ (X_start > first segment X): Z0 + fin
        # ID Finish with Facing (issue #26): the pass starts on the face at Face
        # limit X (- fin) and runs IN along it (X+ to X-) into the bore, the
        # mirror of the OD face leg. Without it (and before issue #26) an ID
        # cleanup comes from the pilot hole across the mouth (air).
        id_face_leg = (mode == MachiningMode.ID and stock.facing is not None
                       and stock.facing.finish_with_facing)
        if mode == MachiningMode.ID and abs(stock.x_start - segments[0].x) < TOLERANCE:
            z0_fin = stock.z_start
        else:
            z0_fin = fin_allowance_radius

        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: the cleanup's start X: X start moved by the finish allowance (diameter),
        #     outward on OD (X start + fin, pre-campaign) and inward for the ID Finish with
        #     Facing face leg (X start - fin, issue #26); an axis-aligned allowance offset.
        #   Kernel equivalent: the X extent of geometry.kernel_offset.offset_face of the face
        #     band inside X start (OD: max X) / outside it (ID: min X) by the allowance.
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_cleanup_start_x_vs_offset_face
        #   To remove: take the start X from that offset_face extent.
        if mode == MachiningMode.OD:
            # OD: X_start + fin (diameter) — approach from centerline outward
            x_start_fin_dia = stock.x_start + fin_allowance_dia
        elif id_face_leg:
            x_start_fin_dia = stock.x_start - fin_allowance_dia
        else:
            # ID: approach from pilot hole outward
            x_start_fin_dia = stock.pilot_hole_dia

        # OD and ID both offset the actual open contour with the shared kernel
        # query and clip it at the operation depth + allowance. (Until
        # 2026-11-09 OD used a face-offset route that put the cleanup inside the
        # finished part at an outward step to the stock OD — an OD profile
        # ending mid-bar, e.g. a turned stub with its step face drawn.)
        # Artificial stock closures must not replace or erase real shoulders.
        if edges is None:
            edges = zone_query.profile_offset_edges(
                profile, params.fin_allowance, z_min=stock.z_end + fin_allowance_radius)
        if not edges:
            raise RuntimeError(f"{mode.name} cleanup produced no contour for the requested profile.")
        if any(edge.edge_type not in ("LINE", "ARC") for edge in edges):
            raise RuntimeError(f"{mode.name} cleanup currently supports line and circular-arc contours only.")
        offset_edges = [(edge.start, edge.end, edge.edge_type, edge.center, edge.radius,
                         edge.direction) for edge in edges]

        if not offset_edges:
            return []

        # The offset edges from the kernel are the turning portion of the offset wire
        # (clipped at Z0+fin or Z=0, Z_end). They start at the first turning edge.
        # Build the approach sequence to reach the first edge's start point.

        first_edge_start = offset_edges[0][0]
        offset_x_dia = first_edge_start[0]
        offset_start_z = first_edge_start[1]

        moves = []

        if id_face_leg:
            return [self._id_face_leg_pass(offset_edges, params, x_start_fin_dia, z0_fin)]

        # OD contour whose first cut starts below the face-allowance level (the
        # offset of a chamfer or rounded edge at the face): don't step straight
        # down to it - that .0007-.0029 step before the turn is an inside corner
        # LinuxCNC's comp can't make, so the program was refused. Run the first
        # cut back along its own direction up to the face level instead: along
        # the face, then straight down the chamfer in one motion, like the finish
        # (owner 2026-11-11: no burr at the face/chamfer transition).
        #
        # OD X start (+fin) OUTSIDE the contour's start (no facing there, issue
        # #24): the pass starts at X start and must still reach the contour's
        # first point, so it feeds INWARD along the face level to it. Skipping
        # that leg (the old outward-only test) ran the pass from X start
        # straight to the next point: a shallower bevel than a face chamfer, or
        # with no allowance a cone. The leg runs at Z0+fin inside X start. Comp
        # skips it as approach motion (planners/comp_contour.py, the inward
        # face-lead rule): it is never cut; the comp entry comes down from the
        # clearance Z at the contour's first point. It is NOT air: the whole
        # bar is raw up to Stock face Z (owner ruling 2026-12-11, audit 1.6;
        # validation/rapid_collision.material_at_start), so outside the face
        # band raw face can stand there. Coming down through it is judged by
        # the leftover-feed rule: before planning ends by the settings checks
        # (validation/pre_planning_validator.validate_face_band_reaches_profile,
        # validate_profile_face_is_faced; issue #49), then by the G-code check
        # (rapid_collision.check_rapids). A contour that
        # starts at the centre and leaves the face level at once (a dome,
        # issue #45) is reached the same way: inward to X0, where comp's centre
        # entry takes the nose across the centreline, as on the finish pass.
        # Without that leg its first arc ran from X start with I/K measured from
        # X0, which LinuxCNC refuses ("radius to end of arc differs") or, under
        # its tolerance, cuts as a spiral. A contour that starts at the centre
        # ALONG the face (an X0 face line) is not this case: its line cuts from
        # X start outward, connected, and those programs are unchanged.
        # Inward by any amount the program could show (1e-6, far below the
        # writer's .0001 in / .001 mm): a shorter skipped leg leaves a taper the
        # one-pass start check (pipeline._contour_start_missed) refuses.
        # "Leaves the face": any first ARC (no arc can be cut from a point off
        # its circle - a shallow tangent arc leaves by .0004, PR #46 review),
        # or a line ending below the face level by more than the program shows
        # (half the writer's .0001 in).
        first = offset_edges[0]
        leaves_face = first[2] == "ARC" or first[1][1] < z0_fin - _FACE_VISIBLE
        od_inward = (mode == MachiningMode.OD and (offset_x_dia > TOLERANCE or leaves_face)
                     and x_start_fin_dia - offset_x_dia > _INWARD_LEG_MIN)
        ext = self._face_level_extension(offset_edges[0], z0_fin,
                                         0.0 if od_inward else x_start_fin_dia) \
            if mode == MachiningMode.OD and offset_start_z < z0_fin - TOLERANCE else None
        if ext is not None:
            if ext[0] - x_start_fin_dia > TOLERANCE or (
                    od_inward and x_start_fin_dia - ext[0] > _INWARD_LEG_MIN):
                moves.append(ToolMove(move_type=MoveType.FEED, x=ext[0], z=z0_fin,
                                      feed=params.feed, pass_type=PassType.CLEANUP, pass_index=0))
            moves.append(ToolMove(move_type=MoveType.FEED, x=offset_x_dia, z=offset_start_z,
                                  feed=params.feed, pass_type=PassType.CLEANUP, pass_index=0))
            moves.extend(self._build_moves_from_offset(offset_edges, params))
            return [TurningPass(
                x_level=x_start_fin_dia, z_start=z0_fin, z_end=min(m.z for m in moves),
                pass_index=0, pass_type=PassType.CLEANUP, moves=moves, swept_region=None)]

        # Approach: feed from (X_start+fin, z0_fin) to the first offset edge start.
        # This may be a face-level feed (if first edge starts at Z≈0) or a
        # two-step approach (feed along face, then down to edge start Z).
        if abs(offset_start_z - z0_fin) < TOLERANCE:
            # First edge starts at face level — single feed along face to it
            if offset_x_dia - x_start_fin_dia > TOLERANCE or od_inward:
                moves.append(ToolMove(
                    move_type=MoveType.FEED,
                    x=offset_x_dia,
                    z=z0_fin,
                    feed=params.feed,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))
        else:
            # First edge starts below face level — feed along face to X, then down
            if offset_x_dia - x_start_fin_dia > TOLERANCE or od_inward:
                moves.append(ToolMove(
                    move_type=MoveType.FEED,
                    x=offset_x_dia,
                    z=z0_fin,
                    feed=params.feed,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))
            if abs(offset_start_z - z0_fin) > TOLERANCE:
                moves.append(ToolMove(
                    move_type=MoveType.FEED,
                    x=offset_x_dia,
                    z=offset_start_z,
                    feed=params.feed,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))

        # Moves 3+: The offset wire edges
        wire_moves = self._build_moves_from_offset(offset_edges, params)
        moves.extend(wire_moves)

        if not moves:
            return []

        cleanup_pass = TurningPass(
            x_level=x_start_fin_dia,
            z_start=z0_fin,
            z_end=min(m.z for m in moves),
            pass_index=0,
            pass_type=PassType.CLEANUP,
            moves=moves,
            swept_region=None,
        )

        return [cleanup_pass]

    @staticmethod
    def _face_level_extension(edge, z_face, x_min_dia, x_max_dia=None):
        """(X dia, Z) where the first cut, run backward along its start direction,
        reaches the face level z_face - or None if it doesn't rise to it at a
        sensible slope (>= 15 deg) or would pass inside x_min_dia (or outside
        x_max_dia, when given: the ID face leg, issue #26)."""
        import math
        start, end, edge_type, center, radius = edge[:5]
        direction = edge[5] if len(edge) > 5 else None
        s0 = (start[0] / 2.0, start[1])
        if edge_type == "LINE":
            t = (end[0] / 2.0 - s0[0], end[1] - s0[1])
        elif edge_type == "ARC" and direction in ("cw", "ccw") and center is not None:
            rv = (s0[0] - center[0] / 2.0, s0[1] - center[1])
            t = (rv[1], -rv[0]) if direction == "cw" else (-rv[1], rv[0])
        else:
            return None
        L = math.hypot(*t)
        if L < 1e-12:
            return None
        u = (t[0] / L, t[1] / L)
        if u[1] > -0.2588:                       # must fall toward the chuck, >= 15 deg
            return None
        s = (z_face - s0[1]) / (-u[1])
        p = (s0[0] - u[0] * s, z_face)
        if 2.0 * p[0] < x_min_dia - 1e-9:
            return None
        if x_max_dia is not None and 2.0 * p[0] > x_max_dia + 1e-9:
            return None
        return (2.0 * p[0], z_face)

    def _id_face_leg_pass(self, offset_edges, params: RoughingParams, x_face_dia: float,
                          z0_fin: float) -> TurningPass:
        """ID cleanup with Finish with Facing (issue #26): from (Face limit X -
        fin, Z0 + fin) IN along the face (X+ to X-) to the bore's offset
        contour, then down it - one contour, no lift. A mouth chamfer or arc
        whose offset starts below the face level is reached by running its
        first cut back up to the face level (as the OD face chamfer is), so
        there is no step down before the turn."""
        start = offset_edges[0][0]
        moves = []

        def feed(x, z):
            moves.append(ToolMove(move_type=MoveType.FEED, x=x, z=z, feed=params.feed,
                                  pass_type=PassType.CLEANUP, pass_index=0))

        ext = (self._face_level_extension(offset_edges[0], z0_fin, 0.0, x_face_dia)
               if start[1] < z0_fin - TOLERANCE else None)
        if ext is not None:
            if x_face_dia - ext[0] > _INWARD_LEG_MIN:
                feed(ext[0], z0_fin)
            feed(start[0], start[1])
        else:
            if x_face_dia - start[0] > _INWARD_LEG_MIN:
                feed(start[0], z0_fin)
            if abs(start[1] - z0_fin) > TOLERANCE:
                feed(start[0], start[1])
        moves.extend(self._build_moves_from_offset(offset_edges, params))
        return TurningPass(x_level=x_face_dia, z_start=z0_fin, z_end=min(m.z for m in moves),
                           pass_index=0, pass_type=PassType.CLEANUP, moves=moves,
                           swept_region=None)

    def _build_moves_from_offset(
        self,
        offset_edges: List[tuple],
        params: RoughingParams,
    ) -> List[ToolMove]:
        """Convert offset edge tuples into ToolMove objects.

        LINE edges -> MoveType.FEED
        ARC edges  -> MoveType.ARC_CW or ARC_CCW (determined by cross product of start→end vs start→center)
        """
        moves = []

        for i, edge in enumerate(offset_edges):
            start, end, edge_type, center, radius = edge[:5]
            direction = edge[5] if len(edge) > 5 else None

            if edge_type == "LINE":
                moves.append(ToolMove(
                    move_type=MoveType.FEED,
                    x=end[0],
                    z=end[1],
                    feed=params.feed,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))

            elif edge_type == "ARC":
                # Direction from the kernel (EdgeData.direction on a canonical
                # <= 90 deg piece, geometry/arc_math.py). Was: shortest sweep,
                # which reversed the 186 deg offset of a concave 180 deg arc.
                if direction in ("cw", "ccw"):
                    sweep = -1.0 if direction == "cw" else 1.0
                else:                                   # legacy 5-tuple callers
                    from geometry.kernel import short_sweep
                    sweep = short_sweep((start[0] / 2.0, start[1]), (end[0] / 2.0, end[1]),
                                        (center[0] / 2.0, center[1]))

                if sweep < 0:
                    move_type = MoveType.ARC_CW
                    radius_signed = radius
                else:
                    move_type = MoveType.ARC_CCW
                    radius_signed = -radius

                # Incremental offsets from start to center (diameter for X, inches for Z)
                center_i = center[0] - start[0]
                center_k = center[1] - start[1]

                moves.append(ToolMove(
                    move_type=move_type,
                    x=end[0],
                    z=end[1],
                    feed=params.feed,
                    radius=radius_signed,
                    center_i=center_i,
                    center_k=center_k,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))

        return moves

    def _filter_turning_edges(
        self,
        edges: List['EdgeData'],
        stock: StockDef,
        mode: MachiningMode,
    ) -> List['EdgeData']:
        """Filter out non-cutting boundary segments, keeping only the turning portion.

        For OD: removes edges at stock OD, centerline, and Z_end
        For ID: removes edges at pilot hole, Z=0 (top), and Z_end boundary
        """
        tol = 1e-4
        pilot_hole_dia = stock.pilot_hole_dia
        stock_dia = stock.diameter
        z_end_val = stock.z_end
        fin_r = 0.001  # fin_allowance_radius approximation for boundary matching

        turning = []
        for edge in edges:
            sx, sz = edge.start
            ex, ez = edge.end

            if mode == MachiningMode.ID:
                # ID: skip edges at pilot hole boundary (safe zone side)
                if abs(sx - pilot_hole_dia) < tol and abs(ex - pilot_hole_dia) < tol:
                    continue
                # ID: skip horizontal edges at Z=0 or Z=fin_allowance (top of MTR zone)
                if abs(sz) < tol and abs(ez) < tol:
                    continue
                if abs(sz - fin_r) < tol and abs(ez - fin_r) < tol:
                    continue
                # ID: skip horizontal edges at Z_end boundary (bottom)
                if abs(sz - z_end_val) < tol and abs(ez - z_end_val) < tol:
                    continue
                if abs(sz - (z_end_val + fin_r)) < tol and abs(ez - (z_end_val + fin_r)) < tol:
                    continue
            else:
                # OD: skip edges at stock OD
                if abs(sx - stock_dia) < tol and abs(ex - stock_dia) < tol:
                    continue
                # OD: skip edges at centerline
                if abs(sx) < tol and abs(ex) < tol:
                    continue
                # OD: skip edges at Z_end
                if abs(sz - z_end_val) < tol and abs(ez - z_end_val) < tol:
                    continue

            turning.append(edge)

        return turning

    def _build_moves_from_edge_data(
        self,
        turning_edges: List['EdgeData'],
        params: RoughingParams,
    ) -> List[ToolMove]:
        """Convert EdgeData sequence into ToolMove objects (fallback path)."""
        moves = []

        for edge in turning_edges:
            if edge.edge_type == "LINE":
                moves.append(ToolMove(
                    move_type=MoveType.FEED,
                    x=edge.end[0],
                    z=edge.end[1],
                    feed=params.feed,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))
            elif edge.edge_type == "ARC":
                if edge.direction == "cw":
                    move_type = MoveType.ARC_CW
                    radius_signed = edge.radius
                else:
                    move_type = MoveType.ARC_CCW
                    radius_signed = -edge.radius

                center_i = edge.center[0] - edge.start[0]
                center_k = edge.center[1] - edge.start[1]

                moves.append(ToolMove(
                    move_type=move_type,
                    x=edge.end[0],
                    z=edge.end[1],
                    feed=params.feed,
                    radius=radius_signed,
                    center_i=center_i,
                    center_k=center_k,
                    pass_type=PassType.CLEANUP,
                    pass_index=0,
                ))

        return moves
