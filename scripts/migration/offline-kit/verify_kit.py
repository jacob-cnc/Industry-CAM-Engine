#!/usr/bin/env python3
"""Independent verifier for the lathe's offline Debian 13 installation kit.

Run it from the APPROVED CHECKOUT, not from the copy inside the kit:

    /usr/bin/python3 -I scripts/migration/offline-kit/verify_kit.py \
        --kit /media/usb/lathe-kit --expect-root <sha256 recorded at build time>

It recomputes everything and trusts nothing the kit says about itself. The
trust anchors are:

* ``--expect-root``: the SHA-256 of the kit's SHA256SUMS, recorded out of band
  when the kit was built (PR comment, sign-off record). Without it the result
  is reported as UNANCHORED and the installer refuses to run.
* The target's own Debian archive keyring (``--debian-keyring``) for every
  Debian index, and the fingerprints in this checkout's ``kit-spec.json`` for
  the LinuxCNC, Chrome and GitHub CLI keyrings.
* The digests in ``kit-spec.json`` for the LinuxCNC 2.9.10 packages (the ones
  vetted in the mill repository), checked in addition to the signed index.
* ``requirements-lathe-trixie.txt`` in this checkout for the Python lock.

Chain checked for every .deb: InRelease signature (sqv) -> Packages digest in
the authenticated InRelease text -> stanza in that Packages -> the kit's local
index stanza (identical except Filename) -> the file's SHA-256 and size.

Chain for every wheel: hashed lock line -> file SHA-256 -> the digest PyPI
published for that filename (saved JSON; TLS-only, PyPI does not sign).

Standard library only, so it runs on a freshly installed Debian 13 before
anything from the kit is installed. Deliberately shares no code with
``kit_build.py``: a bug in the builder must not be able to hide itself here.

Exit status: 0 PASS, 1 FAIL, 2 usage error. An unanchored pass exits 0 but
says so on the last line; ``--require-anchor`` makes it exit 1 instead.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]

DEFAULT_DEBIAN_KEYRING = "/usr/share/keyrings/debian-archive-keyring.pgp"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Kit layout. kit_build.py writes the same names; they are repeated here on
# purpose rather than imported.
SUMS = "SHA256SUMS"
MANIFEST = "MANIFEST.json"
KIT_INFO = "KIT-INFO.json"
SPEC = "spec/kit-spec.json"
REPO_PACKAGES = "apt/repo/Packages"
POOL = "apt/repo/pool"
LISTS = "provenance/apt-lists"
PYPI = "provenance/pypi"
WHEELS = "python/wheels"
LOCK = "python/requirements-lathe-trixie.txt"
HASHED_LOCK = "python/requirements-lathe-trixie.hashes.txt"
KEYRINGS = "apt/keyrings"
GROUPS = "apt/groups"


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.warnings: list[str] = []
        self.notes: list[str] = []

    def fail(self, msg: str) -> None:
        self.failures.append(msg)
        print(f"FAIL  {msg}", flush=True)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        print(f"WARN  {msg}", flush=True)

    def ok(self, msg: str) -> None:
        self.notes.append(msg)
        print(f"ok    {msg}", flush=True)


# --------------------------------------------------------------------------
# small helpers


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_deb822(text: str) -> list[dict[str, str]]:
    """Parse Debian control-file paragraphs. Continuation lines are kept."""
    stanzas: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    key = None
    for line in text.splitlines():
        if not line.strip():
            if cur:
                stanzas.append(cur)
            cur, key = {}, None
            continue
        if line[0] in " \t":
            if key is None:
                raise ValueError(f"continuation line with no field: {line!r}")
            cur[key] += "\n" + line
            continue
        if ":" not in line:
            raise ValueError(f"malformed control line: {line!r}")
        key, _, value = line.partition(":")
        if key in cur:
            raise ValueError(f"duplicate field {key!r}")
        cur[key] = value.strip()
    if cur:
        stanzas.append(cur)
    return stanzas


def norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


# --------------------------------------------------------------------------
# OpenPGP: primary key fingerprints, without gpg (Debian 13 ships sqv, not gpg)


def dearmor(data: bytes) -> bytes:
    if not data.lstrip().startswith(b"-----BEGIN PGP"):
        return data
    out = b""
    for block in re.findall(
        rb"-----BEGIN PGP PUBLIC KEY BLOCK-----\r?\n(.*?)-----END PGP PUBLIC KEY BLOCK-----",
        data,
        re.S,
    ):
        lines = block.splitlines()
        # Skip armor headers (up to the first blank line, if headers exist).
        if b"" in [ln.strip() for ln in lines]:
            idx = [ln.strip() for ln in lines].index(b"")
            if any(b":" in ln for ln in lines[:idx]):
                lines = lines[idx + 1 :]
        body = b"".join(ln.strip() for ln in lines if not ln.startswith(b"="))
        out += base64.b64decode(body, validate=True)
    if not out:
        raise ValueError("armored file holds no public key block")
    return out


def primary_fingerprints(data: bytes) -> list[str]:
    """Fingerprints of the primary keys (packet tag 6) in a keyring."""
    data = dearmor(data)
    fps: list[str] = []
    i = 0
    while i < len(data):
        b = data[i]
        if not b & 0x80:
            raise ValueError(f"not an OpenPGP packet at offset {i}")
        if b & 0x40:  # new format
            tag = b & 0x3F
            o1 = data[i + 1]
            if o1 < 192:
                length, hdr = o1, 2
            elif o1 < 224:
                length, hdr = ((o1 - 192) << 8) + data[i + 2] + 192, 3
            elif o1 == 255:
                length, hdr = int.from_bytes(data[i + 2 : i + 6], "big"), 6
            else:
                raise ValueError("partial body length in a keyring")
        else:  # old format
            tag = (b >> 2) & 0x0F
            lt = b & 0x03
            if lt == 3:
                raise ValueError("indeterminate length in a keyring")
            n = (1, 2, 4)[lt]
            length, hdr = int.from_bytes(data[i + 1 : i + 1 + n], "big"), 1 + n
        body = data[i + hdr : i + hdr + length]
        if len(body) != length:
            raise ValueError("truncated OpenPGP packet")
        if tag == 6:
            version = body[0]
            if version == 4:
                fps.append(
                    hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest().upper()
                )
            elif version == 6:
                fps.append(
                    hashlib.sha256(b"\x9b" + len(body).to_bytes(4, "big") + body).hexdigest().upper()
                )
            else:
                raise ValueError(f"unsupported key version {version}")
        i += hdr + length
    return fps


def check_keyring(path: Path, allowed: list[str], required: list[str], rep: Report, label: str) -> bool:
    try:
        fps = primary_fingerprints(path.read_bytes())
    except (OSError, ValueError) as exc:
        rep.fail(f"{label}: cannot parse keyring {path}: {exc}")
        return False
    allowed_u = {a.upper() for a in allowed}
    if not fps:
        rep.fail(f"{label}: keyring {path} holds no primary key")
        return False
    extra = [fp for fp in fps if fp not in allowed_u]
    missing = [fp for fp in (required or allowed[:1]) if fp.upper() not in fps]
    if extra:
        rep.fail(f"{label}: keyring holds unexpected key(s) {extra}")
    if missing:
        rep.fail(f"{label}: keyring lacks required key(s) {missing}")
    if extra or missing:
        return False
    rep.ok(f"{label}: keyring fingerprints {fps}")
    return True


# --------------------------------------------------------------------------
# signature verification


def sqv_cleartext(inrelease: Path, keyrings: list[Path]) -> str | None:
    """Return the authenticated text of a clearsigned file, or None."""
    sqv = shutil.which("sqv")
    if sqv is None:
        raise RuntimeError("sqv not found (Debian 13 apt depends on it)")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "authenticated"
        cmd = [sqv]
        for k in keyrings:
            cmd += ["--keyring", str(k)]
        cmd += ["--cleartext", "--output", str(out), str(inrelease)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not out.exists():
            return None
        return out.read_text()


# --------------------------------------------------------------------------
# checks


def check_sums(kit: Path, expect_root: str | None, rep: Report) -> dict[str, str]:
    sums_path = kit / SUMS
    if not sums_path.is_file():
        rep.fail(f"{SUMS} missing")
        return {}
    root = sha256_file(sums_path)
    if expect_root:
        if root != expect_root.lower():
            rep.fail(f"root digest {root} != expected {expect_root.lower()}")
        else:
            rep.ok(f"root digest {root} matches the recorded value")
    else:
        rep.warn(f"root digest {root} not compared with a recorded value (UNANCHORED)")
    listed: dict[str, str] = {}
    for n, line in enumerate(sums_path.read_text().splitlines(), 1):
        m = re.fullmatch(r"([0-9a-f]{64})  (\S.*)", line)
        if not m:
            rep.fail(f"{SUMS} line {n} malformed")
            continue
        digest, rel = m.groups()
        if rel.startswith("/") or ".." in Path(rel).parts:
            rep.fail(f"{SUMS} line {n}: unsafe path {rel!r}")
            continue
        if rel in listed:
            rep.fail(f"{SUMS}: {rel} listed twice")
        listed[rel] = digest
    on_disk: set[str] = set()
    for p in kit.rglob("*"):
        rel = p.relative_to(kit).as_posix()
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode):
            rep.fail(f"symlink in kit: {rel}")
        elif stat.S_ISREG(st.st_mode):
            on_disk.add(rel)
        elif not stat.S_ISDIR(st.st_mode):
            rep.fail(f"special file in kit: {rel}")
    on_disk.discard(SUMS)
    for rel in sorted(set(listed) - on_disk):
        rep.fail(f"listed but missing: {rel}")
    for rel in sorted(on_disk - set(listed)):
        rep.fail(f"present but not listed: {rel}")
    bad = 0
    for rel in sorted(set(listed) & on_disk):
        try:
            actual = sha256_file(kit / rel)
        except OSError as exc:
            rep.fail(f"unreadable: {rel}: {exc}")
            bad += 1
            continue
        if actual != listed[rel]:
            rep.fail(f"digest mismatch: {rel}")
            bad += 1
    if not bad and set(listed) == on_disk:
        rep.ok(f"{len(listed)} files match {SUMS}")
    return listed


def check_manifest(kit: Path, listed: dict[str, str], rep: Report) -> dict:
    try:
        man = json.loads((kit / MANIFEST).read_text())
    except (OSError, ValueError) as exc:
        rep.fail(f"{MANIFEST} unreadable: {exc}")
        return {}
    files = {f["path"]: f for f in man.get("files", [])}
    expected = {k: v for k, v in listed.items() if k != MANIFEST}
    if set(files) != set(expected):
        rep.fail(f"{MANIFEST} file list differs from {SUMS}: "
                 f"{sorted(set(files) ^ set(expected))[:10]}")
    for path, entry in files.items():
        if expected.get(path) != entry.get("sha256"):
            rep.fail(f"{MANIFEST} digest for {path} differs from {SUMS}")
        elif (kit / path).is_file() and (kit / path).stat().st_size != entry.get("size"):
            rep.fail(f"{MANIFEST} size for {path} is wrong")
    if not rep.failures:
        rep.ok(f"{MANIFEST} agrees with {SUMS}")
    return man


def check_spec_and_lock(kit: Path, spec_path: Path, lock_path: Path, rep: Report) -> dict:
    spec = json.loads(spec_path.read_text())
    kit_spec = kit / SPEC
    if not kit_spec.is_file() or kit_spec.read_bytes() != spec_path.read_bytes():
        rep.fail(f"kit {SPEC} differs from the checkout's {spec_path} - kit built from other inputs")
    else:
        rep.ok("kit spec is byte-identical to the checkout's")
    kit_lock = kit / LOCK
    if not kit_lock.is_file() or kit_lock.read_bytes() != lock_path.read_bytes():
        rep.fail(f"kit {LOCK} differs from the checkout's {lock_path.name}")
    else:
        rep.ok("kit Python lock is byte-identical to the checkout's")
    return spec


def read_pins(text: str) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name, sep, version = line.partition("==")
        if not sep:
            raise ValueError(f"not an exact pin: {line!r}")
        key = norm_pkg(name)
        if key in pins:
            raise ValueError(f"duplicate pin {name}")
        pins[key] = version.strip()
    return pins


def check_python(kit: Path, spec: dict, lock_path: Path, rep: Report) -> None:
    try:
        pins = read_pins(lock_path.read_text())
    except ValueError as exc:
        rep.fail(f"lock: {exc}")
        return
    want = spec["python"]["lock_pin_count"]
    if len(pins) != want:
        rep.fail(f"lock has {len(pins)} pins, spec says {want}")
    hashed: dict[str, tuple[str, list[str]]] = {}
    try:
        text = (kit / HASHED_LOCK).read_text().replace("\\\n", " ")
    except OSError as exc:
        rep.fail(f"{HASHED_LOCK} unreadable: {exc}")
        return
    # Strict: pip would act on any option or extra requirement token here, so
    # only "name==version" followed by --hash=sha256:<64 hex> is accepted.
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        parts = line.split()
        if not parts:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9.+!_-]*)", parts[0])
        if not m:
            rep.fail(f"hashed lock: {parts[0]!r} is not a plain name==version requirement")
            continue
        name, version = m.groups()
        hashes = []
        for tok in parts[1:]:
            hm = re.fullmatch(r"--hash=sha256:([0-9a-f]{64})", tok)
            if not hm:
                rep.fail(f"hashed lock: unexpected token {tok!r} on {parts[0]}")
            else:
                hashes.append(hm.group(1))
        if not hashes:
            rep.fail(f"hashed lock: {parts[0]} has no sha256")
        key = norm_pkg(name)
        if key in hashed:
            rep.fail(f"hashed lock: {key} appears more than once")
        hashed[key] = (version, hashes)
    if {k: v[0] for k, v in hashed.items()} != pins:
        rep.fail("hashed lock does not pin exactly the lock's names and versions")
    wheels = {p.name: p for p in (kit / WHEELS).glob("*")} if (kit / WHEELS).is_dir() else {}
    by_digest = {sha256_file(p): p for p in wheels.values()}
    used: set[str] = set()
    for key, (version, hashes) in sorted(hashed.items()):
        match = [by_digest[h] for h in hashes if h in by_digest]
        if len(match) != 1:
            rep.fail(f"wheel for {key}=={version}: {len(match)} files match its hashes")
            continue
        whl = match[0]
        used.add(whl.name)
        if not whl.name.endswith(".whl"):
            rep.fail(f"{whl.name} is not a wheel (only binary wheels are allowed)")
        wname, wver = whl.name.split("-")[:2]
        if norm_pkg(wname) != key or wver != version:
            rep.fail(f"{whl.name} does not carry {key} {version}")
        pj = kit / PYPI / f"{key}=={version}.json"
        try:
            meta = json.loads(pj.read_text())
        except (OSError, ValueError) as exc:
            rep.fail(f"PyPI record for {key}=={version} unreadable: {exc}")
            continue
        published = {u["filename"]: u["digests"]["sha256"] for u in meta.get("urls", [])}
        if published.get(whl.name) != sha256_file(whl):
            rep.fail(f"{whl.name}: digest is not the one PyPI published")
    for extra in sorted(set(wheels) - used):
        rep.fail(f"wheelhouse holds an unlocked file: {extra}")
    if not any("wheel" in f or "PyPI" in f or "lock" in f for f in rep.failures):
        rep.ok(f"{len(used)} wheels match the hashed lock and PyPI's published digests")


def check_apt(kit: Path, spec: dict, debian_keyring: Path, rep: Report) -> None:
    # 1. keyrings for third-party archives, against this checkout's spec
    third = spec["third_party"]
    keyrings: dict[str, Path] = {"debian": debian_keyring}
    for name, src in third.items():
        path = kit / KEYRINGS / src["keyring"]
        if check_keyring(path, src["fingerprints"], src.get("require_fingerprints", []), rep, name):
            keyrings[name] = path
    if not debian_keyring.is_file():
        rep.fail(f"Debian keyring {debian_keyring} not found on this system")
        return

    # 2. InRelease signatures and the authenticated Packages digests. Each
    # index is bound to the archive whose key signed it, and that archive must
    # be the one the spec expects: Debian-signed releases need Origin "Debian"
    # and a Codename in spec debian.suites (trixie, trixie-updates,
    # trixie-security); Debian's Suite field (stable, stable-updates, ...) is a
    # moving alias and is not checked. A third-party release needs its spec
    # suite as Suite or Codename.
    lists = kit / LISTS
    deb = spec["debian"]
    # packages sha256 -> (archive, release label, size)
    authenticated: dict[str, tuple[str, str, int]] = {}
    inreleases = sorted(lists.glob("*InRelease")) if lists.is_dir() else []
    if not inreleases:
        rep.fail("no InRelease files in the kit's provenance")
    for ir in inreleases:
        signer = None
        text = None
        for name, kr in keyrings.items():
            text = sqv_cleartext(ir, [kr])
            if text is not None:
                signer = name
                break
        if signer is None:
            rep.fail(f"{ir.name}: no trusted key verifies this InRelease")
            continue
        fields = parse_deb822(text)[0]
        origin, suite, codename = (fields.get(k, "?") for k in ("Origin", "Suite", "Codename"))
        if signer == "debian":
            if origin != "Debian":
                rep.fail(f"{ir.name}: Debian key signed a non-Debian origin {origin!r}")
                continue
            # Debian's Suite is the moving alias ("stable", "stable-security");
            # Codename names the release ("trixie", "trixie-security").
            if codename not in deb["suites"]:
                rep.fail(f"{ir.name}: Debian release {suite!r}/{codename!r} is not one of "
                         f"{', '.join(deb['suites'])}")
                continue
        elif third[signer]["suite"] not in (suite, codename):
            rep.fail(f"{ir.name}: {signer} release {suite!r}/{codename!r} is not {third[signer]['suite']!r}")
            continue
        label = f"{signer} {suite}"
        for row in fields.get("SHA256", "").splitlines():
            row = row.split()
            if len(row) == 3 and SHA256_RE.match(row[0]) and row[1].isdigit():
                authenticated[row[0]] = (signer, label, int(row[1]))
        rep.ok(f"{ir.name}: signed by the {signer} key ({suite}/{codename}), Date {fields.get('Date', '?')}")

    # deb sha256 -> every authenticated (stanza, archive, release) carrying it
    upstream: dict[str, list[tuple[dict[str, str], str, str]]] = {}
    for pk in sorted(lists.glob("*_Packages")):
        digest = sha256_file(pk)
        if digest not in authenticated:
            rep.fail(f"{pk.name}: digest not listed in any verified InRelease")
            continue
        signer, label, size = authenticated[digest]
        if size != pk.stat().st_size:
            rep.fail(f"{pk.name}: size differs from the InRelease entry")
            continue
        for st in parse_deb822(pk.read_text()):
            if "SHA256" in st:
                upstream.setdefault(st["SHA256"], []).append((st, signer, label))
    if not upstream:
        rep.fail("no verified upstream Packages index")
        return
    rep.ok(f"{len(upstream)} upstream package files authenticated")

    # Which archive may supply which package: third-party archives only their
    # listed packages; everything else only Debian.
    owner = {pkg: name for name, src in third.items() for pkg in src.get("packages", [])}

    def admissible(pkg: str, signer: str) -> bool:
        return signer == owner.get(pkg, "debian")

    # 3. the kit's local index, stanza by stanza, and the pool files
    try:
        local = parse_deb822((kit / REPO_PACKAGES).read_text())
    except (OSError, ValueError) as exc:
        rep.fail(f"{REPO_PACKAGES} unreadable: {exc}")
        return
    pool_files = {p.name for p in (kit / POOL).glob("*")} if (kit / POOL).is_dir() else set()
    seen: set[str] = set()
    index: dict[str, dict[str, str]] = {}
    expected_lcnc = third["linuxcnc"].get("expected_debs", {})
    for st in local:
        digest = st.get("SHA256", "")
        ident = f"{st.get('Package')}_{st.get('Version')}_{st.get('Architecture')}"
        if st.get("Package") in index:
            rep.fail(f"local index lists {st.get('Package')} more than once")
        if digest not in upstream:
            rep.fail(f"local index entry {ident} has no authenticated upstream entry")
            continue
        body = {k: v for k, v in st.items() if k != "Filename"}
        same = [(up, signer, label) for up, signer, label in upstream[digest]
                if {k: v for k, v in up.items() if k != "Filename"} == body]
        if not same:
            rep.fail(f"local index entry {ident} differs from the signed upstream entry")
            continue
        allowed = [label for _, signer, label in same if admissible(st["Package"], signer)]
        if not allowed:
            rep.fail(f"{ident} is signed only by {sorted({s for _, s, _ in same})}, "
                     f"but may come only from {owner.get(st['Package'], 'debian')}")
        fn = st.get("Filename", "")
        if not fn.startswith("pool/") or "/" in fn[5:] or fn[5:] not in pool_files:
            rep.fail(f"local index entry {ident}: bad or missing file {fn!r}")
            continue
        path = kit / POOL / fn[5:]
        if path.stat().st_size != int(st["Size"]) or sha256_file(path) != digest:
            rep.fail(f"{fn}: size or digest differs from the index")
        if ident in expected_lcnc and expected_lcnc[ident] != digest:
            rep.fail(f"{ident}: digest differs from the vetted mill copy")
        seen.add(fn[5:])
        index[st["Package"]] = st
    for extra in sorted(pool_files - seen):
        rep.fail(f"pool file without an index entry: {extra}")
    for ident, digest in expected_lcnc.items():
        pkg, ver, arch = ident.split("_")
        st = index.get(pkg)
        if pkg in ("linuxcnc-uspace", "linuxcnc-uspace-dev") and (st is None or st["Version"] != ver):
            rep.fail(f"required {ident} is not in the kit")

    # 4. every requested package is present, at the pinned version where pinned
    for gname, group in spec["package_groups"].items():
        gfile = kit / GROUPS / f"{gname}.txt"
        listed = [ln.strip() for ln in gfile.read_text().splitlines()] if gfile.is_file() else None
        if listed is None or [p for p in listed if p] != group["packages"]:
            rep.fail(f"group file {gname}.txt missing or differs from the spec")
        for req in group["packages"]:
            name, _, ver = req.partition("=")
            st = index.get(name)
            if st is None:
                provided = [s for s in index.values() if re.search(rf"(^|,\s*){re.escape(name)}(\s|,|$)", s.get("Provides", ""))]
                if not provided:
                    rep.fail(f"group {gname}: {name} is not in the kit")
            elif ver and st["Version"] != ver:
                rep.fail(f"group {gname}: {name} is {st['Version']}, spec pins {ver}")
    if not any("index" in f or "group" in f or "pool" in f or "InRelease" in f for f in rep.failures):
        rep.ok(f"{len(index)} local packages trace to signed upstream indexes; all groups complete")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--kit", required=True, type=Path)
    ap.add_argument("--expect-root", help="SHA-256 of the kit's SHA256SUMS, recorded at build time")
    ap.add_argument("--require-anchor", action="store_true", help="fail when --expect-root is not given")
    ap.add_argument("--debian-keyring", type=Path, default=Path(DEFAULT_DEBIAN_KEYRING))
    ap.add_argument("--spec", type=Path, default=HERE / "kit-spec.json")
    ap.add_argument("--lock", type=Path, default=REPO_ROOT / "requirements-lathe-trixie.txt")
    ap.add_argument("--json", type=Path, help="write the report here as JSON")
    args = ap.parse_args(argv)

    if args.expect_root and not SHA256_RE.match(args.expect_root.lower()):
        print("--expect-root must be 64 hex digits", file=sys.stderr)
        return 2
    kit = args.kit.resolve()
    if not kit.is_dir():
        print(f"no kit at {kit}", file=sys.stderr)
        return 2

    rep = Report()
    print(f"Verifying {kit}", flush=True)
    listed = check_sums(kit, args.expect_root, rep)
    # Everything below reads files; stop if the tree itself does not hold up,
    # so a damaged kit produces one clear story rather than hundreds of lines.
    if not rep.failures:
        check_manifest(kit, listed, rep)
        spec = check_spec_and_lock(kit, args.spec, args.lock, rep)
        try:
            check_python(kit, spec, args.lock, rep)
            check_apt(kit, spec, args.debian_keyring, rep)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            rep.fail(f"verification aborted: {type(exc).__name__}: {exc}")
    info = {}
    try:
        info = json.loads((kit / KIT_INFO).read_text())
    except (OSError, ValueError):
        if not rep.failures:
            rep.fail(f"{KIT_INFO} unreadable")

    anchored = bool(args.expect_root)
    if args.json:
        args.json.write_text(json.dumps({
            "kit": str(kit), "anchored": anchored, "failures": rep.failures,
            "warnings": rep.warnings, "notes": rep.notes, "kit_info": info,
        }, indent=2) + "\n")
    print()
    if rep.failures:
        print(f"RESULT: FAIL ({len(rep.failures)} problem(s)). Do not install from this kit.")
        return 1
    if not anchored:
        print("RESULT: PASS (UNANCHORED) - contents are internally consistent and trace to signed "
              "upstream indexes, but the root digest was not compared with a recorded value.")
        return 1 if args.require_anchor else 0
    print(f"RESULT: PASS - kit built {info.get('built_utc', '?')} from {info.get('source_commit', '?')}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
