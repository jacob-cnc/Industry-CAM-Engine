"""Tests for validation/architecture_check.py — static analysis tool.

Verifies that the architecture check correctly detects violations
and produces properly structured output.
"""

import ast
import sys
from pathlib import Path

import pytest

from validation import architecture_check
from validation.architecture_check import (
    ArchitectureViolation,
    NothingScannedError,
    check_dependency_violations,
    check_parse_errors,
    check_dead_code,
    check_fallback_patterns,
    check_dual_implementations,
    check_hand_math,
    run_all_checks,
    _parse_file,
    _get_module_for_file,
    _extract_imports,
    _is_sum_of_squares,
    _has_nontrivial_body,
)


@pytest.fixture
def project_root():
    """Get the project root directory."""
    return Path(__file__).parent.parent.parent


class TestArchitectureViolationDataclass:
    """Verify the ArchitectureViolation dataclass structure."""

    def test_fields_present(self):
        v = ArchitectureViolation(
            file_path="test.py",
            line_number=42,
            category="dependency_violation",
            message="test message",
            severity="error",
        )
        assert v.file_path == "test.py"
        assert v.line_number == 42
        assert v.category == "dependency_violation"
        assert v.message == "test message"
        assert v.severity == "error"

    def test_severity_values(self):
        """Severity must be 'error' or 'warning'."""
        v_err = ArchitectureViolation("f.py", 1, "cat", "msg", "error")
        v_warn = ArchitectureViolation("f.py", 1, "cat", "msg", "warning")
        assert v_err.severity == "error"
        assert v_warn.severity == "warning"


class TestDependencyViolations:
    """Test dependency violation detection."""

    def test_no_violations_in_models(self, project_root):
        """models/ should have no dependency violations (it imports nothing)."""
        violations = check_dependency_violations(project_root)
        model_violations = [
            v for v in violations
            if v.file_path.startswith("models")
            and v.category == "dependency_violation"
        ]
        assert model_violations == [], (
            f"models/ should have no dependency violations: {model_violations}"
        )

    def test_detects_restricted_packages(self, project_root):
        """Restricted packages should only be in their designated modules."""
        violations = check_dependency_violations(project_root)
        # If there are violations, they should be properly categorized
        for v in violations:
            assert v.category == "dependency_violation"
            assert v.severity == "error"

    def test_type_checking_imports_exempt(self, project_root):
        """TYPE_CHECKING imports should not trigger violations."""
        violations = check_dependency_violations(project_root)
        # Verify no violation mentions TYPE_CHECKING
        for v in violations:
            assert "TYPE_CHECKING" not in v.message


class TestDeadCode:
    """Test dead code detection."""

    def test_returns_warnings(self, project_root):
        """Dead code findings should be warnings, not errors."""
        violations = check_dead_code(project_root)
        for v in violations:
            assert v.severity == "warning"
            assert v.category == "dead_code"

    def test_skips_dunder_methods(self, project_root):
        """Dunder methods (__init__, __str__, etc.) should not be flagged."""
        violations = check_dead_code(project_root)
        for v in violations:
            assert not (v.message.startswith("Function '__") and "__'" in v.message)


class TestFallbackPatterns:
    """Test fallback pattern detection."""

    def test_detects_import_error_fallbacks(self, project_root):
        """ImportError fallbacks should be flagged as errors."""
        violations = check_fallback_patterns(project_root)
        import_errors = [v for v in violations if "ImportError" in v.message]
        # The gui/components/status_bar.py has a known ImportError fallback
        assert len(import_errors) >= 1

    def test_skips_architecture_check_itself(self, project_root):
        """architecture_check.py should not flag its own try/except."""
        violations = check_fallback_patterns(project_root)
        self_violations = [
            v for v in violations if "architecture_check.py" in v.file_path
        ]
        assert self_violations == []


class TestHandMath:
    """Test hand math detection."""

    def test_exempts_adaptive_sampling(self, project_root):
        """adaptive_sampling.py should be exempt (it IS the math utility)."""
        violations = check_hand_math(project_root)
        sampling_violations = [
            v for v in violations if "adaptive_sampling" in v.file_path
        ]
        assert sampling_violations == []

    def test_exempts_validators(self, project_root):
        """Validator functions using sqrt for tolerance checks should be exempt."""
        violations = check_hand_math(project_root)
        validator_violations = [
            v for v in violations
            if "validate_profile" in v.message or "validate_gcode" in v.message
        ]
        assert validator_violations == []


