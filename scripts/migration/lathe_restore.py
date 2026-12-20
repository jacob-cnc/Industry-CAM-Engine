#!/usr/bin/env python3
"""Reviewed restore-apply for the pre-migration lathe state archive (R6).

Run it as ``/usr/bin/python3 -I lathe_restore.py ...`` from the reviewed
checkout, next to lathe_backup.py and lathe-inventory.json. Standard library
only; Linux only.

Without ``--apply`` it writes nothing: it verifies the archive, checks the
pinned deploy commit (D2), the Git rehearsal and the preflight, and prints
exactly what an apply would do. With ``--apply`` it recomputes all of that
itself (it never takes a plan file as authority) and then:

* writes ONLY reviewed operator ``copy`` items from the shared inventory, to
  destinations inside the target home or checkout. Deploy, manual, evidence,
  system and network items, SSH host keys, operator ``--extra`` paths and
  corpus aliases are never written;
* refuses the whole apply before any write on a link in a destination path,
  an ambiguous destination, an unverified ownership, or existing content that
  is neither absent, already identical, the D2 version of an override item
  (live ``tool.tbl``) nor listed in a reviewed ``--expected-existing`` file;
* stages every archive member in a private journal directory and checks its
  SHA-256, preserves each file it will replace, then replaces files one at a
  time (temp file in the same directory, fsync, recheck the target, atomic
  rename, fsync the directory), recording each step in a durable journal;
* resumes an interrupted apply from that journal, refusing if any target has
  drifted from both its recorded prior state and the archive; a repeat apply
  after completion makes zero changes;
* finally re-runs the restore-plan qualification with the same pins and the
  reviewed dispositions. A completed copy alone is never reported as
  qualified.

Exit codes: 0 applied (or nothing to do) and qualified / plan clean;
1 verification, preflight, drift or I/O failure; 3 the apply is refused by
the plan, or the copy completed but qualification failed; 64 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tarfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lathe_backup as lb  # noqa: E402  (the reviewed sibling module)

JOURNAL_SCHEMA = "lathe-restore-journal/1"
SPACE_MARGIN = 64 * 1024 * 1024
TMP_SUFFIX = ".lathe-restore.tmp"
EXIT_OK, EXIT_FAIL, EXIT_DIFF, EXIT_USAGE = lb.EXIT_OK, lb.EXIT_FAIL, lb.EXIT_DIFF, lb.EXIT_USAGE


class Drift(Exception):
    """A target changed under the restore; stop without writing more."""


def _crash_point(stage: str, n: int):
    """Test hook: the interruption tests replace this to stop the apply at a
    chosen point. Does nothing in normal use."""


# --------------------------------------------------------------------- helpers

def _fsync_dir(d: Path):
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_durable(path: Path, data: bytes):
    """Atomically replace path with data (temp, fsync, rename, fsync dir)."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _sha_file(p: Path) -> str | None:
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as fh:
        return lb.sha256_stream(fh)[0]


def _copy_durable(src: Path, dst: Path, mode: int):
    """Copy src to a NEW file dst (O_EXCL), fsync it, return its SHA-256."""
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as out, open(src, "rb") as fh:
        shutil.copyfileobj(fh, out, 1 << 20)
        out.flush()
        os.fchmod(out.fileno(), mode)
        os.fsync(out.fileno())
    return _sha_file(dst)


def _file_mode(e: dict) -> int:
    try:
        return int(e.get("mode") or "0o644", 8) & 0o777
    except (TypeError, ValueError):
        return 0o644


def _sidecar_digest(archive: Path) -> str | None:
    side = Path(str(archive) + ".sha256")
    try:
        words = side.read_text().split()
    except OSError:
        return None
    return words[0] if words and len(words[0]) == 64 else None


def _blob_id(cfg: Path, commit: str, rel: str) -> str | None:
    out = lb._git_out(cfg, "rev-parse", "--verify", f"{commit}:{rel}")
    return out.strip() if out else None


def _hash_object(cfg: Path, rel: str) -> str | None:
    out = lb._git_out(cfg, "hash-object", "--", rel)
    return out.strip() if out else None


def _free_bytes(p: Path) -> tuple[int, int]:
    """(device, free bytes) of the filesystem holding p or its nearest
    existing ancestor."""
    q = Path(os.path.abspath(p))
    while not q.exists():
        q = q.parent
    st = os.statvfs(q)
    return os.stat(q).st_dev, st.f_bavail * st.f_frsize


# ---------------------------------------------------------------- the plan

