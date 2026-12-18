#!/usr/bin/python3
"""lathe_backup.py - inventory, manifest, verification and dry-run restore plan
for the lathe PC's pre-migration state archive.

Standard library only, Python 3.11 or later, so it runs on the Bookworm
controller's /usr/bin/python3 and on the Trixie rebuild alike. Always run it
isolated so nothing from the checkout, PYTHONPATH or the user site is imported:

    python3 -I scripts/migration/lathe_backup.py capture ...       (called by capture-lathe-state.sh)
    python3 -I scripts/migration/lathe_backup.py verify ARCHIVE
    python3 -I scripts/migration/lathe_backup.py restore-plan ARCHIVE --home H --config C

capture       copies the reviewed inventory (lathe-inventory.json) into a staging
              directory, records the live checkout's git state, and writes
              manifest.json + SHA256SUMS. Read-only on the sources.
verify        checks an archive (tarball or extracted directory) WITHOUT
              extracting it: every byte against the manifest, nothing extra,
              nothing unsafe, and every mandatory item of the verifier's OWN
              inventory present. An incomplete capture can never pass.
restore-plan  compares a verified archive with a target system and says what a
              restore would do, file by file. It never writes to the target.
              The only writes are to a private temporary directory, where it
              rehearses re-applying the captured git state.

Exit status: 0 success / pass, 1 failed verification or error,
2 capture finished but INCOMPLETE, 3 restore-plan --expect-identical found a
difference, 64 usage error.

The archive is confidential (network keyfiles, SSH authorized keys). This tool
prints paths, sizes, digests and statuses, never file contents.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

MANIFEST_SCHEMA = "lathe-state-manifest/1"
INVENTORY_SCHEMA = "lathe-inventory/1"
CLASSES = ("mandatory", "conditional", "optional")
KINDS = ("file", "tree")
ROOTS = ("config", "home", "system")
RESTORE_MODES = ("copy", "deploy", "manual", "evidence")
LINUXCNC_PROCESSES = ("milltask", "rtapi_app", "linuxcncsvr")

EXIT_OK, EXIT_FAIL, EXIT_INCOMPLETE, EXIT_DIFF, EXIT_USAGE = 0, 1, 2, 3, 64

HERE = Path(__file__).resolve().parent
DEFAULT_INVENTORY = HERE / "lathe-inventory.json"
CHUNK = 1 << 20


class UsageError(Exception):
    pass


# --------------------------------------------------------------------- basics

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_stream(fh) -> tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    while True:
        b = fh.read(CHUNK)
        if not b:
            break
        h.update(b)
        n += len(b)
    return h.hexdigest(), n


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def safe_rel(rel: str) -> bool:
    """A relative POSIX path with no '..', no empty or '.' parts, no leading '/'."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return False
    parts = rel.split("/")
    return all(p not in ("", ".", "..") for p in parts)


# ------------------------------------------------------------------ inventory

def load_inventory(path: Path) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    inv = json.loads(raw)
    if inv.get("schema") != INVENTORY_SCHEMA:
        raise UsageError(f"{path}: schema is {inv.get('schema')!r}, expected {INVENTORY_SCHEMA}")
    seen = set()
    for item in inv.get("items", []):
        iid = item.get("id")
        if not iid or iid in seen:
            raise UsageError(f"{path}: missing or duplicate item id {iid!r}")
        seen.add(iid)
        if item.get("root") not in ROOTS:
            raise UsageError(f"{path}: {iid}: root must be one of {ROOTS}")
        if item.get("kind") not in KINDS:
            raise UsageError(f"{path}: {iid}: kind must be one of {KINDS}")
        if item.get("class") not in CLASSES:
            raise UsageError(f"{path}: {iid}: class must be one of {CLASSES}")
        if item.get("restore") not in RESTORE_MODES:
            raise UsageError(f"{path}: {iid}: restore must be one of {RESTORE_MODES}")
        if item["restore"] == "deploy" and item["root"] != "config":
            raise UsageError(f"{path}: {iid}: only checkout files can be restored from the deploy commit")
        if not safe_rel(item.get("path", "")):
            raise UsageError(f"{path}: {iid}: path must be relative without '..'")
        for ex in item.get("exclude", []):
            if item["kind"] != "tree" or not safe_rel(ex):
                raise UsageError(f"{path}: {iid}: exclude needs a tree and relative paths")
    for key in ("corpus", "git"):
        if key not in inv:
            raise UsageError(f"{path}: missing '{key}' section")
    if inv["corpus"].get("class") not in CLASSES or inv["git"].get("class") not in CLASSES:
        raise UsageError(f"{path}: corpus/git class invalid")
    if not str(inv.get("operator_home", "")).startswith("/"):
        raise UsageError(f"{path}: operator_home must be absolute")
    return inv, sha256_bytes(raw)


def corpus_paths(corpus_text: str) -> list[str]:
    """The absolute paths in corpus.txt, in order. Repository-relative lines are
    in git and are not part of the backup."""
    out = []
    for line in corpus_text.splitlines():
        s = line.strip()
        if s and not s.startswith("#") and s.startswith("/"):
            out.append(s)
    return out


def rebase(abs_path: str, operator_home: str, home: Path) -> Path | None:
    """Map an absolute path under the operator's home onto `home`."""
    prefix = operator_home.rstrip("/") + "/"
    if not abs_path.startswith(prefix):
        return None
    rel = abs_path[len(prefix):]
    return home / rel if safe_rel(rel) else None


# -------------------------------------------------------------------- capture

@dataclass
class ItemResult:
    id: str
    cls: str
    kind: str
    root: str
    path: str
    restore: str
    source: str
    status: str = "ok"
    critical: bool = False
    sensitive: bool = False
    detail: list = field(default_factory=list)
    files: int = 0
    bytes: int = 0
    symlinks: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "class": self.cls, "kind": self.kind, "root": self.root,
            "path": self.path, "restore": self.restore, "source": self.source,
            "status": self.status, "critical": self.critical, "sensitive": self.sensitive,
            "files": self.files, "bytes": self.bytes, "detail": self.detail,
            "symlinks": self.symlinks,
        }


def _open_source(path: Path):
    """Open a source file read-only. Isolated so tests can simulate unreadable files."""
    return open(path, "rb")


def linuxcnc_running(proc_root: Path = Path("/proc")) -> list[str]:
    found = []
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return found
    for d in entries:
        if not d.name.isdigit():
            continue
        try:
            comm = (d / "comm").read_text().strip()
        except OSError:
            continue
        if comm in LINUXCNC_PROCESSES:
            found.append(comm)
    return sorted(set(found))


