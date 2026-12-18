"""venv_imports.py: import names come from installed files, and must load from the venv."""

import importlib
import importlib.util
import sys
from importlib import metadata
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "venv_imports", Path(__file__).resolve().parents[2] / "scripts/migration/offline-kit/venv_imports.py")
venv_imports = importlib.util.module_from_spec(_spec)
sys.modules["venv_imports"] = venv_imports
_spec.loader.exec_module(venv_imports)


def make_dist(site, name, files, top_level=None, create=True):
    """A minimal installed distribution: dist-info with METADATA, RECORD, optional top_level.txt."""
    info = site / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
    record = list(files) + [f"{info.name}/METADATA,,", f"{info.name}/RECORD,,"]
    if top_level is not None:
        (info / "top_level.txt").write_text("\n".join(top_level) + "\n")
        record.append(f"{info.name}/top_level.txt,,")
    (info / "RECORD").write_text("".join(f"{r.split(',')[0]},,\n" for r in record))
    if create:
        for rel in files:
            p = site / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("")
    return metadata.PathDistribution(info)


@pytest.fixture
def site(tmp_path, monkeypatch):
    root = tmp_path / "venv/lib/python3/site-packages"
    root.mkdir(parents=True)
    monkeypatch.setattr(sys, "path", [str(root)] + sys.path)
    importlib.invalidate_caches()
    yield root
    importlib.invalidate_caches()


def test_top_level_txt_extra_names_ignored(site):
    # cadquery-ocp-novtk 7.9.3.1.1 shape: top_level.txt names modules the wheel does not ship.
    dist = make_dist(site, "kitfix-novtk",
                     ["kitfixocp/__init__.py", "kitfixocp/core.cpython-313-x86_64-linux-gnu.so",
                      "kitfix_novtk.libs/libTKernel-abc.so.7.9.3"],
                     top_level=["kitfixocp", "kitfix_novtk", "dist"])
    assert venv_imports.import_roots(dist) == ["kitfixocp"]
    assert venv_imports.check_dist(dist, site.parents[2]) == []


def test_real_package_missing_fails(site):
    dist = make_dist(site, "kitfix-gone", ["kitfixgone/__init__.py"], top_level=["kitfixgone"], create=False)
    errors = venv_imports.check_dist(dist, site.parents[2])
    assert any("kitfixgone not found" in e for e in errors)
    assert any("RECORD files missing" in e for e in errors)


def test_module_resolving_outside_venv_fails(site, tmp_path, monkeypatch):
    dist = make_dist(site, "kitfix-shadow", ["kitfixshadow.py"])
    elsewhere = tmp_path / "debian-dist-packages"
    elsewhere.mkdir()
    (elsewhere / "kitfixshadow.py").write_text("")
    monkeypatch.setattr(sys, "path", [str(elsewhere)] + sys.path)
    importlib.invalidate_caches()
    errors = venv_imports.check_dist(dist, site.parents[2])
    assert errors and "not " + str(site.parents[2].resolve()) in errors[0]


def test_single_file_and_extension_modules(site):
    dist = make_dist(site, "kitfix-mods",
                     ["kitfixone.py", "kitfixext.cpython-313-x86_64-linux-gnu.so", "_kitfixprivate.so",
                      "../../../bin/kitfix-tool", "bin/kitfix-other"])
    assert venv_imports.import_roots(dist) == ["kitfixext", "kitfixone"]
    # The .so is an empty placeholder: find_spec locates it without loading it.
    assert venv_imports.check_dist(dist, site.parents[2]) == []


def test_namespace_package_inside_venv_passes(site):
    dist = make_dist(site, "kitfix-ns", ["kitfixns/sub/mod.py"])
    assert venv_imports.import_roots(dist) == ["kitfixns"]
    assert venv_imports.check_dist(dist, site.parents[2]) == []


def test_deleted_record_file_fails(site):
    dist = make_dist(site, "kitfix-partial", ["kitfixpart/__init__.py", "kitfixpart/core.py"])
    (site / "kitfixpart/core.py").unlink()
    errors = venv_imports.check_dist(dist, site.parents[2])
    assert errors and "RECORD files missing" in errors[0]


def test_missing_record_fails(site):
    dist = make_dist(site, "kitfix-norecord", ["kitfixnorec.py"])
    (Path(dist._path) / "RECORD").unlink()
    assert venv_imports.check_dist(dist, site.parents[2]) == ["kitfix-norecord: no RECORD"]