def build(archive: Path, inv: dict, inv_sha: str, roots: dict[str, Path], deploy_commit: str,
          proc_root: Path, expected: list[dict], journal_dir: Path) -> dict:
    """Recompute everything from the archive, the reviewed inventory and the
    target. Returns the apply plan; 'blockers' (exit 1) and 'refused' (exit 3)
    must both be empty before anything is written."""
    plan = lb.restore_plan(archive, inv, inv_sha, roots, require_sidecar=True,
                           deploy_commit=deploy_commit)
    ap: dict = {"archive": str(archive), "archive_sha256": _sidecar_digest(archive),
                "inventory_sha256": inv_sha, "deploy_commit": deploy_commit,
                "targets": {k: str(v) for k, v in roots.items()},
                "journal": str(journal_dir), "blockers": [], "refused": [], "ops": [],
                "identical": 0, "held": [], "not_applied": [], "expected_existing_used": [],
                "restore_plan": plan}
    B = ap["blockers"]
    if not plan["verified"]:
        B.append("archive failed verification: " + "; ".join(plan["verify_failures"][:5]))
        return ap
    if ap["archive_sha256"] is None:
        B.append("archive has no readable .sha256 sidecar")
    d = plan.get("deploy") or {}
    if d.get("error") or not d.get("pinned"):
        B.append(f"deploy commit not verified: {d.get('error') or 'unpinned'}")
    g = plan.get("git")
    if g is None or not g.get("ok"):
        B.append("git rehearsal did not pass: the captured checkout state is unproven")
    running = lb.linuxcnc_running(proc_root)
    if running:
        B.append("LinuxCNC is running (" + ", ".join(running) + "): stop the controller first")
    try:
        owner = os.lstat(roots["home"]).st_uid
    except OSError:
        owner = None
        B.append(f"target home {roots['home']} does not exist")
    if owner is not None and os.geteuid() != owner:
        B.append(f"run as the owner of {roots['home']} (uid {owner}), not uid {os.geteuid()}")
    for k in ("home", "config"):
        if lb._linked_component(roots[k] / "x") is not None:
            B.append(f"target {k} root {roots[k]} is reached through a link")
    if lb._under(journal_dir, roots["config"]) is not None:
        B.append("the journal directory may not be inside the target checkout")

    reviewed = {i["id"]: i for i in inv["items"]}
    exp = {(os.path.abspath(x["target"]), x["target_sha256"]): x for x in expected}
    used_exp: set = set()
    by_target: dict[str, dict] = {}
    cfg, commit = roots["config"], d.get("commit")
    for e in plan["entries"]:
        mode, act, item = e["restore"], e["action"], e["item"]
        rv = reviewed.get(item)
        if mode != "copy" or act == "symlink-not-captured":
            ap["held"].append({"item": item, "restore": mode, "target": e["target"],
                               "action": act})
            continue
        if rv is None or rv.get("restore") != "copy":
            ap["not_applied"].append({"item": item, "target": e["target"], "action": act,
                                      "why": "not a reviewed copy item (operator extra or alias)"})
            continue
        t = Path(e["target"])
        root = roots.get(rv["root"])
        if rv["root"] not in ("home", "config") or root is None or lb._under(t, root) is None:
            ap["refused"].append(f"{item}: destination {t} is outside the target {rv['root']}")
            continue
        if e.get("ownership_unverified"):
            ap["refused"].append(f"{item}: ownership unverified for {t}")
            continue
        if act.startswith("conflict") or act == "unreadable":
            ap["refused"].append(f"{item}: {act} at {t}")
            continue
        if act == "identical":
            ap["identical"] += 1
            continue
        before, why = None, "create"
        if act == "differs":
            before = e["target_sha256"]
            rel = lb._under(t, cfg)
            key = (os.path.abspath(t), before)
            if rv.get("overrides_deploy") and commit and rel is not None \
                    and _hash_object(cfg, rel) == _blob_id(cfg, commit, rel):
                why = "replace-deploy-version"
            elif key in exp:
                used_exp.add(key)
                why = "replace-reviewed"
                ap["expected_existing_used"].append(exp[key])
            else:
                ap["refused"].append(f"{item}: unexpected existing content at {t} "
                                     f"(sha256 {before}); not the D2 version and not in "
                                     f"--expected-existing")
                continue
        elif act != "create":
            ap["refused"].append(f"{item}: cannot apply action {act} at {t}")
            continue
        op = {"target": str(t), "item": item, "archive_path": e["archive_path"],
              "archive_sha256": e["archive_sha256"], "size": e.get("size") or 0,
              "mode": _file_mode(e), "before_sha256": before, "why": why}
        prev = by_target.get(os.path.abspath(t))
        if prev is not None:
            if prev["archive_sha256"] != op["archive_sha256"]:
                ap["refused"].append(f"{item}: ambiguous destination {t}")
            continue
        by_target[os.path.abspath(t)] = op
        ap["ops"].append(op)
    for x in ap["not_applied"]:
        x["covered"] = os.path.abspath(x["target"]) in by_target or x["action"] == "identical"
    for k, x in exp.items():
        if k not in used_exp:
            ap["refused"].append(f"--expected-existing entry matches nothing to replace "
                                 f"(stale or wrong hash): {x['target']}")
    # Space: staged copy + preserved copy in the journal, temp beside target.
    need: dict[int, int] = {}
    jdev, jfree = _free_bytes(journal_dir)
    free = {jdev: jfree}
    for op in ap["ops"]:
        need[jdev] = need.get(jdev, 0) + op["size"] * (2 if op["before_sha256"] else 1)
        dev, fr = _free_bytes(Path(op["target"]))
        free[dev] = fr
        need[dev] = need.get(dev, 0) + op["size"]
    for dev, n in need.items():
        if n + SPACE_MARGIN > free[dev]:
            B.append(f"not enough free space: need {n + SPACE_MARGIN} bytes, {free[dev]} free")
    ap["bytes_to_write"] = sum(op["size"] for op in ap["ops"])
    return ap


