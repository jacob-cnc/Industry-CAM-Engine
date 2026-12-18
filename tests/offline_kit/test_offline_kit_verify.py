"""Synthetic-fixture tests for the offline kit verifier (work package 5).

Every fixture is generated here: throwaway OpenPGP keys stand in for the
Debian and LinuxCNC archive keys, fake .deb and .whl files carry arbitrary
bytes. Nothing from the lathe and nothing downloaded is used.

The point of each damaged-kit test is that the verifier says FAIL, including
when an attacker (or a careless copy) rewrites SHA256SUMS to match the damage:
the signed-index chain must catch what the checksum list no longer can.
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

ROOT = Path(__file__).resolve().parents[2]
KIT_DIR = ROOT / "scripts" / "migration" / "offline-kit"

pytestmark = pytest.mark.skipif(
    shutil.which("gpg") is None or shutil.which("sqv") is None,
    reason="needs gpg (fixture signing) and sqv (Debian 13's verifier)",
)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, KIT_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


verify_kit = _load("verify_kit")
kit_build = _load("kit_build")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Keys:
    """Two throwaway signing keys in a private GNUPGHOME."""

    def __init__(self, home: Path):
        self.home = home
        home.mkdir(mode=0o700)
        self.env = {**os.environ, "GNUPGHOME": str(home)}
        self.fpr = {}
        for name in ("debian", "linuxcnc", "rogue"):
            subprocess.run(
                ["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                 "--quick-gen-key", f"{name} test <{name}@example.invalid>", "ed25519", "sign", "never"],
                env=self.env, check=True, capture_output=True,
            )
            out = subprocess.run(["gpg", "--batch", "--with-colons", "--fingerprint", f"{name}@example.invalid"],
                                 env=self.env, check=True, capture_output=True, text=True).stdout
            self.fpr[name] = next(l.split(":")[9] for l in out.splitlines() if l.startswith("fpr"))

    def export(self, name: str, dest: Path) -> Path:
        data = subprocess.run(["gpg", "--batch", "--export", self.fpr[name]], env=self.env,
                              check=True, capture_output=True).stdout
        dest.write_bytes(data)
        return dest

    def clearsign(self, name: str, text: str, dest: Path) -> None:
        r = subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                            "--local-user", self.fpr[name], "--clearsign"],
                           input=text.encode(), env=self.env, check=True, capture_output=True)
        dest.write_bytes(r.stdout)


def stanza(pkg: str, ver: str, arch: str, data: bytes, filename: str, extra: str = "") -> str:
    return (f"Package: {pkg}\nVersion: {ver}\nArchitecture: {arch}\n{extra}"
            f"Filename: {filename}\nSize: {len(data)}\nSHA256: {sha(data)}\n")


def inrelease_text(origin: str, packages: bytes, codename: str = "trixie") -> str:
    # Real Debian shape: Suite is the alias, Codename the release.
    suite = "stable" if codename == "trixie" else "oldstable"
    return (f"Origin: {origin}\nSuite: {suite}\nCodename: {codename}\n"
            f"Date: Thu, 17 Dec 2026 00:00:00 UTC\nSHA256:\n"
            f" {sha(packages)} {len(packages)} main/binary-amd64/Packages\n")


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    return Keys(tmp_path_factory.mktemp("gnupg") / "home")


def _resign(env, signer: str, origin: str, codename: str = "trixie") -> None:
    lists = env.kit / "provenance/apt-lists"
    pk = next(lists.glob(f"example_{signer}_*_Packages"))
    env.keys.clearsign(signer, inrelease_text(origin, pk.read_bytes(), codename),
                       lists / f"example_{signer}_dists_trixie_InRelease")


@pytest.fixture
def env(tmp_path, keys):
    """A complete, valid synthetic kit plus the checkout-side spec and lock."""
    kit = tmp_path / "kit"
    debs = {
        "core-tool_1.0-1_amd64.deb": ("core-tool", "1.0-1", "amd64", b"deb core-tool", "debian"),
        "linuxcnc-uspace_1%3a2.9.10_amd64.deb": ("linuxcnc-uspace", "1:2.9.10", "amd64", b"deb lcnc", "linuxcnc"),
    }
    lock_text = "# test lock\nalpha==1.0\nBeta_Pkg==2.0\n"
    wheels = {"alpha-1.0-py3-none-any.whl": b"wheel alpha", "beta_pkg-2.0-py3-none-any.whl": b"wheel beta"}
    spec = {
        "spec_version": 1,
        "debian": {"codename": "trixie", "suites": ["trixie", "trixie-updates", "trixie-security"]},
        "third_party": {
            "linuxcnc": {
                "packages": ["linuxcnc-uspace"],
                "suite": "trixie",
                "keyring": "linuxcnc.gpg",
                "fingerprints": [keys.fpr["linuxcnc"]],
                "expected_debs": {"linuxcnc-uspace_1:2.9.10_amd64": sha(b"deb lcnc")},
            }
        },
        "package_groups": {
            "core": {"install_by_default": True, "packages": ["core-tool", "linuxcnc-uspace=1:2.9.10"]}
        },
        "python": {"lock": "requirements-lathe-trixie.txt", "lock_pin_count": 2, "index": "x"},
        "repo_files": {"files": []},
    }
    spec_path = tmp_path / "kit-spec.json"
    spec_path.write_text(json.dumps(spec, indent=1))
    lock_path = tmp_path / "requirements-lathe-trixie.txt"
    lock_path.write_text(lock_text)
    debian_keyring = keys.export("debian", tmp_path / "debian-archive-keyring.pgp")

    (kit / "apt/repo/pool").mkdir(parents=True)
    (kit / "provenance/apt-lists").mkdir(parents=True)
    local = []
    for origin, signer in (("Debian", "debian"), ("LinuxCNC", "linuxcnc")):
        rows = [(fn, v) for fn, v in debs.items() if v[4] == signer]
        upstream = "\n".join(stanza(v[0], v[1], v[2], v[3], f"pool/main/x/{fn}") for fn, v in rows)
        pk = upstream.encode()
        prefix = f"example_{signer}_dists_trixie_main_binary-amd64"
        (kit / f"provenance/apt-lists/{prefix}_Packages").write_bytes(pk)
        keys.clearsign(signer, inrelease_text(origin, pk), kit / f"provenance/apt-lists/example_{signer}_dists_trixie_InRelease")
        for fn, v in rows:
            (kit / "apt/repo/pool" / fn).write_bytes(v[3])
            local.append(stanza(v[0], v[1], v[2], v[3], f"pool/{fn}"))
    (kit / "apt/repo/Packages").write_text("\n".join(local))
    (kit / "apt/keyrings").mkdir()
    keys.export("linuxcnc", kit / "apt/keyrings/linuxcnc.gpg")
    (kit / "apt/groups").mkdir()
    (kit / "apt/groups/core.txt").write_text("core-tool\nlinuxcnc-uspace=1:2.9.10\n")

    (kit / "python/wheels").mkdir(parents=True)
    (kit / "provenance/pypi").mkdir(parents=True)
    hashed = ["# hashed"]
    for (fn, data), (key, name, ver) in zip(wheels.items(), [("alpha", "alpha", "1.0"), ("beta-pkg", "Beta_Pkg", "2.0")]):
        (kit / "python/wheels" / fn).write_bytes(data)
        (kit / "provenance/pypi" / f"{key}=={ver}.json").write_text(
            json.dumps({"urls": [{"filename": fn, "digests": {"sha256": sha(data)}}]}))
        hashed.append(f"{name}=={ver} \\\n    --hash=sha256:{sha(data)}")
    (kit / "python/requirements-lathe-trixie.hashes.txt").write_text("\n".join(hashed) + "\n")
    (kit / "python/requirements-lathe-trixie.txt").write_text(lock_text)
    (kit / "spec").mkdir()
    shutil.copy2(spec_path, kit / "spec/kit-spec.json")
    root = kit_build.finish(kit, {"built_utc": "2026-12-18T00:00:00Z", "source_commit": "test",
                                  "default_groups": ["core"]})

    class Env:
        pass

    e = Env()
    e.kit, e.root, e.spec, e.lock, e.debian, e.keys, e.tmp = kit, root, spec_path, lock_path, debian_keyring, keys, tmp_path

    def run(root=None, extra=()):
        argv = ["--kit", str(kit), "--spec", str(spec_path), "--lock", str(lock_path),
                "--debian-keyring", str(debian_keyring)]
        if root:
            argv += ["--expect-root", root]
        return verify_kit.main(argv + list(extra))

    def reseal():
        """What a careless copy or an attacker does: regenerate the checksums."""
        for f in ("SHA256SUMS", "MANIFEST.json"):
            (kit / f).unlink()
        info = json.loads((kit / "KIT-INFO.json").read_text())
        (kit / "KIT-INFO.json").unlink()
        return kit_build.finish(kit, info)

    e.run, e.reseal = run, reseal
    return e


def test_good_kit_passes_anchored(env, capsys):
    assert env.run(env.root) == 0
    assert "RESULT: PASS - kit built" in capsys.readouterr().out


def test_unanchored_is_reported_and_can_be_required(env, capsys):
    assert env.run() == 0
    assert "UNANCHORED" in capsys.readouterr().out
    assert env.run(extra=["--require-anchor"]) == 1


def test_wrong_root_digest_fails(env):
    assert env.run("0" * 64) == 1


def test_fingerprint_parser_matches_gpg(env):
    data = (env.kit / "apt/keyrings/linuxcnc.gpg").read_bytes()
    assert verify_kit.primary_fingerprints(data) == [env.keys.fpr["linuxcnc"]]
    armored = subprocess.run(["gpg", "--batch", "--armor", "--export", env.keys.fpr["linuxcnc"]],
                             env=env.keys.env, check=True, capture_output=True).stdout
    assert verify_kit.primary_fingerprints(armored) == [env.keys.fpr["linuxcnc"]]


def test_incomplete_kit_without_sums_fails(env):
    (env.kit / "SHA256SUMS").unlink()
    assert env.run(env.root) == 1


def test_missing_file_fails(env):
    (env.kit / "apt/repo/pool/core-tool_1.0-1_amd64.deb").unlink()
    assert env.run(env.root) == 1


def test_extra_file_fails(env):
    (env.kit / "apt/repo/pool/stray.deb").write_bytes(b"x")
    assert env.run(env.root) == 1


def test_symlink_fails(env):
    (env.kit / "link").symlink_to(env.kit / "README-missing")
    assert env.run(env.root) == 1


def test_truncated_file_fails(env):
    p = env.kit / "python/wheels/alpha-1.0-py3-none-any.whl"
    p.write_bytes(p.read_bytes()[:3])
    assert env.run(env.root) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads mode-000 files")
def test_unreadable_file_fails(env):
    p = env.kit / "apt/repo/Packages"
    p.chmod(0)
    try:
        assert env.run(env.root) == 1
    finally:
        p.chmod(0o644)


def test_resealed_tampered_deb_still_fails(env):
    (env.kit / "apt/repo/pool/core-tool_1.0-1_amd64.deb").write_bytes(b"evil")
    new_root = env.reseal()
    assert env.run(new_root) == 1


def test_resealed_tampered_upstream_index_fails(env):
    pk = next((env.kit / "provenance/apt-lists").glob("example_debian_*_Packages"))
    pk.write_text(pk.read_text() + "\nPackage: injected\nVersion: 1\nArchitecture: amd64\nSHA256: " + "1" * 64 + "\n")
    assert env.run(env.reseal()) == 1


def test_resealed_changed_local_stanza_fails(env):
    p = env.kit / "apt/repo/Packages"
    p.write_text(p.read_text().replace("Package: core-tool\n", "Package: core-tool\nDepends: evil\n"))
    assert env.run(env.reseal()) == 1


def test_inrelease_signed_by_untrusted_key_fails(env):
    pk = next((env.kit / "provenance/apt-lists").glob("example_debian_*_Packages"))
    ir = env.kit / "provenance/apt-lists/example_debian_dists_trixie_InRelease"
    env.keys.clearsign("rogue", inrelease_text("Debian", pk.read_bytes()), ir)
    assert env.run(env.reseal()) == 1


def test_debian_key_signing_foreign_origin_fails(env):
    pk = next((env.kit / "provenance/apt-lists").glob("example_debian_*_Packages"))
    ir = env.kit / "provenance/apt-lists/example_debian_dists_trixie_InRelease"
    env.keys.clearsign("debian", inrelease_text("NotDebian", pk.read_bytes()), ir)
    assert env.run(env.reseal()) == 1


def test_linuxcnc_package_from_wrong_archive_fails(env, keys):
    # Move the LinuxCNC deb's signed entry under the Debian key: signed, but
    # not by the archive the spec requires for linuxcnc-*.
    lists = env.kit / "provenance/apt-lists"
    deb_pk = next(lists.glob("example_debian_*_Packages"))
    lc_pk = next(lists.glob("example_linuxcnc_*_Packages"))
    merged = deb_pk.read_bytes() + b"\n" + lc_pk.read_bytes()
    deb_pk.write_bytes(merged)
    lc_pk.unlink()
    (lists / "example_linuxcnc_dists_trixie_InRelease").unlink()
    keys.clearsign("debian", inrelease_text("Debian", merged), lists / "example_debian_dists_trixie_InRelease")
    assert env.run(env.reseal()) == 1


def test_linuxcnc_digest_must_match_vetted_copy(env):
    spec = json.loads(env.spec.read_text())
    spec["third_party"]["linuxcnc"]["expected_debs"]["linuxcnc-uspace_1:2.9.10_amd64"] = "2" * 64
    env.spec.write_text(json.dumps(spec, indent=1))
    shutil.copy2(env.spec, env.kit / "spec/kit-spec.json")
    assert env.run(env.reseal()) == 1


def test_keyring_with_extra_key_fails(env, keys):
    kr = env.kit / "apt/keyrings/linuxcnc.gpg"
    kr.write_bytes(kr.read_bytes() + keys.export("rogue", env.tmp / "rogue.gpg").read_bytes())
    assert env.run(env.reseal()) == 1


def test_spec_differing_from_checkout_fails(env):
    env.spec.write_text(env.spec.read_text() + " ")
    assert env.run(env.root) == 1


def test_lock_differing_from_checkout_fails(env):
    env.lock.write_text(env.lock.read_text().replace("alpha==1.0", "alpha==1.1"))
    assert env.run(env.root) == 1


def test_swapped_wheel_fails_pypi_digest(env):
    whl = env.kit / "python/wheels/alpha-1.0-py3-none-any.whl"
    whl.write_bytes(b"other wheel")
    h = env.kit / "python/requirements-lathe-trixie.hashes.txt"
    h.write_text(h.read_text().replace(sha(b"wheel alpha"), sha(b"other wheel")))
    assert env.run(env.reseal()) == 1


def test_unlocked_wheel_fails(env):
    (env.kit / "python/wheels/gamma-1.0-py3-none-any.whl").write_bytes(b"g")
    assert env.run(env.reseal()) == 1


def test_missing_group_package_fails(env):
    spec = json.loads(env.spec.read_text())
    spec["package_groups"]["core"]["packages"].append("absent-pkg")
    env.spec.write_text(json.dumps(spec, indent=1))
    shutil.copy2(env.spec, env.kit / "spec/kit-spec.json")
    (env.kit / "apt/groups/core.txt").write_text("\n".join(spec["package_groups"]["core"]["packages"]) + "\n")
    assert env.run(env.reseal()) == 1


def test_json_report_written(env):
    out = env.tmp / "report.json"
    assert env.run(env.root, ["--json", str(out)]) == 0
    rep = json.loads(out.read_text())
    assert rep["anchored"] and not rep["failures"]


def test_debian_package_from_trusted_third_party_key_fails(env, keys):
    # The LinuxCNC key is trusted, but only for LinuxCNC's packages.
    lists = env.kit / "provenance/apt-lists"
    deb_pk = next(lists.glob("example_debian_*_Packages"))
    lc_pk = next(lists.glob("example_linuxcnc_*_Packages"))
    merged = lc_pk.read_bytes() + b"\n" + deb_pk.read_bytes()
    lc_pk.write_bytes(merged)
    deb_pk.unlink()
    (lists / "example_debian_dists_trixie_InRelease").unlink()
    keys.clearsign("linuxcnc", inrelease_text("LinuxCNC", merged), lists / "example_linuxcnc_dists_trixie_InRelease")
    assert env.run(env.reseal()) == 1


def test_debian_index_for_another_release_fails(env):
    _resign(env, "debian", "Debian", codename="bookworm")
    assert env.run(env.reseal()) == 1


def test_third_party_index_for_another_suite_fails(env):
    _resign(env, "linuxcnc", "LinuxCNC", codename="bookworm")
    assert env.run(env.reseal()) == 1


def test_resigned_valid_index_still_passes(env):
    # Control for the two tests above: re-signing with the right release passes.
    _resign(env, "debian", "Debian")
    assert env.run(env.reseal()) == 0


@pytest.mark.parametrize("bad", [
    "alpha==1.0 \\\n    --hash=sha256:{a}\n",                       # duplicate row
    "--extra-index-url https://example.invalid/simple\n",             # pip option
    "alpha==1.0 --hash=sha256:{a} --no-binary=:all:\n",                # option on a row
    "-e ./local\n",                                                     # editable
    "gamma>=1\n",                                                       # not an exact pin
])
def test_hashed_lock_rejects_extra_rows_and_options(env, bad):
    h = env.kit / "python/requirements-lathe-trixie.hashes.txt"
    h.write_text(h.read_text() + bad.format(a=sha(b"wheel alpha")))
    assert env.run(env.reseal()) == 1


def test_real_spec_is_consistent():
    spec = json.loads((KIT_DIR / "kit-spec.json").read_text())
    lock = verify_kit.read_pins((ROOT / spec["python"]["lock"]).read_text())
    assert len(lock) == spec["python"]["lock_pin_count"]
    lc = spec["third_party"]["linuxcnc"]
    assert "linuxcnc-uspace=1:2.9.10" in spec["package_groups"]["core"]["packages"]
    files = lc["mill_repo"]["files"]
    assert files["commissioning/pc/linuxcnc-2.9.10/linuxcnc-uspace_2.9.10_amd64.deb"] == \
        lc["expected_debs"]["linuxcnc-uspace_1:2.9.10_amd64"]
    owners = [p for src in spec["third_party"].values() for p in src["packages"]]
    assert len(owners) == len(set(owners))
    assert spec["debian"]["codename"] == spec["target"]["codename"]
    # Dropped by owner decisions D4 and D5: never in the kit.
    every = [p for g in spec["package_groups"].values() for p in g["packages"]]
    assert not {"mesact", "code"} & {p.split("=")[0] for p in every}
    for rel in spec["repo_files"]["files"]:
        assert (ROOT / rel).is_file(), rel