class TestRunAllChecks:
    """Test the combined run_all_checks function."""

    def test_returns_list_of_violations(self, project_root):
        """run_all_checks should return a list of ArchitectureViolation."""
        violations = run_all_checks(project_root)
        assert isinstance(violations, list)
        for v in violations:
            assert isinstance(v, ArchitectureViolation)

    def test_all_categories_present(self, project_root):
        """All check categories should be represented in results."""
        violations = run_all_checks(project_root)
        categories = set(v.category for v in violations)
        # At minimum, dead_code and fallback_pattern should be found
        assert "dead_code" in categories
        assert "fallback_pattern" in categories


class TestHelperFunctions:
    """Test internal helper functions."""

    def test_parse_file_valid(self, tmp_path):
        """Valid Python files should parse successfully."""
        f = tmp_path / "test.py"
        f.write_text("x = 1\n")
        tree = _parse_file(f)
        assert tree is not None
        assert isinstance(tree, ast.Module)

    def test_parse_file_invalid(self, tmp_path):
        """Invalid Python files should return None."""
        f = tmp_path / "bad.py"
        f.write_text("def broken(\n")
        tree = _parse_file(f)
        assert tree is None

    def test_is_sum_of_squares_mult(self):
        """Detect x*x + y*y pattern."""
        code = "math.sqrt(dx*dx + dy*dy)"
        tree = ast.parse(code, mode="eval")
        call = tree.body
        assert _is_sum_of_squares(call.args[0])

    def test_is_sum_of_squares_pow(self):
        """Detect x**2 + y**2 pattern."""
        code = "math.sqrt(dx**2 + dy**2)"
        tree = ast.parse(code, mode="eval")
        call = tree.body
        assert _is_sum_of_squares(call.args[0])

    def test_has_nontrivial_body_pass(self):
        """Single pass is trivial."""
        code = "try:\n    x = 1\nexcept:\n    pass\n"
        tree = ast.parse(code)
        try_node = tree.body[0]
        handler = try_node.handlers[0]
        assert not _has_nontrivial_body(handler.body)

    def test_has_nontrivial_body_assignment(self):
        """Assignment in except is non-trivial."""
        code = "try:\n    x = 1\nexcept:\n    x = fallback()\n"
        tree = ast.parse(code)
        try_node = tree.body[0]
        handler = try_node.handlers[0]
        assert _has_nontrivial_body(handler.body)

class TestKernelFacadeRule:
    """Owner rule (a), 2026-11-11: planners reach the geometry kernel only via
    geometry/kernel.py; any other geometry module is still a violation."""

    def _project(self, tmp_path, planner_src):
        for pkg in ("models", "geometry", "planners"):
            (tmp_path / pkg).mkdir()
            (tmp_path / pkg / "__init__.py").write_text("")
        (tmp_path / "geometry" / "kernel.py").write_text("def f():\n    return 1\n")
        (tmp_path / "geometry" / "zone_builder.py").write_text("def g():\n    return 2\n")
        (tmp_path / "planners" / "p.py").write_text(planner_src)
        return [v for v in check_dependency_violations(tmp_path) if v.file_path.startswith("planners")]

    def test_planner_may_import_the_kernel_facade(self, tmp_path):
        assert self._project(tmp_path, "from geometry.kernel import f\nimport geometry.kernel\n") == []

    def test_planner_may_not_import_other_geometry_modules(self, tmp_path):
        found = self._project(tmp_path, "from geometry.zone_builder import g\n")
        assert len(found) == 1 and "geometry.zone_builder" in found[0].message

    def test_planner_may_not_import_ocp_even_with_the_facade_rule(self, tmp_path):
        found = self._project(tmp_path, "from OCP.TopoDS import TopoDS\n")
        assert len(found) == 1 and "OCP" in found[0].message