class Capturer:
    def __init__(self, dest: Path, roots: dict[str, Path], inventory: dict,
                 inventory_sha: str, proc_root: Path = Path("/proc")):
        self.dest = dest
        self.roots = roots
        self.inv = inventory
        self.inv_sha = inventory_sha
        self.proc_root = proc_root
        self.items: list[ItemResult] = []
        self.attrib: dict[str, str] = {}      # archive rel path -> item id
        self.sources: dict[str, dict] = {}    # archive rel path -> source, mode, mtime
        self.reasons: list[str] = []
        self.warnings: list[str] = []
        self.convlathe: dict | None = None

    # -- copying -------------------------------------------------------------
    def _copy_one(self, src: Path, arc_rel: str, res: ItemResult, follow=False) -> str:
        """Copy one regular file. Returns a status word. Symlinks are followed
        only for a named single-file item (follow=True), never inside trees."""
        dst = self.dest / arc_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            st = os.stat(src) if follow else os.lstat(src)
        except FileNotFoundError:
            return "absent"
        except OSError as e:
            res.detail.append(f"{src}: {e.strerror}")
            return "unreadable"
        if not stat.S_ISREG(st.st_mode):
            res.detail.append(f"{src}: not a regular file")
            return "not-regular"
        try:
            with _open_source(src) as fin, open(dst, "xb") as fout:
                h = hashlib.sha256()
                n = 0
                while True:
                    b = fin.read(CHUNK)
                    if not b:
                        break
                    h.update(b)
                    fout.write(b)
                    n += len(b)
        except PermissionError as e:
            res.detail.append(f"{src}: {e.strerror or 'permission denied'}")
            _unlink_quiet(dst)
            return "unreadable"
        except OSError as e:
            res.detail.append(f"{src}: {e.strerror or e}")
            _unlink_quiet(dst)
            return "error"
        # Re-read the source: a file being written while we copied is not a capture.
        try:
            with _open_source(src) as fin:
                again, n2 = sha256_stream(fin)
        except OSError as e:
            res.detail.append(f"{src}: reread failed: {e.strerror or e}")
            return "error"
        if again != h.hexdigest() or n2 != n:
            res.detail.append(f"{src}: changed while it was being copied")
            return "changed"
        try:
            os.chmod(dst, stat.S_IMODE(st.st_mode) & 0o700 | 0o600)
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        self.attrib[arc_rel] = res.id
        self.sources[arc_rel] = {"source": str(src), "mode": oct(stat.S_IMODE(st.st_mode)),
                                 "mtime": _dt.datetime.fromtimestamp(st.st_mtime, _dt.timezone.utc)
                                 .isoformat(timespec="seconds")}
        res.files += 1
        res.bytes += n
        return "ok"

    def _capture_file(self, res: ItemResult, src: Path, arc_rel: str):
        if os.path.islink(src):
            target = os.readlink(src)
            res.symlinks.append({"path": str(src), "target": target})
            res.detail.append(f"{src} is a symlink to {target}; captured its target's bytes")
        res.status = self._copy_one(src, arc_rel, res, follow=True)

    def _capture_tree(self, res: ItemResult, src: Path, arc_base: str, max_bytes: int | None,
                      exclude=()):
        try:
            st = os.lstat(src)
        except FileNotFoundError:
            res.status = "absent"
            return
        except OSError as e:
            res.status = "unreadable"
            res.detail.append(f"{src}: {e.strerror}")
            return
        if stat.S_ISLNK(st.st_mode):
            res.symlinks.append({"path": str(src), "target": os.readlink(src)})
            res.status = "not-regular"
            res.detail.append(f"{src}: tree root is a symlink; not followed")
            return
        if not stat.S_ISDIR(st.st_mode):
            res.status = "not-regular"
            res.detail.append(f"{src}: not a directory")
            return
        plan: list[tuple[Path, str, int]] = []
        problems: list[str] = []

        def onerror(e: OSError):
            problems.append(f"{e.filename}: {e.strerror}")

        total = 0
        excluded = {src / e for e in exclude}
        if (src / "pyvenv.cfg").exists():
            res.status = "ok"
            res.detail.append(f"{src} is a virtual environment: rebuilt, never copied")
            self.warnings.append(f"{res.id}: {src} is a virtual environment; not copied")
            return
        for dirpath, dirnames, filenames in os.walk(src, onerror=onerror, followlinks=False):
            venvs = [d for d in dirnames if (Path(dirpath) / d / "pyvenv.cfg").is_file()
                     and not (Path(dirpath) / d).is_symlink()]
            for d in venvs:
                res.detail.append(f"{Path(dirpath) / d}: virtual environment, not copied")
                self.warnings.append(f"{res.id}: skipped virtual environment {Path(dirpath) / d}")
            dirnames[:] = sorted(d for d in dirnames
                                 if Path(dirpath) / d not in excluded and d not in venvs)
            for name in dirnames:
                p = Path(dirpath) / name
                if p.is_symlink():
                    res.symlinks.append({"path": str(p), "target": os.readlink(p)})
            for name in sorted(filenames):
                p = Path(dirpath) / name
                rel = p.relative_to(src).as_posix()
                try:
                    lst = os.lstat(p)
                except OSError as e:
                    problems.append(f"{p}: {e.strerror}")
                    continue
                if stat.S_ISLNK(lst.st_mode):
                    res.symlinks.append({"path": str(p), "target": os.readlink(p)})
                    continue
                if not stat.S_ISREG(lst.st_mode):
                    self.warnings.append(f"{res.id}: skipped special file {p}")
                    continue
                if not safe_rel(rel) or not _utf8(rel):
                    problems.append(f"{p!r}: name is not valid UTF-8; rename it or copy it "
                                    f"off by hand, then capture again")
                    continue
                plan.append((p, rel, lst.st_size))
                total += lst.st_size
        if max_bytes is not None and total > max_bytes:
            listing = self.dest / "evidence" / "too-large" / f"{res.id}.tsv"
            listing.parent.mkdir(parents=True, exist_ok=True)
            with open(listing, "w", encoding="utf-8", errors="surrogateescape") as fh:
                for p, rel, size in plan:
                    fh.write(f"{size}\t{rel}\n")
            res.status = "too-large"
            res.detail.append(f"{total} bytes exceeds the {max_bytes}-byte limit; listed in "
                              f"evidence/too-large/{res.id}.tsv, NOT copied")
            return
        statuses = []
        for p, rel, _size in plan:
            s = self._copy_one(p, f"{arc_base}/{rel}", res)
            if s != "ok":
                statuses.append(s)
        res.detail.extend(problems)
        if problems or statuses:
            res.status = "partial"
        if res.symlinks:
            self.warnings.append(f"{res.id}: {len(res.symlinks)} symlink(s) recorded, NOT followed; "
                                 f"what they point to is not in this archive")

    def _judge(self, res: ItemResult):
        if res.status == "ok":
            return
        msg = f"{res.id} ({res.cls}): {res.status} - {res.source}"
        if res.cls == "mandatory":
            self.reasons.append(msg)
        elif res.cls == "conditional":
            if res.status == "absent":
                return
            self.reasons.append(msg)
        else:
            if res.status != "absent":
                self.warnings.append(msg)

    def _new(self, item: dict, source: Path) -> ItemResult:
        return ItemResult(
            id=item["id"], cls=item["class"], kind=item["kind"], root=item["root"],
            path=item["path"], restore=item["restore"], source=str(source),
            critical=bool(item.get("critical")), sensitive=bool(item.get("sensitive")),
        )

    # -- the inventory -------------------------------------------------------
    def capture_inventory(self):
        for item in self.inv["items"]:
            root = self.roots[item["root"]]
            src = root / item["path"]
            arc = f"files/{item['root']}/{item['path']}"
            res = self._new(item, src)
            if item["kind"] == "file":
                self._capture_file(res, src, arc)
            else:
                self._capture_tree(res, src, arc, item.get("max_bytes"), item.get("exclude", []))
            self._judge(res)
            self.items.append(res)

    def capture_corpus(self):
        spec = self.inv["corpus"]
        corpus_file = self.roots["config"] / "scripts/regression/corpus.txt"
        try:
            text = corpus_file.read_text(encoding="utf-8")
        except OSError:
            # config.corpus (mandatory) already records the failure.
            return
        for n, abs_path in enumerate(corpus_paths(text)):
            iid = f"{spec.get('item_prefix', 'corpus.')}{n:02d}"
            src = rebase(abs_path, self.inv["operator_home"], self.roots["home"])
            item = {"id": iid, "class": spec["class"], "kind": "file", "root": "home",
                    "path": abs_path, "restore": spec["restore"]}
            res = self._new(item, src if src else Path(abs_path))
            if src is None:
                res.status = "error"
                res.detail.append(f"{abs_path} is not under {self.inv['operator_home']}")
            else:
                self._capture_file(res, src, f"files/corpus/{n:02d}/{src.name}")
            self._judge(res)
            self.items.append(res)

    # -- git -------------------------------------------------------------------
    def _git(self, *args, out: Path | None = None, check=True,
             repo: Path | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", LC_ALL="C", GIT_TERMINAL_PROMPT="0",
                   GIT_PAGER="cat", PAGER="cat")
        cmd = ["git", "-C", str(repo or self.roots["config"]), "-c", "core.quotepath=off",
               "--no-pager", *args]
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "xb") as fh:
                cp = subprocess.run(cmd, stdout=fh, stderr=subprocess.PIPE, env=env)
        else:
            cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if check and cp.returncode != 0:
            raise RuntimeError(f"git {' '.join(args[:2])} failed: "
                               f"{cp.stderr.decode(errors='replace').strip()[:300]}")
        return cp

    def capture_git(self, cfg: Path | None = None, base: str = "git", item_id: str = "git.state",
                    cls: str | None = None):
        spec = self.inv["git"]
        cfg = cfg or self.roots["config"]
        res = ItemResult(id=item_id, cls=cls or spec["class"], kind="git",
                         root="config" if item_id == "git.state" else "extra",
                         path="." if item_id == "git.state" else str(cfg),
                         restore="manual", source=str(cfg))
        g = self.dest / base
        _git = self._git

        def git(*a, **kw):
            return _git(*a, repo=cfg, **kw)
        self._git_repo = git
        try:
            top = git("rev-parse", "--show-toplevel").stdout.decode().strip()
            if Path(top).resolve() != cfg.resolve():
                raise RuntimeError(f"{cfg} is inside {top}, not a checkout root")
            head = git("rev-parse", "HEAD").stdout.decode().strip()
            branch = git("symbolic-ref", "-q", "--short", "HEAD", check=False)
            info = {
                "head": head,
                "branch": branch.stdout.decode().strip() if branch.returncode == 0 else None,
                "describe": git("describe", "--always", "--dirty").stdout.decode().strip(),
            }
            g.mkdir(parents=True, exist_ok=True)
            (g / "head.json").write_text(json.dumps(info, indent=2) + "\n")
            git("status", "--porcelain=v2", "--branch", "--untracked-files=all",
                      out=g / "status-porcelain-v2.txt")
            git("diff", "--cached", "--binary", "--no-color", "--no-ext-diff",
                      "--no-textconv", out=g / "staged.diff")
            git("diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv",
                      out=g / "unstaged.diff")
            git("for-each-ref", "--format=%(objectname) %(refname)", out=g / "refs.txt")
            git("worktree", "list", "--porcelain", out=g / "worktrees.txt")
            git("stash", "list", out=g / "stash.txt")
            git("log", "--branches", "--not", "--remotes", "--format=%H %s",
                      out=g / "unpushed.txt")
            remotes = git("remote", "-v").stdout.decode(errors="replace")
            # Strip any credentials embedded in remote URLs.
            remotes = re.sub(r"(\w+://)[^/@\s]+@", r"\1", remotes)
            (g / "remotes.txt").write_text(remotes)
            bundle = g / "all-refs.bundle"
            git("bundle", "create", str(bundle), "--all")
            git("bundle", "verify", str(bundle))
            # Untracked and relevant ignored files are in no branch: copy them.
            listing = git("ls-files", "-z", "--others", "--exclude-standard").stdout
            for rel in [r.decode("utf-8", "surrogateescape") for r in listing.split(b"\0") if r]:
                self._git_extra(res, cfg, rel, "untracked", base)
            ignored = git("ls-files", "-z", "--others", "--ignored",
                                "--exclude-standard").stdout
            ign_rel = [r.decode("utf-8", "surrogateescape") for r in ignored.split(b"\0") if r]
            (g / "ignored.txt").write_text("".join(f"{r}\n" for r in ign_rel),
                                           errors="surrogateescape")
            pats = spec.get("relevant_ignored", [])
            for rel in ign_rel:
                if any(fnmatch.fnmatchcase(PurePosixPath(rel.rstrip("/")).name, p) for p in pats):
                    self._git_extra(res, cfg, rel, "ignored", base)
            if any(d.startswith(("untracked", "ignored")) for d in res.detail):
                res.status = "partial"
        except (RuntimeError, OSError) as e:
            res.status = "error"
            res.detail.append(str(e))
        # Files git wrote directly (head.json, diffs, bundle) belong to this item.
        if g.is_dir():
            for p in g.rglob("*"):
                if p.is_file():
                    self.attrib.setdefault(p.relative_to(self.dest).as_posix(), item_id)
        self._judge(res)
        self.items.append(res)

    def _git_extra(self, res: ItemResult, cfg: Path, rel: str, kind: str, base: str = "git"):
        """Copy one untracked or ignored path. git lists an untracked nested
        repository as 'dir/': capture it whole, since no branch holds it."""
        is_dir = rel.endswith("/")
        rel = rel.rstrip("/")
        src = cfg / rel
        if not safe_rel(rel) or not _utf8(rel):
            res.detail.append(f"{kind} {rel!r}: name is not valid UTF-8; rename or copy by hand")
            return
        if src.is_symlink():
            res.symlinks.append({"path": str(src), "target": os.readlink(src)})
            self.warnings.append(f"{res.id}: {kind} symlink {rel} recorded, not followed")
            return
        if is_dir or src.is_dir():
            self.warnings.append(f"{res.id}: {kind} directory {rel}/ (nested repository?) "
                                 f"captured whole under {base}/{kind}/")
            sub = ItemResult(id=res.id, cls=res.cls, kind="tree", root="config", path=rel,
                             restore="manual", source=str(src))
            self._capture_tree(sub, src, f"{base}/{kind}/{rel}", None)
            res.files += sub.files
            res.bytes += sub.bytes
            res.symlinks.extend(sub.symlinks)
            if sub.status != "ok":
                res.detail.append(f"{kind} {rel}/: {sub.status}")
                res.detail.extend(sub.detail)
            return
        s = self._copy_one(src, f"{base}/{kind}/{rel}", res)
        if s != "ok":
            res.detail.append(f"{kind} {rel}: {s}")

    # -- operator-declared extras ---------------------------------------------
    def capture_extras(self, extras: list[str], checkouts: list[str]):
        """Paths the operator reconciled before capture (a nondefault
        CONVLATHE_HOME, a job folder outside the Desktop, an editable source
        checkout). Declaring one makes it mandatory."""
        for n, raw in enumerate(extras):
            src = Path(raw)
            iid = f"extra.{n:02d}"
            item = {"id": iid, "class": "mandatory", "kind": "tree", "root": "extra",
                    "path": str(src), "restore": "copy"}
            res = self._new(item, src)
            if not src.is_absolute():
                res.status = "error"
                res.detail.append("--extra needs an absolute path")
            elif src.is_file() and not src.is_symlink():
                res.kind = "file"
                self._capture_file(res, src, f"files/extra/{n:02d}/{src.name}")
            else:
                self._capture_tree(res, src, f"files/extra/{n:02d}/{src.name or 'root'}", None)
            self._judge(res)
            self.items.append(res)
        for n, raw in enumerate(checkouts):
            self.capture_git(Path(raw), base=f"extra-git/{n:02d}", item_id=f"extra-git.{n:02d}",
                             cls="mandatory")

    def check_convlathe(self, reviewed: list[str], extras: list[str], checkouts: list[str],
                        prefixes: list[str] | None = None, environ: dict | None = None):
        """Conversational-Lathe's installer writes its record at
        $CONVLATHE_PREFIX/share/convlathe/install-record.json (default prefix
        ~/.local), with the venv beside it. There is no fixed checkout, and
        CONVLATHE_HOME moves recovery and settings data. For every prefix in
        use (default, $CONVLATHE_PREFIX, --convlathe-prefix) that shows an
        install, the record is captured as its own evidence item and must be
        valid; every absolute path it or the environment names must then be
        covered, declared or reviewed. A path inside a git checkout is
        reconciled at the checkout root. Venvs are never copied."""
        spec = self.inv.get("convlathe")
        if not spec:
            return
        home = self.roots["home"]
        environ = os.environ if environ is None else environ
        prefs: list[Path] = [home / spec["default_prefix"]]
        if environ.get("CONVLATHE_PREFIX"):
            prefs.append(Path(environ["CONVLATHE_PREFIX"]))
        prefs += [Path(x) for x in prefixes or []]
        seen, ordered = set(), []
        for pr in prefs:
            if pr not in seen:
                seen.add(pr)
                ordered.append(pr)
        candidates: dict[str, str] = {}
        for var in spec.get("env", []):
            if environ.get(var):
                candidates[environ[var]] = f"${var}"
        installs, records = [], []
        for n, pr in enumerate(ordered):
            rec = pr / spec["record"]
            evidence = [pr / e for e in spec["prefix_evidence"] if (pr / e).exists()]
            if not evidence and not os.path.lexists(rec):
                continue
            installs.append(str(pr))
            item = {"id": f"convlathe.record.{n:02d}", "class": "mandatory", "kind": "file",
                    "root": "extra", "path": str(rec), "restore": "evidence"}
            res = self._new(item, rec)
            self._capture_file(res, rec, f"files/convlathe/{n:02d}/{rec.name}")
            record = None
            if res.status == "ok":
                try:
                    record = json.loads((self.dest / f"files/convlathe/{n:02d}/{rec.name}")
                                        .read_text(encoding="utf-8"))
                    if not isinstance(record, dict) or not record:
                        raise ValueError("empty or not a JSON object")
                except ValueError as e:
                    res.status = "invalid"
                    res.detail.append(f"{rec}: {e}")
                    record = None
            if res.status != "ok":
                res.detail.append("Conversational-Lathe is installed under this prefix but its "
                                  "install record is unusable: reconcile its install, source and "
                                  "data paths before capture (its installer tolerates a failed doctor)")
            self._judge(res)
            self.items.append(res)
            records.append(str(rec))
            if record is not None:
                for key, val in _abs_strings(record):
                    candidates.setdefault(val, f"{rec.name} {key}")
        data_home = home / spec["data_default"]
        if data_home.exists() and not installs:
            self.reasons.append(
                f"Conversational-Lathe data exists at {data_home} but no install was found under "
                f"{', '.join(str(p) for p in ordered)}: pass its prefix with --convlathe-prefix")
        covered = [home / i["path"] for i in self.inv["items"] if i["root"] == "home"]
        covered += [self.roots["config"]] + [Path(x) for x in extras + checkouts + reviewed]
        unresolved, notes = [], []
        for val, why in sorted(candidates.items()):
            p = Path(val)
            if p.parts[:2] in {("/", d) for d in ("usr", "bin", "lib", "lib64", "proc", "sys", "dev")}:
                continue
            if _is_venv(p):
                notes.append(f"{val} ({why}): virtual environment, rebuilt not copied")
                continue
            if val in records or val in installs:
                # A prefix with a captured record is reconciled through that
                # record; the prefix itself is rebuilt by the installer.
                continue
            if not p.exists():
                notes.append(f"{val} ({why}): does not exist on this system")
                continue
            root = _git_root(p)
            if root is not None:
                if root in [Path(c) for c in checkouts]:
                    continue
                unresolved.append(f"{val} ({why}) is inside the git checkout {root}: "
                                  f"use --extra-checkout {root}")
                continue
            if any(p == c or c in p.parents for c in covered):
                continue
            unresolved.append(f"{val} ({why})")
        for u in unresolved:
            self.reasons.append(f"Conversational-Lathe path not covered: {u}. Declare it with "
                                f"--extra/--extra-checkout, or --reviewed-path if it holds nothing to keep")
        self.convlathe = {"prefixes_checked": [str(p) for p in ordered], "installs": installs,
                          "records": records, "paths": candidates, "notes": notes,
                          "reviewed": reviewed}

    # -- finish ----------------------------------------------------------------
    def finalize(self, failed: list[str]) -> dict:
        running = linuxcnc_running(self.proc_root)
        if running:
            self.reasons.append(
                "LinuxCNC is running (" + ", ".join(running) + "): industry-cam.var is only "
                "written at shutdown, so this capture may hold stale offsets")
        for name in failed:
            self.reasons.append(f"{name} capture FAILED (reported by the caller)")
        ev = self.dest / "evidence"
        if ev.is_dir():
            for marker in sorted(ev.glob("*-FAILED.txt")):
                self.reasons.append(f"failure marker present: evidence/{marker.name}")
        complete = not self.reasons
        if not complete:
            (self.dest / "INCOMPLETE.txt").write_text(
                "THIS ARCHIVE IS INCOMPLETE. It is recovery evidence only and must not be\n"
                "used to authorise a reinstall. Reasons:\n\n"
                + "".join(f"- {r}\n" for r in self.reasons))
        files = []
        for p in sorted(self.dest.rglob("*")):
            if p.is_symlink():
                raise RuntimeError(f"unexpected symlink in staging: {p}")
            if not p.is_file():
                continue
            rel = p.relative_to(self.dest).as_posix()
            if rel in ("manifest.json", "SHA256SUMS"):
                continue
            with open(p, "rb") as fh:
                digest, size = sha256_stream(fh)
            top = rel.split("/", 1)[0]
            item = self.attrib.get(rel) or {
                "network": "network", "system": "system-facts", "evidence": "evidence",
                "git": "git.state", "INCOMPLETE.txt": "marker",
            }.get(top, "other")
            entry = {"path": rel, "sha256": digest, "size": size, "item": item}
            entry.update(self.sources.get(rel) or {"source": None})
            files.append(entry)
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "created": now_iso(),
            "hostname": socket.gethostname(),
            "tool_sha256": sha256_bytes(Path(__file__).read_bytes()),
            "inventory_sha256": self.inv_sha,
            "operator_home": self.inv["operator_home"],
            "roots": {k: str(v) for k, v in self.roots.items()},
            "complete": complete,
            "incomplete_reasons": self.reasons,
            "warnings": self.warnings,
            "linuxcnc_running": running,
            "convlathe": self.convlathe,
            "items": [r.as_dict() for r in self.items],
            "files": files,
        }
        mbytes = (json.dumps(manifest, indent=2, ensure_ascii=True) + "\n").encode()
        (self.dest / "manifest.json").write_bytes(mbytes)
        sums = [f"{f['sha256']}  {f['path']}\n" for f in files]
        sums.append(f"{sha256_bytes(mbytes)}  manifest.json\n")
        (self.dest / "SHA256SUMS").write_text("".join(sums))
        return manifest


