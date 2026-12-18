"""Trixie venv probe. Keep the production Bookworm pins separate."""
import os
import re
import sys
from importlib import metadata

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCK = os.path.join(REPO, "requirements-lathe-trixie.txt")

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="lathe runtime is Linux only")


def _pins():
    out = {}
    for line in open(LOCK):
        line = line.split("#", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;]+)$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def test_lock_file_lists_the_runtime_set():
    pins = {k.lower().replace("_", "-"): v for k, v in _pins().items()}
    for name in ("shapely", "pyqtgraph", "numpy", "scipy", "build123d",
                 "ocp-gordon", "ezdxf", "matplotlib", "pytest", "hypothesis"):
        assert name in pins, f"{name} missing from requirements-lathe-trixie.txt"
    # OCP is named for its VTK content, and build123d 0.11 swapped which one it
    # pulls: `cadquery-ocp` carries VTK, `cadquery-ocp-novtk` does not. Either
    # satisfies "the kernel is pinned"; requiring the first by name would fail on
    # the Debian 13 lock for a package-naming reason and nothing else.
    assert ("cadquery-ocp" in pins) or ("cadquery-ocp-novtk" in pins), (
        "no cadquery-ocp* pin in requirements-lathe-trixie.txt")


def test_interpreter_is_the_lathes():
    import site
    assert sys.prefix != sys.base_prefix and not site.ENABLE_USER_SITE
    assert sys.version_info[:2] == (3, 13), (
        f"tests run on Python {sys.version.split()[0]}; the lathe GUI runs Debian's 3.13 "
        f"(scripts/run_tests.sh)")


@pytest.mark.parametrize("name,version", sorted(_pins().items()))
def test_installed_version_matches_lathe(name, version):
    try:
        got = metadata.version(name)
    except metadata.PackageNotFoundError:
        pytest.fail(f"{name}=={version} (requirements-lathe-trixie.txt) is not installed")
    assert got == version, f"{name}: {got} installed, lathe runs {version}"


def test_pyqt5_is_debians():
    from PyQt5.QtCore import PYQT_VERSION_STR
    assert PYQT_VERSION_STR == "5.15.11", f"PyQt5 {PYQT_VERSION_STR}; the lathe runs Debian's 5.15.11"


def test_fonts_are_the_lathes():
    """Pixel-budget layout tests (e.g. the Program column) depend on the fonts.
    The style guide's JetBrains Mono and Inter are installed on the lathe from
    Debian (fonts-jetbrains-mono 2.304+ds-5, fonts-inter 4.1+ds-1,
    2026-11-11); they ship no fontconfig rules, so system defaults (DejaVu) are
    unchanged. Changing fonts changes the layouts: do it deliberately, re-check
    the layout tests, and update this pin."""
    import subprocess
    from PyQt5.QtGui import QFont, QFontInfo
    from PyQt5.QtWidgets import QApplication
    from gui.colors import FONTS
    from gui.components.segment_list import SEG_MONO_FAMILIES
    _app = QApplication.instance() or QApplication([])  # noqa: F841
    seg_font = QFont()
    seg_font.setFamilies(SEG_MONO_FAMILIES)              # as the segment list sets it
    assert QFontInfo(seg_font).family() == "JetBrains Mono"
    assert QFontInfo(QFont(FONTS["mono_family"])).family() == "JetBrains Mono"
    assert QFontInfo(QFont(FONTS["ui_family"])).family() == "Inter"
    for pkg, want in (("fonts-jetbrains-mono", "2.304+ds-5"), ("fonts-inter", "4.1+ds-1"),
                      ("fonts-dejavu-core", "2.37-8")):
        ver = subprocess.run(["dpkg-query", "-W", "-f=${Version}", pkg],
                             capture_output=True, text=True).stdout
        assert ver == want, f"{pkg} {ver!r}; the lathe has {want}"


def test_display_dpi_is_the_lathes():
    """The lathe's display is 1920x1080 at 96 DPI; layouts are measured at it."""
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    assert round(app.primaryScreen().logicalDotsPerInch()) == 96


def test_machine_bindings_are_blocked_in_tests():
    with pytest.raises(ImportError):
        import linuxcnc  # noqa: F401
    from hal.factory import get_backend, reset_backend
    reset_backend()
    try:
        assert type(get_backend()).__name__ == "MockBackend"
    finally:
        reset_backend()
