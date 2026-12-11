"""Issue #37 on programs the engine posts: a two-tool OD turn and a two-tool ID
bore (rough + finish tool, so a tool change and a second G43 mid-program) go
through rs274. With zero offsets the preview and cycle time are as before;
with a different offset per tool the replay, preview and cycle time start
every move at the same point, LinuxCNC's (old - new) after each G43."""
import os
import sys

import pytest

from outputs.gcode_writer import GCodeWriter
from tests.unit.test_tool_offset_start import check_program

sys.path.insert(0, os.path.dirname(__file__))
from test_one_pass_program import ID_FINISH, ID_ROUGH, OD_FINISH, OD_ROUGH, _plan  # noqa: E402

pytestmark = pytest.mark.needs_rs274


def _rows(*tools):
    return {t.tool_number: f"D{2 * t.nose_radius:.6f} I{t.front_angle:.1f} J{t.back_angle:.1f} "
                           f"Q{t.orientation.value} ;" for t in tools}


@pytest.mark.parametrize("mode,x_profile,x_start,tools", [
    ("od", 0.800, 1.000, (OD_ROUGH, OD_FINISH)),
    ("id", 0.600, 0.500, (ID_ROUGH, ID_FINISH)),
])
def test_two_tool_program_starts_after_each_g43_where_linuxcnc_does(tmp_path, monkeypatch, mode,
                                                                     x_profile, x_start, tools):
    result, _ = _plan(mode=mode, x_profile=x_profile, x_start=x_start, allow=0.010,
                      tool=tools[0], finish_tool=tools[1])
    code = GCodeWriter().write(result.plan_result)
    assert code.count("G43") >= 2, code
    sim, changes = check_program(tmp_path, monkeypatch, code, _rows(*tools))
    assert [sim[i].tool for i in changes] == [tools[1].tool_number]