def _abs_strings(obj, key=""):
    """Every absolute-path string anywhere in a JSON value, with its key path."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _abs_strings(v, f"{key}.{k}" if key else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _abs_strings(v, f"{key}[{i}]")
    elif isinstance(obj, str) and obj.startswith("/") and "\n" not in obj:
        yield key, obj


def _git_root(p: Path) -> Path | None:
    """The working-tree root containing p, if any (a .git dir or file)."""
    for q in (p, *p.parents):
        if (q / ".git").exists():
            return q
        if q == q.parent:
            break
    return None


def _is_venv(p: Path) -> bool:
    return any((q / "pyvenv.cfg").is_file() for q in (p, *p.parents))


def _utf8(s: str) -> bool:
    try:
        s.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def _unlink_quiet(p: Path):
    try:
        p.unlink()
    except OSError:
        pass


def cmd_capture(a) -> int:
    inv, inv_sha = load_inventory(a.inventory)
    dest = Path(a.dest)
    if not dest.is_dir():
        raise UsageError(f"--dest {dest} must be an existing directory")
    if (dest / "manifest.json").exists():
        raise UsageError(f"{dest} already holds a manifest")
    roots = {"config": Path(a.config), "home": Path(a.home), "system": Path(a.system_root)}
    old = os.umask(0o077)
    try:
        cap = Capturer(dest, roots, inv, inv_sha, Path(a.proc_root))
        cap.capture_inventory()
        cap.capture_corpus()
        cap.capture_git()
        cap.capture_extras(a.extra or [], a.extra_checkout or [])
        cap.check_convlathe(a.reviewed_path or [], a.extra or [], a.extra_checkout or [],
                            a.convlathe_prefix or [])
        m = cap.finalize(a.failed or [])
    finally:
        os.umask(old)
    ok = sum(1 for i in m["items"] if i["status"] == "ok")
    print(f"Captured {len(m['files'])} files; {ok}/{len(m['items'])} inventory items ok.")
    for w in m["warnings"]:
        print(f"  warning: {w}")
    if not m["complete"]:
        print("INCOMPLETE:", file=sys.stderr)
        for r in m["incomplete_reasons"]:
            print(f"  - {r}", file=sys.stderr)
        return EXIT_INCOMPLETE
    return EXIT_OK


# --------------------------------------------------------------------- verify

class ArchiveReader:
    """Read every regular file of an archive (tarball or directory) into a
    {relpath: (sha256, size)} map without extracting anything. Records unsafe
    or unexpected members as problems instead of following them."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.top: str | None = None
        self.files: dict[str, tuple[str, int]] = {}
        self.problems: list[str] = []
        self._content: dict[str, bytes] = {}

    KEEP = ("manifest.json", "SHA256SUMS", "INCOMPLETE.txt", "git/head.json",
            "files/config/scripts/regression/corpus.txt", "network/SHA256SUMS")

    def _want(self, rel: str) -> bool:
        return rel in self.KEEP or rel.startswith("git/") and rel.endswith(".diff") \
            or rel == "git/all-refs.bundle" or rel.endswith(("tool.tbl", ".var"))

    def read(self):
        if self.path.is_dir():
            self._read_dir()
        else:
            self._read_tar()
        return self

    def _read_dir(self):
        self.top = self.path.name
        for dirpath, dirnames, filenames in os.walk(self.path, followlinks=False):
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                rel = p.relative_to(self.path).as_posix()
                st = os.lstat(p)
                if stat.S_ISDIR(st.st_mode):
                    continue
                if not stat.S_ISREG(st.st_mode):
                    self.problems.append(f"{rel}: not a regular file (symlink or special)")
                    continue
                try:
                    with open(p, "rb") as fh:
                        data = fh.read() if self._want(rel) else None
                        if data is None:
                            digest, size = sha256_stream(fh)
                        else:
                            digest, size = sha256_bytes(data), len(data)
                except OSError as e:
                    self.problems.append(f"{rel}: unreadable ({e.strerror})")
                    continue
                self.files[rel] = (digest, size)
                if data is not None:
                    self._content[rel] = data

    def _read_tar(self):
        try:
            tf = tarfile.open(self.path, "r:*")
        except (tarfile.TarError, OSError, EOFError) as e:
            self.problems.append(f"archive cannot be opened: {e}")
            return
        try:
            for m in tf:
                name = m.name
                while name.startswith("./"):
                    name = name[2:]
                name = name.rstrip("/")
                if not name:
                    continue
                if name.startswith("/") or ".." in name.split("/") or "\\" in name:
                    self.problems.append(f"{m.name}: unsafe member path")
                    continue
                top, _, rel = name.partition("/")
                if self.top is None:
                    self.top = top
                elif top != self.top:
                    self.problems.append(f"{m.name}: outside the single top directory {self.top}")
                    continue
                if m.isdir():
                    continue
                if not m.isreg():
                    self.problems.append(f"{m.name}: not a regular file (symlink, link or special)")
                    continue
                if not rel:
                    self.problems.append(f"{m.name}: file at archive top level")
                    continue
                if rel in self.files:
                    self.problems.append(f"{rel}: duplicate member")
                    continue
                fh = tf.extractfile(m)
                if self._want(rel):
                    data = fh.read()
                    digest, size = sha256_bytes(data), len(data)
                    self._content[rel] = data
                else:
                    digest, size = sha256_stream(fh)
                if size != m.size:
                    self.problems.append(f"{rel}: truncated member")
                self.files[rel] = (digest, size)
        except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
            self.problems.append(f"archive is damaged or truncated: {e}")
        finally:
            tf.close()

    def content(self, rel: str) -> bytes | None:
        return self._content.get(rel)


