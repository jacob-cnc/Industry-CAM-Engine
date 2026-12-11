"""Keep the owner-approved hand-math exceptions honest (audit 3.3, 2026-12-11).

Every `# HAND-MATH EXCEPTION` marker in the source must be listed in the
"Allowed Arithmetic (Owner-Approved Exceptions)" table of
.kiro/steering/architecture-rules.md, and every row there must have its marker,
with the same file, function and cross-check tests; each named test must
exist. Adding or removing an exception without the other side fails here.
"""
import ast
import re
from pathlib import Path

from validation.architecture_check import _get_python_files

REPO = Path(__file__).resolve().parents[2]
RULES = REPO / ".kiro" / "steering" / "architecture-rules.md"
SECTION = "## Allowed Arithmetic (Owner-Approved Exceptions)"
HEADER = re.compile(r"^\s*# HAND-MATH EXCEPTION \(owner-approved \d{4}-\d{2}-\d{2}, audit [\d.]+\)$")
FIELDS = ("Computes:", "Kernel equivalent:", "Cross-checked by:", "To remove:")


def _enclosing_function(tree: ast.AST, line: int) -> str:
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.lineno <= line <= node.end_lineno:
            if best is None or node.lineno > best.lineno:
                best = node
    assert best is not None, f"marker at line {line} is not inside a function"
    return best.name


def _markers():
    """{(file, function): frozenset(tests)} from the source, checking the block format."""
    found = {}
    for path in _get_python_files(REPO):
        text = path.read_text(encoding="utf-8")
        if "HAND-MATH EXCEPTION" not in text:
            continue
        rel = path.relative_to(REPO).as_posix()
        lines = text.splitlines()
        tree = ast.parse(text)
        for i, ln in enumerate(lines):
            if "HAND-MATH EXCEPTION" not in ln:
                continue
            assert HEADER.match(ln), f"{rel}:{i + 1}: malformed marker header: {ln.strip()}"
            block = []
            for nxt in lines[i + 1:]:
                if not nxt.lstrip().startswith("#"):
                    break
                block.append(nxt.lstrip()[1:].strip())
            labels = [b for b in block if b.split(":")[0] + ":" in FIELDS]
            for field in FIELDS:
                assert any(b.startswith(field) for b in labels), f"{rel}:{i + 1}: no '{field}'"
            tests = frozenset(b[len("Cross-checked by:"):].strip()
                              for b in block if b.startswith("Cross-checked by:"))
            key = (rel, _enclosing_function(tree, i + 1))
            assert key not in found, f"two markers for {key}"
            found[key] = tests
    return found


def _listed():
    """{(file, function): frozenset(tests)} from the steering table."""
    text = RULES.read_text(encoding="utf-8")
    assert SECTION in text, f"{RULES.name} has no '{SECTION}' section"
    section = text.split(SECTION, 1)[1].split("\n## ", 1)[0]
    rows = {}
    for ln in section.splitlines():
        if not ln.startswith("| `"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        file, func = cells[0].strip("`"), cells[1].strip("`")
        tests = frozenset(re.findall(r"`([^`]+::[^`]+)`", cells[-1]))
        assert (file, func) not in rows, f"{file} {func} listed twice"
        rows[(file, func)] = tests
    return rows


def _test_exists(node_id: str) -> bool:
    path, name = node_id.split("::")
    file = REPO / path
    if not file.is_file():
        return False
    tree = ast.parse(file.read_text(encoding="utf-8"))
    return any(isinstance(n, ast.FunctionDef) and n.name == name for n in tree.body)


def test_every_marker_is_listed_and_every_listed_exception_is_marked():
    markers, listed = _markers(), _listed()
    assert markers, "no HAND-MATH EXCEPTION markers found: the scan is not looking"
    assert set(markers) == set(listed), (
        f"marked, not listed: {sorted(set(markers) - set(listed))}; "
        f"listed, not marked: {sorted(set(listed) - set(markers))}")
    for key, tests in markers.items():
        assert tests == listed[key], f"{key}: marker tests {sorted(tests)} != listed {sorted(listed[key])}"
        assert tests, f"{key}: no cross-check test"
        missing = [t for t in tests if not _test_exists(t)]
        assert not missing, f"{key}: named cross-check tests do not exist: {missing}"
