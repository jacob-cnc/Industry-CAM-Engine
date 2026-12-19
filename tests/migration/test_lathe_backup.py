"""Synthetic-fixture tests for the pre-migration state archive.

scripts/migration/lathe_backup.py (inventory capture, verifier, dry-run restore
plan) and capture-lathe-state.sh. Every machine, home directory, git checkout
and network profile here is fabricated in a temporary directory; no real lathe
data is read or written. Nothing here needs LinuxCNC, the venv or Qt.

The contract under test, from docs/migration/:
  * an incomplete capture keeps its evidence, is marked unmistakably, returns a
    failing status, and can never pass the verifier;
  * the verifier checks every byte and checks the archive against ITS OWN
    reviewed inventory, not the archive's claims;
  * the restore plan never writes to its target.
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MIG = REPO / "scripts" / "migration"
SCRIPT = MIG / "lathe_backup.py"
CAPTURE_SH = MIG / "capture-lathe-state.sh"
OPERATOR_HOME = "/home/jacob"


def _load():
    spec = importlib.util.spec_from_file_location("lathe_backup", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lathe_backup"] = mod
    spec.loader.exec_module(mod)
    return mod


lb = _load()

# The capture, verifier and restore plan target the Debian controller only.
# Paths are POSIX by design; a Windows run proves nothing about a Linux restore.
pytestmark = [
    pytest.mark.skipif(os.name != "posix", reason="Linux-only tooling (Debian controller)"),
    pytest.mark.skipif(shutil.which("git") is None, reason="git is required"),
]

CORPUS = [
    "/home/jacob/Desktop/CNC Program Files/Corner Break Test.json",
    "/home/jacob/Desktop/CNC Program Files/Regenerated/GUI Conv Test (T4).json",
]

REPO_TOOL_TBL = (
    "T1 P1 X+0.000500 Z+0.000000 D0.031400 I95.0 J175.0 Q3 ;boring\n"
    "T4 P4 X+0.000000 Z+0.000000 D0.032000 I95.0 J175.0 Q2 ;CNMG\n"
)
LIVE_TOOL_TBL = (
    "T1 P1 X+0.000500 Z+0.000000 D0.031400 I95.0 J175.0 Q3 ;boring\n"
    "T4 P4 X+0.000000 Z+0.000000 D0.064000 I95.0 J175.0 Q2 ;VNMG\n"
    "T5 P5 X+0.000000 Z+0.000000 D0.000000 I0.0 J0.0 Q3 ;groove\n"
)


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, stdout=subprocess.DEVNULL,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e",
                            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e",
                            GIT_CONFIG_NOSYSTEM="1"))


def _w(p: Path, data, mode=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    p.write_bytes(data)
    if mode is not None:
        p.chmod(mode)


def make_machine(base: Path) -> dict:
    """A fabricated controller: home, live checkout (git, dirty) and /etc."""
    home, cfg, sysroot = base / "home", base / "home/linuxcnc/configs/industry-cam", base / "root"
    _w(home / "7i96s_7i85sd.bin", bytes(range(256)) * 64)
    _w(home / ".latency", "74097\n")
    _w(home / ".axisrc", "# axisrc\n")
    for p in CORPUS:
        _w(lb.rebase(p, OPERATOR_HOME, home), json.dumps({"program": p}))
    _w(home / "Desktop/CNC Program Files/other.json", "{}")
    _w(home / "linuxcnc/nc_files/part.ngc", "G0 X1\nM2\n")
    _w(home / ".convlathe/jobs/job1.json", "{}")
    # Default-prefix bundle install, shaped like the installer's doctor JSON.
    cl = home / ".local/share/convlathe"
    _w(cl / "venv/pyvenv.cfg", "home = /usr/bin\n")
    _w(cl / "venv/lib/python3.11/site-packages/convlathe/__init__.py", "")
    _w(cl / "install-record.json", json.dumps({"inventory": {
        "package_dir": str(cl / "venv/lib/python3.11/site-packages/convlathe"),
        "python_executable": str(cl / "venv/bin/python"),
        "data_dir": str(home / ".convlathe")}}))
    _w(home / ".config/IndustryCAM/run.conf", "[General]\nsingle_block=false\n")

    _w(cfg / ".gitignore", "*.var\n*.var.bak\n.tool_tab_settings.json\n")
    _w(cfg / "tool.tbl", REPO_TOOL_TBL)
    _w(cfg / "industry-cam.ini", "[RS274NGC]\nPARAMETER_FILE = industry-cam.var\n")
    _w(cfg / "industry-cam.hal", "loadrt hostmot2\n")
    _w(cfg / "custom.hal", "# custom\n")
    _w(cfg / "set-cpu-performance.sh", "#!/bin/bash\n", 0o755)
    _w(cfg / "cpu-performance.service", "[Service]\n")
    _w(cfg / "display_gui.sh", "#!/bin/bash\n", 0o755)
    _w(cfg / "scripts/regression/corpus.txt",
       "\n".join(CORPUS + ["scripts/regression/corpus/in-repo.json"]) + "\n")
    _w(cfg / "session-notes/2026-12-01.md", "note\n")
    _git(cfg, "init", "-q", "-b", "claude/red-button-via-gui")
    _git(cfg, "add", "-A")
    _git(cfg, "commit", "-q", "-m", "base")
    # The live state that exists in no branch:
    _w(cfg / "tool.tbl", LIVE_TOOL_TBL)                       # unstaged
    _w(cfg / "custom.hal", "# custom\nnet extra a b\n")
    _git(cfg, "add", "custom.hal")                             # staged
    _w(cfg / "commissioning_state.json", '{"steps": {}}')      # untracked
    _w(cfg / "industry-cam.var", "5220\t1.000000\n5221\t-0.250000\n")  # ignored
    _w(cfg / ".tool_tab_settings.json", "{}")                 # ignored

    _w(sysroot / "etc/systemd/system/cpu-performance.service", "[Service]\nExecStart=/usr/local/bin/x\n")
    _w(sysroot / "etc/default/grub", 'GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3"\n')
    _w(sysroot / "etc/fstab", "UUID=x / ext4 defaults 0 1\n")
    _w(sysroot / "etc/hostname", "lathe\n")
    _w(sysroot / "etc/hosts", "127.0.0.1 localhost\n")
    return {"home": home, "config": cfg, "system": sysroot}


def fake_network(dest: Path):
    """What capture_network() in the shell script leaves on success."""
    net = dest / "network"
    _w(net / "keyfiles/MESA.nmconnection", "[connection]\nuuid=1\n")
    _w(net / "keyfiles/Shop.nmconnection", "[connection]\nuuid=2\n")
    _w(net / "profile-map.tsv", "1\tmanual\tx\n2\tauto\ty\n")
    _w(net / "ports/enp1s0.txt", "link/ether aa\n")
    _w(net / "ports/enp2s0.txt", "link/ether bb\n")
    sums = "".join(f"{hashlib.sha256((net / 'keyfiles' / n).read_bytes()).hexdigest()}  keyfiles/{n}\n"
                   for n in ("MESA.nmconnection", "Shop.nmconnection"))
    _w(net / "SHA256SUMS", sums)


def capture(tmp: Path, m: dict, *extra, network=True, proc_root=None,
            name="lathe-state-2026-12-18-000000") -> tuple[int, Path]:
    dest = tmp / "work" / name
    dest.mkdir(parents=True)
    if network:
        fake_network(dest)
    empty_proc = tmp / "proc"
    empty_proc.mkdir(exist_ok=True)
    rc = lb.main(["capture", "--dest", str(dest), "--config", str(m["config"]),
                  "--home", str(m["home"]), "--system-root", str(m["system"]),
                  "--proc-root", str(proc_root or empty_proc), *extra])
    return rc, dest


def pack(dest: Path, out: Path, sidecar=True) -> Path:
    with tarfile.open(out, "w:gz") as tf:
        tf.add(dest, arcname=dest.name)
    if sidecar:
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        Path(str(out) + ".sha256").write_text(f"{digest}  {out.name}\n")
    return out


def verify(path: Path, *extra) -> int:
    return lb.main(["verify", str(path), *extra])


@pytest.fixture
def machine(tmp_path):
    return make_machine(tmp_path)


@pytest.fixture
def good(tmp_path, machine):
    rc, dest = capture(tmp_path, machine)
    assert rc == 0
    return dest


def manifest(dest: Path) -> dict:
    return json.loads((dest / "manifest.json").read_text())


def items(dest: Path) -> dict:
    return {i["id"]: i for i in manifest(dest)["items"]}


def failures(path: Path, **kw) -> list[str]:
    inv, sha = lb.load_inventory(lb.DEFAULT_INVENTORY)
    return lb.verify(path, inv, sha, **kw).failures


def resum(dest: Path):
    """Rewrite manifest digests and SHA256SUMS after tampering, so a test can
    show that consistent-looking checksums alone do not make an archive pass."""
    m = manifest(dest)
    for f in m["files"]:
        p = dest / f["path"]
        f["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
        f["size"] = p.stat().st_size
    mb = (json.dumps(m, indent=2) + "\n").encode()
    (dest / "manifest.json").write_bytes(mb)
    lines = [f"{f['sha256']}  {f['path']}\n" for f in m["files"]]
    lines.append(f"{hashlib.sha256(mb).hexdigest()}  manifest.json\n")
    (dest / "SHA256SUMS").write_text("".join(lines))


# ------------------------------------------------------------------ inventory

class TestInventory:
    def test_reviewed_inventory_loads(self):
        inv, sha = lb.load_inventory(lb.DEFAULT_INVENTORY)
        assert len(sha) == 64 and inv["operator_home"] == OPERATOR_HOME

    @pytest.mark.parametrize("iid", ["config.var", "config.tool-table", "config.ini", "config.hal",
                                     "config.custom-hal", "home.firmware", "config.cpu-script",
                                     "system.cpu-unit-installed", "config.corpus"])
    def test_critical_state_is_mandatory(self, iid):
        inv, _ = lb.load_inventory(lb.DEFAULT_INVENTORY)
        item = {i["id"]: i for i in inv["items"]}[iid]
        assert item["class"] == "mandatory"

    def test_live_tables_restore_by_copy_not_from_repo(self):
        inv, _ = lb.load_inventory(lb.DEFAULT_INVENTORY)
        by = {i["id"]: i for i in inv["items"]}
        assert by["config.tool-table"]["restore"] == "copy" and by["config.tool-table"]["critical"]
        assert by["config.var"]["restore"] == "copy" and by["config.var"]["critical"]

    @pytest.mark.parametrize("bad", [{"path": "../etc/passwd"}, {"path": "/etc/passwd"},
                                     {"class": "nice-to-have"}, {"kind": "socket"},
                                     {"exclude": ["../x"]},
                                     {"root": "tmp"}, {"restore": "overwrite"}])
    def test_invalid_inventory_rejected(self, tmp_path, bad):
        inv = json.loads(lb.DEFAULT_INVENTORY.read_text())
        inv["items"][0].update(bad)
        p = tmp_path / "inv.json"
        p.write_text(json.dumps(inv))
        with pytest.raises(lb.UsageError):
            lb.load_inventory(p)

    def test_corpus_paths_take_only_absolute_lines(self):
        text = "# c\n/home/jacob/a.json\nscripts/x.json\n\n  /home/jacob/b c.json \n"
        assert lb.corpus_paths(text) == ["/home/jacob/a.json", "/home/jacob/b c.json"]

    def test_real_corpus_has_nine_desktop_inputs(self):
        paths = lb.corpus_paths((REPO / "scripts/regression/corpus.txt").read_text())
        assert len(paths) == 9 and all(p.startswith(OPERATOR_HOME + "/Desktop/") for p in paths)


# -------------------------------------------------------------------- capture

class TestCapture:
    def test_complete_capture_verifies(self, tmp_path, good):
        m = manifest(good)
        assert m["complete"] is True and m["incomplete_reasons"] == []
        assert not (good / "INCOMPLETE.txt").exists()
        assert failures(good) == []
        tar = pack(good, tmp_path / f"{good.name}.tar.gz")
        assert verify(tar, "--require-sidecar") == 0

    def test_every_file_has_a_checksum(self, good):
        m = manifest(good)
        on_disk = {p.relative_to(good).as_posix() for p in good.rglob("*") if p.is_file()}
        assert on_disk - {"manifest.json", "SHA256SUMS"} == {f["path"] for f in m["files"]}
        for f in m["files"]:
            assert hashlib.sha256((good / f["path"]).read_bytes()).hexdigest() == f["sha256"]

    def test_live_tool_table_captured_not_repo(self, good):
        it = items(good)["config.tool-table"]
        assert it["status"] == "ok"
        assert (good / "files/config/tool.tbl").read_text() == LIVE_TOOL_TBL

    def test_git_state_in_no_branch_is_captured(self, good):
        g = good / "git"
        head = json.loads((g / "head.json").read_text())
        assert head["branch"] == "claude/red-button-via-gui" and len(head["head"]) == 40
        assert "net extra a b" in (g / "staged.diff").read_text()
        assert "VNMG" in (g / "unstaged.diff").read_text()
        assert (g / "untracked/commissioning_state.json").exists()
        assert (g / "ignored/industry-cam.var").exists()
        assert (g / "ignored/.tool_tab_settings.json").exists()
        assert "industry-cam.var" in (g / "ignored.txt").read_text()
        assert (g / "all-refs.bundle").stat().st_size > 0

    def test_corpus_inputs_are_items(self, good):
        it = items(good)
        assert [it[f"corpus.{n:02d}"]["path"] for n in range(2)] == CORPUS
        assert all(it[f"corpus.{n:02d}"]["status"] == "ok" for n in range(2))

    def test_absent_conditional_is_recorded_not_fatal(self, tmp_path, machine):
        shutil.rmtree(machine["home"] / ".convlathe")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0 and items(dest)["home.convlathe"]["status"] == "absent"
        assert failures(dest) == []

    @pytest.mark.parametrize("rel,iid", [
        ("config/tool.tbl", "config.tool-table"),
        ("config/industry-cam.var", "config.var"),
        ("home/7i96s_7i85sd.bin", "home.firmware"),
        ("root/etc/systemd/system/cpu-performance.service", "system.cpu-unit-installed"),
    ])
    def test_missing_mandatory_is_incomplete(self, tmp_path, machine, rel, iid):
        target = {"config": machine["config"], "home": machine["home"], "root": machine["system"]}
        head, _, rest = rel.partition("/")
        (target[head] / rest).unlink()
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)[iid]["status"] == "absent"
        assert "INCOMPLETE" in (dest / "INCOMPLETE.txt").read_text()
        # Everything else is still kept as evidence.
        assert (dest / "files/config/industry-cam.ini").exists()
        fails = failures(dest)
        assert any(iid in f for f in fails) and any("INCOMPLETE" in f for f in fails)

    def test_missing_corpus_input_is_incomplete(self, tmp_path, machine):
        lb.rebase(CORPUS[1], OPERATOR_HOME, machine["home"]).unlink()
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["corpus.01"]["status"] == "absent"

    def _deny(self, monkeypatch, victim: Path):
        real = lb._open_source

        def opener(path):
            if Path(path) == victim:
                raise PermissionError(13, "Permission denied")
            return real(path)
        monkeypatch.setattr(lb, "_open_source", opener)

    def test_unreadable_mandatory_is_incomplete(self, tmp_path, machine, monkeypatch):
        self._deny(monkeypatch, machine["home"] / "7i96s_7i85sd.bin")
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["home.firmware"]["status"] == "unreadable"
        assert not (dest / "files/home/7i96s_7i85sd.bin").exists()

    def test_unreadable_file_in_conditional_tree_is_incomplete(self, tmp_path, machine, monkeypatch):
        self._deny(monkeypatch, machine["home"] / "linuxcnc/nc_files/part.ngc")
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["home.nc-files"]["status"] == "partial"

    def test_unreadable_optional_is_a_warning(self, tmp_path, machine, monkeypatch):
        _w(machine["home"] / "autosave.halscope", "scope")
        self._deny(monkeypatch, machine["home"] / "autosave.halscope")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        assert any("home.halscope" in w for w in manifest(dest)["warnings"])

    def test_file_changing_during_copy_is_incomplete(self, tmp_path, machine, monkeypatch):
        victim = machine["config"] / "industry-cam.var"
        real = lb._open_source
        calls = {"n": 0}

        def opener(path):
            if Path(path) == victim:
                calls["n"] += 1
                if calls["n"] == 2:
                    return io.BytesIO(b"5220\t9.0\n")
            return real(path)
        monkeypatch.setattr(lb, "_open_source", opener)
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE and items(dest)["config.var"]["status"] == "changed"

    def test_tree_over_limit_is_listed_not_copied(self, tmp_path, machine, monkeypatch):
        inv = json.loads(lb.DEFAULT_INVENTORY.read_text())
        for i in inv["items"]:
            if i["id"] == "home.nc-files":
                i["max_bytes"] = 4
        p = tmp_path / "inv.json"
        p.write_text(json.dumps(inv))
        rc, dest = capture(tmp_path, machine, "--inventory", str(p))
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["home.nc-files"]["status"] == "too-large"
        assert (dest / "evidence/too-large/home.nc-files.tsv").exists()
        assert not (dest / "files/home/linuxcnc/nc_files/part.ngc").exists()

    def test_symlink_in_tree_is_recorded_not_followed(self, tmp_path, machine):
        os.symlink("/etc/shadow", machine["home"] / "linuxcnc/nc_files/escape")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        it = items(dest)["home.nc-files"]
        assert it["symlinks"] == [{"path": str(machine["home"] / "linuxcnc/nc_files/escape"),
                                   "target": "/etc/shadow"}]
        assert not (dest / "files/home/linuxcnc/nc_files/escape").exists()

    def test_whole_desktop_is_covered(self, tmp_path, machine):
        _w(machine["home"] / "Desktop/new_part.ngc", "G0 X0\n")
        _w(machine["home"] / "Desktop/Fixtures/jaw.json", "{}")
        _w(machine["home"] / "Desktop/BACKUP linuxcnc/old.ini", "x")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        assert (dest / "files/home/Desktop/new_part.ngc").exists()
        assert (dest / "files/home/Desktop/Fixtures/jaw.json").exists()
        it = items(dest)
        assert it["home.desktop-other"]["files"] == 2          # named folders excluded
        assert it["home.desktop-backup"]["files"] == 1
        assert it["home.desktop-programs"]["files"] == 3

    def test_gui_logs_are_kept(self, tmp_path, machine):
        for n in ("gmoccapy.log", "qtvcp.log", "gladevcp.log", ".machine_log_history"):
            _w(machine["home"] / n, "log\n")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        for n in ("gmoccapy.log", "qtvcp.log", "gladevcp.log", ".machine_log_history"):
            assert (dest / "files/home" / n).exists()

    @pytest.mark.skipif(sys.platform != "linux", reason="needs a byte-name filesystem")
    def test_non_utf8_name_is_named_and_incomplete(self, tmp_path, machine):
        d = os.fsencode(machine["home"] / "linuxcnc/nc_files")
        with open(os.path.join(d, b"caf\xe9.ngc"), "wb") as fh:
            fh.write(b"G0\n")
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        it = items(dest)["home.nc-files"]
        assert it["status"] == "partial" and any("UTF-8" in d for d in it["detail"])
        json.loads((dest / "manifest.json").read_text())       # still a valid manifest

    def test_untracked_nested_repo_captured_whole(self, tmp_path, machine):
        sub = machine["config"] / "helper"
        _w(sub / "tool.py", "print(1)\n")
        _git(sub, "init", "-q")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0, manifest(dest)["incomplete_reasons"]
        assert (dest / "git/untracked/helper/tool.py").exists()
        assert (dest / "git/untracked/helper/.git/HEAD").exists()
        assert any("helper/" in w for w in manifest(dest)["warnings"])

    def test_ignored_symlink_is_recorded_not_fatal(self, tmp_path, machine):
        (machine["config"] / ".gitignore").write_text("*.var\n*.var.bak\n.tool_tab_settings.json\n*.desktop\n")
        os.symlink(machine["home"] / ".latency", machine["config"] / "industry-cam.desktop")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0, manifest(dest)["incomplete_reasons"]
        assert any("industry-cam.desktop" in w for w in manifest(dest)["warnings"])

    def test_not_a_git_checkout_is_incomplete(self, tmp_path, machine):
        shutil.rmtree(machine["config"] / ".git")
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE and items(dest)["git.state"]["status"] == "error"

    def test_linuxcnc_running_is_incomplete(self, tmp_path, machine):
        proc = tmp_path / "fakeproc"
        _w(proc / "4242/comm", "milltask\n")
        _w(proc / "1/comm", "systemd\n")
        rc, dest = capture(tmp_path, machine, proc_root=proc)
        assert rc == lb.EXIT_INCOMPLETE
        assert manifest(dest)["linuxcnc_running"] == ["milltask"]

    def test_caller_reported_network_failure_is_incomplete(self, tmp_path, machine):
        rc, dest = capture(tmp_path, machine, "--failed", "network", network=False)
        assert rc == lb.EXIT_INCOMPLETE
        fails = failures(dest)
        assert any("network capture FAILED" in f for f in fails)
        assert any("profile-map.tsv" in f for f in fails)

    def test_failure_marker_file_is_incomplete(self, tmp_path, machine):
        dest = tmp_path / "work" / "lathe-state-x"
        dest.mkdir(parents=True)
        fake_network(dest)
        _w(dest / "evidence/NETWORK-CAPTURE-FAILED.txt", "failed")
        (tmp_path / "proc").mkdir()
        rc = lb.main(["capture", "--dest", str(dest), "--config", str(machine["config"]),
                      "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                      "--proc-root", str(tmp_path / "proc")])
        assert rc == lb.EXIT_INCOMPLETE

    def test_refuses_to_overwrite_a_manifest(self, tmp_path, machine, good):
        assert lb.main(["capture", "--dest", str(good), "--config", str(machine["config"]),
                        "--home", str(machine["home"])]) == lb.EXIT_USAGE

    def test_sources_unchanged(self, tmp_path, machine):
        def snap():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*")
                    if p.is_file() and ".git" not in p.parts}
        before = snap()
        capture(tmp_path, machine)
        after = {p: v for p, v in snap().items() if p in before}
        assert after == before


# ------------------------------------------- size caps, extras, Conversational-Lathe

def _inv_with(tmp_path: Path, **caps) -> Path:
    inv = json.loads(lb.DEFAULT_INVENTORY.read_text())
    for i in inv["items"]:
        if i["id"] in caps:
            i["max_bytes"] = caps[i["id"]]
    p = tmp_path / "inv-caps.json"
    p.write_text(json.dumps(inv))
    return p


class TestSizeCaps:
    def _size(self, machine):
        return sum(p.stat().st_size for p in (machine["home"] / "linuxcnc/nc_files").rglob("*")
                   if p.is_file())

    def test_exactly_at_the_cap_is_captured(self, tmp_path, machine):
        inv = _inv_with(tmp_path, **{"home.nc-files": self._size(machine)})
        rc, dest = capture(tmp_path, machine, "--inventory", str(inv))
        assert rc == 0 and items(dest)["home.nc-files"]["status"] == "ok"
        assert failures(dest) != []            # different inventory than the reviewed one...
        assert lb.main(["verify", str(dest), "--inventory", str(inv)]) == 0   # ...but its own passes

    def test_one_byte_over_is_incomplete_and_listing_does_not_clear_it(self, tmp_path, machine):
        inv = _inv_with(tmp_path, **{"home.nc-files": self._size(machine) - 1})
        rc, dest = capture(tmp_path, machine, "--inventory", str(inv))
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["home.nc-files"]["status"] == "too-large"
        assert (dest / "evidence/too-large/home.nc-files.tsv").exists()
        assert lb.main(["verify", str(dest), "--inventory", str(inv)]) == 1


def custom_install(m: dict, base: Path, record="valid", remove_default=True) -> dict:
    """An editable install under a nondefault CONVLATHE_PREFIX, laid out as the
    installer does: PREFIX/share/convlathe/{install-record.json,venv}, the
    record shaped like `convlathe doctor --json` (nested under "inventory"),
    package_dir a SUBDIRECTORY of the source checkout. No default-install files."""
    home = m["home"]
    if remove_default:
        shutil.rmtree(home / ".local/share/convlathe")
        shutil.rmtree(home / ".convlathe")
    prefix = base / "opt/cl"
    share = prefix / "share/convlathe"
    src = home / "src/Conversational-Lathe"
    paths = {"prefix": prefix, "record": share / "install-record.json", "venv": share / "venv",
             "src": src, "pkg": src / "convlathe", "data": base / "cl-data",
             "jobs": home / "Jobs"}
    _w(paths["venv"] / "pyvenv.cfg", "home = /usr/bin\n")
    _w(paths["venv"] / "bin/python", "#!/bin/sh\n", 0o755)
    _w(prefix / "bin/convlathe", "#!/bin/sh\n", 0o755)
    _w(paths["pkg"] / "__init__.py", "")
    _git(src, "init", "-q")
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "cl")
    _w(src / "tools/local_only.py", "# outside the package, in no branch\n")
    _w(paths["data"] / "recovery/state.json", "{}")
    _w(paths["jobs"] / "bushing.json", "{}")
    if record == "valid":
        _w(paths["record"], json.dumps({"ok": True, "inventory": {
            "package_dir": str(paths["pkg"]),
            "python_executable": str(paths["venv"] / "bin/python"),
            "data_dir": str(paths["data"])}}))
    elif record is not None:
        _w(paths["record"], record)
    return paths


class TestConvLathe:
    def test_default_install_with_its_venv_is_complete(self, tmp_path, machine):
        rc, dest = capture(tmp_path, machine)
        assert rc == 0, manifest(dest)["incomplete_reasons"]
        assert items(dest)["convlathe.record.00"]["status"] == "ok"
        assert not any("pyvenv.cfg" in f["path"] or "/venv/" in f["path"]
                       for f in manifest(dest)["files"])

    def test_not_installed_needs_nothing(self, tmp_path, machine):
        shutil.rmtree(machine["home"] / ".convlathe")
        shutil.rmtree(machine["home"] / ".local/share/convlathe")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0 and manifest(dest)["convlathe"]["installs"] == []

    def test_data_without_any_known_install_is_incomplete(self, tmp_path, machine):
        shutil.rmtree(machine["home"] / ".local/share/convlathe")
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert any("--convlathe-prefix" in r for r in manifest(dest)["incomplete_reasons"])

    @pytest.mark.parametrize("record", [None, "", "not json", "[]", "{}"])
    def test_default_install_with_unusable_record_is_incomplete(self, tmp_path, machine, record):
        rec = machine["home"] / ".local/share/convlathe/install-record.json"
        rec.unlink()
        if record is not None:
            _w(rec, record)
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["convlathe.record.00"]["status"] in ("absent", "invalid")

    def test_custom_prefix_reads_the_prefix_record_not_the_default(self, tmp_path, machine, monkeypatch):
        paths = custom_install(machine, tmp_path)
        monkeypatch.setenv("CONVLATHE_PREFIX", str(paths["prefix"]))
        rc, dest = capture(tmp_path, machine)
        reasons = " ".join(manifest(dest)["incomplete_reasons"])
        assert rc == lb.EXIT_INCOMPLETE
        assert ".local/share/convlathe" not in reasons         # no demand for the default record
        assert f"use --extra-checkout {paths['src']}" in reasons  # checkout ROOT, not package_dir
        assert str(paths["data"]) in reasons
        assert str(paths["venv"]) not in reasons
        it = items(dest)
        assert it["convlathe.record.01"]["status"] == "ok"
        assert it["convlathe.record.01"]["path"] == str(paths["record"])

    def test_custom_prefix_reconciled_is_complete_and_verifies(self, tmp_path, machine, monkeypatch):
        paths = custom_install(machine, tmp_path)
        monkeypatch.setenv("CONVLATHE_PREFIX", str(paths["prefix"]))
        rc, dest = capture(tmp_path, machine,
                           "--extra", str(paths["data"]), "--extra", str(paths["jobs"]),
                           "--extra-checkout", str(paths["src"]))
        assert rc == 0, manifest(dest)["incomplete_reasons"]
        assert failures(dest) == []
        assert (dest / "files/convlathe/01/install-record.json").exists()
        assert (dest / "files/extra/01/Jobs/bushing.json").exists()           # job outside Desktop
        assert (dest / "extra-git/00/untracked/tools/local_only.py").exists()  # outside the package
        assert not any("pyvenv.cfg" in f["path"] for f in manifest(dest)["files"])

    def test_prefix_given_explicitly(self, tmp_path, machine):
        paths = custom_install(machine, tmp_path)
        rc, dest = capture(tmp_path, machine, "--convlathe-prefix", str(paths["prefix"]),
                           "--extra", str(paths["data"]), "--extra-checkout", str(paths["src"]))
        assert rc == 0, manifest(dest)["incomplete_reasons"]

    @pytest.mark.parametrize("record", [None, "{not json", "{}"])
    def test_bad_custom_record_fails_even_when_prefix_is_an_extra(self, tmp_path, machine, record):
        paths = custom_install(machine, tmp_path, record=record)
        rc, dest = capture(tmp_path, machine, "--convlathe-prefix", str(paths["prefix"]),
                           "--extra", str(paths["prefix"]))
        assert rc == lb.EXIT_INCOMPLETE
        assert items(dest)["convlathe.record.01"]["status"] in ("absent", "invalid")
        assert items(dest)["extra.00"]["status"] == "ok"
        names = [f["path"] for f in manifest(dest)["files"]]
        assert not any("/venv/" in n or n.endswith("pyvenv.cfg") for n in names)
        assert any(n.endswith("bin/convlathe") for n in names)

    def test_install_record_is_evidence_in_restore_plan(self, tmp_path, machine):
        paths = custom_install(machine, tmp_path)
        rc, dest = capture(tmp_path, machine, "--convlathe-prefix", str(paths["prefix"]),
                           "--extra", str(paths["data"]), "--extra-checkout", str(paths["src"]))
        assert rc == 0, manifest(dest)["incomplete_reasons"]

        def rec_entry(p):
            return [e for e in p["entries"] if e["item"] == "convlathe.record.01"]
        assert rec_entry(plan(dest, machine)) == []                  # evidence: hidden by default
        # Outside the home, an absolute path is placed under the target's system
        # root (here a fixture root, "/" on the controller).
        sysroot = tmp_path / "sysroot"
        target = sysroot / str(paths["record"]).lstrip("/")
        roots = {**machine, "system": sysroot}
        e = rec_entry(plan(dest, roots, "include_evidence"))
        assert len(e) == 1 and e[0]["restore"] == "evidence"
        assert e[0]["target"] == str(target) and e[0]["action"] == "create"
        _w(target, paths["record"].read_bytes())
        assert rec_entry(plan(dest, roots, "include_evidence"))[0]["action"] == "identical"
        target.write_text('{"inventory": {}}')
        assert rec_entry(plan(dest, roots, "include_evidence"))[0]["action"] == "differs"

    def test_default_record_rebases_onto_target_home(self, tmp_path, machine):
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        new_home = tmp_path / "newhome"
        e = [e for e in plan(dest, {**machine, "home": new_home}, "include_evidence")["entries"]
             if e["item"] == "convlathe.record.00"]
        assert e[0]["target"] == str(new_home / ".local/share/convlathe/install-record.json")

    def test_venv_never_copied_from_any_tree(self, tmp_path, machine):
        _w(machine["home"] / "Desktop/tools/venv/pyvenv.cfg", "x")
        _w(machine["home"] / "Desktop/tools/venv/lib/big.so", "x" * 100)
        _w(machine["home"] / "Desktop/tools/keep.txt", "k")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        assert (dest / "files/home/Desktop/tools/keep.txt").exists()
        assert not (dest / "files/home/Desktop/tools/venv").exists()

    def test_declared_extra_missing_is_incomplete(self, tmp_path, machine):
        rc, dest = capture(tmp_path, machine, "--extra", str(tmp_path / "nowhere"))
        assert rc == lb.EXIT_INCOMPLETE and items(dest)["extra.00"]["status"] == "absent"

    def test_tampered_extra_fails_verify(self, tmp_path, machine):
        jobs = machine["home"] / "Jobs"
        _w(jobs / "a.json", "{}")
        rc, dest = capture(tmp_path, machine, "--extra", str(jobs))
        assert rc == 0
        m = manifest(dest)
        for i in m["items"]:
            if i["id"] == "extra.00":
                i["status"] = "absent"
        (dest / "manifest.json").write_text(json.dumps(m))
        resum(dest)
        assert any("extra.00" in f for f in failures(dest))

    def test_restore_plan_compares_extra_at_its_path(self, tmp_path, machine):
        jobs = machine["home"] / "Jobs"
        _w(jobs / "a.json", "{}")
        rc, dest = capture(tmp_path, machine, "--extra", str(jobs))
        assert rc == 0
        (jobs / "a.json").write_text('{"changed": 1}')
        p = plan(dest, machine)
        e = next(e for e in p["entries"] if e["item"] == "extra.00")
        assert e["target"] == str(jobs / "a.json") and e["action"] == "differs"
        new_home = tmp_path / "newhome"
        p = plan(dest, {**machine, "home": new_home})
        e = next(e for e in p["entries"] if e["item"] == "extra.00")
        assert e["target"] == str(new_home / "Jobs/a.json") and e["action"] == "create"


# --------------------------------------------------------------------- verify

class TestVerify:
    def test_byte_flip_in_extracted_copy_fails(self, good):
        p = good / "files/config/tool.tbl"
        p.write_text(p.read_text().replace("VNMG", "CNMG"))
        assert any("tool.tbl" in f and "SHA-256" in f for f in failures(good))

    def test_truncated_tarball_fails(self, tmp_path, good):
        tar = pack(good, tmp_path / "lathe-state-a.tar.gz", sidecar=False)
        data = tar.read_bytes()
        tar.write_bytes(data[: len(data) // 2])
        fails = failures(tar)
        assert any("damaged or truncated" in f or "cannot be opened" in f or "missing" in f
                   for f in fails)
        assert verify(tar) == 1

    def test_corrupt_byte_in_tarball_fails(self, tmp_path, good):
        tar = pack(good, tmp_path / "lathe-state-a.tar.gz")
        data = bytearray(tar.read_bytes())
        data[len(data) // 2] ^= 0xFF
        tar.write_bytes(bytes(data))
        fails = failures(tar)
        assert fails and any("does not match" in f for f in fails)

    def test_sidecar_mismatch_and_absence(self, tmp_path, good):
        tar = pack(good, tmp_path / "lathe-state-a.tar.gz")
        Path(str(tar) + ".sha256").write_text("0" * 64 + "  x\n")
        assert any("does not match" in f for f in failures(tar))
        Path(str(tar) + ".sha256").unlink()
        assert failures(tar) == []
        assert any("sha256" in f for f in failures(tar, require_sidecar=True))

    def test_incomplete_name_fails(self, tmp_path, good):
        tar = pack(good, tmp_path / "lathe-state-a-INCOMPLETE.tar.gz")
        assert any("INCOMPLETE" in f for f in failures(tar))

    def test_missing_manifest_fails(self, good):
        (good / "manifest.json").unlink()
        assert any("manifest.json is missing" in f for f in failures(good))

    def test_extra_file_fails(self, good):
        _w(good / "files/home/smuggled.txt", "x")
        assert any("smuggled.txt" in f and "not in manifest" in f for f in failures(good))

    def test_removed_file_fails(self, good):
        (good / "files/home/.latency").unlink()
        assert any(".latency" in f and "missing from archive" in f for f in failures(good))

    def test_resummed_tamper_still_fails_on_inventory(self, good):
        """Delete the tool table AND its manifest entries, then recompute every
        checksum. The checksums agree; the verifier's own inventory does not."""
        (good / "files/config/tool.tbl").unlink()
        m = manifest(good)
        m["files"] = [f for f in m["files"] if f["path"] != "files/config/tool.tbl"]
        m["items"] = [i for i in m["items"] if i["id"] != "config.tool-table"]
        (good / "manifest.json").write_text(json.dumps(m))
        resum(good)
        fails = failures(good)
        assert fails == ["config.tool-table: required by the inventory but absent from the manifest"]

    def test_status_ok_without_bytes_fails(self, good):
        (good / "files/home/7i96s_7i85sd.bin").unlink()
        m = manifest(good)
        m["files"] = [f for f in m["files"] if not f["path"].endswith(".bin")]
        (good / "manifest.json").write_text(json.dumps(m))
        resum(good)
        assert any("home.firmware" in f and "verified" in f for f in failures(good))

    def test_incomplete_flag_cannot_be_flipped(self, tmp_path, machine):
        (machine["config"] / "tool.tbl").unlink()
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        m = manifest(dest)
        m["complete"], m["incomplete_reasons"] = True, []
        (dest / "manifest.json").write_text(json.dumps(m))
        (dest / "INCOMPLETE.txt").unlink()
        m["files"] = [f for f in m["files"] if f["path"] != "INCOMPLETE.txt"]
        (dest / "manifest.json").write_text(json.dumps(m))
        resum(dest)
        assert any("config.tool-table" in f and "absent" in f for f in failures(dest))

    def test_different_inventory_fails(self, tmp_path, good):
        inv = json.loads(lb.DEFAULT_INVENTORY.read_text())
        inv["description"] += " (edited)"
        p = tmp_path / "inv2.json"
        p.write_text(json.dumps(inv))
        assert verify(good, "--inventory", str(p)) == 1

    def test_corpus_mismatch_fails(self, good):
        m = manifest(good)
        for i in m["items"]:
            if i["id"] == "corpus.01":
                i["path"] = "/home/jacob/Desktop/other.json"
        (good / "manifest.json").write_text(json.dumps(m))
        resum(good)
        assert any("corpus.01" in f and "corpus.txt names" in f for f in failures(good))

    @pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink", "second-top"])
    def test_unsafe_members_fail(self, tmp_path, good, kind):
        tar = pack(good, tmp_path / "lathe-state-a.tar.gz", sidecar=False)
        evil = tmp_path / "lathe-state-evil.tar"
        with tarfile.open(tar) as src, tarfile.open(evil, "w") as dst:
            for mbr in src:
                dst.addfile(mbr, src.extractfile(mbr) if mbr.isreg() else None)
            ti = tarfile.TarInfo()
            ti.size = 0
            if kind == "traversal":
                ti.name = f"{good.name}/../../etc/cron.d/x"
            elif kind == "absolute":
                ti.name = "/etc/cron.d/x"
            elif kind == "symlink":
                ti.name, ti.type, ti.linkname = f"{good.name}/files/home/link", tarfile.SYMTYPE, "/etc"
            else:
                ti.name = "other-top/x"
            dst.addfile(ti, io.BytesIO(b""))
        fails = failures(evil)
        assert any(w in f for f in fails for w in ("unsafe", "regular file", "top directory"))

    def test_network_hash_mismatch_fails(self, good):
        p = good / "network/keyfiles/MESA.nmconnection"
        p.write_text("[connection]\nuuid=1\naddress1=10.0.0.1/8\n")
        resum(good)
        assert any("MESA.nmconnection" in f and "network/SHA256SUMS" in f for f in failures(good))

    def test_one_keyfile_fails(self, good):
        (good / "network/keyfiles/Shop.nmconnection").unlink()
        m = manifest(good)
        m["files"] = [f for f in m["files"] if "Shop" not in f["path"]]
        (good / "manifest.json").write_text(json.dumps(m))
        resum(good)
        assert any("keyfile" in f for f in failures(good))

    def test_verify_never_prints_contents(self, tmp_path, good, capsys):
        p = good / "network/keyfiles/MESA.nmconnection"
        p.write_text("[wifi-security]\npsk=SECRET-PSK-VALUE\n")
        verify(good)
        out = capsys.readouterr()
        assert "SECRET-PSK-VALUE" not in out.out + out.err


