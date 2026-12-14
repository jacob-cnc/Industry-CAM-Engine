"""Grooving and parting planner for Industry CAM Engine.

Plans radial plunges for grooving and parting with a checked grooving tool
(groove_plunges). Grooving tools do NOT side-cut — for grooves wider than
blade width, multiple plunge positions are computed automatically.

Imports from: models/
"""

from typing import List

from models.program import GroovePlunges, GroovingParams
from models.constants import TOLERANCE


def groove_plunges(params: GroovingParams, tool, block_label: str = "groove") -> GroovePlunges:
    """The ONE groove result for a groove block cut with a grooving tool
    (audit 2026-12-10 item 1.1): the tool table's blade width
    (ToolDef.blade_width, F18), the point the tool's Q names, the programmed
    Z of each plunge (that point, GroovingPlanner.corner_plunge_positions)
    and the blade's reach toward the chuck past it, from which
    GroovePlunges.blade_at gives the physical blade interval. The writer
    emits it and the pilot-depth check (F6) measures it.

    Refuses (ValueError, before planning) a tool the tool policy refuses for
    this groove (models.tool_policy.check_groove_tool: a grooving tool, a Q
    on the side being grooved, a blade width and a groove at least one blade
    wide). block_label names the block in the message."""
    from models.tool import groove_corner, groove_corner_z
    from models.tool_policy import check_groove_tool
    if tool is None:
        raise ValueError("A groove can't be planned without a tool: choose the grooving "
                         "tool for this block.")
    check_groove_tool(tool, block_label, params.is_internal,
                      abs(float(params.z_start) - float(params.z_end))).raise_if_refused()
    w = float(tool.blade_width)
    q = int(getattr(tool.orientation, "value", tool.orientation))
    positions = GroovingPlanner().corner_plunge_positions(params.z_start, params.z_end, w, q)
    # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
    #   Computes: chuck_reach = w + groove_corner_z: how far the blade extends toward the
    #     chuck past the programmed point (an axis-aligned blade-width offset).
    #   Kernel equivalent: minus the lowest Z of the kernel blade rectangle
    #     (geometry/tool_outline._groove) about its controlled point.
    #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline
    #   To remove: take it from that outline's Z bounds.
    return GroovePlunges(blade_width=w, orientation=q, corner=groove_corner(q),
                         positions=tuple(positions),
                         chuck_reach=w + groove_corner_z(q, w))


class GroovingPlanner:
    """Plunge Z positions for radial grooving and parting (no motion).

    groove_plunges (above) is the only groove planning entry: it checks the
    tool and builds the groove result the writer emits. The old tool-less
    plan() that built moves itself was deleted (PR #38 re-review); nothing in
    the app called it.
    """

    def compute_plunge_positions(
        self, z_start: float, z_end: float, blade_width: float
    ) -> List[float]:
        """Compute Z positions for plunge operations to fill the groove width.

        The blade sits at [z_pos - blade_width, z_pos] (extends in -Z from position).
        First plunge: blade left edge at z_start → z_pos = z_start
        Last plunge: blade right edge at z_end → z_pos = z_end + blade_width

        For grooves narrower than or equal to blade width: single plunge.
        For wider grooves: fill with adjacent plunges. The last plunge
        overlaps only as much as needed to reach z_end.

        Args:
            z_start: Left edge of groove (less negative Z)
            z_end: Right edge of groove (more negative Z)
            blade_width: Grooving insert width (inches)

        Returns:
            List of Z positions for each plunge (blade left edge at each position).
        """
        groove_width = z_start - z_end  # positive

        # Single plunge if groove fits within one blade width
        if groove_width <= blade_width + TOLERANCE:
            # Center the blade in the groove
            center_z = (z_start + z_end) / 2.0
            return [center_z + blade_width / 2.0]

        # Multiple plunges needed
        # First plunge: left edge of blade at z_start
        positions = [z_start]

        # Fill interior with full blade-width steps
        z_current = z_start - blade_width
        # The last plunge needs to have its right edge (z_pos - blade_width) at z_end
        last_position = z_end + blade_width

        while z_current > last_position + TOLERANCE:
            positions.append(z_current)
            z_current -= blade_width

        # Final position: ensures right edge of blade reaches z_end
        if abs(positions[-1] - last_position) > TOLERANCE:
            positions.append(last_position)

        return positions

    def corner_plunge_positions(
        self, z_start: float, z_end: float, blade_width: float, orientation: int
    ) -> List[float]:
        """Programmed Z of each plunge for a grooving tool whose orientation Q
        names the controlled corner (LinuxCNC convention, F18, owner 2026-12-09).

        compute_plunge_positions gives the blade's tailstock-side (+Z) edge at
        each plunge; the programmed point is the Q corner, so each is shifted
        by models.tool.groove_corner_z: tailstock-side corner (Q1/Q4) +0,
        chuck-side corner (Q2/Q3) -blade_width, centre (Q6/Q8) -blade_width/2.
        Either way the first plunge's +Z edge is at z_start and the last
        plunge's -Z edge at z_end."""
        from models.tool import groove_corner_z
        shift = groove_corner_z(orientation, blade_width)
        # HAND-MATH EXCEPTION (owner-approved 2026-12-11, audit 3.3)
        #   Computes: each plunge's programmed Z: the blade's +Z edge moved by the Q corner's
        #     offset (z + shift).
        #   Kernel equivalent: the controlled point of the kernel blade rectangle
        #     (geometry/tool_outline._groove) placed with its +Z edge on that edge.
        #   Cross-checked by: tests/unit/test_hand_math_kernel.py::test_groove_blade_vs_kernel_outline
        #   To remove: place the kernel blade outline and read its controlled point.
        return [z + shift for z in self.compute_plunge_positions(z_start, z_end, blade_width)]