# ------------------------------------------------------------------- journal

def _journal_path(jdir: Path) -> Path:
    return jdir / "journal.json"


def _load_journal(jdir: Path) -> dict | None:
    p = _journal_path(jdir)
    if not p.exists():
        return None
    j = json.loads(p.read_text(encoding="utf-8"))
    if j.get("schema") != JOURNAL_SCHEMA:
        raise lb.UsageError(f"{p}: not a {JOURNAL_SCHEMA} journal")
    return j


def _save_journal(jdir: Path, j: dict):
    _write_durable(_journal_path(jdir), (json.dumps(j, indent=2) + "\n").encode())


def _stage(archive: Path, ops: list[dict], jdir: Path):
    """Extract each needed member into jdir/staged and check its SHA-256
    against the verified manifest. Nothing outside jdir is touched."""
    sdir = jdir / "staged"
    sdir.mkdir(mode=0o700, exist_ok=True)
    want = {op["archive_path"]: op for op in ops
            if _sha_file(sdir / op["staged"]) != op["archive_sha256"]}
    if not want:
        return
    try:
        tf = tarfile.open(archive, "r:*")
    except (tarfile.TarError, OSError, EOFError) as e:
        raise RuntimeError(f"cannot open archive for staging: {e}")
    try:
        for m in tf:
            name = m.name
            while name.startswith("./"):
                name = name[2:]
            rel = name.partition("/")[2]
            op = want.get(rel)
            if op is None or not m.isreg():
                continue
            dst = sdir / op["staged"]
            if dst.exists():
                dst.unlink()
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(tf.extractfile(m), out, 1 << 20)
                out.flush()
                os.fsync(out.fileno())
            if _sha_file(dst) != op["archive_sha256"]:
                raise RuntimeError(f"staged {rel} does not match the manifest SHA-256")
            del want[rel]
    except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
        raise RuntimeError(f"archive damaged while staging: {e}")
    finally:
        tf.close()
    _fsync_dir(sdir)
    if want:
        raise RuntimeError("archive members missing while staging: " + ", ".join(sorted(want)))


def _make_parents(target: Path, root: Path, created: list[str]):
    missing = []
    q = target.parent
    while not q.exists():
        if lb._under(q, root) is None:
            raise Drift(f"{q} is outside {root}")
        missing.append(q)
        q = q.parent
    for d in reversed(missing):
        os.mkdir(d)
        created.append(str(d))
        if not stat.S_ISDIR(os.lstat(d).st_mode):
            raise Drift(f"{d} is not a directory after mkdir")
        _fsync_dir(d.parent)
    if lb._linked_component(target) is not None:
        raise Drift(f"a link appeared in the path of {target}")


def _target_state(t: Path) -> str | None:
    """SHA-256 of the regular file at t, None if absent; Drift otherwise."""
    if lb._linked_component(t) is not None:
        raise Drift(f"a link is in the path of {t}")
    try:
        st = os.lstat(t)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise Drift(f"{t} is no longer a regular file")
    return _sha_file(t)