@dataclass
class Verdict:
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    manifest: dict | None = None
    reader: ArchiveReader | None = None

    @property
    def passed(self) -> bool:
        return not self.failures

    def as_dict(self) -> dict:
        m = self.manifest or {}
        return {"passed": self.passed, "failures": self.failures, "warnings": self.warnings,
                "archive_top": self.reader.top if self.reader else None,
                "manifest_complete": m.get("complete"), "files": len(m.get("files", []))}


def _check_sidecar(path: Path, v: Verdict, require: bool):
    side = Path(str(path) + ".sha256")
    if not side.is_file():
        (v.failures if require else v.warnings).append(
            f"no {side.name} beside the archive: its digest cannot be checked against the capture")
        return
    want = side.read_text().split()[0] if side.read_text().split() else ""
    with open(path, "rb") as fh:
        got, _ = sha256_stream(fh)
    if want != got:
        v.failures.append(f"archive SHA-256 {got} does not match {side.name} ({want})")


def verify(path: Path, inventory: dict, inventory_sha: str, require_sidecar=False) -> Verdict:
    v = Verdict()
    path = Path(path)
    if not path.exists():
        v.failures.append(f"{path}: does not exist")
        return v
    if path.is_file():
        _check_sidecar(path, v, require_sidecar)
        if "INCOMPLETE" in path.name:
            v.failures.append(f"archive name marks it INCOMPLETE: {path.name}")
    r = ArchiveReader(path).read()
    v.reader = r
    v.failures.extend(r.problems)
    if r.top is not None and not r.top.startswith("lathe-state-"):
        v.failures.append(f"top directory {r.top!r} is not a lathe-state capture")
    raw = r.content("manifest.json")
    if raw is None:
        v.failures.append("manifest.json is missing: nothing in this archive can be trusted")
        return v
    try:
        m = json.loads(raw)
    except ValueError as e:
        v.failures.append(f"manifest.json does not parse: {e}")
        return v
    v.manifest = m
    if m.get("schema") != MANIFEST_SCHEMA:
        v.failures.append(f"manifest schema {m.get('schema')!r} is not {MANIFEST_SCHEMA}")
        return v

    # 1. Completeness as the capture saw it. Any one of these blocks readiness.
    if m.get("complete") is not True:
        v.failures.append("manifest records the capture as INCOMPLETE")
    for reason in m.get("incomplete_reasons") or []:
        v.failures.append(f"capture reported: {reason}")
    if "INCOMPLETE.txt" in r.files:
        v.failures.append("INCOMPLETE.txt marker present")
    for rel in r.files:
        if rel.startswith("evidence/") and rel.endswith("-FAILED.txt"):
            v.failures.append(f"failure marker present: {rel}")

    # 2. Every byte matches; nothing missing, nothing extra.
    listed = {}
    for f in m.get("files", []):
        p = f.get("path", "")
        if not safe_rel(p) or p in listed:
            v.failures.append(f"manifest entry {p!r} is unsafe or duplicated")
            continue
        listed[p] = f
    for p, f in listed.items():
        got = r.files.get(p)
        if got is None:
            v.failures.append(f"{p}: listed in manifest, missing from archive")
        elif got[1] != f.get("size"):
            v.failures.append(f"{p}: size {got[1]} != manifest {f.get('size')}")
        elif got[0] != f.get("sha256"):
            v.failures.append(f"{p}: SHA-256 does not match the manifest (damaged)")
    for p in r.files:
        if p not in listed and p not in ("manifest.json", "SHA256SUMS"):
            v.failures.append(f"{p}: in archive but not in manifest")

    # 3. SHA256SUMS agrees with what is actually there, manifest included.
    sums = r.content("SHA256SUMS")
    if sums is None:
        v.failures.append("SHA256SUMS is missing")
    else:
        seen = set()
        for line in sums.decode(errors="replace").splitlines():
            parts = line.split("  ", 1)
            if len(parts) != 2:
                v.failures.append(f"SHA256SUMS: malformed line {line[:60]!r}")
                continue
            digest, p = parts
            seen.add(p)
            got = r.files.get(p)
            if got is None or got[0] != digest:
                v.failures.append(f"SHA256SUMS: {p} does not match")
        for p in r.files:
            if p != "SHA256SUMS" and p not in seen:
                v.failures.append(f"SHA256SUMS: {p} not listed")

    # 4. Independent check against the verifier's own reviewed inventory.
    if m.get("inventory_sha256") != inventory_sha:
        v.failures.append("archive was captured against a different inventory than the one "
                          "this verifier was given; re-capture with the reviewed inventory")
    items = {i.get("id"): i for i in m.get("items", [])}
    by_item: dict[str, int] = {}
    for p, f in listed.items():
        if p in r.files and r.files[p][0] == f.get("sha256"):
            by_item[f.get("item")] = by_item.get(f.get("item"), 0) + 1

    def require(iid: str, cls: str, what: str):
        it = items.get(iid)
        if it is None:
            v.failures.append(f"{iid}: required by the inventory but absent from the manifest")
            return
        st = it.get("status")
        if cls == "mandatory" and st != "ok":
            v.failures.append(f"{iid}: mandatory {what} has status {st!r}")
        elif cls == "conditional" and st not in ("ok", "absent"):
            v.failures.append(f"{iid}: conditional {what} has status {st!r}")
        elif cls == "optional" and st not in ("ok", "absent"):
            v.warnings.append(f"{iid}: optional {what} has status {st!r}")
        if st == "ok" and it.get("kind") != "git" and by_item.get(iid, 0) != it.get("files"):
            v.failures.append(f"{iid}: manifest claims {it.get('files')} file(s), "
                              f"{by_item.get(iid, 0)} verified in the archive")
        if st == "ok" and it.get("kind") == "file" and by_item.get(iid, 0) != 1:
            v.failures.append(f"{iid}: expected exactly one verified file")

    for item in inventory["items"]:
        require(item["id"], item["class"], item["kind"])

    corpus_raw = r.content("files/config/scripts/regression/corpus.txt")
    if corpus_raw is not None:
        prefix = inventory["corpus"].get("item_prefix", "corpus.")
        paths = corpus_paths(corpus_raw.decode("utf-8", "replace"))
        for n, abs_path in enumerate(paths):
            iid = f"{prefix}{n:02d}"
            it = items.get(iid)
            if it is not None and it.get("path") != abs_path:
                v.failures.append(f"{iid}: manifest names {it.get('path')!r}, corpus.txt names {abs_path!r}")
            require(iid, inventory["corpus"]["class"], f"regression input {abs_path}")
        wanted = {f"{prefix}{n:02d}" for n in range(len(paths))}
        for i in items:
            if i.startswith(prefix) and i not in wanted:
                v.failures.append(f"{i}: corpus item not named by corpus.txt")

    require("git.state", inventory["git"]["class"], "git state")
    for iid, it in items.items():
        if iid.startswith(("extra.", "extra-git.", "convlathe.record.")):
            require(iid, "mandatory", f"declared extra {it.get('path')}")
    for f in ("git/head.json", "git/status-porcelain-v2.txt", "git/staged.diff",
              "git/unstaged.diff", "git/all-refs.bundle", "git/stash.txt", "git/unpushed.txt"):
        if f not in r.files:
            v.failures.append(f"{f}: missing")

    # 5. Network evidence: present, and internally consistent.
    net = r.content("network/SHA256SUMS")
    keyfiles = [p for p in r.files if p.startswith("network/keyfiles/")]
    ports = [p for p in r.files if p.startswith("network/ports/")]
    if "network/profile-map.tsv" not in r.files:
        v.failures.append("network/profile-map.tsv missing: network capture did not complete")
    if net is None:
        v.failures.append("network/SHA256SUMS missing")
    else:
        named = set()
        for line in net.decode(errors="replace").splitlines():
            parts = line.split("  ", 1)
            if len(parts) != 2:
                v.failures.append("network/SHA256SUMS malformed")
                continue
            named.add("network/" + parts[1])
            got = r.files.get("network/" + parts[1])
            if got is None or got[0] != parts[0]:
                v.failures.append(f"network/{parts[1]}: does not match network/SHA256SUMS")
        for k in keyfiles:
            if k not in named:
                v.failures.append(f"{k}: not in network/SHA256SUMS")
    if len(keyfiles) < 2:
        v.failures.append(f"network: {len(keyfiles)} keyfile(s); the Mesa and shop profiles need 2")
    if len(ports) < 2:
        v.failures.append(f"network: {len(ports)} port record(s); both wired interfaces need one")

    for w in m.get("warnings") or []:
        v.warnings.append(f"capture warning: {w}")
    return v