@pytest.fixture
def late_site(site, monkeypatch):
    """The fixture site after the stdlib on sys.path, as in a real venv."""
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(site)] + [str(site)])
    importlib.invalidate_caches()
    return site


def test_reviewed_stdlib_shadowed_name_passes(late_site, monkeypatch):
    # svgelements 1.9.6 shape: ships a top-level "test" package that the stdlib shadows.
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-shadowed": {"json"}})
    dist = make_dist(late_site, "kitfix-shadowed", ["json/__init__.py", "kitfixsh/__init__.py"])
    assert venv_imports.check_dist(dist, late_site.parents[2]) == []


def test_unreviewed_stdlib_shadowed_name_fails(late_site, monkeypatch):
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {})
    dist = make_dist(late_site, "kitfix-shadowed", ["json/__init__.py"])
    errors = venv_imports.check_dist(dist, late_site.parents[2])
    assert errors and "json resolves to" in errors[0]


def test_reviewed_name_outside_stdlib_and_venv_fails(site, tmp_path, monkeypatch):
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-fake": {"kitfixelse"}})
    dist = make_dist(site, "kitfix-fake", ["kitfixelse.py", "kitfixreal/__init__.py"])
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    (elsewhere / "kitfixelse.py").write_text("")
    monkeypatch.setattr(sys, "path", [str(elsewhere)] + sys.path)
    importlib.invalidate_caches()
    errors = venv_imports.check_dist(dist, site.parents[2])
    assert len(errors) == 1 and "neither the stdlib nor" in errors[0]


def test_real_spec_exception_is_only_svgelements_test():
    assert venv_imports.STDLIB_SHADOWED == {"svgelements": {"test"}}


def test_empty_record_fails(site):
    dist = make_dist(site, "kitfix-empty", [])
    (Path(dist._path) / "RECORD").write_text("")
    assert venv_imports.check_dist(dist, site.parents[2]) == ["kitfix-empty: empty RECORD"]


def test_no_importable_root_fails(site):
    # Only data, scripts and a .libs directory: nothing to import, so nothing proven.
    dist = make_dist(site, "kitfix-dataonly", ["kitfix_dataonly.libs/libx.so.1", "bin/kitfix-run"])
    errors = venv_imports.check_dist(dist, site.parents[2])
    assert errors == ["kitfix-dataonly: no importable top-level module to check"]


def test_only_reviewed_exception_names_fails(late_site, monkeypatch):
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-onlyex": {"json"}})
    dist = make_dist(late_site, "kitfix-onlyex", ["json/__init__.py"])
    errors = venv_imports.check_dist(dist, late_site.parents[2])
    assert errors == ["kitfix-onlyex: no importable top-level module to check"]


def test_debian_collision_with_shadowed_real_module_fails(late_site, tmp_path, monkeypatch):
    # svgelements shape: the reviewed "test" collision is accepted, but the real
    # module shadowed from outside the venv still fails.
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-svg": {"json"}})
    dist = make_dist(late_site, "kitfix-svg", ["kitfixsvg/__init__.py", "json/__init__.py"])
    elsewhere = tmp_path / "dist-packages"
    (elsewhere / "kitfixsvg").mkdir(parents=True)
    (elsewhere / "kitfixsvg/__init__.py").write_text("")
    monkeypatch.setattr(sys, "path", [str(elsewhere)] + sys.path)
    importlib.invalidate_caches()
    errors = venv_imports.check_dist(dist, late_site.parents[2])
    assert len(errors) == 1 and "kitfixsvg resolves to" in errors[0]


def test_debian_collision_with_real_module_in_venv_passes(late_site, monkeypatch):
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-svg": {"json"}})
    dist = make_dist(late_site, "kitfix-svg", ["kitfixsvg/__init__.py", "json/__init__.py"])
    assert venv_imports.check_dist(dist, late_site.parents[2]) == []


def test_reviewed_exception_record_files_still_required(late_site, monkeypatch):
    monkeypatch.setattr(venv_imports, "STDLIB_SHADOWED", {"kitfix-svg": {"json"}})
    dist = make_dist(late_site, "kitfix-svg", ["kitfixsvg/__init__.py", "json/__init__.py", "json/test_a.py"])
    (late_site / "json/test_a.py").unlink()
    errors = venv_imports.check_dist(dist, late_site.parents[2])
    assert errors and "RECORD files missing" in errors[0]