def apply(ap: dict, roots: dict[str, Path], log=print) -> dict:
    """Write the plan's ops. Returns {'changed': n, 'resumed': bool}."""
    jdir = Path(ap["journal"])
    jdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    ident = {k: ap[k] for k in ("archive_sha256", "inventory_sha256", "deploy_commit", "targets")}
    j = _load_journal(jdir)
    resumed = j is not None and not j.get("completed")
    repeat = j is not None and bool(j.get("completed"))
    if j is not None:
        if {k: j.get(k) for k in ident} != ident:
            raise Drift(f"{_journal_path(jdir)} belongs to another restore "
                        f"(archive, inventory, D2 or targets differ); move it aside after review")
        known = {o["target"]: o for o in j["ops"]}
        for op in ap["ops"]:
            o = known.get(op["target"])
            if o is None or o["archive_sha256"] != op["archive_sha256"]:
                raise Drift(f"{op['target']} needs writing but is not in the journal: "
                            f"the target changed since the interrupted apply")
            if op["before_sha256"] != o["before_sha256"]:
                raise Drift(f"{op['target']} drifted since the interrupted apply")
    else:
        j = dict(ident, schema=JOURNAL_SCHEMA, created=lb.now_iso(), completed=None,
                 created_dirs=[], ops=[])
        for n, op in enumerate(ap["ops"]):
            j["ops"].append(dict(op, n=n, staged=f"{n:05d}", preserved=None, status="planned"))
        _save_journal(jdir, j)
    if j.get("completed") and ap["ops"]:
        raise Drift("the journal says this restore completed, but targets differ again")
    pending = [o for o in j["ops"] if o["status"] != "done"]
    _stage(Path(ap["archive"]), pending, jdir)
    pdir = jdir / "preserved"
    changed = 0
    for o in j["ops"]:
        if o["status"] == "done":
            if _target_state(Path(o["target"])) != o["archive_sha256"]:
                raise Drift(f"{o['target']} changed after this restore wrote it")
            continue
        t = Path(o["target"])
        root = roots["config"] if lb._under(t, roots["config"]) else roots["home"]
        tmp = t.with_name("." + t.name + TMP_SUFFIX)
        if os.path.lexists(tmp):
            os.unlink(tmp)                      # our own leftover from an interruption
        cur = _target_state(t)
        if cur == o["archive_sha256"]:
            o["status"] = "done"                # replaced just before an interruption
            _save_journal(jdir, j)
            continue
        if cur != o["before_sha256"]:
            raise Drift(f"{t} is neither its recorded prior state nor the archive version")
        if cur is not None and o["preserved"] is None:
            pdir.mkdir(mode=0o700, exist_ok=True)
            keep = pdir / o["staged"]
            if keep.exists():
                keep.unlink()
            if _copy_durable(t, keep, 0o600) != cur:
                raise Drift(f"{t} changed while it was being preserved")
            _fsync_dir(pdir)
            o["preserved"] = str(keep)
            _save_journal(jdir, j)
        _make_parents(t, root, j["created_dirs"])
        _save_journal(jdir, j)
        got = _copy_durable(jdir / "staged" / o["staged"], tmp, o["mode"])
        if got != o["archive_sha256"]:
            os.unlink(tmp)
            raise RuntimeError(f"temp copy for {t} does not match the archive")
        _crash_point("staged", o["n"])
        if _target_state(t) != o["before_sha256"]:  # recheck immediately before replacing
            os.unlink(tmp)
            raise Drift(f"{t} changed just before replacement")
        os.replace(tmp, t)
        _fsync_dir(t.parent)
        _crash_point("replaced", o["n"])
        o["status"] = "done"
        changed += 1
        _save_journal(jdir, j)
        log(f"  wrote {t}" + (f" (prior state kept: {o['preserved']})" if o["preserved"] else ""))
    j["completed"] = j.get("completed") or lb.now_iso()
    _save_journal(jdir, j)
    shutil.rmtree(jdir / "staged", ignore_errors=True)
    return {"changed": changed, "resumed": resumed, "already_complete": repeat}


# ----------------------------------------------------------------------- CLI

def _print(ap: dict):
    print(f"Restore apply for {ap['archive']}")
    for k, t in ap["targets"].items():
        print(f"  target {k}: {t}")
    print(f"  deploy commit (pinned): {ap['deploy_commit']}")
    print(f"  journal: {ap['journal']}")
    for b in ap["blockers"]:
        print(f"BLOCKED: {b}")
    for r in ap["refused"]:
        print(f"REFUSED: {r}")
    for op in ap["ops"]:
        print(f"  {op['why']:<22} {op['target']}")
    for x in ap["not_applied"]:
        if not x["covered"]:
            print(f"  not-applied            {x['target']} ({x['item']}: {x['why']}; restore by hand)")
    held = {}
    for h in ap["held"]:
        held[h["restore"]] = held.get(h["restore"], 0) + 1
    print(f"Summary: {len(ap['ops'])} to write ({ap.get('bytes_to_write', 0)} bytes), "
          f"{ap['identical']} already identical; never written here: "
          + (", ".join(f"{k} {v}" for k, v in sorted(held.items())) or "none"))


