#!/usr/bin/env python3
"""Required check: is this interpreter the platform's, and did every package come
from where the platform record says it must?

Run it with the interpreter under test, the way the lathe runs it:

    bookworm:  /usr/bin/python3 ci/verify/check_env.py ci/platforms/bookworm.json
    trixie:    PYTHONNOUSERSITE=1 ~/.venvs/industry-cam/bin/python -s \
                   ci/verify/check_env.py ci/platforms/trixie.json

Do not run it with the repository on sys.path (no `-m`, no PYTHONPATH): the repo
has its own `hal/` package, which would shadow Debian's `hal` binding and make the
provenance check prove nothing. Running a script puts only ci/verify/ on the path.

Fails (exit 1) on: wrong interpreter or prefix, a conda/Miniforge interpreter
anywhere on the path, user-site packages visible where they must not be (or
invisible where the lock lives in them), lock drift (missing, extra or different
versions), `pip check` problems, a required binding that does not import, a module
loaded from the wrong place, or an apt package at an unexpected version.

Stdlib only, Python 3.11+.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import site
import subprocess
import sys
from importlib import metadata
from pathlib import Path

DEBIAN_DIST = Path("/usr/lib/python3/dist-packages")
FOREIGN_PYTHON = re.compile(r"(conda|miniforge|mambaforge|micromamba|pyenv|anaconda)", re.I)


def norm(name: str) -> str:
    """PEP 503 normalisation, so `ocp_gordon` and `ocp-gordon` are one package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_pins(text: str, source: str = "lock") -> dict[str, str]:
    """`name==version` lines; comments and blanks ignored. Anything else is an error:
    a lock with a range, a URL or a duplicate is not a lock."""
    pins: dict[str, str] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.\-]*)==([^\s;=]+)", line)
        if not m:
            raise ValueError(f"{source}:{n}: not an exact pin: {raw.strip()!r}")
        key = norm(m.group(1))
        if key in pins:
            raise ValueError(f"{source}:{n}: duplicate pin {m.group(1)!r}")
        pins[key] = m.group(2)
    return pins


