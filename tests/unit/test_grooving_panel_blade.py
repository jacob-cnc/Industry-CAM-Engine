"""The groove panel shows the selected tool's tool-table blade width, read-only,
and its plunge preview uses it - the width Generate uses (PR #28 review, F18).
Old saved grooves that carry the panel's own width still load; the value is
kept with the block only so Generate can say it is ignored."""
import pytest
from PyQt5.QtWidgets import QApplication

from models.tool import ToolDef, ToolDirection, ToolOrientation, ToolType

_app = QApplication.instance() or QApplication([])


def _tools(**blades):
    out = {}
    for n, (ttype, w) in blades.items():
        out[int(n[1:])] = ToolDef(tool_number=int(n[1:]), nose_radius=0.008, tip_angle=0.0,
                                  edge_length=0.0, orientation=ToolOrientation(2),
                                  direction=ToolDirection.NEUTRAL, tool_type=ttype,
                                  blade_width=w)
    return out.get


@pytest.fixture
def panel():
    from gui.components.grooving_panel import GroovingPanel
    p = GroovingPanel()
    p.set_tool_resolver(_tools(T5=(ToolType.GROOVING, 0.04), T4=(ToolType.TURNING, 0.0),
                               T6=(ToolType.GROOVING, 0.0)))
    yield p
    p.deleteLater()


@pytest.mark.parametrize("tool,z_end,blade,plunges", [
    (5, -0.400, '0.0400" (T5, tool table)', "3"),          # 0.100 groove / .040 blade
    (5, -0.340, '0.0400" (T5, tool table)', "1"),
    (5, -0.320, '0.0400" (T5, tool table)', "groove narrower than the blade"),
    (4, -0.400, "T4 is not a grooving tool", "-"),
    (6, -0.400, "T6 has no blade width", "-"),
    (9, -0.400, "T9 not in the tool table", "-"),
])
def test_panel_shows_the_tool_table_blade_and_counts_plunges_with_it(panel, tool, z_end,
                                                                     blade, plunges):
    # an old file with its own .125 width: one plunge with it, but not used
    panel.set_values({"z_start": -0.300, "z_end": z_end, "tool_number": tool,
                      "blade_width": 0.125})
    assert panel._blade_width_label.text() == blade
    assert panel._plunges_label.text() == plunges
    assert panel.get_values()["blade_width"] == 0.125      # kept only for the Generate note


def test_new_groove_saves_no_panel_blade_width(panel):
    panel.set_values({"z_start": -0.3, "z_end": -0.4, "tool_number": 5})
    assert "blade_width" not in panel.get_values()
    panel._tool_num.setValue(4)
    assert panel._blade_width_label.text() == "T4 is not a grooving tool"
