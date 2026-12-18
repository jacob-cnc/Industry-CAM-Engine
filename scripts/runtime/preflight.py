"""Industry CAM runtime preflight. Standard library only; runs on 3.11 and 3.13.

Run by scripts/runtime/runtime.sh on the interpreter it selected, in the
environment the application is about to get, before anything starts:

    <python> [-s] scripts/runtime/preflight.py --record <platform.conf> \
        --root <checkout> --mode display|offline|tests|full [--json <file>]

It answers one question: is this the reviewed Industry CAM runtime for this
platform, and will the code import what we think it imports? It checks the
interpreter's identity, that the user site is off (venv platforms), that no
foreign path (Miniforge, another venv) is on sys.path, the lock both ways
(versions, origins and, on a venv, nothing extra), and that LinuxCNC's
bindings and PyQt5 come from Debian.

Output is one machine-greppable line per finding:

    industry-cam-preflight: FAIL <check-id>: <message>
    industry-cam-preflight: WARN <check-id>: <message>
    industry-cam-preflight: OK <platform> <mode> (<n> checks, <w> warnings)

Exit 0 when nothing failed, 5 when anything did, 4 for a bad record.

STRICT=1 records (trixie) make every finding a FAIL. STRICT=0 (bookworm, the
production platform until cutover) fails only on a wrong interpreter, or on
Debian PyQt5 or LinuxCNC bindings that do not import; everything else is a WARN,
so the launcher is never stricter than what the Bookworm queue was qualified on.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import os
import re
import site
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

PREFIX = "industry-cam-preflight:"
MARKER = "industry-cam-runtime.json"     # written by build-venv.sh on success
FAILED_MARKER = "BUILD-FAILED"           # written by build-venv.sh on failure
FOREIGN = re.compile(r"(miniforge|mambaforge|miniconda|anaconda|/conda/|/\.?venv/)", re.I)

# Imported by the application from outside the lock's top-level names, or
# importable from both Debian and the lock: checked for where they resolve.
CAM_MODULES = ("numpy", "scipy", "shapely", "build123d", "OCP", "pyqtgraph",
               "ezdxf", "matplotlib")
# What ensurepip itself puts in a new venv; not part of `pip freeze --local`.
# Python 3.11's ensurepip also bundles setuptools (dropped in 3.12), which only
# matters for the hermetic tests on Bookworm; the Trixie venv is 3.13.
VENV_TOOLING = {"pip"} | ({"setuptools"} if sys.version_info < (3, 12) else set())


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_record(path: Path) -> dict:
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise ValueError(f"not KEY=VALUE: {line!r}")
        out[key] = value
    return out


def read_lock(path: Path) -> dict:
    pins = {}
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.\-]+)==([^\s;]+)", line)
        if not m:
            raise ValueError(f"not an exact pin: {raw!r}")
        key = norm(m.group(1))
        if key in pins:
            raise ValueError(f"duplicate pin {m.group(1)}")
        pins[key] = m.group(2)
    return pins


def under(path, base) -> bool:
    try:
        return Path(path).resolve().is_relative_to(Path(base).resolve())
    except (OSError, ValueError):
        return False


class Report:
    def __init__(self, strict: bool):
        self.strict = strict
        self.findings = []
        self.checks = 0
        self.facts = {}

    def check(self, ok: bool, check_id: str, message: str, *, fatal: bool = False) -> bool:
        self.checks += 1
        if not ok:
            level = "FAIL" if (self.strict or fatal) else "WARN"
            self.findings.append((level, check_id, message))
            print(f"{PREFIX} {level} {check_id}: {message}", flush=True)
        return ok

    @property
    def failed(self) -> bool:
        return any(level == "FAIL" for level, _, _ in self.findings)


def module_origin(name: str, do_import: bool):
    """(origin path or None, error text or None). Imports only when asked."""
    try:
        if do_import:
            mod = importlib.import_module(name)
            origin = getattr(mod, "__file__", None)
        else:
            spec = importlib.util.find_spec(name)
            if spec is None:
                return None, "not found"
            origin = spec.origin
            if origin in (None, "namespace") and spec.submodule_search_locations:
                origin = list(spec.submodule_search_locations)[0]
        return origin, None
    except Exception as exc:  # report the real reason, never mask it
        return None, f"{type(exc).__name__}: {exc}"


def check_closure(r: "Report", packages: Path) -> None:
    """Every runtime requirement of every package in the venv must itself be
    satisfied inside the venv. pip check and freeze --local both pass when a
    dependency is quietly met from /usr/lib/python3/dist-packages (found by the
    WP5 offline-kit build: matplotlib -> packaging, Debian's python3-packaging),
    so the lock would not be closed and apt could change it underneath us."""
    try:  # the venv's own pip carries packaging; the venv must not need another
        from pip._vendor.packaging.requirements import Requirement
    except Exception as exc:
        r.check(False, "lock.closure", f"cannot parse requirements ({type(exc).__name__}: {exc})")
        return
    for dist in metadata.distributions(path=[str(packages)]):
        owner = dist.metadata["Name"]
        if norm(owner or "") in VENV_TOOLING:
            continue
        for spec in dist.requires or ():
            try:
                req = Requirement(spec)
            except Exception:
                r.check(False, f"lock.closure.{norm(owner)}", f"{owner}: unparsable requirement {spec!r}")
                continue
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            name = norm(req.name)
            try:
                dep = metadata.distribution(name)
                where = dep.locate_file("")
            except metadata.PackageNotFoundError:
                r.check(False, f"lock.closure.{name}", f"{owner} requires {req}, which is not installed")
                continue
            if r.check(under(where, packages), f"lock.closure.{name}",
                       f"{owner} requires {req}; it is met by {name} {dep.version} from {where}, "
                       f"outside the venv - the lock is not closed"):
                r.check(not req.specifier or req.specifier.contains(dep.version, prereleases=True),
                        f"lock.closure.{name}", f"{owner} requires {req}; venv has {dep.version}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", required=True, type=Path)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--mode", required=True, choices=("display", "offline", "tests", "full"))
    ap.add_argument("--json", type=Path, help="also write the findings and facts here")
    args = ap.parse_args(argv)

    try:
        rec = read_record(args.record)
        kind = rec["KIND"]
        want_ver = tuple(int(x) for x in rec["PYTHON_VERSION"].split("."))
        base_python = Path(rec["BASE_PYTHON"])
        strict = rec["STRICT"] == "1"
        lock_path = args.root / rec["LOCK"]
        debian = Path(rec["DEBIAN_DIST"])
    except (OSError, KeyError, ValueError) as exc:
        print(f"{PREFIX} FAIL record: {args.record}: {type(exc).__name__}: {exc}", flush=True)
        return 4

    r = Report(strict)
    platform = rec.get("CODENAME", args.record.stem)
    r.facts.update(platform=platform, mode=args.mode, kind=kind,
                   executable=sys.executable, version=sys.version.split()[0],
                   prefix=sys.prefix, base_prefix=sys.base_prefix,
                   sys_path=list(sys.path), lock=str(lock_path))

    # ---------------------------------------------------------------- interpreter
    r.check(sys.version_info[:2] == want_ver, "interpreter.version",
            f"Python {sys.version.split()[0]}, this platform runs {rec['PYTHON_VERSION']}", fatal=True)
    base_prefix = base_python.resolve().parent.parent
    r.check(under(sys.base_prefix, base_prefix) and under(base_prefix, sys.base_prefix),
            "interpreter.base", f"base prefix {sys.base_prefix}, expected {base_prefix} "
            f"({base_python})", fatal=True)

    if kind == "venv":
        venv = Path(os.environ.get("ICAM_VENV") or "")
        in_venv = sys.prefix != sys.base_prefix
        r.check(in_venv and bool(str(venv)) and under(sys.prefix, venv) and under(venv, sys.prefix),
                "interpreter.venv", f"sys.prefix {sys.prefix} is not the Industry CAM venv {venv}",
                fatal=True)
        cfg = {}
        try:
            for line in (Path(sys.prefix) / "pyvenv.cfg").read_text().splitlines():
                k, sep, v = line.partition("=")
                if sep:
                    cfg[k.strip()] = v.strip()
        except OSError as exc:
            cfg = {}
            r.check(False, "venv.config", f"cannot read pyvenv.cfg: {exc}")
        if cfg:
            r.check(cfg.get("include-system-site-packages") == "true", "venv.system-site",
                    "venv was not created with --system-site-packages; Debian's LinuxCNC "
                    "bindings and PyQt5 would be invisible")
            r.check(under(cfg.get("home", "/nonexistent"), base_python.parent)
                    and under(base_python.parent, cfg.get("home", "/nonexistent")),
                    "venv.home", f"venv home {cfg.get('home')!r} is not {base_python.parent}")
        failed_marker = Path(sys.prefix) / FAILED_MARKER
        r.check(not failed_marker.exists(), "venv.build-failed",
                f"{failed_marker} exists: the last build of this venv did not finish")
        marker = Path(sys.prefix) / MARKER
        try:
            info = json.loads(marker.read_text())
            r.facts["venv_marker"] = info
            lock_sha = hashlib.sha256(lock_path.read_bytes()).hexdigest()
            r.check(info.get("lock_sha256") == lock_sha, "venv.lock-digest",
                    f"venv was built from lock {str(info.get('lock_sha256'))[:12]}, "
                    f"this checkout's {lock_path.name} is {lock_sha[:12]}: rebuild the venv")
        except (OSError, ValueError) as exc:
            r.check(False, "venv.marker", f"no valid {MARKER} in the venv ({type(exc).__name__}); "
                    "it was not completed by scripts/runtime/build-venv.sh")
        packages = Path(sysconfig.get_paths()["purelib"])
        r.check(not site.ENABLE_USER_SITE and site.getusersitepackages() not in sys.path,
                "usersite.disabled", "the user site is enabled (missing -s / PYTHONNOUSERSITE)")
        r.check(os.environ.get("PYTHONNOUSERSITE") == "1", "usersite.env",
                "PYTHONNOUSERSITE is not 1, so child Python processes would see ~/.local")
    else:
        r.check(sys.prefix == sys.base_prefix, "interpreter.no-venv",
                f"running inside a virtual environment ({sys.prefix}); this platform runs "
                f"{base_python} directly", fatal=True)
        r.check(under(sys.executable, base_python) or
                Path(sys.executable).resolve() == base_python.resolve(),
                "interpreter.executable", f"{sys.executable} is not {base_python}", fatal=True)
        packages = Path(site.getusersitepackages())
    r.facts["packages_dir"] = str(packages)

    # ------------------------------------------------------------------- sys.path
    # Package-managed system paths (/usr/lib: Debian, including LinuxCNC's own
    # $LINUXCNC_HOME/lib/python), the interpreter's own prefixes, the checkout
    # and the runtime's package directory. Nothing else.
    allowed = [Path(sys.base_prefix), Path(sys.prefix), Path("/usr/lib"), debian,
               args.root, packages, Path(__file__).parent]
    for entry in sys.path:
        if not entry:
            continue
        ok = not FOREIGN.search(entry) or under(entry, sys.prefix) or under(entry, args.root)
        ok = ok and any(under(entry, a) for a in allowed)
        r.check(ok, "syspath.foreign", f"unexpected sys.path entry {entry}")

    # ----------------------------------------------------------------------- lock
    try:
        pins = read_lock(lock_path)
    except (OSError, ValueError) as exc:
        r.check(False, "lock.parse", f"{lock_path}: {exc}", fatal=True)
        pins = {}
    if pins:
        want_count = rec.get("LOCK_COUNT")
        r.check(want_count is None or len(pins) == int(want_count), "lock.count",
                f"{lock_path.name} has {len(pins)} pins, the record says {want_count}")
    for name, version in sorted(pins.items()):
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            r.check(False, f"lock.missing.{name}", f"{name}=={version} is not installed")
            continue
        r.check(dist.version == version, f"lock.version.{name}",
                f"{name} {dist.version} installed, lock says {version}")
        r.check(under(dist.locate_file(""), packages), f"lock.origin.{name}",
                f"{name} resolves from {dist.locate_file('')}, not {packages}")
    if kind == "venv" and pins:
        for dist in metadata.distributions(path=[str(packages)]):
            key = norm(dist.metadata["Name"] or "")
            if key and key not in pins and key not in VENV_TOOLING:
                r.check(False, f"lock.extra.{key}",
                        f"{dist.metadata['Name']} {dist.version} is in the venv but not in the lock")
        check_closure(r, packages)
        local = Path(sys.base_prefix) / "local" / "lib"
        for d in sorted(local.glob("python%d.%d/dist-packages" % sys.version_info[:2])):
            stray = sorted(f"{x.metadata['Name']} {x.version}" for x in metadata.distributions(path=[str(d)]))
            r.check(not stray, "usrlocal.packages",
                    f"{d} holds {', '.join(stray)}; it sits between the venv and Debian on sys.path")

    # ------------------------------------------------------------ Debian bindings
    origin, err = module_origin("PyQt5.QtCore", do_import=True)
    r.check(err is None, "debian.PyQt5", f"PyQt5.QtCore does not import: {err}", fatal=True)
    if err is None:
        r.facts["PyQt5.QtCore"] = origin
        r.check(under(origin, debian), "debian.PyQt5.origin",
                f"PyQt5.QtCore resolves from {origin}, not Debian's {debian}", fatal=True)
        want_qt = rec.get("PYQT5_VERSION")
        if want_qt:
            from PyQt5.QtCore import PYQT_VERSION_STR
            r.check(PYQT_VERSION_STR == want_qt, "debian.PyQt5.version",
                    f"PyQt5 {PYQT_VERSION_STR}, this platform runs Debian's {want_qt}")

    live = args.mode == "display"
    for name in ("linuxcnc", "_hal"):
        origin, err = module_origin(name, do_import=live)
        r.facts[name] = origin or err
        if live:
            r.check(err is None, f"debian.{name}",
                    f"{name} does not import under LinuxCNC ({err}); the GUI would run on "
                    "simulated data", fatal=True)
        if origin:
            r.check(under(origin, debian), f"debian.{name}.origin",
                    f"{name} resolves from {origin}, not Debian's {debian}", fatal=live)
    if live:
        r.check((debian / "hal.py").is_file(), "debian.hal.py",
                f"{debian / 'hal.py'} is missing; hal/live_backend.py loads it by path", fatal=True)

    # -------------------------------------------------------------- CAM packages
    do_import = args.mode == "full"
    for name in CAM_MODULES:
        origin, err = module_origin(name, do_import=do_import)
        r.facts[name] = origin or err
        if r.check(err is None, f"cam.{name}", f"{name}: {err}"):
            r.check(under(origin, packages), f"cam.{name}.origin",
                    f"{name} resolves from {origin}, not {packages}")

    warnings = sum(1 for level, _, _ in r.findings if level == "WARN")
    if args.json:
        args.json.write_text(json.dumps({
            "ok": not r.failed, "checks": r.checks, "strict": strict,
            "findings": [{"level": lv, "id": i, "message": m} for lv, i, m in r.findings],
            "facts": r.facts}, indent=2, default=str) + "\n")
    if r.failed:
        print(f"{PREFIX} FAILED {platform} {args.mode} ({r.checks} checks, "
              f"{len(r.findings) - warnings} failed, {warnings} warnings)", flush=True)
        return 5
    print(f"{PREFIX} OK {platform} {args.mode} ({r.checks} checks, {warnings} warnings)", flush=True)
    if warnings:
        # Codex review, PR #71: a launch that succeeds with drift is not
        # qualification evidence until the drift is reviewed against the
        # approved baseline.
        print(f"{PREFIX} NOTE drift from the approved baseline: review the WARN lines before "
              f"using this run as qualification evidence", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
