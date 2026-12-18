"""Interpreter selection and preflight for the GUI launchers and the test runner.

Hermetic: every case builds a throwaway checkout (the real display_gui.sh,
scripts/run_tests.sh and scripts/runtime/, a stub gui/main_window.py), a fake
os-release, a fake platform record and a throwaway venv made with --without-pip
whose "packages" are dist-info stubs and whose "Debian" directory holds stub
linuxcnc, _hal, hal.py and PyQt5. Nothing here touches ~/.venvs, the user
site, LinuxCNC or the network, and launch_gui.sh is only ever read, never run:
it pings the Mesa card and would start LinuxCNC on the lathe.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="bash launchers are Linux only")

BASE_PYTHON = Path(os.path.realpath(getattr(sys, "_base_executable", sys.executable)))
PYVER = "%d.%d" % sys.version_info[:2]
PINS = {"icam-stub-alpha": "1.0", "icam-stub-beta": "2.5"}
CAM = ("numpy", "scipy", "shapely", "build123d", "OCP", "pyqtgraph", "ezdxf", "matplotlib")

STUB_GUI = textwrap.dedent("""\
    import json, os, site, sys
    with open(os.environ["ICAM_TEST_REPORT"], "w") as f:
        json.dump({"executable": sys.executable, "prefix": sys.prefix,
                   "no_user_site": sys.flags.no_user_site,
                   "user_site_enabled": bool(site.ENABLE_USER_SITE),
                   "unbuffered": bool(getattr(sys.stdout, "write_through", False)),
                   "env": {k: os.environ.get(k) for k in
                           ("PYTHONPATH", "PYTHONNOUSERSITE", "PATH", "VIRTUAL_ENV",
                            "CONDA_PREFIX", "LD_LIBRARY_PATH", "PYTHONHOME")},
                   "argv": sys.argv[1:]}, f)
