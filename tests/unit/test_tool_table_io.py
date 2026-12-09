"""Unit tests for tools.tool_table_io — ToolTableSerializer module.

Tests serialization, deserialization, file I/O, and backup creation.
"""

import os
import tempfile

import pytest

from tools.tool_card_data import ToolCardData
from tools.tool_table_io import (
    serialize_tool,
    deserialize_tool,
    save_tool_table,
    load_tool_table,
    create_backup,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_tool():
    """A typical turning tool."""
    return ToolCardData(
        tool_number=1,
        tool_type="Turning RH",
        insert_code="CNMG",
        orientation=1,
        description="CNMG 432 roughing",
        nose_radius=0.016,
        front_angle=95.0,
        back_angle=175.0,
        x_offset=0.0,
        z_offset=-1.234567,
        x_wear=0.001,
        z_wear=-0.002,
        blade_width=0.0,
    )


@pytest.fixture
def boring_tool():
    """A boring bar tool with non-zero X offset."""
    return ToolCardData(
        tool_number=2,
        tool_type="Boring Bar",
        insert_code="DCMT",
        orientation=5,
        description="DCMT boring",
        nose_radius=0.016,
        front_angle=62.5,
        back_angle=117.5,
        x_offset=0.5,
        z_offset=-0.5,
        x_wear=0.0,
        z_wear=0.0,
        blade_width=0.0,
    )


@pytest.fixture
def grooving_tool():
    """A grooving tool with blade width."""
    return ToolCardData(
        tool_number=3,
        tool_type="Grooving/Parting",
        insert_code="Grooving",
        orientation=2,
        description="0.125 cutoff",
        nose_radius=0.005,
        front_angle=0.0,
        back_angle=0.0,
        x_offset=0.0,
        z_offset=-0.75,
        x_wear=0.0,
        z_wear=0.0,
        blade_width=0.125,
    )


@pytest.fixture
def tmp_tbl_path():
    """Provide a temporary .tbl file path, cleaned up after test."""
    path = tempfile.mktemp(suffix=".tbl")
    yield path
    if os.path.exists(path):
        os.unlink(path)
    bak = path + ".bak"
    if os.path.exists(bak):
        os.unlink(bak)


# ---------------------------------------------------------------------------
# serialize_tool tests
# ---------------------------------------------------------------------------

class TestSerializeTool:
    def test_basic_format(self, sample_tool):
        line = serialize_tool(sample_tool)
        assert line.startswith("T1 P1 ")
        assert "X+0.001000" in line
        assert "Z-1.236567" in line
        assert "D0.032000" in line
        assert "I95.0" in line
        assert "J175.0" in line
        assert "Q1" in line

    def test_x_offset_stored_as_radius(self, boring_tool):
        """X offset 0.5 radius stays 0.5 machine units."""
        line = serialize_tool(boring_tool)
        assert "X+0.500000" in line

    def test_nose_radius_stored_as_diameter(self, sample_tool):
        """nose_radius 0.016 should be written as D0.032000."""
        line = serialize_tool(sample_tool)
        assert "D0.032000" in line

    def test_metadata_encoding(self, sample_tool):
        line = serialize_tool(sample_tool)
        assert "type=turning_rh|insert=CNMG|blade=0.000|desc=CNMG 432 roughing" in line
        assert "ice=2|xwear=0.001000000|zwear=-0.002000000" in line

    def test_grooving_type_encoding(self, grooving_tool):
        line = serialize_tool(grooving_tool)
        assert "type=grooving_parting" in line
        assert "blade=0.125" in line

    def test_all_type_encodings(self):
        """Every tool type should serialize to a known key."""
        types_and_keys = [
            ("Turning RH", "turning_rh"),
            ("Turning LH", "turning_lh"),
            ("Boring Bar", "boring_bar"),
            ("Threading External", "threading_external"),
            ("Threading Internal", "threading_internal"),
            ("Grooving/Parting", "grooving_parting"),
            ("Grooving Internal", "grooving_internal"),
            ("Knurling", "knurling"),
            ("Custom", "custom"),
        ]
        for tool_type, expected_key in types_and_keys:
            tool = ToolCardData(
                tool_number=1, tool_type=tool_type, insert_code="CNMG",
                orientation=1, description="", nose_radius=0.016,
                front_angle=95.0, back_angle=175.0, x_offset=0.0,
                z_offset=0.0, x_wear=0.0, z_wear=0.0, blade_width=0.0,
            )
            line = serialize_tool(tool)
            assert f"type={expected_key}" in line

    def test_precision_offsets_6_decimals(self):
        """Offsets should have exactly 6 decimal places."""
        tool = ToolCardData(
            tool_number=1, tool_type="Turning RH", insert_code="CNMG",
            orientation=1, description="", nose_radius=0.0165,
            front_angle=95.0, back_angle=175.0, x_offset=0.1234567,
            z_offset=-0.9876543, x_wear=0.0, z_wear=0.0, blade_width=0.0,
        )
        line = serialize_tool(tool)
        # X = 0.1234567 * 2 = 0.2469134
        assert "X+0.123457" in line
        assert "Z-0.987654" in line

    def test_precision_angles_1_decimal(self):
        """Angles should have exactly 1 decimal place."""
        tool = ToolCardData(
            tool_number=1, tool_type="Turning RH", insert_code="CNMG",
            orientation=1, description="", nose_radius=0.016,
            front_angle=62.5, back_angle=117.5, x_offset=0.0,
            z_offset=0.0, x_wear=0.0, z_wear=0.0, blade_width=0.0,
        )
        line = serialize_tool(tool)
        assert "I62.5" in line
        assert "J117.5" in line

    def test_wear_is_applied_and_split_is_preserved(self, sample_tool):
        sample_tool.x_wear = 0.005
        sample_tool.z_wear = -0.003
        line = serialize_tool(sample_tool)
        assert "X+0.005000" in line
        assert "Z-1.237567" in line
        recovered = deserialize_tool(line)
        assert recovered.x_offset == pytest.approx(0.0)
        assert recovered.x_wear == pytest.approx(0.005)
        assert recovered.z_wear == pytest.approx(-0.003)


# ---------------------------------------------------------------------------
# deserialize_tool tests
# ---------------------------------------------------------------------------

class TestDeserializeTool:
    def test_basic_parse(self):
        line = "T1 P1 X+0.000000 Z-1.234567 D0.032000 I95.0 J175.0 Q1 ;type=turning_rh|insert=CNMG|blade=0.000|desc=CNMG 432 roughing"
        tool = deserialize_tool(line)
        assert tool.tool_number == 1
        assert tool.tool_type == "Turning RH"
        assert tool.insert_code == "CNMG"
        assert tool.orientation == 1
        assert tool.description == "CNMG 432 roughing"
        assert abs(tool.nose_radius - 0.016) < 1e-7
        assert abs(tool.front_angle - 95.0) < 0.1
        assert abs(tool.back_angle - 175.0) < 0.1
        assert abs(tool.z_offset - (-1.234567)) < 1e-7

    def test_native_x_is_already_radius(self):
        """Native LinuxCNC X is already in radius machine units."""
        line = "T1 P1 X+1.000000 Z-0.500000 D0.032000 I62.5 J117.5 Q5 ;native machine table"
        tool = deserialize_tool(line, unversioned_x_units="radius")
        assert abs(tool.x_offset - 1.0) < 1e-7

    def test_nose_diameter_to_radius(self):
        """D in file is diameter; should be halved to radius."""
        line = "T1 P1 X+0.000000 Z+0.000000 D0.064000 I95.0 J175.0 Q1 ;type=turning_rh|insert=CNMG|blade=0.000|desc="
        tool = deserialize_tool(line)
        assert abs(tool.nose_radius - 0.032) < 1e-7

    def test_missing_metadata_defaults(self):
        """Lines without metadata comment should use defaults."""
        line = "T3 P3 X+0.000000 Z-0.500000 D0.032000 I95.0 J175.0 Q1"
        tool = deserialize_tool(line)
        assert tool.tool_type == "Turning RH"
        assert tool.insert_code == "CNMG"
        assert tool.blade_width == 0.0
        assert tool.description == ""

    def test_wear_defaults_to_zero(self):
        """Wear offsets should always be 0.0 on load."""
        line = "T1 P1 X+0.000000 Z-1.000000 D0.032000 I95.0 J175.0 Q1 ;type=turning_rh|insert=CNMG|blade=0.000|desc=test"
        tool = deserialize_tool(line)
        assert tool.x_wear == 0.0
        assert tool.z_wear == 0.0

    def test_malformed_line_raises(self):
        """Malformed lines should raise ValueError."""
        with pytest.raises(ValueError):
            deserialize_tool("this is not a valid line")

    def test_empty_line_raises(self):
        with pytest.raises(ValueError):
            deserialize_tool("")

    def test_partial_metadata(self):
        """Lines with partial metadata should fill missing keys with defaults."""
        line = "T1 P1 X+0.000000 Z-1.000000 D0.032000 I95.0 J175.0 Q1 ;type=boring_bar|insert=CCMT"
        tool = deserialize_tool(line)
        assert tool.tool_type == "Boring Bar"
        assert tool.insert_code == "CCMT"
        assert tool.blade_width == 0.0
        assert tool.description == ""


# ---------------------------------------------------------------------------
# Round-trip tests
# ---------------------------------------------------------------------------

class TestRoundTrip:
    def test_serialize_deserialize_roundtrip(self, sample_tool):
        """Serialize then deserialize should produce equivalent data."""
        line = serialize_tool(sample_tool)
        parsed = deserialize_tool(line)
        assert parsed.tool_number == sample_tool.tool_number
        assert parsed.tool_type == sample_tool.tool_type
        assert parsed.insert_code == sample_tool.insert_code
        assert parsed.orientation == sample_tool.orientation
        assert parsed.description == sample_tool.description
        assert abs(parsed.nose_radius - sample_tool.nose_radius) < 1e-6
        assert abs(parsed.front_angle - sample_tool.front_angle) < 0.1
        assert abs(parsed.back_angle - sample_tool.back_angle) < 0.1
        assert abs(parsed.x_offset - sample_tool.x_offset) < 1e-6
        assert abs(parsed.z_offset - sample_tool.z_offset) < 1e-6
        assert abs(parsed.blade_width - sample_tool.blade_width) < 1e-3

    def test_roundtrip_with_nonzero_x(self, boring_tool):
        line = serialize_tool(boring_tool)
        parsed = deserialize_tool(line)
        assert abs(parsed.x_offset - boring_tool.x_offset) < 1e-6

    def test_roundtrip_grooving(self, grooving_tool):
        line = serialize_tool(grooving_tool)
        parsed = deserialize_tool(line)
        assert abs(parsed.blade_width - 0.125) < 1e-3
        assert parsed.tool_type == "Grooving/Parting"


# ---------------------------------------------------------------------------
# File I/O tests
# ---------------------------------------------------------------------------

def test_existing_table_lines_round_trip_byte_identical():
    """Adding the Grooving Internal type (F5) changes no existing row: every
    line of the frozen fixture table loads and saves back byte for byte.
    (The live tool.tbl is not used: LinuxCNC's G10 L1 rewrite pads it.)"""
    from tests.fixture_paths import TEST_TOOL_TABLE
    with open(TEST_TOOL_TABLE, encoding="utf-8") as f:
        rows = [line.rstrip("\n") for line in f if line.strip() and not line.startswith(";")]
    assert rows
    for line in rows:
        assert serialize_tool(deserialize_tool(line)) == line


class TestFileIO:
    def test_save_and_load(self, sample_tool, boring_tool, tmp_tbl_path):
        tools = [sample_tool, boring_tool]
        save_tool_table(tools, tmp_tbl_path)
        loaded = load_tool_table(tmp_tbl_path)
        assert len(loaded) == 2
        assert loaded[0].tool_number == 1
        assert loaded[1].tool_number == 2

    def test_load_skips_blank_lines(self, sample_tool, tmp_tbl_path):
        """Blank lines in the file should be skipped."""
        line = serialize_tool(sample_tool)
        with open(tmp_tbl_path, "w") as f:
            f.write(f"\n\n{line}\n\n")
        loaded = load_tool_table(tmp_tbl_path)
        assert len(loaded) == 1

    def test_load_skips_malformed_lines(self, sample_tool, tmp_tbl_path):
        """Malformed lines should be skipped without raising."""
        line = serialize_tool(sample_tool)
        with open(tmp_tbl_path, "w") as f:
            f.write(f"this is garbage\n{line}\nalso garbage\n")
        loaded = load_tool_table(tmp_tbl_path)
        assert len(loaded) == 1
        assert loaded[0].tool_number == 1

    def test_load_nonexistent_raises(self):
        with pytest.raises(FileNotFoundError):
            load_tool_table("/nonexistent/path/tool.tbl")

    def test_save_creates_directory(self, sample_tool):
        """save_tool_table should create parent directories if needed."""
        tmp_dir = tempfile.mkdtemp()
        nested_path = os.path.join(tmp_dir, "sub", "dir", "tool.tbl")
        save_tool_table([sample_tool], nested_path)
        assert os.path.exists(nested_path)
        # Cleanup
        import shutil
        shutil.rmtree(tmp_dir)


# ---------------------------------------------------------------------------
# Backup tests
# ---------------------------------------------------------------------------

class TestBackup:
    def test_create_backup(self, sample_tool, tmp_tbl_path):
        save_tool_table([sample_tool], tmp_tbl_path)
        bak_path = create_backup(tmp_tbl_path)
        assert bak_path == tmp_tbl_path + ".bak"
        assert os.path.exists(bak_path)
        # Backup content should match original
        with open(tmp_tbl_path) as f:
            original = f.read()
        with open(bak_path) as f:
            backup = f.read()
        assert original == backup

    def test_backup_nonexistent_raises(self):
        with pytest.raises(FileNotFoundError):
            create_backup("/nonexistent/file.tbl")


def test_backups_are_numbered_newest_highest_and_bounded(tmp_path):
    """Campaign E3: never more than `keep` beside the table; older ones are
    moved to backups/tool-table/, not deleted; a gap is never refilled."""
    src = tmp_path / "tool.tbl"
    made = []
    for i in range(7):
        src.write_text(f"version {i}\n")
        made.append(create_backup(str(src), keep=3))
    assert made[0].endswith("tool.tbl.bak") and made[1].endswith(".bak.1")
    assert made[-1].endswith(".bak.6")
    beside = sorted(p.name for p in tmp_path.glob("tool.tbl.bak*"))
    assert beside == ["tool.tbl.bak.4", "tool.tbl.bak.5", "tool.tbl.bak.6"]
    archived = sorted(p.name for p in (tmp_path / "backups" / "tool-table").iterdir())
    assert archived == ["tool.tbl.bak", "tool.tbl.bak.1", "tool.tbl.bak.2", "tool.tbl.bak.3"]
    assert (tmp_path / "tool.tbl.bak.6").read_text() == "version 6\n"
    assert (tmp_path / "backups" / "tool-table" / "tool.tbl.bak").read_text() == "version 0\n"


# --- blade width keeps 4 decimals; old 3-decimal values save byte-identical (PR #28) ---

def _groover(blade, desc=""):
    return ToolCardData(tool_number=5, tool_type="Grooving/Parting", insert_code="Grooving",
                        orientation=2, description=desc, nose_radius=0.008, front_angle=0.0,
                        back_angle=0.0, x_offset=0.0, z_offset=0.0, x_wear=0.0, z_wear=0.0,
                        blade_width=blade)


@pytest.mark.parametrize("blade,text", [(0.0394, "0.0394"), (0.0396, "0.0396"),
                                        (0.05, "0.050"), (0.125, "0.125"), (0.0, "0.000"),
                                        (0.1, "0.100"), (0.0625, "0.0625")])
def test_blade_width_saves_4_decimals_without_rewriting_old_values(blade, text, tmp_path):
    line = serialize_tool(_groover(blade))
    assert f"|blade={text}|" in line
    path = tmp_path / "t.tbl"
    save_tool_table([_groover(blade)], str(path))
    reloaded = load_tool_table(str(path))[0]
    assert reloaded.blade_width == pytest.approx(blade, abs=1e-9)
    assert serialize_tool(reloaded) == line                     # stable on re-save


@pytest.mark.parametrize("table", ["tests/fixtures/tool.tbl", "tool.tbl"])
def test_table_rows_round_trip_byte_identical_with_4_decimal_blades(table):
    """The frozen fixture and the live machine table (read only, never
    written) load and save back byte for byte under the new blade format."""
    path = os.path.join(os.path.dirname(__file__), "..", "..", table)
    if not os.path.exists(path):
        pytest.skip(f"{table} not present")
    with open(path, encoding="utf-8") as f:
        rows = [ln.rstrip("\n") for ln in f if ln.strip() and not ln.startswith(";")]
    assert rows
    for line in rows:
        assert serialize_tool(deserialize_tool(line)) == line


def test_four_decimal_blade_still_respects_the_linuxcnc_row_limit():
    """Every row serialize_tool returns fits LinuxCNC's 256-byte entry (both
    the row as written and LinuxCNC's own G10 L1 rewrite); longer ones raise."""
    returned = refused = 0
    for n in range(0, 200):
        tool = _groover(0.0394, "x" * n)
        try:
            line = serialize_tool(tool)
        except ValueError as exc:
            assert "255" in str(exc) or "200" in str(exc)
            refused += 1
            continue
        returned += 1
        assert len((line + "\n").encode("utf-8")) < 256
        nose_d = tool.nose_radius * 2.0
        meta = line.partition(";")[2]
        rewritten = (f"T{tool.tool_number:<3d} P{tool.tool_number:<3d} D{nose_d:+f} "
                     f"X{0.0:+f} Z{0.0:+f} I{0.0:+f} J{0.0:+f} Q{tool.orientation} ;{meta}\n")
        assert len(rewritten.encode("utf-8")) < 256
    assert returned and refused
