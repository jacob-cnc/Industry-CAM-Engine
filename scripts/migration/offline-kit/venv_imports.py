"""Which import names an installed distribution provides, and where they load from.

Used by install-venv-offline.sh (kit self-test) to prove that every locked pin
is not only listed by pip but actually importable from the venv.

The import names come from the files the wheel installed (its RECORD, via
importlib.metadata), not from top_level.txt. top_level.txt is advisory and can
name modules a wheel does not ship: cadquery-ocp-novtk 7.9.3.1.1 lists OCP,
cadquery_ocp_novtk and dist, but ships only the OCP/ package plus a
cadquery_ocp_novtk.libs/ directory of shared libraries.

A top-level directory, .py file or extension module (.so) is a candidate.
Names that cannot be imported by name are skipped: non-identifiers (.libs,
.dist-info, .data), private names (_foo), and entries outside site-packages
(../, bin/). Every file RECORD lists must exist, and every remaining candidate must resolve with find_spec, exactly as
an import would, and the result must lie inside the venv.

One reviewed exception: svgelements 1.9.6 installs its own test suite as a
top-level package named "test". On Debian the standard library's "test"
package (libpython3.13-stdlib ships test/__init__.py) comes first on sys.path
and shadows it; nothing in the runtime imports either. So for that one name
the check accepts the stdlib or the venv, and nothing else. Any other pin that
ships a name resolving outside the venv fails until it is reviewed and added
to STDLIB_SHADOWED.

Stdlib only.
"""

from __future__ import annotations

import csv
import importlib.util
import sysconfig
from importlib import metadata
from pathlib import Path, PurePosixPath


# distribution name -> top-level names it ships that the stdlib shadows (reviewed).
STDLIB_SHADOWED = {"svgelements": {"test"}}


def record_paths(dist: metadata.Distribution) -> list[PurePosixPath]:
    """Every path the distribution's RECORD lists, present on disk or not.

    Read RECORD directly: Distribution.files (Python 3.13) silently drops
    listed files that no longer exist, which would hide a deleted package.
    """
    text = dist.read_text("RECORD")
    if text is None:
        return []
    return [PurePosixPath(row[0]) for row in csv.reader(text.splitlines()) if row and row[0]]


def import_roots(dist: metadata.Distribution) -> list[str]:
    """Top-level import names the distribution's installed files provide."""
    tops: set[str] = set()
    for f in record_paths(dist):
        if not f.parts or f.parts[0] in ("..", "bin"):
            continue
        if len(f.parts) > 1:
            tops.add(f.parts[0])
        elif f.suffix in (".py", ".so"):
            tops.add(f.name.split(".", 1)[0])
    return sorted(t for t in tops if t.isidentifier() and not t.startswith("_"))


def check_dist(dist: metadata.Distribution, root: Path) -> list[str]:
    """Errors for dist: missing RECORD files, no real module, or import names missing or loading from outside root."""
    name = dist.metadata["Name"]
    root = Path(root).resolve()
    errors = []
    if dist.read_text("RECORD") is None:
        return [f"{name}: no RECORD"]
    if not record_paths(dist):
        return [f"{name}: empty RECORD"]
    # Every pin must prove at least one real import inside the venv: a pin
    # whose only names are reviewed exceptions, or that has none, would
    # otherwise pass without checking anything.
    real = [t for t in import_roots(dist) if t not in STDLIB_SHADOWED.get(name, ())]
    if not real:
        errors.append(f"{name}: no importable top-level module to check")
    missing = [str(f) for f in record_paths(dist) if not Path(dist.locate_file(f)).exists()]
    if missing:
        errors.append(f"{name}: {len(missing)} RECORD files missing, e.g. {missing[:3]}")
    for top in import_roots(dist):
        # find_spec resolves exactly as import would, without running the module.
        spec = importlib.util.find_spec(top)
        if spec is None:
            errors.append(f"{name}: top-level module {top} not found")
            continue
        where = spec.origin if spec.origin not in (None, "built-in", "frozen") else \
            next(iter(spec.submodule_search_locations or []), None)
        if top in STDLIB_SHADOWED.get(name, ()):
            stdlib = Path(sysconfig.get_paths()["stdlib"]).resolve()
            if where is None or not any(Path(where).resolve().is_relative_to(b) for b in (stdlib, root)):
                errors.append(f"{name}: {top} resolves to {where}, neither the stdlib nor {root}")
            continue
        if where is None or not Path(where).resolve().is_relative_to(root):
            errors.append(f"{name}: {top} resolves to {where}, not {root}")
    return errors