""")


def _dist(where: Path, name: str, version: str):
    d = where / f"{name.replace('-', '_')}-{version}.dist-info"
    d.mkdir(parents=True)
    (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")


def _fake_debian(where: Path, *, linuxcnc=True, pyqt="5.15.11"):
    where.mkdir(parents=True, exist_ok=True)
    if linuxcnc:
        (where / "linuxcnc.py").write_text("STUB = True\n")
        (where / "_hal.py").write_text("STUB = True\n")
        (where / "hal.py").write_text("from _hal import *\n")
    else:
        # "Absent" must not depend on the host: on a Debian with LinuxCNC
        # installed the real bindings are visible through the system site.
        # Shadow them with modules that fail to import, inside the fixture's
        # Debian root, so find_spec still resolves there (offline passes the
        # production origin check) and the live import fails as if missing.
        for mod in ("linuxcnc", "_hal"):
            (where / f"{mod}.py").write_text(
                f"raise ImportError('fixture: {mod} is absent')\n")
    (where / "PyQt5").mkdir(exist_ok=True)
    (where / "PyQt5" / "__init__.py").write_text("")
    (where / "PyQt5" / "QtCore.py").write_text(f"PYQT_VERSION_STR = {pyqt!r}\n")


def _packages(where: Path, pins=PINS, cam=CAM):
    where.mkdir(parents=True, exist_ok=True)
    for name, version in pins.items():
        _dist(where, name, version)
    for mod in cam:
        (where / mod).mkdir(exist_ok=True)
        (where / mod / "__init__.py").write_text("")


class Rig:
    """A throwaway checkout plus everything the runtime selector reads."""

    def __init__(self, tmp: Path, kind: str = "venv", codename: str = "trixie"):
        self.tmp = tmp
        self.root = tmp / "checkout"
        self.home = tmp / "home"
        self.home.mkdir()
        (self.root / "scripts").mkdir(parents=True)
        shutil.copytree(REPO / "scripts" / "runtime", self.root / "scripts" / "runtime",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(REPO / "scripts" / "run_tests.sh", self.root / "scripts" / "run_tests.sh")
        shutil.copy2(REPO / "display_gui.sh", self.root / "display_gui.sh")
        (self.root / "gui").mkdir()
        (self.root / "gui" / "__init__.py").write_text("")
        (self.root / "gui" / "main_window.py").write_text(STUB_GUI)
        self.lock = self.root / "requirements-test.txt"
        self.write_lock(PINS)
        self.os_release = tmp / "os-release"
        self.os_release.write_text(f'PRETTY_NAME="Fake"\nVERSION_CODENAME={codename}\n')
        self.platforms = tmp / "platforms"
        self.platforms.mkdir()
        self.report = tmp / "report.json"
        self.log = tmp / "gui.log"
        self.kind = kind
        self.venv = self.home / ".venvs" / "industry-cam"
        self.record = {
            "CODENAME": codename, "KIND": kind, "BASE_PYTHON": str(BASE_PYTHON),
            "PYTHON_VERSION": PYVER, "LOCK": self.lock.name, "LOCK_COUNT": str(len(PINS)),
            "STRICT": "1" if kind == "venv" else "0", "PYQT5_VERSION": "5.15.11",
            "VENV": ".venvs/industry-cam",
        }
        if kind == "venv":
            self.debian = self.venv / "fake-debian"
        else:
            self.debian = self.user_site / "_fake_debian"
        self.record["DEBIAN_DIST"] = str(self.debian)
        self.write_record()

    @property
    def user_site(self) -> Path:
        return self.home / ".local" / "lib" / f"python{PYVER}" / "site-packages"

    def write_lock(self, pins):
        self.lock.write_text("# test lock\n" + "".join(f"{k}=={v}\n" for k, v in pins.items()))

    def write_record(self, **changes):
        self.record.update(changes)
        (self.platforms / f"{self.record['CODENAME']}.conf").write_text(
            "# test record\n" + "".join(f"{k}={v}\n" for k, v in self.record.items()))

    def build_venv(self, *, system_site=True, marker=True, debian=True, linuxcnc=True):
        args = [str(BASE_PYTHON), "-I", "-m", "venv", "--without-pip", str(self.venv)]
        if system_site:
            args.insert(-1, "--system-site-packages")
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode:
            pytest.skip(f"cannot create a venv here: {r.stderr.strip()[:200]}")
        out = subprocess.run([str(self.venv / "bin" / "python"), "-I", "-c",
                              "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                             capture_output=True, text=True, check=True)
        self.site = Path(out.stdout.strip())
        _packages(self.site)
        if debian:
            _fake_debian(self.debian, linuxcnc=linuxcnc)
            (self.site / "zz_fake_debian.pth").write_text(str(self.debian) + "\n")
        if marker:
            self.write_marker()
        return self

    def write_marker(self, sha=None):
        sha = sha or hashlib.sha256(self.lock.read_bytes()).hexdigest()
        (self.venv / "industry-cam-runtime.json").write_text(json.dumps({"lock_sha256": sha}))

    def build_user_site(self, linuxcnc=True):
        _packages(self.user_site)
        _fake_debian(self.debian, linuxcnc=linuxcnc)
        (self.user_site / "zz_fake_debian.pth").write_text(str(self.debian) + "\n")
        return self

    def env(self, **extra):
        miniforge = self.tmp / "miniforge3" / "bin"
        miniforge.mkdir(parents=True, exist_ok=True)
        fake = miniforge / "python3"
        fake.write_text("#!/bin/sh\necho MINIFORGE >&2\nexit 99\n")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        env = {
            "HOME": str(self.home),
            "PATH": f"{miniforge}:/usr/local/bin:/usr/bin:/bin",
            "INDUSTRY_CAM_TEST_OS_RELEASE": str(self.os_release),
            "INDUSTRY_CAM_TEST_PLATFORM_DIR": str(self.platforms),
            "INDUSTRY_CAM_TEST_LOG": str(self.log),
            "ICAM_TEST_REPORT": str(self.report),
            # Inherited junk the selector must scrub.
            "PYTHONPATH": "/home/someone/evil:/usr/lib/python:/usr/lib/other",
            "PYTHONHOME": "/nonexistent",
            "VIRTUAL_ENV": "/somewhere/else",
            "CONDA_PREFIX": str(self.tmp / "miniforge3"),
            "LD_LIBRARY_PATH": str(self.tmp / "miniforge3" / "lib"),
            "PYTHONNOUSERSITE": "",
        }
        env.update(extra)
        return env

    def display(self, **extra):
        return subprocess.run(["bash", str(self.root / "display_gui.sh"), "--probe"],
                              env=self.env(**extra), capture_output=True, text=True, timeout=120)

    def run_tests(self, **extra):
        return subprocess.run(["bash", str(self.root / "scripts" / "run_tests.sh"), "-q"],
                              env=self.env(**extra), capture_output=True, text=True, timeout=120)

    def preflight(self, mode="tests", flags=("-s",), **extra):
        env = self.env()
        env.pop("PYTHONHOME")
        env["PYTHONPATH"] = str(self.root)
        env["ICAM_VENV"] = str(self.venv)
        env["PYTHONNOUSERSITE"] = "1"
        env.update(extra)
        py = self.venv / "bin" / "python" if self.kind == "venv" else BASE_PYTHON
        return subprocess.run(
            [str(py), *flags, str(self.root / "scripts" / "runtime" / "preflight.py"),
             "--record", str(self.platforms / f"{self.record['CODENAME']}.conf"),
             "--root", str(self.root), "--mode", mode],
            env=env, capture_output=True, text=True, timeout=120)

    def started(self):
        return json.loads(self.report.read_text()) if self.report.exists() else None

    def text(self, r):
        return r.stdout + r.stderr + (self.log.read_text() if self.log.exists() else "")


def fails(r, rig, check_id):
    out = rig.text(r)
    return f"FAIL {check_id}" in out


# ------------------------------------------------------------------ trixie venv

def test_display_starts_on_the_venv_with_a_clean_environment(tmp_path):
    rig = Rig(tmp_path).build_venv()
    r = rig.display()
    assert r.returncode == 0, rig.text(r)
    got = rig.started()
    assert got is not None, rig.text(r)
    assert Path(got["executable"]) == rig.venv / "bin" / "python"
    assert Path(got["prefix"]).resolve() == rig.venv.resolve()
    assert got["no_user_site"] == 1 and not got["user_site_enabled"]
    assert got["unbuffered"]
    env = got["env"]
    assert env["PYTHONNOUSERSITE"] == "1"
    # Only the checkout, plus the one entry LinuxCNC's script prepends, survive.
    assert env["PYTHONPATH"] == f"{rig.root}:/usr/lib/python"
    assert "dropped inherited PYTHONPATH entry /usr/lib/other" in rig.text(r)
    assert "miniforge" not in env["PATH"]
    for k in ("VIRTUAL_ENV", "CONDA_PREFIX", "LD_LIBRARY_PATH", "PYTHONHOME"):
        assert env[k] is None, k
    assert got["argv"] == ["--probe"]
    assert "dropped inherited PYTHONPATH entry /home/someone/evil" in rig.text(r)
    assert "MINIFORGE" not in rig.text(r)


def test_missing_venv_starts_nothing(tmp_path):
    rig = Rig(tmp_path)                      # no venv built
    r = rig.display()
    assert r.returncode == 5
    assert rig.started() is None
    out = rig.text(r)
    assert "is missing or incomplete" in out and "build-venv.sh" in out
    assert "MINIFORGE" not in out            # no fallback to python3 on PATH


def test_unknown_os_starts_nothing(tmp_path):
    rig = Rig(tmp_path).build_venv()
    rig.os_release.write_text("VERSION_CODENAME=forky\n")
    r = rig.display()
    assert r.returncode == 4 and rig.started() is None
    assert "no Industry CAM runtime is defined for OS 'forky'" in rig.text(r)


def test_explicit_platform_must_agree_with_the_os(tmp_path):
    rig = Rig(tmp_path).build_venv()
    r = rig.display(INDUSTRY_CAM_PLATFORM="bookworm")
    assert r.returncode == 4 and rig.started() is None
    assert "INDUSTRY_CAM_PLATFORM=bookworm but this OS is 'trixie'" in rig.text(r)
    r = rig.display(INDUSTRY_CAM_PLATFORM="trixie")
    assert r.returncode == 0, rig.text(r)


def test_wrong_python_version_is_refused(tmp_path):
    rig = Rig(tmp_path).build_venv()
    rig.write_record(PYTHON_VERSION="3.99")
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "interpreter.version")


def test_venv_without_system_site_packages_is_refused(tmp_path):
    rig = Rig(tmp_path).build_venv(system_site=False)
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "venv.system-site")


@pytest.mark.parametrize("damage,check", [
    ("version", "lock.version.icam-stub-beta"),
    ("missing", "lock.missing.icam-stub-beta"),
    ("extra", "lock.extra.icam-stub-gamma"),
    ("no-marker", "venv.marker"),
    ("build-failed", "venv.build-failed"),
    ("lock-changed", "venv.lock-digest"),
    ("lock-count", "lock.count"),
    ("cam-missing", "cam.build123d"),
])
def test_damaged_venv_is_refused(tmp_path, damage, check):
    rig = Rig(tmp_path).build_venv()
    beta = next(rig.site.glob("icam_stub_beta-*.dist-info"))
    if damage == "version":
        shutil.rmtree(beta)
        _dist(rig.site, "icam-stub-beta", "2.6")
    elif damage == "missing":
        shutil.rmtree(beta)
    elif damage == "extra":
        _dist(rig.site, "icam-stub-gamma", "0.1")
    elif damage == "no-marker":
        (rig.venv / "industry-cam-runtime.json").unlink()
    elif damage == "build-failed":
        (rig.venv / "BUILD-FAILED").write_text("pip install\n")
    elif damage == "lock-changed":
        rig.write_lock({**PINS, "icam-stub-alpha": "1.1"})
    elif damage == "lock-count":
        rig.write_record(LOCK_COUNT="61")
    elif damage == "cam-missing":
        shutil.rmtree(rig.site / "build123d")
    r = rig.display()
    assert r.returncode == 5, rig.text(r)
    assert rig.started() is None
    assert fails(r, rig, check), rig.text(r)


def test_live_display_requires_debian_linuxcnc_bindings(tmp_path):
    """Without them hal/factory.py would quietly start on the MockBackend."""
    rig = Rig(tmp_path).build_venv(linuxcnc=False)
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "debian.linuxcnc")
    assert fails(r, rig, "debian.hal.py")
    # Offline and tests do not need LinuxCNC at all.
    assert rig.preflight("offline").returncode == 0
    assert rig.preflight("tests").returncode == 0


def test_pyqt5_must_be_debians(tmp_path):
    rig = Rig(tmp_path).build_venv()
    shutil.copytree(rig.debian / "PyQt5", rig.site / "PyQt5")   # a pip PyQt5 in the venv
    r = rig.preflight("offline")
    assert r.returncode == 5
    assert "FAIL debian.PyQt5.origin" in r.stdout


def test_user_site_must_be_off(tmp_path):
    rig = Rig(tmp_path).build_venv()
    r = rig.preflight("tests", flags=(), PYTHONNOUSERSITE="")
    assert r.returncode == 5
    assert "FAIL usersite.disabled" in r.stdout
    assert "FAIL usersite.env" in r.stdout


def test_foreign_sys_path_entry_is_refused(tmp_path):
    rig = Rig(tmp_path).build_venv()
    elsewhere = tmp_path / "miniforge3" / "lib" / f"python{PYVER}" / "site-packages"
    elsewhere.mkdir(parents=True)
    (rig.site / "zz_foreign.pth").write_text(str(elsewhere) + "\n")
    r = rig.preflight("tests")
    assert r.returncode == 5
    assert "FAIL syspath.foreign" in r.stdout


def test_one_greppable_line_per_failed_check(tmp_path):
    rig = Rig(tmp_path).build_venv()
    (rig.venv / "industry-cam-runtime.json").unlink()
    shutil.rmtree(rig.site / "numpy")
    r = rig.preflight("tests")
    fail_lines = [ln for ln in r.stdout.splitlines() if ln.startswith("industry-cam-preflight: FAIL ")]
    ids = {ln.split()[2].rstrip(":") for ln in fail_lines}
    # numpy either vanishes or resolves from outside the venv: both are named.
    assert "venv.marker" in ids and ids - {"venv.marker"} <= {"cam.numpy", "cam.numpy.origin"}
    assert len(ids) == 2, fail_lines
    assert r.stdout.splitlines()[-1].startswith("industry-cam-preflight: FAILED trixie tests")


def test_run_tests_refuses_before_pytest(tmp_path):
    rig = Rig(tmp_path)                      # no venv
    r = rig.run_tests()
    assert r.returncode == 5
    assert "No module named pytest" not in rig.text(r)


def test_venv_override_is_announced(tmp_path):
    rig = Rig(tmp_path).build_venv()
    moved = tmp_path / "other-venv-path"
    r = rig.display(INDUSTRY_CAM_VENV=str(moved))
    assert r.returncode == 5                 # it does not exist: no fallback to the default
    assert f"venv overridden by INDUSTRY_CAM_VENV={moved}" in rig.text(r)


# -------------------------------------------------------------- bookworm system

def test_bookworm_display_runs_the_system_python_with_the_user_site(tmp_path):
    if sys.prefix != sys.base_prefix and not BASE_PYTHON.exists():
        pytest.skip("no base interpreter")
    rig = Rig(tmp_path, kind="system-user-site", codename="bookworm").build_user_site()
    r = rig.display()
    assert r.returncode == 0, rig.text(r)
    got = rig.started()
    assert Path(got["executable"]).resolve() == BASE_PYTHON
    assert got["user_site_enabled"] and got["no_user_site"] == 0
    assert got["env"]["PYTHONNOUSERSITE"] is None
    assert "MINIFORGE" not in rig.text(r)


def test_bookworm_lock_drift_warns_but_does_not_block(tmp_path):
    """The production platform is not made stricter than it was qualified on."""
    rig = Rig(tmp_path, kind="system-user-site", codename="bookworm").build_user_site()
    rig.write_lock({**PINS, "icam-stub-beta": "9.9"})
    r = rig.display()
    assert r.returncode == 0, rig.text(r)
    assert "WARN lock.version.icam-stub-beta" in rig.text(r)
    assert "NOTE drift from the approved baseline" in rig.text(r)
    assert rig.started() is not None


def test_bookworm_still_refuses_missing_linuxcnc_bindings(tmp_path):
    rig = Rig(tmp_path, kind="system-user-site", codename="bookworm").build_user_site(linuxcnc=False)
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "debian.linuxcnc")


def test_bookworm_refuses_a_wrong_interpreter(tmp_path):
    rig = Rig(tmp_path, kind="system-user-site", codename="bookworm").build_user_site()
    rig.write_record(PYTHON_VERSION="3.99")
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "interpreter.version")


# ------------------------------------------------------------- build-venv.sh

def _build(rig, *args, **extra):
    return subprocess.run(["bash", str(rig.root / "scripts" / "runtime" / "build-venv.sh"), *args],
                          env=rig.env(**extra), capture_output=True, text=True, timeout=120)


def test_build_venv_refuses_the_bookworm_platform(tmp_path):
    rig = Rig(tmp_path, kind="system-user-site", codename="bookworm")
    r = _build(rig, "--target", str(tmp_path / "v"))
    assert r.returncode == 4 and not (tmp_path / "v").exists()


def test_build_venv_never_builds_over_an_existing_target(tmp_path):
    rig = Rig(tmp_path).build_venv()
    before = sorted(p.name for p in rig.venv.iterdir())
    r = _build(rig, "--target", str(rig.venv))
    assert r.returncode == 5 and "already exists" in r.stderr
    assert sorted(p.name for p in rig.venv.iterdir()) == before


def test_build_venv_activate_never_replaces_a_real_directory(tmp_path):
    rig = Rig(tmp_path).build_venv()
    r = _build(rig, "--target", str(tmp_path / "new"), "--activate")
    assert r.returncode == 5 and "is a real directory" in r.stderr
    assert not (tmp_path / "new").exists() and not rig.venv.is_symlink()


def test_build_venv_marks_a_failed_build(tmp_path):
    """An unreachable package leaves BUILD-FAILED, which the launchers refuse."""
    rig = Rig(tmp_path)
    wheels = tmp_path / "empty-wheelhouse"
    wheels.mkdir()
    target = tmp_path / "v"
    r = _build(rig, "--target", str(target), "--wheelhouse", str(wheels))
    if "cannot create a venv" in r.stderr:
        pytest.skip("python3-venv (ensurepip) is not installed here")
    assert r.returncode == 5, r.stderr
    assert (target / "BUILD-FAILED").exists()
    assert not (target / "industry-cam-runtime.json").exists()


# ------------------------------------------------------ every entry point agrees

@pytest.mark.parametrize("script,mode", [
    ("display_gui.sh", "display"), ("launch_gui.sh", "offline"), ("scripts/run_tests.sh", "tests"),
])
def test_entry_points_use_the_selector_and_never_bare_python(script, mode):
    text = (REPO / script).read_text()
    assert ". \"$SCRIPT_DIR/scripts/runtime/runtime.sh\"" in text or \
        ". scripts/runtime/runtime.sh" in text, script
    assert f"icam_prepare {mode} || exit" in text, script
    assert '"$ICAM_PYTHON" "${ICAM_PYFLAGS[@]}"' in text, script
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    for ln in code:
        assert not ln.lstrip().startswith(("exec python", "python3 ", "exec /usr/bin/python3")), ln
    if script == "scripts/run_tests.sh":
        assert "exit 3" in text                 # the running-controller refusal stays


@pytest.mark.parametrize("problem", ["mismatch", "no-hash", "duplicate", "extra-token",
                                     "long-digest", "not-sha256", "uppercase"])
def test_build_venv_hash_file_must_match_the_lock(tmp_path, problem):
    rig = Rig(tmp_path)
    digest = "0" * 64
    pins = dict(PINS)
    if problem == "mismatch":
        pins["icam-stub-beta"] = "2.6"
    lines = [f"{k}=={v} \\\n    --hash=sha256:{digest}" for k, v in pins.items()]
    if problem == "no-hash":
        lines[0] = lines[0].split(" \\")[0]
    elif problem == "duplicate":
        lines.append(lines[0].replace("icam-stub-alpha", "icam_stub.alpha"))
    elif problem == "extra-token":
        lines[0] += " --no-binary=:all:"
    elif problem == "long-digest":
        lines[0] = lines[0].replace(digest, digest + "0")
    elif problem == "not-sha256":
        lines[0] = lines[0].replace("sha256:" + digest, "md5:" + "0" * 32)
    elif problem == "uppercase":
        lines[0] = lines[0].replace(digest, "A" * 64)
    hashes = tmp_path / "hashes.txt"
    hashes.write_text("\n".join(lines) + "\n")
    target = tmp_path / "v"
    r = _build(rig, "--target", str(target), "--hashes", str(hashes))
    if "cannot create a venv" in r.stderr:
        pytest.skip("python3-venv (ensurepip) is not installed here")
    assert r.returncode == 5, r.stderr
    assert "does not match" in r.stderr
    assert not target.exists()               # refused before anything was built


# ------------------------------------------- build, activate, roll back (offline)

def _wheel(wh: Path, name: str, version: str, files: dict, requires=None):
    import base64
    import zipfile
    dist = f"{name.replace('-', '_')}-{version}"
    info = f"{dist}.dist-info"
    files = dict(files)
    files[f"{info}/METADATA"] = (f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                                 + "".join(f"Requires-Dist: {r}\n" for r in (requires or ())))
    files[f"{info}/WHEEL"] = "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    record = []
    for path, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(text.encode())}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = "\n".join(record) + "\n"
    with zipfile.ZipFile(wh / f"{dist}-py3-none-any.whl", "w") as z:
        for path, text in files.items():
            z.writestr(path, text)


def _stub_wheelhouse(wh: Path, debian_extra=None, alpha_requires=None):
    """The stub lock as real wheels: alpha carries the CAM stubs, beta a fake
    Debian directory reached through a relative .pth (relative to site-packages)."""
    wh.mkdir()
    alpha = {f"{m}/__init__.py": "" for m in CAM}
    _wheel(wh, "icam-stub-alpha", PINS["icam-stub-alpha"], alpha, requires=alpha_requires)
    _wheel(wh, "icam-stub-beta", PINS["icam-stub-beta"], {**(debian_extra or {}),
        "_fake_debian/linuxcnc.py": "STUB = True\n",
        "_fake_debian/_hal.py": "STUB = True\n",
        "_fake_debian/hal.py": "from _hal import *\n",
        "_fake_debian/PyQt5/__init__.py": "",
        "_fake_debian/PyQt5/QtCore.py": "PYQT_VERSION_STR = '5.15.11'\n",
        "zz_fake_debian.pth": "_fake_debian\n",
    })


def test_build_activate_relative_target_and_rollback(tmp_path):
    """Codex review on PR #71: a relative --target must activate to the
    directory actually built, from any working directory; a failed build
    leaves the prior link; a rollback by link is accepted when lock and source
    match."""
    rig = Rig(tmp_path)
    if subprocess.run([str(BASE_PYTHON), "-I", "-c", "import ensurepip"]).returncode:
        pytest.skip("python3-venv (ensurepip) is not installed here")
    wh = tmp_path / "wh"
    _stub_wheelhouse(wh)
    work = tmp_path / "work"
    work.mkdir()
    link = rig.venv                            # ~/.venvs/industry-cam
    site_rel = f"lib/python{PYVER}/site-packages/_fake_debian"

    def build(rel, wheelhouse=wh):
        # Every build's Debian stand-in lives inside that build.
        rig.write_record(DEBIAN_DIST=str(work / rel / site_rel))
        return subprocess.run(
            ["bash", str(rig.root / "scripts" / "runtime" / "build-venv.sh"),
             "--target", rel, "--wheelhouse", str(wheelhouse), "--activate"],
            cwd=work, env=rig.env(), capture_output=True, text=True, timeout=300)

    def why(r, rel):
        # Quote the FAIL lines in full: CI truncates long assertion messages.
        report = work / rel / "preflight-full.json"
        found = json.loads(report.read_text())["findings"] if report.exists() else []
        return "\n".join(f"{f['level']} {f['id']}: {f['message'][:300]}" for f in found) or r.stderr[-2000:]

    r = build("builds/v1")
    assert r.returncode == 0, why(r, "builds/v1")
    v1 = work / "builds" / "v1"
    assert os.readlink(link) == str(v1)        # absolute, not relative to ~/.venvs
    assert link.resolve() == v1.resolve()
    assert (v1 / "previous-activation.txt").read_text().strip() == "none"

    r = build("builds/v2")
    assert r.returncode == 0, why(r, "builds/v2")
    v2 = work / "builds" / "v2"
    assert os.readlink(link) == str(v2)
    assert (v2 / "previous-activation.txt").read_text().strip() == str(v1)

    empty = tmp_path / "empty"
    empty.mkdir()
    r = build("builds/v3", wheelhouse=empty)
    assert r.returncode == 5
    assert os.readlink(link) == str(v2)        # the failed build did not take the link
    assert (work / "builds" / "v3" / "BUILD-FAILED").exists()

    # Roll back to v1 by the link; same lock and source, so it is accepted.
    tmp = link.with_name("rollback.tmp")
    tmp.symlink_to(v1)
    os.replace(tmp, link)
    rig.write_record(DEBIAN_DIST=str(v1 / site_rel))
    r = rig.display()
    assert r.returncode == 0, rig.text(r)
    assert Path(rig.started()["prefix"]).resolve() == v1.resolve()

    # ... and refused once the checkout's lock no longer matches that venv.
    rig.write_lock({**PINS, "icam-stub-alpha": "1.1"})
    rig.report.unlink()
    r = rig.display()
    assert r.returncode == 5 and rig.started() is None
    assert fails(r, rig, "venv.lock-digest")


def test_lock_must_be_closed_inside_the_venv(tmp_path):
    """WP5 finding: pip check and freeze --local both pass when a locked
    package's dependency is met from Debian's dist-packages."""
    rig = Rig(tmp_path).build_venv()
    meta = next(rig.site.glob("icam_stub_alpha-*.dist-info")) / "METADATA"
    meta.write_text(meta.read_text() + "Requires-Dist: icam-outside>=1.0\n"
                    "Requires-Dist: icam-never; extra == 'docs'\n")
    _dist(rig.debian, "icam-outside", "1.2")          # satisfied, but from "Debian"
    r = rig.preflight("tests")
    assert r.returncode == 5
    assert "FAIL lock.closure.icam-outside: icam-stub-alpha requires icam-outside>=1.0" in r.stdout
    assert "icam-never" not in r.stdout               # extras are not runtime requirements
    shutil.rmtree(next(rig.debian.glob("icam_outside-*.dist-info")))
    _dist(rig.site, "icam-outside", "1.2")            # now inside the venv ...
    rig.write_lock({**PINS, "icam-outside": "1.2"})   # ... and in the lock
    rig.write_record(LOCK_COUNT="3")
    rig.write_marker()
    assert rig.preflight("tests").returncode == 0


def test_build_venv_hash_file_accepts_continuations_and_several_hashes(tmp_path):
    """Valid forms still pass the pre-build check: it then fails later, at pip,
    because the digests are fake - proving the check let it through."""
    rig = Rig(tmp_path)
    a, b = "a" * 64, "b" * 64
    hashes = tmp_path / "hashes.txt"
    hashes.write_text(
        f"# kit hashes\nicam-stub-alpha==1.0 \\\n    --hash=sha256:{a} \\\n    --hash=sha256:{b}\n"
        f"icam_stub_beta==2.5 --hash=sha256:{a}\n")
    wheels = tmp_path / "wh"
    wheels.mkdir()
    r = _build(rig, "--target", str(tmp_path / "v"), "--hashes", str(hashes), "--wheelhouse", str(wheels))
    if "cannot create a venv" in r.stderr:
        pytest.skip("python3-venv (ensurepip) is not installed here")
    assert "hash file matches the lock: 2 pins" in r.stdout + r.stderr
    assert "does not match" not in r.stderr


# A Debian-owned dist-info whose dependency has no dist-info, as on a stock
# Debian 13 install (apt-listchanges -> debconf; WP6 rehearsal run 50379076175).
APT_LISTCHANGES = {"_fake_debian/apt_listchanges-4.8.dist-info/METADATA":
                   "Metadata-Version: 2.1\nName: apt-listchanges\nVersion: 4.8\n"
                   "Requires-Dist: debconf\n"}


@pytest.mark.parametrize("case", ["debian-owned-broken", "venv-package-broken"])
def test_build_pip_check_is_scoped_to_the_venv(tmp_path, case):
    rig = Rig(tmp_path)
    if subprocess.run([str(BASE_PYTHON), "-I", "-c", "import ensurepip"]).returncode:
        pytest.skip("python3-venv (ensurepip) is not installed here")
    wh = tmp_path / "wh"
    if case == "debian-owned-broken":
        _stub_wheelhouse(wh, debian_extra=APT_LISTCHANGES)
    else:
        _stub_wheelhouse(wh, debian_extra=APT_LISTCHANGES, alpha_requires=["icam-missing>=1"])
    target = tmp_path / "v"
    rig.write_record(DEBIAN_DIST=str(target / f"lib/python{PYVER}/site-packages/_fake_debian"))
    r = _build(rig, "--target", str(target), "--wheelhouse", str(wh))
    out = r.stdout + r.stderr
    assert "apt-listchanges 4.8 requires debconf" in out          # pip did report it
    if case == "debian-owned-broken":
        assert r.returncode == 0, out
        assert "ignored, not a venv package (Debian-owned): apt-listchanges" in out
        assert (target / "industry-cam-runtime.json").exists()
    else:
        assert r.returncode == 5, out
        assert "venv package inconsistent: icam-stub-alpha" in out
        assert (target / "BUILD-FAILED").exists()