def cmd(a) -> int:
    inv, inv_sha = lb.load_inventory(Path(a.inventory))
    if not lb.FULL_SHA.match(a.deploy_commit or ""):
        raise lb.UsageError("--deploy-commit must be the approved D2 as a full 40-hex SHA")
    roots = {"config": Path(os.path.abspath(a.config)), "home": Path(os.path.abspath(a.home)),
             "system": Path(os.path.abspath(a.system_root))}
    archive = Path(os.path.abspath(a.archive))
    if archive.is_dir():
        raise lb.UsageError("restore-apply needs the archive tarball with its .sha256 sidecar")
    expected = lb.load_dispositions(Path(a.expected_existing) if a.expected_existing else None)
    disp = lb.load_dispositions(Path(a.dispositions) if a.dispositions else None)
    digest = _sidecar_digest(archive) or "no-sidecar"
    jdir = Path(a.journal) if a.journal else \
        roots["home"] / ".local/state/lathe-restore" / digest[:16]
    jdir = Path(os.path.abspath(jdir))
    ap = build(archive, inv, inv_sha, roots, a.deploy_commit, Path(a.proc_root), expected, jdir)
    rp = ap.pop("restore_plan")
    result: dict = {"apply_plan": ap, "applied": None, "qualification": None}
    _print(ap)
    if ap["blockers"]:
        rc = EXIT_FAIL
    elif ap["refused"]:
        rc = EXIT_DIFF
    elif not a.apply:
        print("NO-WRITE PLAN: nothing was written. Re-run with --apply to restore.")
        rc = EXIT_OK
    else:
        try:
            res = apply(ap, roots)
        except (Drift, RuntimeError, OSError) as e:
            print(f"APPLY STOPPED: {e}")
            print(f"Nothing further was written. The journal at {jdir} records what was done; "
                  f"replaced files are kept under {jdir / 'preserved'}.")
            result["applied"] = {"error": str(e)}
            rc = EXIT_FAIL
        else:
            result["applied"] = res
            print(f"APPLIED: {res['changed']} file(s) written"
                  + (" (resumed from the journal)" if res["resumed"] else "")
                  + (" (this restore had already completed)" if res["already_complete"] else "")
                  + ".")
            post = lb.restore_plan(archive, inv, inv_sha, roots, require_sidecar=True,
                                   deploy_commit=a.deploy_commit)
            q = lb.qualify(post, disp)
            result["qualification"] = q
            for x in q["accepted"]:
                print(f"  disposed: {x['was']} {x['target']} - {x['reason']} ({x['by']})")
            for f in q["failures"]:
                print(f"  NOT QUALIFIED: {f}")
            rc = EXIT_OK if q["passed"] else EXIT_DIFF
            print("QUALIFIED: restore matches the archive and the approved deploy commit."
                  if rc == EXIT_OK else "COPY COMPLETE, NOT QUALIFIED.")
    result["exit_code"] = rc
    if a.json:
        result["restore_plan"] = rp
        Path(a.json).write_text(json.dumps(result, indent=2, default=str) + "\n")
    return rc


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lathe_restore.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("archive", help="lathe-state-*.tar.gz, with its .sha256 sidecar beside it")
    ap.add_argument("--config", required=True, help="target checkout (at the approved D2)")
    ap.add_argument("--home", required=True, help="target home directory")
    ap.add_argument("--system-root", default="/", help="read for qualification only; never written")
    ap.add_argument("--deploy-commit", required=True, metavar="SHA",
                    help="approved D2, full SHA, from the readiness record")
    ap.add_argument("--apply", action="store_true", help="write; without it nothing is written")
    ap.add_argument("--expected-existing", metavar="FILE",
                    help="reviewed JSON list (target, target_sha256, reason, by) of existing "
                         "files the restore may replace")
    ap.add_argument("--dispositions", metavar="FILE",
                    help="reviewed dispositions for the post-restore qualification")
    ap.add_argument("--journal", metavar="DIR",
                    help="journal directory (default ~/.local/state/lathe-restore/<archive digest>)")
    ap.add_argument("--json", help="also write the result as JSON to this path")
    ap.add_argument("--inventory", default=str(lb.DEFAULT_INVENTORY))
    ap.add_argument("--proc-root", default="/proc", help=argparse.SUPPRESS)
    ap.set_defaults(func=cmd)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.func(a)
    except lb.UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    except (OSError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
