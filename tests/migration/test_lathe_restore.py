"""Synthetic-fixture tests for the reviewed restore-apply tool (R6).

scripts/migration/lathe_restore.py writes a verified archive's reviewed
operator copy items onto a fresh target (a new home with the approved D2
checkout). Every machine, archive and target here is fabricated in a
temporary directory; nothing touches a real lathe.

The contract under test (Codex review on PR 72, comment 7857332318):
  * no writes without --apply; an apply recomputes everything itself;
  * only reviewed copy items are written; deploy, manual, evidence and system
    files, operator extras and aliases never are;
  * links, ambiguous targets and unexpected existing content refuse the whole
    apply before any write;
  * per-file atomic replacement with a durable journal; replaced files kept;
    interruption, safe resume, zero-change repeat and refusal after drift;
  * a completed copy is not a qualification: the same pins and reviewed
    dispositions decide that.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lathe_backup import _git, _w, capture, lb, make_machine, pack  # noqa: E402

SCRIPT = Path(lb.__file__).resolve().parent / "lathe_restore.py"


def _load():
    spec = importlib.util.spec_from_file_location("lathe_restore", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lathe_restore"] = mod
    spec.loader.exec_module(mod)
    return mod


lr = _load()

pytestmark = [
    pytest.mark.skipif(os.name != "posix", reason="Linux-only tooling (Debian controller)"),
    pytest.mark.skipif(shutil.which("git") is None, reason="git is required"),
]


class Stop(Exception):
    """Simulated power loss / kill in the middle of an apply."""


def snapshot(*roots: Path) -> dict[str, str]:
    out = {}
    for r in roots:
        for p in sorted(Path(r).rglob("*")):
            if p.is_symlink():
                out[str(p)] = "link:" + os.readlink(p)
            elif p.is_file():
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
            elif p.is_dir():
                out[str(p)] = "dir"
    return out


@pytest.fixture
def world(tmp_path):
    """Old machine -> verified tarball; new machine = fresh home with the
    approved D2 checkout and a reviewed (manually restored) /etc."""
    old = make_machine(tmp_path / "old")
    rc, dest = capture(tmp_path, old)
    assert rc == 0
    tar = pack(dest, tmp_path / f"{dest.name}.tar.gz")
    new_home = tmp_path / "new/home"
    cfg = new_home / "linuxcnc/configs/industry-cam"
    cfg.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", str(old["config"]), str(cfg))
    _w(cfg / "display_gui.sh", "#!/bin/bash\nexec ~/.venvs/industry-cam/bin/python -s -m gui\n", 0o755)
    _git(cfg, "add", "display_gui.sh")
    _git(cfg, "commit", "-q", "-m", "D2: venv launcher")
    sysroot = tmp_path / "new/root"
    shutil.copytree(old["system"], sysroot, symlinks=True)
    proc = tmp_path / "proc-new"
    proc.mkdir()
    d2 = subprocess.run(["git", "-C", str(cfg), "rev-parse", "HEAD"], check=True,
                        stdout=subprocess.PIPE).stdout.decode().strip()
    return {"old": old, "archive": tar, "dir": dest, "home": new_home, "config": cfg,
            "system": sysroot, "proc": proc, "d2": d2, "tmp": tmp_path,
            "journal": tmp_path / "journal"}


def run(w, *more, apply=False, json_out=None, capsys=None):
    args = [str(w["archive"]), "--config", str(w["config"]), "--home", str(w["home"]),
            "--system-root", str(w["system"]), "--deploy-commit", w["d2"],
            "--proc-root", str(w["proc"]), "--journal", str(w["journal"]), *more]
    if apply:
        args.append("--apply")
    if json_out:
        args += ["--json", str(json_out)]
    if capsys:
        capsys.readouterr()
    rc = lr.main(args)
    out = capsys.readouterr().out if capsys else ""
    return rc, out


def dispositions(w) -> Path:
    """The reviewed post-restore differences: the two live checkout files D2
    deliberately replaces (venv launcher; custom.hal held at D2)."""
    out = []
    for rel in ("display_gui.sh", "custom.hal"):
        t = w["config"] / rel
        out.append({"target": str(t), "target_sha256": hashlib.sha256(t.read_bytes()).hexdigest(),
                    "reason": "D2 owns it (test)", "by": "test"})
    f = w["tmp"] / "dispositions.json"
    f.write_text(json.dumps(out))
    return f


def archived(w, rel: str) -> bytes:
    return (w["dir"] / rel).read_bytes()


# --------------------------------------------------------------------- tests

def test_runs_isolated_from_the_script_directory(world):
    """Production runs `/usr/bin/python3 -I lathe_restore.py`; -I drops the
    script directory from sys.path, so the sibling import must still work."""
    py = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
    cp = subprocess.run([py, "-I", str(SCRIPT), "--help"], stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    assert cp.returncode == 0, cp.stderr.decode()
    assert b"--apply" in cp.stdout


def test_default_is_a_no_write_plan(world, capsys):
    before = snapshot(world["tmp"] / "new")
    out_json = world["tmp"] / "plan.json"
    rc, out = run(world, json_out=out_json, capsys=capsys)
    assert rc == 0 and "NO-WRITE PLAN" in out
    assert snapshot(world["tmp"] / "new") == before
    assert not world["journal"].exists()
    j = json.loads(out_json.read_text())
    assert j["exit_code"] == 0 and j["applied"] is None
    ops = {Path(o["target"]).name: o for o in j["apply_plan"]["ops"]}
    assert ops["tool.tbl"]["why"] == "replace-deploy-version"
    assert ops["industry-cam.var"]["why"] == "create"
    # Nothing D2, manual, evidence or system is ever an op.
    names = {o["item"] for o in j["apply_plan"]["ops"]}
    assert not any(n.startswith(("system.", "extra.", "corpus.")) for n in names)
    assert "config.display-launcher" not in names and "config.custom-hal" not in names


def test_apply_restores_copy_items_only_and_qualifies(world, capsys):
    deploy_before = {p: (world["config"] / p).read_bytes()
                     for p in ("display_gui.sh", "custom.hal", "industry-cam.ini", "industry-cam.hal")}
    sys_before = snapshot(world["system"])
    d2_tool = (world["config"] / "tool.tbl").read_bytes()
    out_json = world["tmp"] / "apply.json"
    rc, out = run(world, "--dispositions", str(dispositions(world)), apply=True,
                  json_out=out_json, capsys=capsys)
    assert rc == 0, out
    assert "QUALIFIED: restore matches" in out and "NOT QUALIFIED" not in out
    j = json.loads(out_json.read_text())
    assert j["exit_code"] == 0 and j["qualification"]["passed"] is True
    assert j["applied"]["changed"] == len(j["apply_plan"]["ops"]) > 5
    # Operator data is back, byte for byte.
    assert (world["config"] / "tool.tbl").read_bytes() == archived(world, "files/config/tool.tbl")
    assert (world["config"] / "industry-cam.var").read_bytes() == \
        archived(world, "files/config/industry-cam.var")
    assert (world["home"] / "linuxcnc/nc_files/part.ngc").read_text() == "G0 X1\nM2\n"
    assert (world["home"] / "7i96s_7i85sd.bin").read_bytes() == bytes(range(256)) * 64
    # D2 files and the system root are untouched.
    for p, data in deploy_before.items():
        assert (world["config"] / p).read_bytes() == data
    assert snapshot(world["system"]) == sys_before
    # The replaced D2 tool table is preserved, and the journal is complete.
    jr = json.loads((world["journal"] / "journal.json").read_text())
    assert jr["completed"] and all(o["status"] == "done" for o in jr["ops"])
    kept = [o for o in jr["ops"] if o["target"].endswith("tool.tbl")][0]["preserved"]
    assert Path(kept).read_bytes() == d2_tool
    assert not (world["journal"] / "staged").exists()
    # No temp files left beside targets.
    assert not [p for p in world["home"].rglob("*" + lr.TMP_SUFFIX)]


def test_completed_copy_is_not_a_qualification(world, capsys):
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_DIFF
    assert "APPLIED:" in out and "COPY COMPLETE, NOT QUALIFIED." in out
    assert "live file differs from D2, needs a disposition" in out


def test_repeat_apply_changes_nothing(world, capsys):
    disp = str(dispositions(world))
    assert run(world, "--dispositions", disp, apply=True)[0] == 0
    after = snapshot(world["home"])
    rc, out = run(world, "--dispositions", disp, apply=True, capsys=capsys)
    assert rc == 0 and "APPLIED: 0 file(s) written (this restore had already completed)." in out
    assert "resumed" not in out
    assert snapshot(world["home"]) == after


@pytest.mark.parametrize("stage", ["staged", "replaced"])
@pytest.mark.parametrize("at", [0, 3])
def test_interrupted_apply_resumes_safely(world, capsys, monkeypatch, stage, at):
    def crash(s, n):
        if (s, n) == (stage, at):
            raise Stop()
    monkeypatch.setattr(lr, "_crash_point", crash)
    with pytest.raises(Stop):
        run(world, apply=True)
    jr = json.loads((world["journal"] / "journal.json").read_text())
    assert jr["completed"] is None
    assert sum(o["status"] == "done" for o in jr["ops"]) == at
    monkeypatch.setattr(lr, "_crash_point", lambda s, n: None)
    rc, out = run(world, "--dispositions", str(dispositions(world)), apply=True, capsys=capsys)
    assert rc == 0, out
    assert "resumed from the journal" in out and "QUALIFIED: restore matches" in out
    assert not [p for p in world["home"].rglob("*" + lr.TMP_SUFFIX)]
    assert (world["config"] / "tool.tbl").read_bytes() == archived(world, "files/config/tool.tbl")


def test_resume_refuses_after_drift(world, capsys, monkeypatch):
    def crash(s, n):
        if (s, n) == ("replaced", 2):
            raise Stop()
    monkeypatch.setattr(lr, "_crash_point", crash)
    with pytest.raises(Stop):
        run(world, apply=True)
    monkeypatch.setattr(lr, "_crash_point", lambda s, n: None)
    jr = json.loads((world["journal"] / "journal.json").read_text())
    pending = next(o for o in jr["ops"] if o["status"] == "planned" and o["before_sha256"] is None)
    _w(Path(pending["target"]), "someone wrote this meanwhile\n")
    before = snapshot(world["home"])
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_DIFF and "REFUSED: " in out and "unexpected existing content" in out
    assert snapshot(world["home"]) == before


def test_change_just_before_replacement_stops(world, capsys, monkeypatch):
    target = {}

    def race(s, n):
        if s == "staged" and n == 1:
            jr = json.loads((world["journal"] / "journal.json").read_text())
            t = Path(jr["ops"][1]["target"])
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text("raced in\n")
            target["t"] = t
    monkeypatch.setattr(lr, "_crash_point", race)
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "APPLY STOPPED" in out and "changed just before replacement" in out
    assert target["t"].read_text() == "raced in\n"
    assert not [p for p in world["home"].rglob("*" + lr.TMP_SUFFIX)]


def test_running_controller_blocks(world, capsys):
    _w(world["proc"] / "4242/comm", "milltask\n")
    before = snapshot(world["tmp"] / "new")
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "BLOCKED: LinuxCNC is running (milltask)" in out
    assert snapshot(world["tmp"] / "new") == before


def test_wrong_deploy_commit_blocks(world, capsys):
    head1 = subprocess.run(["git", "-C", str(world["config"]), "rev-parse", "HEAD~1"], check=True,
                           stdout=subprocess.PIPE).stdout.decode().strip()
    before = snapshot(world["tmp"] / "new")
    w = dict(world, d2=head1)
    rc, out = run(w, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "BLOCKED: deploy commit not verified" in out
    assert snapshot(world["tmp"] / "new") == before


def test_other_uid_blocks(world, capsys, monkeypatch):
    monkeypatch.setattr(lr.os, "geteuid", lambda: os.lstat(world["home"]).st_uid + 1)
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "run as the owner of" in out


def test_unexpected_existing_content_refuses_whole_apply(world, capsys):
    _w(world["home"] / ".axisrc", "# a new install's own axisrc\n")
    before = snapshot(world["tmp"] / "new")
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_DIFF and "unexpected existing content" in out
    assert snapshot(world["tmp"] / "new") == before          # nothing at all written


def test_reviewed_existing_content_is_replaced_and_kept(world, capsys):
    t = world["home"] / ".axisrc"
    _w(t, "# a new install's own axisrc\n")
    exp = world["tmp"] / "expected.json"
    exp.write_text(json.dumps([{"target": str(t),
                                "target_sha256": hashlib.sha256(t.read_bytes()).hexdigest(),
                                "reason": "fresh install default", "by": "test"}]))
    rc, out = run(world, "--expected-existing", str(exp), "--dispositions",
                  str(dispositions(world)), apply=True, capsys=capsys)
    assert rc == 0, out
    assert t.read_text() == "# axisrc\n"
    jr = json.loads((world["journal"] / "journal.json").read_text())
    kept = next(o for o in jr["ops"] if o["target"] == str(t))["preserved"]
    assert Path(kept).read_text() == "# a new install's own axisrc\n"


def test_stale_expected_existing_refuses(world, capsys):
    exp = world["tmp"] / "expected.json"
    exp.write_text(json.dumps([{"target": str(world["home"] / ".axisrc"),
                                "target_sha256": "0" * 64, "reason": "r", "by": "b"}]))
    rc, out = run(world, "--expected-existing", str(exp), apply=True, capsys=capsys)
    assert rc == lb.EXIT_DIFF and "matches nothing to replace" in out


def test_linked_destination_refuses_whole_apply(world, capsys):
    elsewhere = world["tmp"] / "other-disk"
    elsewhere.mkdir()
    (world["home"] / "linuxcnc/nc_files").symlink_to(elsewhere)
    before = snapshot(world["tmp"] / "new", elsewhere)
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_DIFF and "conflict-symlink-parent" in out
    assert snapshot(world["tmp"] / "new", elsewhere) == before


def test_operator_extra_is_never_written(tmp_path, capsys):
    old = make_machine(tmp_path / "old")
    _w(old["home"] / "jobs/j1.ngc", "G0 X0\n")
    rc, dest = capture(tmp_path, old, "--extra", str(old["home"] / "jobs"))
    assert rc == 0
    tar = pack(dest, tmp_path / f"{dest.name}.tar.gz")
    home = tmp_path / "new/home"
    cfg = home / "linuxcnc/configs/industry-cam"
    cfg.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", str(old["config"]), str(cfg))
    (tmp_path / "proc").mkdir(exist_ok=True)
    d2 = subprocess.run(["git", "-C", str(cfg), "rev-parse", "HEAD"], check=True,
                        stdout=subprocess.PIPE).stdout.decode().strip()
    w = {"archive": tar, "config": cfg, "home": home, "system": old["system"],
         "proc": tmp_path / "proc", "d2": d2, "journal": tmp_path / "journal"}
    rc, out = run(w, apply=True, capsys=capsys)
    assert not (home / "jobs").exists()
    assert "not-applied" in out and "jobs/j1.ngc" in out
    assert rc == lb.EXIT_DIFF and "COPY COMPLETE, NOT QUALIFIED." in out


def test_directory_archive_and_short_sha_are_usage_errors(world):
    w = dict(world, archive=world["dir"])
    assert run(w)[0] == lb.EXIT_USAGE
    assert run(dict(world, d2=world["d2"][:12]))[0] == lb.EXIT_USAGE


def test_missing_sidecar_blocks(world, capsys):
    Path(str(world["archive"]) + ".sha256").unlink()
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "BLOCKED: archive failed verification" in out


def test_journal_from_another_restore_is_refused(world, capsys, monkeypatch):
    def crash(s, n):
        if (s, n) == ("replaced", 1):
            raise Stop()
    monkeypatch.setattr(lr, "_crash_point", crash)
    with pytest.raises(Stop):
        run(world, apply=True)
    monkeypatch.setattr(lr, "_crash_point", lambda s, n: None)
    jp = world["journal"] / "journal.json"
    jr = json.loads(jp.read_text())
    jr["deploy_commit"] = "f" * 40
    jp.write_text(json.dumps(jr))
    rc, out = run(world, apply=True, capsys=capsys)
    assert rc == lb.EXIT_FAIL and "belongs to another restore" in out
