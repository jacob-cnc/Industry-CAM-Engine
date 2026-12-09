"""On-center axial drilling planner for Industry CAM Engine.

The toolpath of a hole on the spindle centreline (X0), fed along Z by a drill
in the QCTP holder. The motion is a canned cycle's (owner ruling 2026-12-09):

    none          (G81)  rapid to Z start, feed to Z end, rapid to Z start
    full_retract  (G83)  each peck: feed Q deeper, rapid to Z start, rapid back
                         to G83_RAPID_DELTA above the last depth
    chip_break    (G73)  each peck: feed Q deeper, rapid back retract_amount
    dwell > 0     (G82)  G4 at the bottom before the final rapid out

Pecks are measured from Z start, as LinuxCNC's G83 does, and the last one
lands on Z end. The engine emits these as G0 / G1 / G4 moves, NOT a G8x canned
cycle: a canned cycle in the G18 (XZ) plane drills along Y, not Z.

Z end is the depth of the drill TIP (canned-cycle convention). Z is positive
away from the chuck; feeds go to more-negative Z.

Imports from: models/ only.
"""

import math
from typing import List

from models.moves import MoveType, PassType, ToolMove
from models.program import DrillingParams
from models.tool import ToolDef, ToolDirection, ToolType

# LinuxCNC 2.9.6 G83: after the retract to R the tool rapids back to this far
# above the previous peck (src/emc/rs274ngc/interp_internal.hh G83_RAPID_DELTA).
G83_RAPID_DELTA = 0.010

# More pecks than this is a typo (e.g. a hand-edited peck of 0.000001), not a
# cycle: refuse it before planning millions of moves on the GUI thread.
MAX_PECKS = 1000


class DrillingPlanner:
    """Plan one on-center axial drilling operation; never emits G-code.

    ``plan`` returns an ordered list of ToolMove (RAPID / FEED / DWELL) at X0:
    the first is the rapid along the centreline to Z start, the last the rapid
    back to Z start. outputs/gcode_writer.write_drilling_block formats them.
    """

    def plan(self, params: DrillingParams, tool: ToolDef) -> List[ToolMove]:
        """Raises ValueError (operator wording) on input the cycle can't run."""
        self._validate(params, tool)
        zs, ze = params.z_start, params.z_end
        moves = [self._move(MoveType.RAPID, zs)]
        if params.peck_style == "none":
            moves.append(self._move(MoveType.FEED, ze, params.feed))
        else:
            n = max(1, math.ceil((zs - ze) / params.peck_amount - 1e-9))
            for k in range(1, n + 1):
                z = ze if k == n else zs - k * params.peck_amount
                moves.append(self._move(MoveType.FEED, z, params.feed))
                if k == n:
                    break
                if params.peck_style == "full_retract":
                    moves.append(self._move(MoveType.RAPID, zs))
                    moves.append(self._move(MoveType.RAPID, min(z + G83_RAPID_DELTA, zs)))
                else:
                    moves.append(self._move(MoveType.RAPID, min(z + params.retract_amount, zs)))
        if params.dwell > 0.0:
            # DWELL carries its seconds in the feed field (writer: G04 P<seconds>)
            moves.append(self._move(MoveType.DWELL, ze, params.dwell))
        moves.append(self._move(MoveType.RAPID, zs))
        return moves

    @staticmethod
    def _move(kind: MoveType, z: float, feed: float = 0.0) -> ToolMove:
        return ToolMove(kind, x=0.0, z=z, feed=feed, pass_type=PassType.DRILLING)

    @staticmethod
    def _validate(params: DrillingParams, tool: ToolDef) -> None:
        """Refuse only what would damage the machine or is nonsense input."""
        t = f"T{tool.tool_number}"
        # A Reference tool (F9, the QCTP master) has no cutting edge, and its
        # moves are left out of the gouge / rapid checks: it can't drill.
        if tool.is_reference:
            raise ValueError(
                f"{t} is a reference tool (no cutting edge) and can't drill on center. "
                f"Choose a drill for this block.")
        # A handed turning / boring insert, a threading insert or a grooving
        # blade fed along the centreline plunges its edge into the face. Drill
        # types and Custom / Knurling (neutral, typed TURNING) are accepted.
        if (tool.tool_type in (ToolType.THREADING, ToolType.GROOVING, ToolType.BORING)
                or (tool.tool_type == ToolType.TURNING
                    and tool.direction != ToolDirection.NEUTRAL)):
            raise ValueError(
                f"{t} is a {tool.tool_type.value} tool and can't drill on center. Choose a "
                f"drill (or set {t}'s type to a drill type in the Tools tab).")
        if params.spindle_rpm <= 0.0:
            raise ValueError(f"RPM must be greater than 0 (got {params.spindle_rpm:g}).")
        if params.feed <= 0.0:
            raise ValueError(f"Feed must be greater than 0 (got {params.feed:g} ipr).")
        if params.z_end >= params.z_start:
            raise ValueError(
                f"Z end Z{params.z_end:.4f} (the drill tip at the bottom) must be below "
                f"Z start Z{params.z_start:.4f} (where the feed begins).")
        if params.peck_style not in DrillingParams.PECK_STYLES:
            raise ValueError(f"Unknown peck style '{params.peck_style}'.")
        if params.peck_style != "none" and params.peck_amount <= 0.0:
            raise ValueError(
                f"Peck amount must be greater than 0 (got {params.peck_amount:g}).")
        depth = params.z_start - params.z_end
        if params.peck_style != "none" and depth / params.peck_amount > MAX_PECKS:
            raise ValueError(
                f"A peck amount of {params.peck_amount:g} over the {depth:.4f} from Z start "
                f"to Z end makes more than {MAX_PECKS} pecks. Use a peck amount of at "
                f"least {depth / MAX_PECKS:.4f}.")
        if params.peck_style == "chip_break" and params.retract_amount <= 0.0:
            raise ValueError(
                f"Chip-break retract amount must be greater than 0 "
                f"(got {params.retract_amount:g}).")
        if params.dwell < 0.0:
            raise ValueError(f"Dwell can't be negative (got {params.dwell:g} s).")
