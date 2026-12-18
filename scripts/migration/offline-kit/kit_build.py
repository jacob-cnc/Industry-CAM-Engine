#!/usr/bin/env python3
"""Assemble the lathe's offline Debian 13 installation kit.

Runs INSIDE a disposable Debian 13 (trixie) container as root, started by
``build-kit.sh``. It rewrites that container's apt configuration, so never run
it on the lathe or on any machine you care about; it refuses unless
``/.dockerenv`` exists or ``--i-am-disposable`` is given.

Steps (each fails loudly; nothing falls back to a weaker source):

1. Third-party keyrings: LinuxCNC's from the vetted mill files (by digest),
   Chrome's and GitHub CLI's downloaded and checked against the spec's
   fingerprints.
2. apt sources for Debian (all components, trixie + updates + security) and the
   three third-party archives; the LinuxCNC 2.9.10 pin.
3. ``apt-get update`` (apt verifies every signature), then
   ``apt-get install --download-only`` of every package group against an EMPTY
   dpkg status, so the kit holds the full dependency closure and not only what
   this container happens to lack.
4. A flat local repository: each downloaded .deb is matched by SHA-256 to its
   signed upstream stanza, which is copied verbatim with only ``Filename``
   rewritten. The signed InRelease and Packages files are kept as provenance.
5. Wheels for the locked set (62 pins since #71) (binary only, no dependency resolution: the lock
   is already the closure), each checked against PyPI's published digest; a
   ``--require-hashes`` lock is written from them.
6. Reference copies of the repo files listed in the spec, the kit tools,
   KIT-INFO.json, MANIFEST.json and SHA256SUMS. The SHA-256 of SHA256SUMS is
   the kit's root digest: record it out of band.

``verify_kit.py`` re-derives all of this independently; it does not import
this module.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
APT_LISTS = Path("/var/lib/apt/lists")
KEYRING_DIR = Path("/etc/apt/keyrings")


def log(msg: str) -> None:
    print(f"[kit] {msg}", flush=True)


def die(msg: str) -> "NoReturn":  # noqa: F821
    print(f"[kit] ERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(cmd: list[str], retries: int = 1, **kw) -> None:
    for attempt in range(1, retries + 1):
        log("$ " + " ".join(cmd))
        r = subprocess.run(cmd, **kw)
        if r.returncode == 0:
            return
        if attempt < retries:
            wait = 30 * attempt
            log(f"attempt {attempt} failed (exit {r.returncode}); retrying in {wait}s")
            time.sleep(wait)
    die(f"command failed: {' '.join(cmd)}")


def fetch(url: str, retries: int = 4) -> bytes:
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except OSError as exc:
            if attempt == retries:
                die(f"cannot fetch {url}: {exc}")
            log(f"fetch {url} failed ({exc}); retry {attempt}")
            time.sleep(10 * attempt)
    raise AssertionError


def parse_deb822(text: str) -> list[dict[str, str]]:
    stanzas, cur, key = [], {}, None
    for line in text.splitlines():
        if not line.strip():
            if cur:
                stanzas.append(cur)
            cur, key = {}, None
        elif line[0] in " \t":
            cur[key] += "\n" + line
        else:
            key, _, value = line.partition(":")
            cur[key] = value.strip()
    if cur:
        stanzas.append(cur)
    return stanzas


def format_deb822(st: dict[str, str]) -> str:
    return "".join(f"{k}: {v}\n" if not v.startswith("\n") else f"{k}:{v}\n" for k, v in st.items())


def gpg_fingerprints(data: bytes) -> list[str]:
    # Reuse the verifier's parser for the build-time check only. The verifier
    # re-checks the result itself, so sharing this one function cannot mask a
    # builder bug from it.
    sys.path.insert(0, str(HERE))
    from verify_kit import dearmor, primary_fingerprints  # noqa: E402

    return primary_fingerprints(dearmor(data))


# --------------------------------------------------------------------------


def setup_keyrings(spec: dict, mill: Path | None, kit: Path) -> None:
    KEYRING_DIR.mkdir(parents=True, exist_ok=True)
    (kit / "apt/keyrings").mkdir(parents=True)
    for name, src in spec["third_party"].items():
        dest = KEYRING_DIR / src["keyring"]
        if name == "linuxcnc":
            if mill is None:
                die("--mill-dir is required: the LinuxCNC key comes from the vetted mill files")
            rel = "commissioning/pc/files/linuxcnc-archive-2025.gpg"
            path = mill / rel
            want = src["mill_repo"]["files"][rel]
            if sha256_file(path) != want:
                die(f"{path} digest differs from the spec ({want})")
            data = path.read_bytes()
        else:
            from verify_kit import dearmor  # noqa: E402

            data = dearmor(fetch(src["key_url"]))
        fps = gpg_fingerprints(data)
        allowed = {f.upper() for f in src["fingerprints"]}
        required = {f.upper() for f in src.get("require_fingerprints", src["fingerprints"][:1])}
        if not fps or set(fps) - allowed or required - set(fps):
            die(f"{name}: keyring fingerprints {fps} do not match the spec {sorted(allowed)}")
        log(f"{name}: keyring {fps}")
        dest.write_bytes(data)
        os.chmod(dest, 0o644)
        shutil.copy2(dest, kit / "apt/keyrings" / src["keyring"])


def write_sources(spec: dict, kit: Path) -> None:
    deb = spec["debian"]
    comps = " ".join(deb["components"])
    Path("/etc/apt/sources.list.d/debian.sources").write_text(
        f"Types: deb\nURIs: {deb['mirror']}\nSuites: trixie trixie-updates\n"
        f"Components: {comps}\nSigned-By: /usr/share/keyrings/debian-archive-keyring.pgp\n\n"
        f"Types: deb\nURIs: {deb['security_mirror']}\nSuites: trixie-security\n"
        f"Components: {comps}\nSigned-By: /usr/share/keyrings/debian-archive-keyring.pgp\n"
    )
    cfg = kit / "apt/config"
    cfg.mkdir(parents=True)
    for name, src in spec["third_party"].items():
        text = (
            f"# {name}: installed by the lathe offline kit for ONLINE use after migration.\n"
            f"Types: deb\nURIs: {src['uri']}\nSuites: {src['suite']}\n"
            f"Components: {' '.join(src['components'])}\nArchitectures: amd64\n"
            f"Signed-By: {KEYRING_DIR / src['keyring']}\n"
        )
        Path(f"/etc/apt/sources.list.d/{name}.sources").write_text(text)
        (cfg / f"{name}.sources").write_text(text)
    pin = (HERE / "00-linuxcnc-pin.pref").read_text()
    Path("/etc/apt/preferences.d/00-linuxcnc-pin.pref").write_text(pin)
    (cfg / "00-linuxcnc-pin.pref").write_text(pin)


def resolve_and_download(spec: dict, mill: Path | None, work: Path) -> Path:
    archives = work / "archives"
    (archives / "partial").mkdir(parents=True)
    if mill is not None:
        for rel, want in spec["third_party"]["linuxcnc"]["mill_repo"]["files"].items():
            if rel.endswith(".deb"):
                path = mill / rel
                if sha256_file(path) != want:
                    die(f"{path} digest differs from the spec")
                # apt's cache name carries the epoch as %3a.
                name = path.name.replace("_2.9.10_", "_1%3a2.9.10_")
                shutil.copy2(path, archives / name)
                log(f"seeded {name} from the vetted mill copy")
    empty = work / "empty-status"
    empty.write_text("")
    pkgs = [p for g in spec["package_groups"].values() for p in g["packages"]]
    common = [
        "-o", f"Dir::Cache::archives={archives}",
        "-o", f"Dir::State::status={empty}",
        "-o", "APT::Install-Recommends=true",
    ]
    run(["apt-get", "-q", "-y", *common, "--download-only", "install", *pkgs], retries=3,
        env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"})
    return archives


def build_repo(archives: Path, kit: Path) -> dict:
    upstream: dict[str, dict[str, str]] = {}
    prov = kit / "provenance/apt-lists"
    prov.mkdir(parents=True)
    for f in sorted(APT_LISTS.iterdir()):
        if f.name.endswith("_InRelease") or f.name.endswith("_Packages"):
            shutil.copy2(f, prov / f.name)
            if f.name.endswith("_Packages"):
                for st in parse_deb822(f.read_text()):
                    if "SHA256" in st:
                        upstream[st["SHA256"]] = st
        elif f.name.endswith((".gz", ".xz", ".lz4", ".zst")):
            die(f"compressed list {f.name}: run apt-get update with Acquire::GzipIndexes=false")
    pool = kit / "apt/repo/pool"
    pool.mkdir(parents=True)
    out = []
    lcnc = {}
    for deb in sorted(archives.glob("*.deb")):
        digest = sha256_file(deb)
        st = upstream.get(digest)
        if st is None:
            die(f"{deb.name} matches no signed upstream entry")
        st = dict(st)
        st["Filename"] = f"pool/{deb.name}"
        shutil.copy2(deb, pool / deb.name)
        out.append(st)
        if st["Package"].startswith("linuxcnc"):
            lcnc[f"{st['Package']}_{st['Version']}_{st['Architecture']}"] = digest
    (kit / "apt/repo/Packages").write_text("\n".join(format_deb822(s) for s in out))
    log(f"local repository: {len(out)} packages")
    return {"packages": len(out), "linuxcnc": lcnc}


def check_linuxcnc(spec: dict, lcnc: dict) -> None:
    for ident, want in spec["third_party"]["linuxcnc"]["expected_debs"].items():
        if ident in lcnc and lcnc[ident] != want:
            die(f"{ident}: downloaded digest {lcnc[ident]} differs from the vetted {want}")
    for need in ("linuxcnc-uspace_1:2.9.10_amd64", "linuxcnc-uspace-dev_1:2.9.10_amd64"):
        if need not in lcnc:
            die(f"{need} is not in the kit")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


def build_python(spec: dict, repo_root: Path, kit: Path, work: Path) -> dict:
    lock = repo_root / spec["python"]["lock"]
    pins = {}
    for line in lock.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, _, ver = line.partition("==")
            pins[norm(name)] = (name, ver)
    if len(pins) != spec["python"]["lock_pin_count"]:
        die(f"lock has {len(pins)} pins, spec says {spec['python']['lock_pin_count']}")
    wheels = kit / "python/wheels"
    wheels.mkdir(parents=True)
    run([sys.executable, "-m", "pip", "download", "--isolated", "--no-cache-dir",
         "--only-binary=:all:", "--no-deps", "--dest", str(wheels), "-r", str(lock)], retries=3)
    found = {}
    for whl in sorted(wheels.iterdir()):
        if not whl.name.endswith(".whl"):
            die(f"{whl.name} is not a wheel")
        key = norm(whl.name.split("-")[0])
        if key in found:
            die(f"two files for {key}")
        found[key] = whl
    if set(found) != set(pins):
        die(f"wheel set differs from the lock: {sorted(set(found) ^ set(pins))}")
    pypi = kit / "provenance/pypi"
    pypi.mkdir(parents=True)
    lines = [
        "# Generated by kit_build.py from requirements-lathe-trixie.txt. One wheel per pin,",
        "# each digest checked against the one PyPI published. Install with:",
        "#   pip install --no-index --find-links python/wheels --require-hashes -r <this file>",
    ]
    for key in sorted(pins):
        name, ver = pins[key]
        whl = found[key]
        raw = fetch(f"{spec['python']['index']}/pypi/{name}/{ver}/json")
        meta = json.loads(raw)
        published = {u["filename"]: u["digests"]["sha256"] for u in meta["urls"]}
        digest = sha256_file(whl)
        if published.get(whl.name) != digest:
            die(f"{whl.name}: digest differs from PyPI's published value")
        (pypi / f"{key}=={ver}.json").write_bytes(raw)
        lines.append(f"{name}=={ver} \\\n    --hash=sha256:{digest}")
    (kit / "python/requirements-lathe-trixie.hashes.txt").write_text("\n".join(lines) + "\n")
    shutil.copy2(lock, kit / "python/requirements-lathe-trixie.txt")
    log(f"wheelhouse: {len(found)} wheels")
    return {"wheels": len(found)}


def copy_reference(spec: dict, repo_root: Path, kit: Path, spec_path: Path) -> None:
    (kit / "spec").mkdir()
    shutil.copy2(spec_path, kit / "spec/kit-spec.json")
    for rel in spec["repo_files"]["files"]:
        src = repo_root / rel
        if not src.is_file():
            die(f"reference file {rel} missing from the source tree")
        dst = kit / "reference" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    tools = kit / "tools"
    tools.mkdir()
    for name in ("verify_kit.py", "apt_check.py", "venv_imports.py", "install-offline.sh", "install-venv-offline.sh",
                 "kit_build.py", "build-kit.sh", "acquire.sh", "00-linuxcnc-pin.pref"):
        shutil.copy2(HERE / name, tools / name)
    groups = kit / "apt/groups"
    groups.mkdir(parents=True)
    for gname, g in spec["package_groups"].items():
        (groups / f"{gname}.txt").write_text("\n".join(g["packages"]) + "\n")
    (kit / "README.txt").write_text(
        "Lathe PC offline installation kit (Debian 13 trixie, LinuxCNC 2.9.10).\n\n"
        "Verify BEFORE use, with the verifier from the approved checkout and the root digest\n"
        "recorded when this kit was built:\n\n"
        "  /usr/bin/python3 -I scripts/migration/offline-kit/verify_kit.py --kit <this dir> --expect-root <digest>\n\n"
        "The copies under tools/ and reference/ are for reading; run the checkout's copies.\n"
        "Procedure: docs/migration/offline-kit.md\n"
    )


def finish(kit: Path, info: dict) -> str:
    (kit / "KIT-INFO.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    files = []
    for p in sorted(kit.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS" and p.relative_to(kit).as_posix() != "MANIFEST.json":
            rel = p.relative_to(kit).as_posix()
            kind = rel.split("/")[0]
            if rel.startswith("apt/repo/pool/"):
                kind = "deb"
            elif rel.startswith("python/wheels/"):
                kind = "wheel"
            files.append({"path": rel, "size": p.stat().st_size, "sha256": sha256_file(p), "kind": kind})
    (kit / "MANIFEST.json").write_text(json.dumps({"kit_info": info, "files": files}, indent=1) + "\n")
    rows = [f"{f['sha256']}  {f['path']}" for f in files]
    rows.append(f"{sha256_file(kit / 'MANIFEST.json')}  MANIFEST.json")
    (kit / "SHA256SUMS").write_text("\n".join(sorted(rows, key=lambda r: r[66:])) + "\n")
    return sha256_file(kit / "SHA256SUMS")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the offline kit (disposable container only).")
    ap.add_argument("--spec", type=Path, default=HERE / "kit-spec.json")
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mill-dir", type=Path)
    ap.add_argument("--source-commit", default="unknown")
    ap.add_argument("--work", type=Path, default=Path("/var/tmp/kit-work"))
    ap.add_argument("--i-am-disposable", action="store_true")
    args = ap.parse_args()

    if not (Path("/.dockerenv").exists() or args.i_am_disposable):
        die("refusing: this rewrites apt configuration; run it in a disposable container")
    if os.geteuid() != 0:
        die("must run as root inside the container")
    kit = args.out
    if kit.exists() and any(kit.iterdir()):
        die(f"{kit} is not empty")
    kit.mkdir(parents=True, exist_ok=True)
    args.work.mkdir(parents=True, exist_ok=True)
    spec = json.loads(args.spec.read_text())
    if Path("/etc/debian_version").read_text().split(".")[0].strip() != "13":
        die("build container is not Debian 13")

    for f in Path("/etc/apt/apt.conf.d").glob("docker-*"):
        f.unlink()  # docker-gzip-indexes would store lists compressed
    Path("/etc/apt/apt.conf.d/90offline-kit").write_text(
        'Acquire::GzipIndexes "false";\nAcquire::Languages "none";\nAcquire::Retries "3";\n'
    )
    setup_keyrings(spec, args.mill_dir, kit)
    write_sources(spec, kit)
    # --error-on=any: a source that fails to download (linuxcnc.org times out
    # from CI runners) must fail the update, not leave apt with stale or no
    # lists and a misleading "version not found" later.
    run(["apt-get", "-q", "--error-on=any", "update"], retries=6)
    archives = resolve_and_download(spec, args.mill_dir, args.work)
    repo = build_repo(archives, kit)
    check_linuxcnc(spec, repo["linuxcnc"])
    py = build_python(spec, args.repo_root, kit, args.work)
    copy_reference(spec, args.repo_root, kit, args.spec)

    releases = {}
    for ir in sorted((kit / "provenance/apt-lists").glob("*_InRelease")):
        head = parse_deb822(ir.read_text().split("-----BEGIN PGP SIGNATURE-----")[0]
                            .split("\n\n", 1)[1])[0]
        releases[ir.name] = {k: head.get(k) for k in ("Origin", "Suite", "Version", "Date", "Valid-Until")}
    info = {
        "kit_format": 1,
        "built_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_commit": args.source_commit,
        "spec_sha256": sha256_file(args.spec),
        "lock_sha256": sha256_file(args.repo_root / spec["python"]["lock"]),
        "build_container_debian_version": Path("/etc/debian_version").read_text().strip(),
        "build_python": sys.version.split()[0],
        "apt_releases": releases,
        "packages": repo["packages"],
        "linuxcnc_debs": repo["linuxcnc"],
        "wheels": py["wheels"],
        "groups": {g: v["packages"] for g, v in spec["package_groups"].items()},
        "default_groups": [g for g, v in spec["package_groups"].items() if v["install_by_default"]],
    }
    root = finish(kit, info)
    total = sum(p.stat().st_size for p in kit.rglob("*") if p.is_file())
    log(f"kit complete: {info['packages']} debs, {info['wheels']} wheels, {total / 2**20:.0f} MiB")
    log(f"ROOT DIGEST (sha256 of SHA256SUMS): {root}")
    (kit.parent / f"{kit.name}.ROOT-DIGEST").write_text(root + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
