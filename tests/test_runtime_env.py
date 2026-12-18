"""The suite runs on the lathe's runtime, version for version (owner 2026-11-11:
"they should match all versions of lathe runtime deps").

Which runtime is "the lathe's" is decided per platform by the record in
scripts/runtime/platforms/<codename>.conf, chosen the same way the launchers
choose it (scripts/runtime/runtime.sh): /etc/os-release VERSION_CODENAME, or
INDUSTRY_CAM_PLATFORM, which must then agree with it.

  bookworm  the lathe today: Debian's /usr/bin/python3 3.11 with the pinned
            packages in ~/.local (requirements-lathe.txt), PyQt5 5.15.9.
  trixie    the migration target (D3): the dedicated venv from Debian's 3.13
            with --system-site-packages and the user site off, exactly
            requirements-lathe-trixie.txt inside it, PyQt5 5.15.11.

If this fails, the tests are running on something else - use
scripts/run_tests.sh - or the machine's packages changed and the lock and the
record must be updated with them, from the machine itself (never from CI,
because point releases move).
"""
import importlib.util
import os
import re
import site
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
RUNTIME = REPO / "scripts" / "runtime"

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="lathe runtime is Linux only")


def _preflight():
    spec = importlib.util.spec_from_file_location("icam_preflight", RUNTIME / "preflight.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PF = _preflight()


def _codename():
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        return None
    m = re.search(r"^VERSION_CODENAME=\"?([^\"\n]*)\"?$", text, re.M)
    return m.group(1) if m else None


def _platform():
    # Under scripts/run_tests.sh the selector has already chosen, and exported
    # its choice: assert exactly that record rather than choosing again.
    chosen = os.environ.get("ICAM_RECORD")
    if chosen and Path(chosen).is_file():
        return os.environ.get("ICAM_PLATFORM", Path(chosen).stem), PF.read_record(Path(chosen)), None
    os_name = _codename()
    asked = os.environ.get("INDUSTRY_CAM_PLATFORM")
    if asked and asked != os_name:
        return None, {}, f"INDUSTRY_CAM_PLATFORM={asked} but this OS is {os_name!r}"
    name = asked or os_name
    record = RUNTIME / "platforms" / f"{name}.conf"
    if not record.is_file():
        return None, {}, f"no Industry CAM runtime record for OS {name!r} ({record})"
    return name, PF.read_record(record), None


PLATFORM, REC, NO_RECORD = _platform() if sys.platform == "linux" else (None, {}, "not Linux")
LOCK = REPO / REC["LOCK"] if REC else None
needs_record = pytest.mark.skipif(not REC, reason=f"no runtime record: {NO_RECORD}")


def test_platform_record_selected():
    """Fails (rather than skipping everything quietly) on an OS with no record."""
    assert REC, NO_RECORD


def _pins():
    return PF.read_lock(LOCK) if LOCK else {}


@needs_record
def test_lock_file_lists_the_runtime_set():
    pins = _pins()
    assert len(pins) == int(REC["LOCK_COUNT"]), (
        f"{LOCK.name} has {len(pins)} pins, the {PLATFORM} record says {REC['LOCK_COUNT']}")
    for name in ("shapely", "pyqtgraph", "numpy", "scipy", "build123d",
                 "ocp-gordon", "ezdxf", "matplotlib", "pytest", "hypothesis"):
        assert name in pins, f"{name} missing from {LOCK.name}"
    # OCP is named for its VTK content, and build123d 0.11 swapped which one it
    # pulls: `cadquery-ocp` carries VTK, `cadquery-ocp-novtk` does not. Either
    # satisfies "the kernel is pinned"; requiring the first by name would fail on
    # the Debian 13 lock for a package-naming reason and nothing else.
    assert ("cadquery-ocp" in pins) or ("cadquery-ocp-novtk" in pins), (
        f"no cadquery-ocp* pin in {LOCK.name}")


@needs_record
def test_interpreter_is_the_lathes():
    want = tuple(int(x) for x in REC["PYTHON_VERSION"].split("."))
    assert sys.version_info[:2] == want, (
        f"tests run on Python {sys.version.split()[0]}; the {PLATFORM} lathe GUI runs "
        f"{REC['PYTHON_VERSION']} (scripts/run_tests.sh)")
    base = Path(REC["BASE_PYTHON"]).resolve().parent.parent
    assert Path(sys.base_prefix).resolve() == base, (
        f"base interpreter {sys.base_prefix}, the lathe runs {REC['BASE_PYTHON']}")
    if REC["KIND"] == "venv":
        assert sys.prefix != sys.base_prefix, "not running inside the Industry CAM venv"
        assert not site.ENABLE_USER_SITE, "user site enabled (scripts/run_tests.sh passes -s)"
        assert site.getusersitepackages() not in sys.path
        assert os.environ.get("PYTHONNOUSERSITE") == "1"
        cfg = (Path(sys.prefix) / "pyvenv.cfg").read_text()
        assert re.search(r"^include-system-site-packages\s*=\s*true$", cfg, re.M)
    else:
        assert sys.prefix == sys.base_prefix, f"running in a venv ({sys.prefix})"


@pytest.mark.parametrize("name,version", sorted(_pins().items()))
def test_installed_version_matches_lathe(name, version):
    try:
        got = metadata.version(name)
    except metadata.PackageNotFoundError:
        pytest.fail(f"{name}=={version} ({LOCK.name}) is not installed")
    assert got == version, f"{name}: {got} installed, lathe runs {version}"


@pytest.mark.skipif(REC.get("KIND") != "venv",
                    reason="not-applicable:system-user-site - venv-only check (Bookworm has no venv); "
                           "not a missing dependency")
def test_venv_holds_exactly_the_lock():
    import sysconfig
    packages = Path(sysconfig.get_paths()["purelib"]).resolve()
    pins = _pins()
    for name in pins:
        where = Path(metadata.distribution(name).locate_file("")).resolve()
        assert where == packages, f"{name} resolves from {where}, not the venv"
    extra = sorted(PF.norm(d.metadata["Name"]) for d in metadata.distributions(path=[str(packages)])
                   if PF.norm(d.metadata["Name"]) not in set(pins) | PF.VENV_TOOLING)
    assert not extra, f"in the venv but not in {LOCK.name}: {extra}"


@needs_record
def test_pyqt5_is_debians():
    from PyQt5 import QtCore
    from PyQt5.QtCore import PYQT_VERSION_STR
    want = REC["PYQT5_VERSION"]
    assert PYQT_VERSION_STR == want, f"PyQt5 {PYQT_VERSION_STR}; the lathe runs Debian's {want}"
    assert PF.under(QtCore.__file__, REC["DEBIAN_DIST"]), QtCore.__file__


@needs_record
def test_fonts_are_the_lathes():
    """Pixel-budget layout tests (e.g. the Program column) depend on the fonts.
    The style guide's JetBrains Mono and Inter are installed on the lathe from
    Debian; they ship no fontconfig rules, so system defaults (DejaVu) are
    unchanged. The package versions per platform are in the runtime record.
    Changing fonts changes the layouts: do it deliberately, re-check the layout
    tests, and update the record."""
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
    for item in REC["FONT_PACKAGES"].split():
        pkg, want = item.split("=", 1)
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