def diff_pins(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    problems = []
    for k in sorted(expected.keys() - actual.keys()):
        problems.append(f"missing: {k}=={expected[k]} is in the lock but not installed")
    for k in sorted(actual.keys() - expected.keys()):
        problems.append(f"extra: {k}=={actual[k]} is installed but not in the lock")
    for k in sorted(expected.keys() & actual.keys()):
        if expected[k] != actual[k]:
            problems.append(f"version: {k} lock {expected[k]} installed {actual[k]}")
    return problems


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append(("PASS" if ok else "FAIL", name, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{': ' + detail if detail else ''}", flush=True)
        return ok

    def info(self, name: str, detail: str) -> None:
        self.rows.append(("INFO", name, detail))
        print(f"[INFO] {name}: {detail}", flush=True)

    @property
    def failed(self) -> list[tuple[str, str, str]]:
        return [r for r in self.rows if r[0] == "FAIL"]

    def markdown(self, title: str) -> str:
        out = [f"### {title}", "", "| | check | detail |", "|---|---|---|"]
        for status, name, detail in self.rows:
            mark = {"PASS": "✅", "FAIL": "❌", "INFO": "ℹ️"}[status]
            out.append(f"| {mark} | {name} | {detail.replace('|', '/')[:400]} |")
        return "\n".join(out) + "\n"


def site_dir_for(platform: dict) -> Path:
    """Where the locked packages must live."""
    mode = platform["install_mode"]
    if mode == "venv":
        return Path(sys.prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages"
    if mode == "user":
        return Path(site.getusersitepackages())
    raise ValueError(f"unknown install_mode {mode!r}")


def check_interpreter(platform: dict, r: Report) -> None:
    want = tuple(int(x) for x in platform["python"].split("."))
    r.check("python version", sys.version_info[:2] == want,
            f"{sys.version.split()[0]} (platform wants {platform['python']})")
    exe = Path(sys.executable)
    r.info("interpreter", f"{exe} -> {exe.resolve()}; prefix {sys.prefix}; base {sys.base_prefix}")
    foreign = [p for p in [sys.executable, sys.prefix, sys.base_prefix, *sys.path] if p and FOREIGN_PYTHON.search(p)]
    r.check("no conda/Miniforge/pyenv interpreter or path", not foreign, ", ".join(foreign[:5]))
    r.check("base interpreter is Debian's /usr", sys.base_prefix == "/usr", sys.base_prefix)
    mode = platform["install_mode"]
    if mode == "venv":
        venv = Path(os.path.expanduser(platform["venv"]))
        r.check("running inside the platform venv", sys.prefix != sys.base_prefix and Path(sys.prefix) == venv,
                f"sys.prefix {sys.prefix}, expected {venv}")
        r.check("interpreter is the venv's", exe.parent == venv / "bin", str(exe))
        cfg = venv / "pyvenv.cfg"
        text = cfg.read_text() if cfg.exists() else ""
        r.check("venv includes system site-packages (Debian bindings)",
                re.search(r"^include-system-site-packages\s*=\s*true\s*$", text, re.M) is not None,
                str(cfg))
        home = re.search(r"^home\s*=\s*(.+)$", text, re.M)
        r.check("venv was created from /usr/bin", bool(home) and home.group(1).strip() == "/usr/bin",
                home.group(1).strip() if home else "no home= line")
    else:
        r.check("not inside a venv", sys.prefix == sys.base_prefix == "/usr", sys.prefix)
        r.check("interpreter is /usr/bin/python3",
                exe.resolve() == Path(f"/usr/bin/python{want[0]}.{want[1]}").resolve(), str(exe.resolve()))


def check_user_site(platform: dict, r: Report) -> None:
    user = site.getusersitepackages()
    on_path = user in sys.path
    if platform["install_mode"] == "venv":
        r.check("user site disabled", not site.ENABLE_USER_SITE and not on_path,
                f"ENABLE_USER_SITE={site.ENABLE_USER_SITE}, {user} on sys.path={on_path}")
        r.check("PYTHONNOUSERSITE=1 in the environment", os.environ.get("PYTHONNOUSERSITE") == "1",
                repr(os.environ.get("PYTHONNOUSERSITE")))
    else:
        r.check("user site enabled (the Bookworm lock lives there)", bool(site.ENABLE_USER_SITE) and on_path,
                f"ENABLE_USER_SITE={site.ENABLE_USER_SITE}, {user} on sys.path={on_path}")
    leaked = [v for v in ("PYTHONPATH", "PYTHONHOME") if os.environ.get(v)]
    r.check("no PYTHONPATH/PYTHONHOME override", not leaked, ", ".join(leaked))


def installed_pins(platform: dict) -> dict[str, str]:
    flag = "--local" if platform["install_mode"] == "venv" else "--user"
    cmd = [sys.executable, "-m", "pip", "freeze", flag]
    if platform["install_mode"] == "venv":
        cmd.insert(1, "-s")
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    return parse_pins(out, "pip freeze")


def check_lock(platform: dict, repo: Path, r: Report) -> dict[str, str]:
    lock_path = repo / platform["lockfile"]
    if not r.check("lockfile present", lock_path.is_file(), str(lock_path)):
        return {}
    try:
        expected = parse_pins(lock_path.read_text(), platform["lockfile"])
    except ValueError as e:
        r.check("lockfile is exact pins only", False, str(e))
        return {}
    r.check("lockfile pin count", len(expected) == platform["lock_pin_count"],
            f"{len(expected)} pins, platform record says {platform['lock_pin_count']}")
    try:
        actual = installed_pins(platform)
    except (subprocess.CalledProcessError, ValueError) as e:
        r.check("pip freeze", False, str(e))
        return expected
    problems = diff_pins(expected, actual)
    r.check("installed set equals the lock (no drift)", not problems, "; ".join(problems[:12]))
    pc = subprocess.run([sys.executable, "-s", "-m", "pip", "check"] if platform["install_mode"] == "venv"
                        else [sys.executable, "-m", "pip", "check"], capture_output=True, text=True)
    r.check("pip check", pc.returncode == 0, (pc.stdout + pc.stderr).strip().splitlines()[-1] if (pc.stdout + pc.stderr).strip() else "")
    where = site_dir_for(platform).resolve()
    wrong = []
    for name, version in expected.items():
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            wrong.append(f"{name} not importable as a distribution")
            continue
        loc = Path(dist.locate_file("")).resolve()
        if dist.version != version or not loc.is_relative_to(where):
            wrong.append(f"{name} {dist.version} at {loc}")
    r.check(f"every locked distribution resolves from {where}", not wrong, "; ".join(wrong[:8]))
    check_closure(platform, expected, r)
    return expected


def check_closure(platform: dict, expected: dict[str, str], r: Report) -> None:
    """Every runtime requirement of a locked distribution must itself be locked.
    `pip check` accepts a requirement met by a Debian package outside the venv
    (e.g. trixie's python3-packaging for matplotlib and pytest), so a lock can
    pass the freeze comparison while the runtime depends on an apt package nobody
    pinned. Markers are evaluated with pip's vendored `packaging`."""
    try:
        from pip._vendor.packaging.requirements import Requirement
    except ImportError as e:
        r.check("lock closure", False, f"cannot evaluate requirements: {e}")
        return
    outside: dict[str, set[str]] = {}
    for name in expected:
        try:
            reqs = metadata.distribution(name).requires or []
        except metadata.PackageNotFoundError:
            continue
        for spec in reqs:
            req = Requirement(spec)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            dep = norm(req.name)
            if dep not in expected:
                try:
                    loc = Path(metadata.distribution(dep).locate_file("")).resolve()
                except metadata.PackageNotFoundError:
                    loc = Path("NOT INSTALLED")
                outside.setdefault(f"{dep} ({loc})", set()).add(name)
    detail = "; ".join(f"{d} needed by {', '.join(sorted(n))}" for d, n in sorted(outside.items()))
    if platform.get("lock_closed", True):
        r.check("lock is closed (every requirement of a locked package is locked)", not outside, detail)
    else:
        r.info("lock closure (not required on this platform; met outside the lock)", detail or "closed")


def module_file(name: str) -> Path:
    mod = importlib.import_module(name)
    f = getattr(mod, "__file__", None)
    if not f:
        raise ImportError(f"{name} has no __file__ (namespace package?)")
    return Path(f).resolve()


def check_provenance(platform: dict, r: Report) -> None:
    where = site_dir_for(platform).resolve()
    for name in platform["debian_modules"]:
        try:
            f = module_file(name)
        except Exception as e:  # noqa: BLE001 - every failure is a FAIL row, never fatal
            r.check(f"binding `{name}` imports", False, f"{type(e).__name__}: {e}")
            continue
        r.check(f"`{name}` from Debian dist-packages", f.is_relative_to(DEBIAN_DIST), str(f))
    for name in platform["locked_modules"]:
        try:
            f = module_file(name)
        except Exception as e:  # noqa: BLE001
            r.check(f"`{name}` imports", False, f"{type(e).__name__}: {e}")
            continue
        r.check(f"`{name}` from the lock ({platform['install_mode']})", f.is_relative_to(where), str(f))
    try:
        from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
        r.check("PyQt5 version", PYQT_VERSION_STR == platform["pyqt5"],
                f"PyQt5 {PYQT_VERSION_STR} / Qt {QT_VERSION_STR}, platform wants {platform['pyqt5']}")
    except Exception as e:  # noqa: BLE001
        r.check("PyQt5 version", False, f"{type(e).__name__}: {e}")


def check_apt(platform: dict, r: Report) -> None:
    if not shutil.which("dpkg-query"):
        r.check("dpkg-query available", False, "not a Debian system")
        return
    for pkg, want in sorted(platform["apt_versions"].items()):
        got = subprocess.run(["dpkg-query", "-W", "-f=${Version}", pkg], capture_output=True, text=True).stdout
        r.check(f"apt {pkg}", got == want, f"{got or 'not installed'} (want {want})")
    rs274 = shutil.which("rs274")
    if r.check("rs274 on PATH", bool(rs274), str(rs274)):
        owner = subprocess.run(["dpkg-query", "-S", str(Path(rs274).resolve())], capture_output=True, text=True)
        r.check("rs274 belongs to linuxcnc-uspace", owner.stdout.startswith("linuxcnc-uspace:"),
                (owner.stdout or owner.stderr).strip())
    codename = ""
    osr = Path("/etc/os-release")
    if osr.exists():
        m = re.search(r"^VERSION_CODENAME=(.*)$", osr.read_text(), re.M)
        codename = m.group(1).strip('"') if m else ""
    r.check("Debian release", codename == platform["debian"], f"{codename or '?'} (want {platform['debian']})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("platform", help="ci/platforms/<name>.json")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--summary", help="append a markdown table here (e.g. $GITHUB_STEP_SUMMARY)")
    ap.add_argument("--json", help="write the rows as JSON here")
    a = ap.parse_args(argv)
    platform = json.loads(Path(a.platform).read_text())
    repo = Path(a.repo).resolve()
    if any(Path(p or ".").resolve() == repo for p in sys.path):
        print(f"FAIL: the repository {repo} is on sys.path, so its hal/ package could shadow Debian's. "
              "Run this as a script, not with -m or PYTHONPATH.", file=sys.stderr)
        return 2
    r = Report()
    check_interpreter(platform, r)
    check_user_site(platform, r)
    check_lock(platform, repo, r)
    check_provenance(platform, r)
    check_apt(platform, r)
    if a.summary:
        with open(a.summary, "a") as f:
            f.write(r.markdown(f"Environment: {platform['name']}"))
    if a.json:
        Path(a.json).write_text(json.dumps([dict(zip(("status", "check", "detail"), row)) for row in r.rows], indent=1))
    bad = r.failed
    print(f"\n{len(bad)} environment check(s) failed" if bad else "\nenvironment: every check passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