def _print_verdict(v: Verdict, path: Path):
    print(f"Archive: {path}")
    if v.manifest:
        m = v.manifest
        print(f"Captured {m.get('created')} on {m.get('hostname')}; "
              f"{len(m.get('files', []))} files, complete={m.get('complete')}")
    for w in v.warnings:
        print(f"  warning: {w}")
    for f in v.failures:
        print(f"  FAIL: {f}")
    print("VERIFIED: every check passed." if v.passed else
          f"NOT VERIFIED: {len(v.failures)} failure(s). This archive does not satisfy migration readiness.")


def cmd_verify(a) -> int:
    inv, inv_sha = load_inventory(a.inventory)
    v = verify(Path(a.archive), inv, inv_sha, a.require_sidecar)
    _print_verdict(v, Path(a.archive))
    if a.json:
        Path(a.json).write_text(json.dumps(v.as_dict(), indent=2) + "\n")
    return EXIT_OK if v.passed else EXIT_FAIL


# --------------------------------------------------------------- restore plan

TOOL_RE = re.compile(r"^\s*T(\d+)\b")


def tool_rows(text: str) -> dict[int, str]:
    rows = {}
    for line in text.splitlines():
        m = TOOL_RE.match(line)
        if m:
            rows[int(m.group(1))] = line.split(";", 1)[0].strip()
    return rows


