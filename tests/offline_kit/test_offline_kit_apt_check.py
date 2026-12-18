"""apt_check.py: the simulation and the real install fail on solver failure or removal."""

import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "apt_check", Path(__file__).resolve().parents[2] / "scripts/migration/offline-kit/apt_check.py")
apt_check = importlib.util.module_from_spec(_spec)
sys.modules["apt_check"] = apt_check
_spec.loader.exec_module(apt_check)

INSTALL = """Reading package lists...
The following NEW packages will be installed:
  foo bar
Inst foo (1.0 kit [amd64])
Inst bar (2.0 kit [amd64])
Conf foo (1.0 kit [amd64])
Conf bar (2.0 kit [amd64])
0 upgraded, 2 newly installed, 0 to remove and 1 not upgraded.
"""
NOOP = "Reading package lists...\nfoo is already the newest version (1.0).\n0 upgraded, 0 newly installed, 0 to remove and 2 not upgraded.\n"
REMOVE = INSTALL.replace("Conf bar", "Remv baz [3.0]\nConf bar").replace("0 to remove", "1 to remove")
SOLVER = "Reading package lists...\nE: Unable to correct problems, you have held broken packages.\n"


def test_install_passes():
    assert apt_check.judge(0, INSTALL)[0]


def test_noop_passes_and_is_recognised():
    assert apt_check.judge(0, NOOP, expect_noop=True)[0]
    assert not apt_check.judge(0, INSTALL, expect_noop=True)[0]


@pytest.mark.parametrize("status,text", [(100, SOLVER), (100, INSTALL), (0, SOLVER), (0, REMOVE),
                                         (0, INSTALL + INSTALL)])
def test_failures(status, text):
    ok, msg = apt_check.judge(status, text)
    assert not ok, msg


def test_cli(tmp_path, capsys):
    f = tmp_path / "out.txt"
    f.write_text(SOLVER)
    assert apt_check.main(["--status", "100", "--output", str(f)]) == 1
    assert "FAIL" in capsys.readouterr().out
    f.write_text(NOOP)
    assert apt_check.main(["--status", "0", "--output", str(f), "--expect-noop"]) == 0