# --------------------------------------------------------------- restore plan

def plan(archive, roots, *extra, deploy_commit=None):
    inv, sha = lb.load_inventory(lb.DEFAULT_INVENTORY)
    flags = {k: True for k in extra}
    return lb.restore_plan(archive, inv, sha, roots, deploy_commit=deploy_commit, **flags)


def head(repo: Path) -> str:
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          stdout=subprocess.PIPE).stdout.decode().strip()


class TestRestorePlan:
    def test_same_machine_is_identical_and_untouched(self, tmp_path, machine, good):
        tar = pack(good, tmp_path / f"{good.name}.tar.gz")

        def snap():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
                    for p in machine["home"].rglob("*") if p.is_file()}
        before = snap()
        args = ["restore-plan", str(tar), "--config", str(machine["config"]),
                "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                "--expect-identical", "--require-sidecar"]
        # The live machine carries an uncommitted custom.hal line, so it is not
        # at its own commit: deploy-owned files do not match it.
        assert lb.main(args) == lb.EXIT_DIFF
        assert snap() == before
        p = plan(tar, machine, deploy_commit=head(machine["config"]))
        bad = [(e["item"], e["action"]) for e in p["entries"]
               if e["action"] not in ("identical", "matches-deploy")]
        assert bad == [("config.custom-hal", "deploy-modified")]
        assert p["deploy"]["pinned"] == p["deploy"]["head"]

    def _deploy_d2(self, tmp_path, machine, good) -> Path:
        """Stage a correct restore onto a fresh D2 checkout: D2 is the live
        commit plus a NEW display launcher (the venv startup); the live
        tool.tbl and offsets are copied back from the archive; the launcher
        and custom.hal stay at D2."""
        d2 = tmp_path / "d2"
        _git(tmp_path, "clone", "-q", str(machine["config"]), str(d2))
        _w(d2 / "display_gui.sh", "#!/bin/bash\nexec ~/.venvs/industry-cam/bin/python -s -m gui\n", 0o755)
        _git(d2, "add", "display_gui.sh")
        _git(d2, "commit", "-q", "-m", "D2: venv launcher")
        for rel in ("tool.tbl", "industry-cam.var", "commissioning_state.json",
                    ".tool_tab_settings.json"):
            (d2 / rel).write_bytes((good / "files/config" / rel).read_bytes())
        return d2

    def _rp(self, archive, machine, cfg, *more):
        return lb.main(["restore-plan", str(archive), "--config", str(cfg),
                        "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                        *more])

    def _disp(self, tmp_path, p, *items) -> Path:
        out = [{"target": e["target"], "target_sha256": e["target_sha256"],
                "reason": "reviewed in test", "by": "test"}
               for e in p["entries"] if e["item"] in items]
        f = tmp_path / "dispositions.json"
        f.write_text(json.dumps(out))
        return f

    def test_correct_restore_onto_deploy_commit_passes(self, tmp_path, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        by = {e["item"]: e for e in p["entries"]}
        assert by["config.display-launcher"]["restore"] == "deploy"
        assert by["config.display-launcher"]["action"] == "matches-deploy"
        assert by["config.display-launcher"]["live_differs_from_deploy"] is True
        assert by["config.custom-hal"]["action"] == "matches-deploy"
        assert by["config.custom-hal"]["live_differs_from_deploy"] is True   # live line held for review
        assert by["config.ini"]["action"] == "matches-deploy"
        assert by["config.ini"]["live_differs_from_deploy"] is False
        assert by["config.tool-table"]["restore"] == "copy" and by["config.tool-table"]["action"] == "identical"
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--expect-identical") == 0
        # Qualification also needs each live difference explicitly disposed of.
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--qualify") == lb.EXIT_DIFF
        disp = self._disp(tmp_path, p, "config.display-launcher", "config.custom-hal")
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--qualify",
                        "--dispositions", str(disp)) == 0

    def test_unpinned_plan_is_diagnostic_only(self, tmp_path, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        p = plan(good, {**machine, "config": d2})
        assert {e["action"] for e in p["entries"] if e["restore"] == "deploy"} == {"matches-head-unpinned"}
        assert self._rp(good, machine, d2, "--expect-identical") == lb.EXIT_DIFF
        assert self._rp(good, machine, d2, "--qualify") == lb.EXIT_USAGE

    def test_wrong_clean_head_is_not_the_deploy_commit(self, tmp_path, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        _git(d2, "checkout", "-q", "HEAD~1", "--", ".")
        _git(d2, "checkout", "-q", "--detach", "HEAD~1")
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        assert "is not the approved deploy commit" in p["deploy"]["error"]
        assert {e["action"] for e in p["entries"] if e["restore"] == "deploy"} == {"deploy-unverifiable"}
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--expect-identical") == lb.EXIT_DIFF

    def test_staged_removal_does_not_hand_a_file_back(self, tmp_path, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        _git(d2, "rm", "-q", "--cached", "display_gui.sh")      # index no longer lists it
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        e = next(e for e in p["entries"] if e["item"] == "config.display-launcher")
        assert e["restore"] == "deploy" and e["action"] == "matches-deploy"

    def test_failed_tree_read_fails_closed(self, tmp_path, machine, good, monkeypatch):
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        real = lb._git_out
        monkeypatch.setattr(lb, "_git_out",
                            lambda repo, *a: None if a and a[0] == "ls-tree" else real(repo, *a))
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        assert "cannot list the tree" in p["deploy"]["error"]
        tool = next(e for e in p["entries"] if e["item"] == "config.tool-table")
        assert tool.get("ownership_unverified") is True
        assert lb.strict_failures(p)
        assert not lb.qualify(p, [])["passed"]

    def test_extra_aliasing_a_launcher_is_refused(self, tmp_path, machine):
        rc, dest = capture(tmp_path, machine, "--extra", str(machine["config"] / "display_gui.sh"))
        assert rc == 0
        p = plan(dest, machine, deploy_commit=head(machine["config"]))
        alias = [e for e in p["entries"] if e["target"] == str(machine["config"] / "display_gui.sh")]
        assert len(alias) == 2
        assert {e["action"] for e in alias} == {"conflict-duplicate-destination"}
        assert {e["restore"] for e in alias} == {"deploy"}      # extra is held at D2 too

    def test_manual_difference_needs_a_disposition(self, tmp_path, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        grub = machine["system"] / "etc/default/grub"
        grub.write_text('GRUB_CMDLINE_LINUX_DEFAULT="quiet isolcpus=2,3 debian13"\n')
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        g = next(e for e in p["entries"] if e["item"] == "system.grub")
        assert g["restore"] == "manual" and g["action"] == "differs"
        live = ("config.display-launcher", "config.custom-hal")
        # Strict forensic comparison still reports it.
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--expect-identical") == lb.EXIT_DIFF
        disp = self._disp(tmp_path, p, *live)
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--qualify",
                        "--dispositions", str(disp)) == lb.EXIT_DIFF
        disp = self._disp(tmp_path, p, *live, "system.grub")
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--qualify",
                        "--dispositions", str(disp)) == 0
        assert grub.read_text().endswith('debian13"\n')                  # never overwritten
        grub.write_text("changed after review\n")                        # disposition goes stale
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--qualify",
                        "--dispositions", str(disp)) == lb.EXIT_DIFF

    def _qualify_run(self, tmp_path, capsys, archive, machine, cfg, sha, *more):
        out = tmp_path / "verdict.json"
        capsys.readouterr()
        rc = self._rp(archive, machine, cfg, "--deploy-commit", sha, "--qualify",
                      "--json", str(out), *more)
        return rc, capsys.readouterr().out, json.loads(out.read_text())

    def test_verdict_stdout_json_and_exit_agree_when_qualified(self, tmp_path, capsys, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        p = plan(good, {**machine, "config": d2}, deploy_commit=head(d2))
        disp = self._disp(tmp_path, p, "config.display-launcher", "config.custom-hal")
        rc, out, j = self._qualify_run(tmp_path, capsys, good, machine, d2, head(d2),
                                       "--dispositions", str(disp))
        assert rc == 0 and j["exit_code"] == 0
        assert j["qualification"]["passed"] is True
        assert "QUALIFIED: restore matches" in out and "NOT QUALIFIED" not in out

    def test_failed_git_rehearsal_never_qualifies(self, tmp_path, capsys, machine, good, monkeypatch):
        """Codex 7857332318: files matching while the Git state fails to
        re-apply must not print QUALIFIED or write a passing verdict."""
        d2 = self._deploy_d2(tmp_path, machine, good)
        p = plan(good, {**machine, "config": d2}, deploy_commit=head(d2))
        disp = self._disp(tmp_path, p, "config.display-launcher", "config.custom-hal")
        monkeypatch.setattr(lb, "_git_rehearsal",
                            lambda r, roots: {"ok": False, "steps": ["git apply: FAILED (forced)"]})
        rc, out, j = self._qualify_run(tmp_path, capsys, good, machine, d2, head(d2),
                                       "--dispositions", str(disp))
        assert rc == lb.EXIT_FAIL and j["exit_code"] == lb.EXIT_FAIL
        assert j["qualification"]["passed"] is False
        assert any("git rehearsal FAILED" in f for f in j["qualification"]["failures"])
        assert "QUALIFIED: restore matches" not in out and "NOT QUALIFIED." in out

    def test_missing_git_rehearsal_never_qualifies(self, tmp_path, machine, good, monkeypatch):
        d2 = self._deploy_d2(tmp_path, machine, good)
        p = plan(good, {**machine, "config": d2}, deploy_commit=head(d2))
        p["git"] = None
        q = lb.qualify(p, [])
        assert not q["passed"] and any("did not run" in f for f in q["failures"])

    def test_evidence_only_never_qualifies(self, tmp_path, capsys, machine):
        (machine["config"] / "tool.tbl").unlink()
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        rc, out, j = self._qualify_run(tmp_path, capsys, dest, machine, machine["config"],
                                       head(machine["config"]), "--evidence-only")
        assert j["evidence_only"] is True and j["entries"]
        assert rc == lb.EXIT_FAIL and j["exit_code"] == lb.EXIT_FAIL
        assert j["qualification"]["passed"] is False
        assert any("evidence only" in f for f in j["qualification"]["failures"])
        assert "QUALIFIED: restore matches" not in out and "NOT QUALIFIED." in out

    def test_strict_verdict_recorded_in_json(self, tmp_path, capsys, machine, good):
        d2 = self._deploy_d2(tmp_path, machine, good)
        out = tmp_path / "strict.json"
        args = ("--deploy-commit", head(d2), "--expect-identical", "--json", str(out))
        rc = self._rp(good, machine, d2, *args)
        j = json.loads(out.read_text())
        assert rc == 0 and j["exit_code"] == 0 and j["strict"] == {"passed": True, "failures": []}
        (d2 / "display_gui.sh").write_bytes((good / "files/config/display_gui.sh").read_bytes())
        rc = self._rp(good, machine, d2, *args)
        j = json.loads(out.read_text())
        assert rc == lb.EXIT_DIFF and j["exit_code"] == rc
        assert j["strict"]["passed"] is False and j["strict"]["failures"]

    GOOD_DISP = {"target": "/etc/default/grub", "target_sha256": "a" * 64,
                 "reason": "reviewed", "by": "Jacob"}

    @pytest.mark.parametrize("bad", [
        {"by": None}, {"by": ""}, {"by": "   "}, {"by": 5}, {"reason": None}, {"reason": " "},
        {"reason": ["x"]}, {"target": ""}, {"target": "relative/path"}, {"target": None},
        {"target_sha256": "ABC"}, {"target_sha256": 1}, {"extra": "field"},
    ])
    def test_malformed_disposition_is_refused(self, tmp_path, machine, good, bad):
        d = {**self.GOOD_DISP, **bad}
        f = tmp_path / "d.json"
        f.write_text(json.dumps([d]))
        with pytest.raises(lb.UsageError):
            lb.load_dispositions(f)
        assert self._rp(good, machine, machine["config"], "--deploy-commit",
                        head(machine["config"]), "--qualify", "--dispositions", str(f)) == lb.EXIT_USAGE

    def test_missing_disposition_field_is_refused(self, tmp_path):
        d = dict(self.GOOD_DISP)
        del d["target_sha256"]
        f = tmp_path / "d.json"
        f.write_text(json.dumps([d]))
        with pytest.raises(lb.UsageError):
            lb.load_dispositions(f)

    def test_duplicate_dispositions_are_refused(self, tmp_path):
        f = tmp_path / "d.json"
        f.write_text(json.dumps([self.GOOD_DISP, {**self.GOOD_DISP, "target_sha256": None}]))
        with pytest.raises(lb.UsageError, match="duplicate target"):
            lb.load_dispositions(f)
        f.write_text('[{"target": "/etc/default/grub", "target_sha256": null, '
                     '"reason": "ok", "by": "Jacob", "by": "someone else"}]')
        with pytest.raises(lb.UsageError, match="duplicate key"):
            lb.load_dispositions(f)
        f.write_text(json.dumps([self.GOOD_DISP]))
        assert lb.load_dispositions(f) == [self.GOOD_DISP]

    def test_old_launcher_copied_back_fails(self, tmp_path, machine, good):
        """The rehearsal's R5: copying the Bookworm launcher back undoes the
        venv startup. That must not pass."""
        d2 = self._deploy_d2(tmp_path, machine, good)
        sha = head(d2)
        (d2 / "display_gui.sh").write_bytes((good / "files/config/display_gui.sh").read_bytes())
        p = plan(good, {**machine, "config": d2}, deploy_commit=sha)
        e = next(e for e in p["entries"] if e["item"] == "config.display-launcher")
        assert e["archive_action"] == "identical" and e["action"] == "deploy-modified"
        assert self._rp(good, machine, d2, "--deploy-commit", sha, "--expect-identical") == lb.EXIT_DIFF

    def test_tracked_copy_item_is_held_at_deploy_unless_it_overrides(self, tmp_path, machine, good):
        """commissioning_state.json is a copy item; if D2 tracks it, D2 owns it."""
        d2 = self._deploy_d2(tmp_path, machine, good)
        _git(d2, "add", "commissioning_state.json")
        _git(d2, "commit", "-q", "-m", "track it")
        p = plan(good, {**machine, "config": d2})
        by = {e["item"]: e for e in p["entries"]}
        assert by["config.commissioning-state"]["restore"] == "deploy"
        assert by["config.tool-table"]["restore"] == "copy"          # overrides_deploy

    def test_deploy_files_without_a_checkout_are_unverifiable(self, tmp_path, good):
        empty = {k: tmp_path / "new" / k for k in ("home", "config", "system")}
        p = plan(good, empty)
        e = next(e for e in p["entries"] if e["item"] == "config.ini")
        assert e["action"] == "deploy-unverifiable"

    def test_deploy_mode_only_for_checkout_files(self, tmp_path):
        inv = json.loads(lb.DEFAULT_INVENTORY.read_text())
        for i in inv["items"]:
            if i["id"] == "home.firmware":
                i["restore"] = "deploy"
        p = tmp_path / "inv.json"
        p.write_text(json.dumps(inv))
        with pytest.raises(lb.UsageError):
            lb.load_inventory(p)

    def test_git_rehearsal_reapplies_live_changes(self, tmp_path, machine, good):
        p = plan(good, machine)
        g = p["git"]
        assert g["ok"], g["steps"]
        assert g["captured_branch"] == "claude/red-button-via-gui"
        assert g["target_head"] == g["captured_head"]

    def test_fresh_target_plans_creates(self, tmp_path, good):
        empty = {k: tmp_path / "new" / k for k in ("home", "config", "system")}
        p = plan(good, empty)
        acts = {e["target"]: e["action"] for e in p["entries"]}
        assert acts[str(empty["config"] / "tool.tbl")] == "create"
        assert acts[str(empty["home"] / "7i96s_7i85sd.bin")] == "create"
        assert not (tmp_path / "new").exists()
        assert p["tool_table"]["target_present"] is False

    def test_repo_tool_table_on_target_is_flagged(self, tmp_path, machine, good):
        (machine["config"] / "tool.tbl").write_text(REPO_TOOL_TBL)
        p = plan(good, machine)
        e = next(e for e in p["entries"] if e["item"] == "config.tool-table")
        assert e["action"] == "differs" and e["critical"]
        changed = {c["tool"]: c for c in p["tool_table"]["changed"]}
        assert set(changed) == {4, 5}
        assert "D0.064000" in changed[4]["archive"] and "D0.032000" in changed[4]["target"]
        rc = lb.main(["restore-plan", str(good), "--config", str(machine["config"]),
                      "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                      "--expect-identical"])
        assert rc == lb.EXIT_DIFF

    def test_offsets_diff_named_by_parameter(self, machine, good):
        (machine["config"] / "industry-cam.var").write_text("5220\t1.000000\n5221\t0.000000\n")
        p = plan(good, machine)
        assert p["var"]["changed"] == ["5221"]

    def test_symlink_target_is_a_conflict(self, tmp_path, machine, good):
        fw = machine["home"] / "7i96s_7i85sd.bin"
        fw.unlink()
        fw.symlink_to(tmp_path / "elsewhere.bin")
        p = plan(good, machine)
        e = next(e for e in p["entries"] if e["item"] == "home.firmware")
        assert e["action"] == "conflict-symlink"

    def test_recorded_symlink_is_listed_and_not_identical(self, tmp_path, machine):
        os.symlink("/srv/programs/a.ngc", machine["home"] / "linuxcnc/nc_files/a.ngc")
        rc, dest = capture(tmp_path, machine)
        assert rc == 0
        p = plan(dest, machine)
        e = [e for e in p["entries"] if e["action"] == "symlink-not-captured"]
        assert len(e) == 1 and e[0]["link_target"] == "/srv/programs/a.ngc"
        rc = lb.main(["restore-plan", str(dest), "--config", str(machine["config"]),
                      "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                      "--expect-identical"])
        assert rc == lb.EXIT_DIFF

    def test_linked_target_directory_is_a_conflict_not_identical(self, tmp_path, machine, good):
        """A restore root whose directory is a symlink to an OLD copy with the
        same bytes must not pass as restored."""
        nc = machine["home"] / "linuxcnc/nc_files"
        old = tmp_path / "old-disk/nc_files"
        shutil.copytree(nc, old)
        shutil.rmtree(nc)
        nc.symlink_to(old)
        p = plan(good, machine)
        e = [e for e in p["entries"] if e["item"] == "home.nc-files"]
        assert e and all(x["action"] == "conflict-symlink-parent" for x in e)
        rc = lb.main(["restore-plan", str(good), "--config", str(machine["config"]),
                      "--home", str(machine["home"]), "--system-root", str(machine["system"]),
                      "--expect-identical"])
        assert rc == lb.EXIT_DIFF

    def test_linked_restore_root_is_a_conflict(self, tmp_path, machine, good):
        real = tmp_path / "real-home"
        shutil.copytree(machine["home"], real, symlinks=True)
        linked = tmp_path / "linked-home"
        linked.symlink_to(real)
        p = plan(good, {**machine, "home": linked})
        e = next(e for e in p["entries"] if e["item"] == "home.firmware")
        assert e["action"] == "conflict-symlink-parent"

    @pytest.mark.parametrize("how", ["leaf", "parent"])
    def test_conflicting_tables_are_never_opened(self, tmp_path, machine, good, monkeypatch, how):
        cfg = machine["config"]
        if how == "leaf":
            for n in ("tool.tbl", "industry-cam.var"):
                (tmp_path / n).write_bytes((cfg / n).read_bytes())
                (cfg / n).unlink()
                (cfg / n).symlink_to(tmp_path / n)
            roots = machine
        else:
            linked = tmp_path / "cfg-link"
            linked.symlink_to(cfg)
            roots = {**machine, "config": linked}
        opened = []
        real = lb._read_text
        monkeypatch.setattr(lb, "_read_text", lambda q: opened.append(q) or real(q))
        p = plan(good, roots)
        tool = next(e for e in p["entries"] if e["item"] == "config.tool-table")
        assert tool["action"].startswith("conflict-symlink")
        assert opened == []
        assert p["tool_table"]["target_present"] is False and p["var"]["target_present"] is False
        assert p["tool_table"]["target_action"] == tool["action"]

    def test_incomplete_archive_yields_no_plan(self, tmp_path, machine):
        (machine["config"] / "tool.tbl").unlink()
        rc, dest = capture(tmp_path, machine)
        assert rc == lb.EXIT_INCOMPLETE
        p = plan(dest, machine)
        assert p["verified"] is False and p["entries"] == [] and p["git"] is None
        args = ["restore-plan", str(dest), "--config", str(machine["config"]),
                "--home", str(machine["home"]), "--system-root", str(machine["system"])]
        assert lb.main(args) == 1
        assert lb.main(args + ["--evidence-only"]) == 1
        ev = plan(dest, machine, "evidence_only")
        assert ev["evidence_only"] is True and ev["entries"]

    def test_evidence_items_hidden_unless_asked(self, machine, good):
        p = plan(good, machine)
        assert not any(e["restore"] == "evidence" for e in p["entries"])
        p = plan(good, machine, "include_evidence")
        assert any(e["item"] == "home.latency" for e in p["entries"])


# ------------------------------------------------- capture-lathe-state.sh e2e

def _stub(bin_dir: Path, name: str, body: str):
    _w(bin_dir / name, "#!/bin/bash\n" + body, 0o755)


NMCLI_OK = r'''
args="$*"
case "$args" in
  "-t -e no -f UUID,TYPE,FILENAME connection show")
    echo "11111111-1111-1111-1111-111111111111:802-3-ethernet:/etc/NetworkManager/system-connections/MESA.nmconnection"
    echo "22222222-2222-2222-2222-222222222222:802-3-ethernet:/etc/NetworkManager/system-connections/Shop.nmconnection" ;;
  "-m multiline connection show uuid "*) echo "connection.id: x" ;;
  "-g ipv4.method connection show uuid 1111"*) echo manual ;;
  "-g ipv4.method connection show uuid 2222"*) echo auto ;;
  "-g ipv4.addresses connection show uuid 1111"*) echo "192.168.1.1/24" ;;
  "-g ipv4.addresses connection show uuid 2222"*) echo "" ;;
  "-t -e no -f TYPE,DEVICE device status") printf 'ethernet:enp1s0\nethernet:enp2s0\nloopback:lo\n' ;;
  "device show "*) echo "GENERAL.DEVICE: $3" ;;
  *) echo "unexpected nmcli $args" >&2; exit 9 ;;
esac
'''


def _run_capture_sh(tmp_path: Path, m: dict, bin_dir: Path) -> tuple[subprocess.CompletedProcess, Path]:
    out = tmp_path / "out"
    out.mkdir()
    env = {
        "PATH": f"{bin_dir}:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(m["home"]), "CONFIG_DIR": str(m["config"]),
        "SYSTEM_ROOT": str(m["system"]), "LC_ALL": "C", "TMPDIR": str(tmp_path / "tmp"),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    (tmp_path / "tmp").mkdir()
    cmd = ["bash", str(CAPTURE_SH), str(out)]
    if os.geteuid() == 0:
        # The script refuses root by design. Run it as an unprivileged user.
        runuser = shutil.which("runuser")
        if runuser is None:
            pytest.skip("running as root without runuser")
        for p in [tmp_path, *tmp_path.parents]:
            if p == Path("/"):
                break
            os.chmod(p, os.stat(p).st_mode | 0o011)
        shutil.chown(tmp_path, "nobody")
        for root, dirs, files in os.walk(tmp_path):
            for n in dirs + files:
                os.lchown(os.path.join(root, n), 65534, -1)
        os.chmod(SCRIPT.parent, os.stat(SCRIPT.parent).st_mode | 0o005)
        cmd = [runuser, "-u", "nobody", "--", "env", "-i",
               *(f"{k}={v}" for k, v in env.items()), *cmd]
        cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    else:
        cp = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=300)
    return cp, out


needs_unix_tools = pytest.mark.skipif(
    not Path("/usr/bin/python3").exists() or shutil.which("sha256sum") is None,
    reason="capture-lathe-state.sh needs /usr/bin/python3 and coreutils")


@needs_unix_tools
class TestCaptureScript:
    def _fake_keyfiles(self, tmp_path: Path, bin_dir: Path):
        kf = tmp_path / "nm"
        _w(kf / "MESA.nmconnection", "[connection]\nuuid=11111111-1111-1111-1111-111111111111\n")
        _w(kf / "Shop.nmconnection", "[connection]\nuuid=22222222-2222-2222-2222-222222222222\n")
        # sudo /usr/bin/cat -- /etc/NetworkManager/system-connections/NAME
        _stub(bin_dir, "sudo", f'exec cat -- "{kf}/${{3##*/}}"\n')
        _stub(bin_dir, "nmcli", NMCLI_OK)
        _stub(bin_dir, "ip", 'case "$1" in -details) echo "2: x: <UP> link/ether aa:bb" ;; *) echo ip ;; esac\n')
        for t in ("ethtool", "tc"):
            _stub(bin_dir, t, "echo ok\n")

    def test_complete_run_passes_and_verifies(self, tmp_path):
        m = make_machine(tmp_path / "m")
        bin_dir = tmp_path / "bin"
        self._fake_keyfiles(tmp_path, bin_dir)
        cp, out = _run_capture_sh(tmp_path, m, bin_dir)
        log = cp.stdout.decode() + cp.stderr.decode()
        assert cp.returncode == 0, log
        tars = sorted(out.glob("lathe-state-*.tar.gz"))
        assert len(tars) == 1 and "INCOMPLETE" not in tars[0].name, log
        assert Path(str(tars[0]) + ".sha256").exists()
        assert "VERIFIED" in log
        assert verify(tars[0], "--require-sidecar") == 0

    def test_network_failure_keeps_evidence_marks_and_fails(self, tmp_path):
        m = make_machine(tmp_path / "m")
        bin_dir = tmp_path / "bin"
        _stub(bin_dir, "nmcli", "exit 1\n")
        cp, out = _run_capture_sh(tmp_path, m, bin_dir)
        log = cp.stdout.decode() + cp.stderr.decode()
        assert cp.returncode == 1, log
        tars = sorted(out.glob("lathe-state-*-INCOMPLETE.tar.gz"))
        assert len(tars) == 1, log
        with tarfile.open(tars[0]) as tf:
            names = tf.getnames()
        top = names[0].split("/")[0]
        assert f"{top}/evidence/NETWORK-CAPTURE-FAILED.txt" in names
        assert f"{top}/INCOMPLETE.txt" in names
        assert f"{top}/files/config/tool.tbl" in names          # evidence retained
        assert verify(tars[0]) == 1

    def test_missing_live_file_fails_the_script(self, tmp_path):
        m = make_machine(tmp_path / "m")
        (m["config"] / "industry-cam.var").unlink()
        bin_dir = tmp_path / "bin"
        self._fake_keyfiles(tmp_path, bin_dir)
        cp, out = _run_capture_sh(tmp_path, m, bin_dir)
        assert cp.returncode == 1
        assert len(list(out.glob("lathe-state-*-INCOMPLETE.tar.gz"))) == 1