def var_params(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit():
            out[parts[0]] = parts[1]
    return out


def _target_for(item: dict, f: dict, roots: dict[str, Path], operator_home: str,
                captured_home: str | None = None) -> Path | None:
    if item["id"].startswith("corpus."):
        return rebase(item["path"], operator_home, roots["home"])
    if item["id"].startswith("convlathe.record."):
        n = item["id"].rsplit(".", 1)[1]
        src = Path(item["path"])
        if f["path"] != f"files/convlathe/{n}/{src.name}":
            return None
        return rebase(str(src), captured_home or operator_home, roots["home"]) or \
            roots["system"] / str(src).lstrip("/")
    if item["id"].startswith("extra."):
        n = item["id"].split(".", 1)[1]
        src = Path(item["path"])
        prefix = f"files/extra/{n}/{src.name or 'root'}"
        if not f["path"].startswith(prefix):
            return None
        tail = f["path"][len(prefix):].lstrip("/")
        base = rebase(str(src), captured_home or operator_home, roots["home"]) or \
            roots["system"] / str(src).lstrip("/")
        return base / tail if tail else base
    root = item["root"]
    prefix = f"files/{root}/"
    if not f["path"].startswith(prefix):
        return None
    return roots[root] / f["path"][len(prefix):]


def _linked_component(target: Path) -> Path | None:
    """The first symlink among target's directory components, from the
    filesystem root down. A restore through a linked directory would land on
    whatever disk the link points at, so a match there proves nothing."""
    p = Path(os.path.abspath(target))
    for q in reversed(p.parents):
        try:
            if stat.S_ISLNK(os.lstat(q).st_mode):
                return q
        except FileNotFoundError:
            return None
        except OSError:
            return q
    return None


def _compare(target: Path, want_sha: str) -> tuple[str, str | None]:
    link = _linked_component(target)
    if link is not None:
        return "conflict-symlink-parent", None
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return "create", None
    except OSError as e:
        return "unreadable", None
    if stat.S_ISLNK(st.st_mode):
        return "conflict-symlink", None
    if not stat.S_ISREG(st.st_mode):
        return "conflict-not-file", None
    try:
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            got, _ = sha256_stream(fh)
    except OSError:
        return "unreadable", None
    return ("identical" if got == want_sha else "differs"), got


def _git_rehearsal(r: ArchiveReader, roots: dict[str, Path]) -> dict:
    """Clone the captured bundle into a private temp dir, check out the captured
    HEAD and re-apply the staged then unstaged diffs. Touches nothing else."""
    out: dict = {"ok": False, "steps": []}
    head_raw, bundle = r.content("git/head.json"), r.content("git/all-refs.bundle")
    if head_raw is None or bundle is None:
        out["steps"].append("git state not in archive")
        return out
    head = json.loads(head_raw)
    out["captured_head"], out["captured_branch"] = head.get("head"), head.get("branch")
    env = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
    with tempfile.TemporaryDirectory(prefix="lathe-restore-rehearsal-") as tmp:
        t = Path(tmp)
        (t / "all.bundle").write_bytes(bundle)
        for name in ("staged.diff", "unstaged.diff"):
            (t / name).write_bytes(r.content(f"git/{name}") or b"")

        def run(*args, cwd=None) -> bool:
            cp = subprocess.run(["git", *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
            out["steps"].append(f"git {' '.join(args[:3])}: "
                                f"{'ok' if cp.returncode == 0 else 'FAILED ' + cp.stderr.decode(errors='replace').strip()[:200]}")
            return cp.returncode == 0

        wt = t / "wt"
        if not run("clone", "-q", "--no-checkout", str(t / "all.bundle"), str(wt)):
            return out
        if not run("-c", "advice.detachedHead=false", "checkout", "-q", head["head"], cwd=wt):
            return out
        for name, extra in (("staged.diff", ["--index"]), ("unstaged.diff", [])):
            if (t / name).stat().st_size and not run("apply", *extra, str(t / name), cwd=wt):
                return out
        out["ok"] = True
    tgt = roots["config"]
    if (tgt / ".git").exists():
        cp = subprocess.run(["git", "-C", str(tgt), "rev-parse", "HEAD"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out["target_head"] = cp.stdout.decode().strip() if cp.returncode == 0 else None
    return out


def restore_plan(path: Path, inventory: dict, inv_sha: str, roots: dict[str, Path],
                 evidence_only=False, include_evidence=False, require_sidecar=False,
                 deploy_commit: str | None = None) -> dict:
    v = verify(path, inventory, inv_sha, require_sidecar)
    plan: dict = {"archive": str(path), "verified": v.passed, "verify_failures": v.failures,
                  "evidence_only": not v.passed, "targets": {k: str(p) for k, p in roots.items()},
                  "entries": [], "tool_table": None, "var": None, "git": None}
    if not v.passed and not evidence_only:
        return plan
    m, r = v.manifest or {}, v.reader
    items = {i["id"]: i for i in m.get("items", [])}
    # The restore mode is the verifier's reviewed inventory's, not the archive's.
    reviewed = {i["id"]: i for i in inventory["items"]}
    oh = m.get("operator_home", inventory["operator_home"])
    deploy = _deploy_state(roots["config"], deploy_commit)
    plan["deploy"] = {k: v for k, v in deploy.items() if k != "tracked"}
    overrides = {i["path"] for i in inventory["items"]
                 if i["root"] == "config" and i.get("overrides_deploy")}
    for f in m.get("files", []):
        item = items.get(f.get("item"))
        if item is None or item.get("kind") == "git" or item["id"].startswith("extra-git."):
            continue
        rv = reviewed.get(item["id"], {})
        mode = rv.get("restore", item["restore"])
        if mode == "evidence" and not include_evidence:
            continue
        target = _target_for(item, f, roots, oh, (m.get("roots") or {}).get("home"))
        if target is None:
            continue
        # Ownership is decided by DESTINATION: anything landing inside the
        # target checkout that the deploy commit's tree owns is held at the
        # deploy commit, whichever item (an --extra included) carries it.
        # Only a reviewed inventory override of that exact path is copied.
        rel = _under(target, roots["config"])
        if rel is not None and mode in ("copy", "deploy"):
            if rel in deploy["tracked"]:
                if not (rel in overrides and rv.get("overrides_deploy")
                        and item.get("root") == "config"):
                    mode = "deploy"
        action, got = _compare(target, f["sha256"])
        entry = {"item": item["id"], "restore": mode, "critical": item.get("critical", False),
                 "archive_path": f["path"], "target": str(target), "action": action,
                 "archive_sha256": f["sha256"], "target_sha256": got,
                 "size": f.get("size"), "mode": f.get("mode")}
        if rel is not None and mode == "copy" and deploy["commit"] is None:
            # Inside the checkout, but the deploy tree could not be read, so
            # nobody can say this file is not D2's: fail closed.
            entry["ownership_unverified"] = True
        if mode == "deploy":
            entry["archive_action"] = action
            entry["action"] = _deploy_action(roots["config"], rel, action, deploy)
            entry["live_differs_from_deploy"] = (entry["action"] == "matches-deploy"
                                                  and action == "differs")
        plan["entries"].append(entry)
        if r is None:
            continue
        # Semantic diffs read the target only when it is a verified regular
        # file reached through no linked directory.
        readable = target if action in ("identical", "differs") else None
        if f["path"].endswith("tool.tbl") and item["id"] == "config.tool-table":
            plan["tool_table"] = _tool_diff(r.content(f["path"]), readable)
            plan["tool_table"]["target_action"] = action
        if f["path"].endswith(".var") and item["id"] == "config.var":
            plan["var"] = _var_diff(r.content(f["path"]), readable)
            plan["var"]["target_action"] = action
    # Two archive files restored onto one destination is ambiguous: refuse
    # both, unless they are the same bytes under the same rule from the
    # reviewed inventory (a corpus input is also inside its Desktop tree). An
    # operator --extra may never alias another item's destination.
    by_target: dict[str, list] = {}
    for e in plan["entries"]:
        by_target.setdefault(os.path.abspath(e["target"]), []).append(e)
    for dup in (v for v in by_target.values() if len(v) > 1):
        same = (len({d["archive_sha256"] for d in dup}) == 1
                and len({d["restore"] for d in dup}) == 1
                and not any(d["item"].startswith("extra.") for d in dup))
        if same:
            continue
        for e in dup:
            e["action"] = "conflict-duplicate-destination"
            e["duplicates"] = [d["item"] for d in dup]
    for item in m.get("items", []):
        for link in item.get("symlinks") or []:
            plan["entries"].append({"item": item["id"], "restore": item.get("restore"),
                                    "critical": False, "archive_path": None,
                                    "target": link.get("path"), "action": "symlink-not-captured",
                                    "archive_sha256": None, "target_sha256": None,
                                    "link_target": link.get("target")})
    if r is not None:
        plan["git"] = _git_rehearsal(r, roots)
    return plan


def _git_out(repo: Path, *args) -> str | None:
    env = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    cp = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return cp.stdout.decode("utf-8", "surrogateescape") if cp.returncode == 0 else None


FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def _deploy_state(cfg: Path, pinned: str | None) -> dict:
    """The deploy commit the target checkout is judged against, and the files
    its TREE owns (git ls-tree on the commit, never the index, so a staged
    removal cannot hand a file back to the archive).

    pinned is the full D2 SHA from the independent readiness record. With it,
    HEAD must equal it and every blob comes from it. Without it the plan is
    diagnostic only: judged against HEAD and marked unpinned."""
    st = {"checkout": str(cfg), "pinned": pinned, "head": None, "commit": None,
          "tracked": set(), "error": None}
    if pinned is not None and not FULL_SHA.match(pinned):
        st["error"] = f"--deploy-commit {pinned!r} is not a full 40-hex commit"
        return st
    if _linked_component(cfg / ".git") is not None or not (cfg / ".git").exists():
        st["error"] = f"{cfg} is not a git checkout (or is reached through a link)"
        return st
    h = _git_out(cfg, "rev-parse", "--verify", "HEAD^{commit}")
    st["head"] = h.strip() if h else None
    if st["head"] is None:
        st["error"] = "cannot read the target checkout's HEAD"
        return st
    if pinned is not None and st["head"] != pinned:
        st["error"] = f"target HEAD {st['head']} is not the approved deploy commit {pinned}"
        return st
    commit = pinned or st["head"]
    ls = _git_out(cfg, "ls-tree", "-r", "-z", "--name-only", "--full-tree", commit)
    if ls is None:
        st["error"] = f"cannot list the tree of {commit}"
        return st
    st["commit"] = commit
    st["tracked"] = {x for x in ls.split("\0") if x}
    return st


def _deploy_action(cfg: Path, rel: str | None, action: str, deploy: dict) -> str:
    """For a file the deploy commit owns, the target must equal that commit's
    blob (I3), whatever the archived live copy says. Fails closed."""
    if action.startswith("conflict") or action == "unreadable":
        return action
    if deploy["commit"] is None or rel is None:
        return "deploy-unverifiable"
    if action == "create":
        return "deploy-missing"
    want = _git_out(cfg, "rev-parse", "--verify", f"{deploy['commit']}:{rel}")
    got = _git_out(cfg, "hash-object", "--", rel)
    if want is None or got is None:
        return "deploy-unverifiable"
    if got.strip() != want.strip():
        return "deploy-modified"
    return "matches-deploy" if deploy["pinned"] else "matches-head-unpinned"


def _under(target: Path, root: Path) -> str | None:
    """target's path relative to root, if it lies inside it (lexically)."""
    t, r = os.path.abspath(target), os.path.abspath(root)
    if t == r or not t.startswith(r.rstrip("/") + "/"):
        return None
    return os.path.relpath(t, r).replace(os.sep, "/")


def _read_text(p: Path) -> str | None:
    try:
        with open(p, "rb") as fh:
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return None


def _tool_diff(archived: bytes | None, target: Path | None) -> dict:
    a = tool_rows((archived or b"").decode("utf-8", "replace"))
    t_text = _read_text(target) if target is not None else None
    t = tool_rows(t_text) if t_text is not None else {}
    changes = []
    for n in sorted(set(a) | set(t)):
        if a.get(n) != t.get(n):
            changes.append({"tool": n, "archive": a.get(n), "target": t.get(n)})
    return {"archive_tools": sorted(a), "target_tools": sorted(t), "changed": changes,
            "target_present": t_text is not None}


def _var_diff(archived: bytes | None, target: Path | None) -> dict:
    a = var_params((archived or b"").decode("utf-8", "replace"))
    t_text = _read_text(target) if target is not None else None
    t = var_params(t_text) if t_text is not None else {}
    changed = sorted((k for k in set(a) | set(t) if a.get(k) != t.get(k)), key=int)
    return {"archive_params": len(a), "target_params": len(t), "changed": changed[:200],
            "changed_count": len(changed), "target_present": t_text is not None}


STRICT_OK = ("identical", "matches-deploy")


def strict_failures(p: dict) -> list[str]:
    """Forensic comparison: every restorable file byte-equal to the archive,
    every deploy-owned file equal to the PINNED deploy commit. Nothing waived."""
    out = []
    for e in p["entries"]:
        if e["action"] not in STRICT_OK or e.get("ownership_unverified"):
            out.append(f"{e['action']}{' (ownership unverified)' if e.get('ownership_unverified') else ''}"
                       f" [{e['restore']}] {e['target']}")
    return out


SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def _no_duplicate_keys(pairs):
    keys = [k for k, _ in pairs]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise UsageError(f"--dispositions: duplicate key(s) {', '.join(dup)} in one entry")
    return dict(pairs)


def _nonblank(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def load_dispositions(path: Path | None) -> list[dict]:
    """Reviewed, signed-off differences. Each entry names the target, the
    exact target SHA-256 reviewed (or null for an absent target / recorded
    symlink), a reason and who decided. A disposition never changes a file.
    Malformed, blank or duplicate entries are refused, never coerced."""
    if path is None:
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"),
                          object_pairs_hook=_no_duplicate_keys)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UsageError(f"--dispositions: cannot read {path}: {exc}")
    if not isinstance(data, list):
        raise UsageError("--dispositions must be a JSON list")
    seen: set[str] = set()
    for i, d in enumerate(data):
        if not isinstance(d, dict) or set(d) != {"target", "target_sha256", "reason", "by"}:
            raise UsageError(f"disposition {i}: needs exactly target, target_sha256, reason and by")
        for k in ("target", "reason", "by"):
            if not _nonblank(d[k]):
                raise UsageError(f"disposition {i}: {k} must be a non-blank string")
        if not os.path.isabs(d["target"]):
            raise UsageError(f"disposition {i}: target must be an absolute path")
        sha = d["target_sha256"]
        if sha is not None and not (isinstance(sha, str) and SHA256_HEX.match(sha)):
            raise UsageError(f"disposition {i}: target_sha256 must be null or 64 lowercase hex")
        t = os.path.abspath(d["target"])
        if t in seen:
            raise UsageError(f"disposition {i}: duplicate target {t}")
        seen.add(t)
    return data


def qualify(p: dict, dispositions: list[dict]) -> dict:
    """The qualification outcome (distinct from the strict forensic one):
    copy files identical and deploy files equal to the pinned D2, exactly;
    a manual-item difference, a recorded symlink or a live file that D2
    differs from passes only with an explicit disposition of that exact
    target state. The archive must have verified and its Git state must
    have re-applied in the rehearsal: an evidence-only inspection never
    qualifies. Evidence items are not judged."""
    failures, accepted = [], []
    if not p.get("verified") or p.get("evidence_only"):
        failures.append("archive failed verification (evidence only): not a restore source")
    g = p.get("git")
    if g is None:
        failures.append("git rehearsal did not run: the checkout state is unproven")
    elif not g.get("ok"):
        failures.append("git rehearsal FAILED: the captured checkout state does not re-apply")
    d = p.get("deploy") or {}
    if not d.get("pinned"):
        failures.append("no approved deploy commit given (--deploy-commit): not a qualification")
    if d.get("error"):
        failures.append(f"deploy commit: {d['error']}")
    disp = {(os.path.abspath(x["target"]), x.get("target_sha256")): x for x in dispositions}
    used = set()

    def disposed(e, why) -> bool:
        key = (os.path.abspath(e["target"]), e.get("target_sha256"))
        if key in disp:
            used.add(key)
            accepted.append({"target": e["target"], "item": e["item"], "was": why,
                             "reason": disp[key]["reason"], "by": disp[key]["by"]})
            return True
        return False

    for e in p["entries"]:
        mode, act = e["restore"], e["action"]
        if mode == "evidence":
            continue
        if e.get("ownership_unverified"):
            failures.append(f"ownership unverified: {e['target']}")
        elif act == "symlink-not-captured":
            if not disposed(e, act):
                failures.append(f"recorded symlink needs a disposition: {e['target']}")
        elif mode == "copy":
            if act != "identical":
                failures.append(f"{act} [copy] {e['target']}")
        elif mode == "deploy":
            if act != "matches-deploy":
                failures.append(f"{act} [deploy] {e['target']}")
            elif e.get("live_differs_from_deploy") and not disposed(e, "live-differs"):
                failures.append(f"live file differs from D2, needs a disposition: {e['target']}")
        elif mode == "manual":
            if act == "identical":
                continue
            if act.startswith("conflict") or act == "unreadable":
                failures.append(f"{act} [manual] {e['target']}")
            elif not disposed(e, act):
                failures.append(f"{act} [manual] needs a disposition: {e['target']}")
    stale = [k[0] for k in disp if k not in used]
    for t in stale:
        failures.append(f"disposition matches no current difference (stale or wrong hash): {t}")
    return {"passed": not failures, "failures": failures, "accepted": accepted}


def _print_plan(p: dict):
    print(f"Restore plan (DRY RUN - nothing is written) for {p['archive']}")
    for k, t in p["targets"].items():
        print(f"  target {k}: {t}")
    if not p["verified"]:
        print("ARCHIVE FAILED VERIFICATION:")
        for f in p["verify_failures"]:
            print(f"  FAIL: {f}")
        if not p["entries"]:
            print("No plan: an unverified archive is not a restore source. "
                  "Use --evidence-only to inspect it as evidence.")
            return
        print("*** EVIDENCE ONLY: this plan may not be used for a restore. ***")
    d = p.get("deploy") or {}
    if d.get("error"):
        print(f"Deploy commit: UNVERIFIED - {d['error']}")
    elif d.get("pinned"):
        print(f"Deploy commit: {d['commit']} (pinned, target HEAD matches)")
    else:
        print(f"Deploy commit: {d.get('commit')} = target HEAD, UNPINNED (diagnostic only; "
              f"pass --deploy-commit to judge against the approved D2)")
    counts: dict[str, int] = {}
    for e in p["entries"]:
        counts[e["action"]] = counts.get(e["action"], 0) + 1
        if e.get("live_differs_from_deploy"):
            print(f"  {'live-differs':<18} [deploy] {e['target']}  (the captured live file "
                  f"differs from the deploy commit: confirm D2 explains it; NOT copied back)")
        if e["action"] not in STRICT_OK or e.get("ownership_unverified"):
            flag = " CRITICAL" if e["critical"] else ""
            print(f"  {e['action']:<18} [{e['restore']}]{flag} {e['target']}")
    print("Summary: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    tt = p.get("tool_table")
    if tt and tt.get("target_action") not in ("identical", "differs"):
        print(f"Tool table: target NOT compared ({tt.get('target_action')}); "
              f"archive holds tools {tt['archive_tools']}")
    elif tt:
        if not tt["changed"]:
            print("Tool table: every tool row identical.")
        for c in tt["changed"]:
            print(f"  tool T{c['tool']}: archive {c['archive']!r}  target {c['target']!r}")
    var = p.get("var")
    if var and var.get("target_action") not in ("identical", "differs"):
        print(f"Parameter file: target NOT compared ({var.get('target_action')})")
    elif var and var["changed_count"]:
        print(f"Parameter file: {var['changed_count']} parameter(s) differ: "
              f"{', '.join(var['changed'][:20])}{' ...' if var['changed_count'] > 20 else ''}")
    g = p.get("git")
    if g:
        print(f"Git rehearsal: {'OK' if g['ok'] else 'FAILED'}; captured "
              f"{g.get('captured_branch') or '(detached)'} @ {g.get('captured_head')}"
              + (f"; target checkout @ {g['target_head']}" if g.get("target_head") else ""))
        for s in g["steps"]:
            print(f"  {s}")


def cmd_restore_plan(a) -> int:
    inv, inv_sha = load_inventory(a.inventory)
    roots = {"config": Path(a.config), "home": Path(a.home), "system": Path(a.system_root)}
    if a.qualify and not a.deploy_commit:
        raise UsageError("--qualify needs --deploy-commit (the approved D2, full SHA)")
    disp = load_dispositions(Path(a.dispositions) if a.dispositions else None)
    p = restore_plan(Path(a.archive), inv, inv_sha, roots, a.evidence_only,
                     a.include_evidence, a.require_sidecar, a.deploy_commit)
    # Decide every verdict before anything is printed or written, so stdout,
    # the JSON and the exit code can never disagree.
    base_ok = p["verified"] and not p.get("evidence_only") and \
        (p["git"] is None or p["git"]["ok"])
    strict = strict_failures(p) if a.expect_identical else None
    q = qualify(p, disp) if a.qualify else None
    if q is not None:
        p["qualification"] = q
    if not base_ok:
        rc = EXIT_FAIL
    elif (strict or (q is not None and not q["passed"])):
        rc = EXIT_DIFF
    else:
        rc = EXIT_OK
    if a.expect_identical:
        p["strict"] = {"passed": rc == EXIT_OK, "failures": strict or []}
    p["exit_code"] = rc
    _print_plan(p)
    if q is not None:
        for x in q["accepted"]:
            print(f"  disposed: {x['was']} {x['target']} - {x['reason']} ({x['by']})")
        for f in q["failures"]:
            print(f"  NOT QUALIFIED: {f}")
        print("QUALIFIED: restore matches the archive and the approved deploy commit."
              if q["passed"] and rc == EXIT_OK else "NOT QUALIFIED.")
    if a.json:
        Path(a.json).write_text(json.dumps(p, indent=2) + "\n")
    return rc


# ------------------------------------------------------------------------ cli

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lathe_backup.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("capture", help="copy the inventory into a staging directory")
    c.add_argument("--dest", required=True)
    c.add_argument("--config", required=True, help="live checkout")
    c.add_argument("--home", required=True)
    c.add_argument("--system-root", default="/")
    c.add_argument("--proc-root", default="/proc", help=argparse.SUPPRESS)
    c.add_argument("--failed", action="append", help="name of a capture step the caller saw fail")
    c.add_argument("--extra", action="append", metavar="PATH",
                   help="reconciled extra file or tree to capture (mandatory once named)")
    c.add_argument("--extra-checkout", action="append", metavar="PATH",
                   help="extra git checkout: capture its full git state")
    c.add_argument("--convlathe-prefix", action="append", metavar="PATH",
                   help="a nondefault Conversational-Lathe install prefix (CONVLATHE_PREFIX)")
    c.add_argument("--reviewed-path", action="append", metavar="PATH",
                   help="path named by the Conversational-Lathe record, reviewed as holding nothing to keep")
    c.set_defaults(func=cmd_capture)

    for name, fn, hlp in (("verify", cmd_verify, "verify an archive without extracting it"),
                          ("restore-plan", cmd_restore_plan, "dry-run restore comparison")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("archive")
        s.add_argument("--require-sidecar", action="store_true",
                       help="fail when ARCHIVE.sha256 is absent")
        s.add_argument("--json", help="also write the result as JSON to this path")
        s.set_defaults(func=fn)
        if name == "restore-plan":
            s.add_argument("--config", required=True, help="target checkout")
            s.add_argument("--home", required=True, help="target home directory")
            s.add_argument("--system-root", default="/")
            s.add_argument("--evidence-only", action="store_true",
                           help="list an unverified archive's contents as evidence; exit stays 1")
            s.add_argument("--include-evidence", action="store_true",
                           help="also compare items kept only as evidence")
            s.add_argument("--deploy-commit", metavar="SHA",
                           help="approved D2 (full SHA): target HEAD must equal it; D2-owned "
                                "files are judged against its tree")
            s.add_argument("--qualify", action="store_true",
                           help="exit 3 unless copies are identical, D2 files match the pinned "
                                "commit, and every manual/live/symlink difference has a disposition")
            s.add_argument("--dispositions", metavar="FILE",
                           help="JSON list of reviewed differences: target, target_sha256, reason, by")
            s.add_argument("--expect-identical", action="store_true",
                           help="exit 3 unless every restorable file is identical, and every deploy-owned file equals the deploy commit")

    for s in sub.choices.values():
        s.add_argument("--inventory", default=str(DEFAULT_INVENTORY),
                       help="reviewed inventory (default: beside this script)")
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    a = ap.parse_args(argv)
    try:
        return a.func(a)
    except UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    except (OSError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