class TestScanScope:
    """Audit 2.1 (2026-12-10): SKIP_DIRS applies inside the project only, and a
    check that scanned nothing fails instead of passing."""

    @staticmethod
    def _project(root):
        for pkg in ("models", "planners"):
            (root / pkg).mkdir(parents=True)
            (root / pkg / "__init__.py").write_text("")
        (root / "planners" / "p.py").write_text("from OCP.TopoDS import TopoDS\n")
        return root

    @pytest.mark.parametrize("parent", [".kiro", "tests", "reference"])
    def test_project_under_a_skipped_name_is_still_scanned(self, tmp_path, parent):
        root = self._project(tmp_path / parent / "checkout")
        found = [v for v in check_dependency_violations(root) if v.file_path.startswith("planners")]
        assert len(found) == 1 and "OCP" in found[0].message

    def test_skip_dirs_still_apply_inside_the_project(self, tmp_path):
        root = self._project(tmp_path / "checkout")
        (root / "planners" / "tests").mkdir()
        (root / "planners" / "tests" / "t.py").write_text("import shapely\n")
        found = [v for v in check_dependency_violations(root) if v.file_path.startswith("planners")]
        assert [v.file_path.replace("\\", "/") for v in found] == ["planners/p.py"]

    def test_zero_files_scanned_fails(self, tmp_path):
        (tmp_path / "models").mkdir()            # looks like the project, holds no source
        with pytest.raises(NothingScannedError, match="no Python source files"):
            run_all_checks(tmp_path)

    def test_a_project_of_only_unparseable_files_fails(self, tmp_path, monkeypatch, capsys):
        """Re-review of PR #35: a file that does not parse was skipped, so a
        project of only invalid Python returned [] and printed PASS."""
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "bad.py").write_text("x = 1\n\ndef broken(\n")
        (tmp_path / "models" / "latin.py").write_bytes(b"s = '\xe9'\n")
        found = run_all_checks(tmp_path)
        assert {(v.category, v.severity) for v in found} == {("parse_error", "error")}
        by_file = {v.file_path.replace("\\", "/"): v for v in found}
        assert set(by_file) == {"models/bad.py", "models/latin.py"}
        assert by_file["models/bad.py"].line_number == 3
        assert "syntax error" in by_file["models/bad.py"].message
        assert "not UTF-8" in by_file["models/latin.py"].message
        monkeypatch.setattr(sys, "argv", ["architecture_check", str(tmp_path)])
        assert architecture_check.main() == 1
        out = capsys.readouterr().out
        assert "models" in out and "bad.py:3" in out and "RESULT: FAIL" in out
        assert "latin.py:1" in out and "Save the file as UTF-8" in out


class TestNonUtf8Location:
    """PR #35 review SHOULD: a non-UTF-8 file was reported at line 0. It now
    names the line and column of the first byte that does not decode."""

    @staticmethod
    def _only(tmp_path, raw):
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "enc.py").write_bytes(raw)
        found = check_parse_errors(tmp_path)
        assert len(found) == 1 and found[0].category == "parse_error"
        return found[0]

    @pytest.mark.parametrize("line", [1, 2, 7])
    def test_cp1252_byte_on_line_n_reports_line_n(self, tmp_path, line):
        raw = b"x = 1\n" * (line - 1) + b"s = 'caf\xe9'\n" + b"y = 2\n" * 3
        v = self._only(tmp_path, raw)
        assert v.line_number == line
        assert f"line {line}, column 9" in v.message and "0xE9" in v.message
        assert "enc.py is not UTF-8" in v.message and "Save the file as UTF-8" in v.message

    def test_column_counts_characters_not_bytes(self, tmp_path):
        v = self._only(tmp_path, "s = 'é'  # ".encode("utf-8") + b"\x96\n")
        assert v.line_number == 1 and "column 12" in v.message

    def test_valid_bom_file_parses(self, tmp_path):
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "bom.py").write_bytes(b"\xef\xbb\xbfx = 1\n")
        assert check_parse_errors(tmp_path) == []
        assert _parse_file(tmp_path / "models" / "bom.py") is not None

    def test_bom_then_bad_byte_reports_its_line_and_column(self, tmp_path):
        v = self._only(tmp_path, b"\xef\xbb\xbfx = 1\ns = '\xe9'\n")
        assert v.line_number == 2 and "column 6" in v.message

    def test_file_valid_except_the_last_byte(self, tmp_path):
        v = self._only(tmp_path, b"x = 1\ny = 2\n# end\n\xff")
        assert v.line_number == 4 and "line 4, column 1" in v.message

    def test_truncated_multibyte_character_at_end_of_file(self, tmp_path):
        v = self._only(tmp_path, b"x = 1\n# caf\xc3")
        assert v.line_number == 2 and "column 6" in v.message and "0xC3" in v.message

    def test_mixed_crlf_lf_and_cr_line_breaks(self, tmp_path):
        v = self._only(tmp_path, b"a = 1\r\nb = 2\nc = 3\rd = 4\r\ne = '\x80'\r\n")
        assert v.line_number == 5 and "column 6" in v.message

    def test_crlf_does_not_shift_syntax_error_lines(self, tmp_path):
        v = self._only(tmp_path, b"x = 1\r\n\r\ndef broken(\r\n")
        assert v.line_number == 3 and "syntax error" in v.message

    def test_cli_exits_non_zero_when_nothing_is_scanned(self, tmp_path, monkeypatch, capsys):
        (tmp_path / "models").mkdir()
        monkeypatch.setattr(sys, "argv", ["architecture_check", str(tmp_path)])
        assert architecture_check.main() == 1
        assert "no Python source files" in capsys.readouterr().err
