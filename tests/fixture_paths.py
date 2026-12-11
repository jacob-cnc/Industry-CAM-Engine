"""Paths to the test-only copies of machine files (debug campaign E1).

The repo's ``tool.tbl`` is the LIVE machine table: the Tools tab and LinuxCNC
rewrite it on the lathe (2026-11: T4 became a VNMG R.032 insert, which broke
two rs274 tests that assumed a CNMG R.016). Tests must not depend on whatever
is mounted on the machine today, so they read ``tests/fixtures/tool.tbl``,
a frozen copy of the table the expectations were written against
(T1 CCMT boring bar R.0157 Q3, T2 60deg thread, T3 custom, T4 CNMG R.016 Q2,
T5 OD grooving blade Q2 .050, T6 ID grooving blade Q3 .050 (added 2026-12-09:
a groove block needs a grooving tool, F18), T99 QCTP master).
"""

import os
import shutil

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS_DIR)
TEST_TOOL_TABLE = os.path.join(TESTS_DIR, "fixtures", "tool.tbl")
# LinuxCNC's interpreter, or None. Tests that need it carry
# @pytest.mark.needs_rs274 (tests/conftest.py skips them without it).
RS274 = shutil.which("rs274")


def machine_file(name: str, repo: str = REPO) -> str:
    """Source path for a machine file a test copies next to rs274.

    ``tool.tbl`` comes from the frozen fixture; everything else (INI, var)
    from the repo.
    """
    if name == "tool.tbl":
        return TEST_TOOL_TABLE
    return os.path.join(repo, name)
