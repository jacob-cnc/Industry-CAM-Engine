"""Program Tab for Industry CAM Engine.

Main machining program interface: input fields (left) + graph/playback (right).
Implements state machine: IDLE → BUILDING → READY → GENERATING → DISPLAYING ↔ PLAYING.

This tab is usable in offline mode (no LinuxCNC dependency).
"""

from enum import Enum, auto
from typing import Optional, List
import math
import logging
import os

from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QSignalBlocker
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QScrollArea, QLabel, QComboBox, QCheckBox, QSpinBox,
    QPushButton, QGroupBox, QFormLayout, QFrame,
    QFileDialog, QMessageBox,
)

from gui.colors import COLORS, FONTS
from gui.components.numeric_field import NumericField, NumericFieldConfig
from gui.components.segment_list import SegmentListWidget
from gui.components.graph_widget import MachiningGraphWidget
from gui.unit_state import unit_state

# Pipeline imports
from pipeline.pipeline import execute as pipeline_execute
from pipeline.model_builder import build_from_fields
from outputs.gcode_writer import GCodeWriter
from outputs.graph_adapter import convert as graph_convert
from outputs.gcode_parser import parse as parse_gcode
from models.params import final_contour_tool
from models.tool import ToolDef, ToolOrientation, ToolDirection, ToolType
from models.validation import PipelineStatus

logger = logging.getLogger(__name__)


def _facing_params(facing, stock: dict):
    """FacingParams from a block's saved "facing" settings, or None for a block
    saved before issue #26 (build_from_fields then reads its X Start / Z Start
    as they were meant: models.stock.legacy_facing)."""
    if not isinstance(facing, dict):
        return None
    from models.params import FacingParams, FaceFeed
    return FacingParams(
        face_roughing=bool(facing.get("face_roughing", True)),
        finish_with_facing=bool(facing.get("finish_with_facing", True)),
        stock_face_z=float(facing.get("stock_face_z", 0.1)),
        face_limit_x=float(facing.get("face_limit_x", 0.0)),
        approach_x=float(stock.get("x_start", 0.0)),
        approach_z=float(stock.get("z_start", 0.1)),
        feed_direction=FaceFeed.Z if facing.get("feed_direction") == "z" else FaceFeed.X,
        profile=bool(facing.get("profile", True)),
        rect_x_start=float(facing.get("rect_x_start", 1.0)),
        rect_x_end=float(facing.get("rect_x_end", 0.0)),
        rect_z_start=float(facing.get("rect_z_start", 0.05)),
        rect_z_end=float(facing.get("rect_z_end", 0.0)),
    )


def _profile_point_rows(profile, segments) -> list:
    """Program-tab row of every profile point. Normally one to one; a row the
    engine splits in two (a same-X arc, an arc past its own X extreme -
    geometry/arc_entry.normalize_profile) gives an extra point that belongs to
    that row."""
    rows, j = [], 0
    for m in profile.segments:
        j = min(j, len(segments) - 1)
        rows.append(j)
        try:
            same = (abs(float(segments[j].get("x", 0.0)) - m.x) < 1e-9
                    and abs(float(segments[j].get("z", 0.0)) - m.z) < 1e-9)
        except (TypeError, ValueError):
            same = True
        if same:
            j += 1
    return rows


def _engine_outline(segments, corner_breaks, mode, result) -> list:
    """[(row, [(r, z), ...])]: the engine's own profile outline (what is
    machined: corner breaks, quadrant arcs, arc sides from the kernel),
    sampled per Program-tab row; a corner break belongs to the row after
    its vertex. `result` is the corner solver's result for these rows, or
    None if it could not be solved.

    While a row is being edited the profile may not build:
      * a break that cannot be solved -> the outline without breaks;
      * an element the kernel cannot build (e.g. a radius shorter than
        half its chord) -> a straight guide line for that element;
      * fields that do not parse -> straight lines through the rows.
    Those rows are flagged by validation; only finished rows are exact.
    """
    def straight():
        out, prev = [], None
        for row, seg in enumerate(segments):
            try:
                p = (float(seg.get("x", 0.0)) / 2.0, float(seg.get("z", 0.0)))
            except (TypeError, ValueError):
                continue
            out.append((row, [prev, p] if prev else [p]))
            prev = p
        return out

    try:
        from dataclasses import replace
        from pipeline.model_builder import profile_from_fields
        from geometry.corner_breaks_od import build_od_corner_coords
        from geometry.zone_builder import sample_outline
        profile = profile_from_fields(segments, mode, corner_breaks)
        if result is None:
            result = build_od_corner_coords(replace(
                profile, corner_breaks=[None] * len(profile.corner_breaks)))
        pieces = sample_outline(result.coords)
    except Exception:
        logger.debug("Engine outline unavailable for preview", exc_info=True)
        return straight()

    rows = _profile_point_rows(profile, segments)
    out, prev_end = [], None
    for k, (src, pts) in enumerate(zip(result.sources, pieces)):
        end = (result.coords[k]["x_radius"], result.coords[k]["z"])
        if pts is None:                       # kernel cannot build it yet
            pts = [prev_end, end] if prev_end is not None else [end]
        out.append((rows[min(src, len(rows) - 1)], pts))
        prev_end = end
    # The profile starts at Z0 on the first row's X (the face); the engine
    # outline starts at the first point, or where a V1 break starts.
    first = (float(segments[0].get("x", 0.0)) / 2.0, 0.0)
    if out and 0 not in result.geometry and math.dist(first, out[0][1][0]) > 1e-9:
        out[0] = (out[0][0], [first] + out[0][1])
    return out


from gui.atomic_file import atomic_write as _atomic_write  # noqa: E402

class ProgramState(Enum):
    """State machine states for the Program Tab."""
    IDLE = auto()
    BUILDING = auto()
    READY = auto()
    GENERATING = auto()
    DISPLAYING = auto()
    PLAYING = auto()


class ProgramTab(QWidget):
    """Main machining program tab with input fields and graph visualization.

    State Machine:
        IDLE → BUILDING: Any field edit
        BUILDING → READY: All required fields valid
        READY → GENERATING: Generate button clicked
        GENERATING → DISPLAYING: Pipeline completes (external signal)
        DISPLAYING → PLAYING: Play button clicked
        PLAYING → DISPLAYING: Pause/stop or playback finishes
        Any → BUILDING: Field edited while in READY/DISPLAYING/PLAYING

    Signals:
        gcode_generated(str): Emitted when G-code text is ready
        plan_result_ready(object): Emitted when PlanResult is available
        tool_requested(int): Emitted when user wants to select a tool
        generate_requested(): Emitted when Generate button is clicked (for pipeline)
        state_changed(str): Emitted on state transitions (state name)
    """

    gcode_generated = pyqtSignal(str)
    plan_result_ready = pyqtSignal(object)
    tool_requested = pyqtSignal(int)
    generate_requested = pyqtSignal()
    state_changed = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._state = ProgramState.IDLE
        self._active_tool: Optional[ToolDef] = None
        self._tool_resolver = None  # Callable[[int], Optional[ToolDef]] set by main_window
        self._generate_notes = []   # writer notes from the last Generate
        self._program_file_path: Optional[str] = None
        self._last_gcode_text: str = ""  # Last generated G-code for saving
        self._profile_contour_segments: list = []  # Profile overlay for toolpath display
        self._active_block_id: int = -1  # Currently displayed block ID
        self._selected_segment_index: int = -1  # Currently selected segment in builder
        # Corner-break tool state: point indices selected, graph overlay items.
        self._cb_selected: list = []
        self._cb_overlay_items: list = []
        self._cb_vertex_screen_cache = None
        self._setup_ui()
        self._connect_signals()
        self._refresh_facing_rows()
        self._update_ui_for_state()
        self._refresh_finish_doc()
        # Start with a default OD Profile block in the block list
        default_block = self._block_list.add_block("od_profile", select=True)
        self._active_block_id = default_block.block_id

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> ProgramState:
        """Current state machine state."""
        return self._state

    def set_state(self, new_state: ProgramState) -> None:
        """Transition to a new state (with UI update)."""
        if new_state == self._state:
            return
        self._state = new_state
        self._update_ui_for_state()
        self.state_changed.emit(new_state.name)
        # A freshly loaded toolpath replaces the plot; put the tool's dots back.
        if getattr(self, "_btn_cb_tool", None) is not None:
            self._sync_cb_overlay()

    def get_stock_values(self) -> dict:
        """Return current stock field values as a dict."""
        return {
            "diameter": self._stock_diameter.value(),
            "x_start": self._stock_x_start.value(),
            "z_start": self._stock_z_start.value(),
            "z_end": self._stock_z_end.value(),
            "back_face_z": self._stock_back_z.value(),
            "x_park": self._stock_x_park.value(),
            "z_park": self._stock_z_park.value(),
            "pilot_hole_dia": self._stock_pilot_hole.value(),
            "mode": self._get_machining_mode(),
        }

    def get_roughing_values(self) -> dict:
        """Return current roughing field values as a dict."""
        return {
            "tool_number": self._rough_tool_num.value(),
            "doc_dia": self._rough_doc.value(),
            "feed": self._rough_feed.value(),
            "strategy": self._rough_strategy.currentText().lower().replace(" ", "_"),
            "fin_allowance": self._rough_fin_allowance.value(),
            "peck_enabled": self._rough_peck_check.isChecked(),
            "peck_length": self._rough_peck_length.value() if self._rough_peck_check.isChecked() else None,
            "spindle_rpm": self._rough_rpm.value(),
        }

    def get_finishing_values(self) -> dict:
        """Return current finishing field values as a dict."""
        return {
            "tool_number": self._finish_tool_num.value(),
            "passes": int(self._finish_passes.value()) if float(self._finish_passes.value()).is_integer() else self._finish_passes.value(),
            "doc_dia": self._finish_doc.value(),
            "feed": self._finish_feed.value(),
            "spindle_rpm": self._finish_rpm.value(),
            "spring_pass": self._finish_spring_pass.isChecked(),
        }

    def get_segments(self) -> list:
        """Return current profile segments from the segment list widget."""
        return self._segment_list.get_segments()

    def get_corner_breaks(self) -> list:
        """Return current corner break data from the segment list widget."""
        return self._segment_list.get_corner_breaks()

    def get_block_type(self) -> str:
        """Return current block type selection."""
        return self._block_type_combo.currentText()

    def set_active_tool(self, tool_def) -> None:
        """Set the active tool for pipeline generation.

        Called from MainWindow when user selects a tool in the Tools tab.

        Args:
            tool_def: ToolDef instance to use for next generation.
        """
        self._active_tool = tool_def
        self._on_field_changed()  # Mark as stale so user re-generates

    def set_tool_resolver(self, resolver) -> None:
        """Set the tool lookup callback for resolving tool numbers to ToolDef.

        Args:
            resolver: Callable[[int], Optional[ToolDef]] that looks up a tool
                      by number from the tool table.
        """
        self._tool_resolver = resolver
        # the groove panels show the selected tool's tool-table blade width (F18)
        for panel in (getattr(self, "_grooving_panel", None), getattr(self, "_parting_panel", None)):
            if panel is not None:
                panel.set_tool_resolver(resolver)

    @property
    def graph_widget(self) -> MachiningGraphWidget:
        """Access the graph widget for external data loading."""
        return self._graph_widget

    # ------------------------------------------------------------------
    # UI Setup
    # ------------------------------------------------------------------

    def _setup_ui(self):
        """Build the complete tab layout."""
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # QSplitter: left panel + right panel
        self._splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(self._splitter)

        # Left panel (scrollable input fields)
        self._left_panel = self._build_left_panel()
        self._splitter.addWidget(self._left_panel)

        # Right panel (graph + playback)
        self._right_panel = self._build_right_panel()
        self._splitter.addWidget(self._right_panel)

        # Programming column opens at PROGRAM_COLUMN_WIDTH every launch (LINE
        # rows fit, nothing cut off); the user can drag it narrower (220 px
        # min) or wider.
        # It also widens on its own when the segment table needs more room
        # (r column open for a selected ARC row) and returns afterwards; see
        # _fit_program_column.
        self._user_column_width = self.PROGRAM_COLUMN_WIDTH
        self._splitter.setSizes([self.PROGRAM_COLUMN_WIDTH, 1200])
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._left_panel.setMinimumWidth(220)
        self._splitter.splitterMoved.connect(self._on_splitter_moved)
        self._segment_list.required_width_changed.connect(
            lambda _w: self._fit_program_column())
        # Widening changes the chrome (scrollbars, margins) around the table:
        # re-check after every resize so the final fit has no overflow.
        self._segment_list.installEventFilter(self)
        for section in (self._section_parameters, self._section_profile):
            section.toggled.connect(lambda _e: self._fit_program_column())

    # px, default programming-column width, sized for the lathe's fonts
    # (JetBrains Mono / Inter, installed 2026-11-11 - tests/test_runtime_env.py):
    # the segment table with corner-break badges needs 416 px, plus 16 px of
    # panel and section margins = 432 at 96 dpi. (At the old 420, with the DejaVu
    # fallback fonts, the right 5-9 px of the profile section were cut off.)
    PROGRAM_COLUMN_WIDTH = 432

    def eventFilter(self, obj, event):  # noqa: N802 (Qt naming)
        from PyQt5.QtCore import QEvent
        if obj is getattr(self, "_segment_list", None) and \
                event.type() in (QEvent.Resize, QEvent.Show):
            self._fit_program_column()
        return super().eventFilter(obj, event)

    def _on_splitter_moved(self, pos: int, index: int):
        """A user drag sets the column width to return to."""
        self._user_column_width = self._splitter.sizes()[0]

    def _fit_program_column(self):
        """Column = the user's width, widened just enough that the segment
        table never overflows (e.g. +r column for a selected ARC row)."""
        sizes = self._splitter.sizes()
        if len(sizes) != 2 or sum(sizes) <= 0:
            return
        target = self._user_column_width
        seg = self._segment_list
        if seg.isVisible() and seg.width() > 0:
            # Chrome measured from the structure: panel -> scroll viewport
            # (margins, vertical scrollbar) + scroll content -> segment list
            # (section margins). "panel width - segment width" was wrong when
            # the list sat at its minimum width: the content was then wider than
            # the viewport (horizontal scrolling off), its right edge was cut
            # off, and the fit over-widened by the shortfall (lathe 2026-11-11).
            scroll = getattr(self, "_left_scroll", None)
            content = scroll.widget() if scroll is not None else None
            if scroll is not None and content is not None:
                chrome = (self._left_panel.width() - scroll.viewport().width()) \
                    + (content.width() - seg.width())
            else:
                chrome = self._left_panel.width() - seg.width()
            # The widget can't be narrower than its own minimum (the button row)
            need = max(seg.required_width(), seg.minimumSizeHint().width())
            target = max(target, need + chrome)
        if target != sizes[0]:
            total = sum(sizes)
            self._splitter.setSizes([target, max(0, total - target)])

    def _build_left_panel(self) -> QWidget:
        """Build the left panel with collapsible accordion sections.

        Layout:
            - File ops row (always visible)
            - Toolpath Type (collapsible, starts expanded)
            - Stock (collapsible, starts expanded)
            - Roughing (collapsible, starts collapsed)
            - Finishing (collapsible, starts collapsed)
            - Profile Segments (collapsible, starts expanded)
            - Generate button (always visible, fixed at bottom)
            - Status label
        """
        from gui.components.collapsible_section import CollapsibleSection
        from gui.components.block_list import BlockListWidget

        panel = QWidget()
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        panel_layout.setSpacing(2)

        # File operations row (always visible)
        panel_layout.addWidget(self._build_file_ops_section())

        # Block list (multi-operation management) — inside a collapsible section
        from gui.components.collapsible_section import CollapsibleSection as CS
        # First view shows the whole workflow: Parameters and Profile Segments
        # open, the setup sections inside Parameters collapsed.
        self._section_blocks = CS("Blocks", expanded=False)
        self._block_list = BlockListWidget()
        self._section_blocks.add_widget(self._block_list)
        self._section_blocks.setMinimumHeight(240)

        # Parameters: one collapsible parent for everything defined before
        # the profile (Blocks, Stock, Roughing, Finishing, and the Threading/
        # Grooving/Parting panels). Collapse it once set, and Profile
        # Segments below gets nearly the whole column height. Order follows a
        # lathe program's decisions: toolpath type -> parameters -> profile.
        self._section_parameters = CS("Parameters", expanded=True)
        params_layout = self._section_parameters.content_layout()
        params_layout.setContentsMargins(8, 2, 0, 2)   # slight indent: nested
        # Exactly as tall as its contents: spare height goes to Profile
        # Segments (or below it), never into gaps between these sections.
        from PyQt5.QtWidgets import QSizePolicy
        self._section_parameters.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        params_layout.addWidget(self._section_blocks)

        # Scrollable area for the accordion sections
        scroll = QScrollArea()
        self._left_scroll = scroll          # _fit_program_column measures its viewport
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(f"QScrollArea {{ background-color: {COLORS['bg_base']}; border: none; }}")

        container = QWidget()
        sections_layout = QVBoxLayout(container)
        sections_layout.setContentsMargins(0, 0, 0, 0)
        sections_layout.setSpacing(2)

        # --- Toolpath Type section (hidden — replaced by block list, kept for internal state) ---
        self._section_type = CollapsibleSection("Toolpath Type", expanded=True)
        self._build_block_type_content(self._section_type)
        self._section_type.setVisible(False)
        params_layout.addWidget(self._section_type)

        # --- Stock section ---
        self._section_stock = CollapsibleSection("Stock", expanded=False)
        self._build_stock_content(self._section_stock)
        params_layout.addWidget(self._section_stock)

        # --- Facing section (profile blocks, issue #26) ---
        self._section_facing = CollapsibleSection("Facing", expanded=False)
        self._build_facing_content(self._section_facing)
        params_layout.addWidget(self._section_facing)

        # --- Roughing section ---
        self._section_roughing = CollapsibleSection("Roughing", expanded=False)
        self._build_roughing_content(self._section_roughing)
        params_layout.addWidget(self._section_roughing)

        # --- Finishing section ---
        self._section_finishing = CollapsibleSection("Finishing", expanded=False)
        self._build_finishing_content(self._section_finishing)
        params_layout.addWidget(self._section_finishing)

        # --- Threading Parameters section (hidden by default) ---
        from gui.components.threading_panel import ThreadingPanel
        self._section_threading = CollapsibleSection("Threading Parameters", expanded=True)
        self._threading_panel = ThreadingPanel()
        self._section_threading.add_widget(self._threading_panel)
        params_layout.addWidget(self._section_threading)
        self._section_threading.setVisible(False)

        # --- Grooving Parameters section (hidden by default) ---
        from gui.components.grooving_panel import GroovingPanel
        self._section_grooving = CollapsibleSection("Grooving Parameters", expanded=True)
        self._grooving_panel = GroovingPanel()
        self._section_grooving.add_widget(self._grooving_panel)
        params_layout.addWidget(self._section_grooving)
        self._section_grooving.setVisible(False)

        # --- Parting Parameters section (hidden by default) ---
        self._section_parting = CollapsibleSection("Parting Parameters", expanded=True)
        self._parting_panel = GroovingPanel(is_parting=True)
        self._section_parting.add_widget(self._parting_panel)
        params_layout.addWidget(self._section_parting)
        self._section_parting.setVisible(False)

        # --- Drilling Parameters section (hidden by default) ---
        from gui.components.drilling_panel import DrillingPanel
        self._section_drilling = CollapsibleSection("Drilling Parameters", expanded=True)
        self._drilling_panel = DrillingPanel()
        self._section_drilling.add_widget(self._drilling_panel)
        params_layout.addWidget(self._section_drilling)
        self._section_drilling.setVisible(False)

        sections_layout.addWidget(self._section_parameters)

        # --- Profile Segments section (below Parameters; takes the height) ---
        self._section_profile = CollapsibleSection("Profile Segments", expanded=True)
        self._build_profile_content(self._section_profile)
        sections_layout.addWidget(self._section_profile, stretch=1)

        # Leftover height collects here, below the last section, so collapsed
        # headers stay packed at the top instead of being spread apart. An
        # expanded Profile Segments (stretch=1) still takes the height first.
        sections_layout.addStretch()

        scroll.setWidget(container)
        panel_layout.addWidget(scroll, stretch=1)

        # --- Generate button (always visible at bottom) ---
        self._generate_btn = QPushButton("Generate Toolpath")
        self._generate_btn.setObjectName("generateBtn")
        self._generate_btn.setMinimumHeight(44)
        self._generate_btn.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: {COLORS['btn_generate']};"
            f"  color: {COLORS['text_primary']};"
            f"  border: none;"
            f"  border-radius: 4px;"
            f"  padding: 8px 16px;"
            f"  min-height: 44px;"
            f"  font-size: 11pt;"
            f"  font-weight: bold;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: {COLORS['status_ok']};"
            f"}}"
            f"QPushButton:disabled {{"
            f"  background-color: {COLORS['bg_surface']};"
            f"  color: {COLORS['text_disabled']};"
            f"}}"
        )
        panel_layout.addWidget(self._generate_btn)

        # Status label
        self._status_label = QLabel("")
        self._status_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: {FONTS['small_size']}pt;"
        )
        self._status_label.setAlignment(Qt.AlignCenter)
        panel_layout.addWidget(self._status_label)

        return panel

    # --- Accordion content builders ---

    def _build_block_type_content(self, section):
        """Populate the Toolpath Type section."""
        from PyQt5.QtWidgets import QFormLayout
        form = QFormLayout()
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(2)

        self._block_type_combo = QComboBox()
        self._block_type_combo.addItem("OD Profile")
        self._block_type_combo.addItem("ID Profile")
        self._block_type_combo.addItem("Threading")
        self._block_type_combo.addItem("Grooving")

        form.addRow("Type:", self._block_type_combo)
        section.add_layout(form)

    def _build_stock_content(self, section):
        """Populate the Stock section."""
        from PyQt5.QtWidgets import QFormLayout
        form = QFormLayout()
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(2)

        self._stock_diameter = NumericField(NumericFieldConfig(
            min_value=0.01, max_value=20.0, decimals=4,
            default_value=1.0, suffix="dia",
        ))
        form.addRow("Diameter:", self._stock_diameter)

        # Approach only (issue #26): where facing runs and stops is the Facing
        # section's job. Saved as x_start / z_start, the keys X Start / Z Start
        # had (a program saved before issue #26 is read by legacy_facing).
        self._stock_x_start = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=20.0, decimals=4,
            default_value=0.0, suffix="dia",
        ))
        self._stock_x_start.setToolTip(
            "Where the cleanup and finish come in when Finish with Facing is off: at or "
            "outside the profile's first point (OD), at or inside it (ID).")
        self._approach_x_label = QLabel("Approach X:")
        form.addRow(self._approach_x_label, self._stock_x_start)

        self._stock_z_start = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=5.0, decimals=4,
            default_value=0.1, suffix="in",
        ))
        self._stock_z_start.setToolTip(
            "Approach Z in front of the finished face (Z0). Never below Stock face Z when "
            "the block faces; at or below the finish allowance it is raised to the "
            "allowance + .050.")
        form.addRow("Approach Z:", self._stock_z_start)

        self._stock_z_end = NumericField(NumericFieldConfig(
            min_value=-1000.0, max_value=0.0, decimals=4,
            default_value=0.0, suffix="in",
        ))
        self._stock_z_end.setReadOnly(True)
        self._stock_z_end.setToolTip("Derived from the active block contour, including arc extrema.")
        self._stock_z_end.set_value(0.0)
        form.addRow("Operation Z End:", self._stock_z_end)

        self._stock_back_z = NumericField(NumericFieldConfig(
            min_value=-1000.0, max_value=0.0, decimals=4,
            default_value=-1.0, suffix="in",
        ))
        self._stock_back_z.setToolTip("Physical back face of the stock, independent of cutting depth.")
        form.addRow("Stock Back Face:", self._stock_back_z)

        self._stock_x_park = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=20.0, decimals=4,
            default_value=2.0, suffix="dia",
        ))
        form.addRow("X Park:", self._stock_x_park)

        self._stock_z_park = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=20.0, decimals=4,
            default_value=2.0, suffix="in",
        ))
        form.addRow("Z Park:", self._stock_z_park)

        self._stock_pilot_hole = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=10.0, decimals=4,
            default_value=0.0, suffix="dia",
        ))
        self._pilot_hole_label = QLabel("Pilot Hole:")
        form.addRow(self._pilot_hole_label, self._stock_pilot_hole)
        self._pilot_hole_label.setVisible(False)
        self._stock_pilot_hole.setVisible(False)

        section.add_layout(form)

    def _build_facing_content(self, section):
        """Populate the Facing section (issue #26). Feed, speed and DOC come from
        the block's Roughing / Finishing settings; the finished face is Z0."""
        from PyQt5.QtWidgets import QFormLayout, QCheckBox
        form = QFormLayout()
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(2)

        self._face_profile = QCheckBox("Profile")
        self._face_profile.setChecked(True)
        self._face_profile.setToolTip(
            "Off: a facing-only block. No profile segments; it faces the rectangle X start "
            "to X end by Z start to Z end, starting at (X start, Z start), then finishes "
            "the face at Z end at the finish feed and speed, with this block's tool.")
        form.addRow(self._face_profile)

        # Facing-only rectangle (Profile off; owner ruling 2026-12-10, issue #26)
        def _rect_field(label, default, suffix, lo, hi, tip):
            field = NumericField(NumericFieldConfig(
                min_value=lo, max_value=hi, decimals=4, default_value=default, suffix=suffix))
            field.setToolTip(tip)
            lab = QLabel(label)
            form.addRow(lab, field)
            return lab, field
        self._rect_xs_label, self._rect_xs = _rect_field(
            "X start:", 1.0, "dia", 0.0, 20.0,
            "Where the cut begins: OD the outside (usually the stock OD), ID the bore "
            "(usually the pilot hole). OD: larger than X end; ID: smaller.")
        self._rect_xe_label, self._rect_xe = _rect_field(
            "X end:", 0.0, "dia", 0.0, 20.0,
            "Where the face stops: OD the inner diameter (0 faces the whole end), ID the "
            "outer diameter.")
        self._rect_zs_label, self._rect_zs = _rect_field(
            "Z start:", 0.05, "in", -5.0, 5.0, "The raw face, where cutting begins.")
        self._rect_ze_label, self._rect_ze = _rect_field(
            "Z end:", 0.0, "in", -5.0, 5.0,
            "The finished face (normally 0; negative faces to a depth). The finish face "
            "pass cuts here.")

        self._face_roughing = QCheckBox("Face roughing")
        self._face_roughing.setChecked(True)
        self._face_roughing.setToolTip(
            "Plan passes that remove the stock in front of the finished face (Z0), down "
            "to Z0 + the finish allowance, at the roughing feed, speed and DOC.")
        form.addRow(self._face_roughing)

        self._face_feed = QComboBox()
        self._face_feed.addItem("Feed in X")
        self._face_feed.addItem("Feed in Z")
        self._face_feed.setToolTip(
            "Feed in X: levels at constant Z, stepping Z by the DOC. Feed in Z: columns "
            "at constant X, stepping X by the DOC. OD passes go from the outside in, "
            "ID passes from the bore out.")
        self._face_feed_label = QLabel("Roughing feed:")
        form.addRow(self._face_feed_label, self._face_feed)

        self._face_stock_z = NumericField(NumericFieldConfig(
            min_value=-1.0, max_value=5.0, decimals=4,
            default_value=0.1, suffix="in",
        ))
        self._face_stock_z.setToolTip("Where the raw bar end is (+ is in front of Z0).")
        self._face_stock_z_label = QLabel("Stock face Z:")
        form.addRow(self._face_stock_z_label, self._face_stock_z)

        self._face_limit_x = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=20.0, decimals=4,
            default_value=0.0, suffix="dia",
        ))
        self._face_limit_x.setToolTip(
            "Where facing stops: the face's inner diameter on an OD block (0 faces the "
            "whole end), its outer diameter on an ID block.")
        self._face_limit_x_label = QLabel("Face limit X:")
        form.addRow(self._face_limit_x_label, self._face_limit_x)

        self._finish_with_facing = QCheckBox("Finish with Facing")
        self._finish_with_facing.setChecked(True)
        self._finish_with_facing.setToolTip(
            "The cleanup and finish start on the face at Face limit X and run along it "
            "straight into the profile in one contour, with no lift (no burr at the "
            "corner), at the finish feed and speed.")
        form.addRow(self._finish_with_facing)

        section.add_layout(form)

    def get_facing_values(self) -> dict:
        """Return current Facing field values as a dict (saved as "facing")."""
        return {
            "profile": self._face_profile.isChecked(),
            "face_roughing": self._face_roughing.isChecked(),
            "feed_direction": "z" if self._face_feed.currentIndex() == 1 else "x",
            "stock_face_z": self._face_stock_z.value(),
            "face_limit_x": self._face_limit_x.value(),
            "finish_with_facing": self._finish_with_facing.isChecked(),
            "rect_x_start": self._rect_xs.value(),
            "rect_x_end": self._rect_xe.value(),
            "rect_z_start": self._rect_zs.value(),
            "rect_z_end": self._rect_ze.value(),
        }

    def _set_facing_values(self, facing: dict) -> None:
        for box, key in ((self._face_profile, "profile"), (self._face_roughing, "face_roughing"),
                         (self._finish_with_facing, "finish_with_facing")):
            box.blockSignals(True)
            box.setChecked(bool(facing.get(key, True)))
            box.blockSignals(False)
        self._face_feed.setCurrentIndex(1 if facing.get("feed_direction") == "z" else 0)
        self._face_stock_z.set_value(facing.get("stock_face_z", self._face_stock_z._config.default_value))
        self._face_limit_x.set_value(facing.get("face_limit_x", self._face_limit_x._config.default_value))
        for field, key in ((self._rect_xs, "rect_x_start"), (self._rect_xe, "rect_x_end"),
                           (self._rect_zs, "rect_z_start"), (self._rect_ze, "rect_z_end")):
            field.set_value(facing.get(key, field._config.default_value))
        self._refresh_facing_rows()

    def _refresh_facing_rows(self, *_):
        """Show only the rows the facing settings use."""
        profile_on = self._face_profile.isChecked()
        fr = self._face_roughing.isChecked()
        # A facing-only block always finishes its face (Finish with Facing is implied).
        fwf = self._finish_with_facing.isChecked() or not profile_on
        self._finish_with_facing.setVisible(profile_on)
        for w in (self._face_feed_label, self._face_feed):
            w.setVisible(fr)
        for w in (self._face_stock_z_label, self._face_stock_z,
                  self._face_limit_x_label, self._face_limit_x):
            w.setVisible(profile_on and (fr or fwf))
        for w in (self._rect_xs_label, self._rect_xs, self._rect_xe_label, self._rect_xe,
                  self._rect_zs_label, self._rect_zs, self._rect_ze_label, self._rect_ze):
            w.setVisible(not profile_on)
        for w in (self._approach_x_label, self._stock_x_start):
            w.setVisible(not fwf)
        # Profile Off: no segments to enter (only for a profile block, whose
        # Facing section is shown).
        if not self._section_facing.isHidden():
            self._section_profile.setVisible(profile_on)

    def _on_finish_with_facing_toggled(self, on: bool):
        """Turning Finish with Facing off: the cleanup and finish now come in at
        Approach X, which must be at or outside the first point (OD) / at or
        inside it (ID). An Approach X on the face side is moved, visibly, to the
        stock diameter (OD) or the pilot hole (ID)."""
        if not on and self._get_machining_mode() == "od":
            segments = self._segment_list.get_segments()
            if segments:
                from models.profile import MachiningMode
                from models.stock import on_face_side
                is_id = self._get_machining_mode() == "id"
                first = float(segments[0].get("x", 0.0))
                mode = MachiningMode.ID if is_id else MachiningMode.OD
                if on_face_side(mode, self._stock_x_start.value(), first):
                    self._stock_x_start.set_value(
                        self._stock_pilot_hole.value() if is_id else self._stock_diameter.value())
        self._refresh_facing_rows()
        self._on_field_changed()

    def _legacy_facing_dict(self, stock: dict, roughing: dict, segments: list, is_id: bool) -> dict:
        """The Facing settings a block saved before issue #26 meant, from its X
        Start / Z Start (models.stock.legacy_facing, the same rule Generate
        uses for a block it has not shown), so it generates the same G-code."""
        from models.profile import MachiningMode
        from models.stock import legacy_facing
        fac = legacy_facing(
            MachiningMode.ID if is_id else MachiningMode.OD,
            float(stock.get("x_start", 0.0)), float(stock.get("z_start", 0.1)),
            float(roughing.get("fin_allowance", 0.010)), float(stock.get("diameter", 1.0)),
            float(stock.get("pilot_hole_dia", 0.0)),
            float(segments[0].get("x", 0.0)) if segments else 0.0)
        return {"face_roughing": fac.face_roughing, "feed_direction": fac.feed_direction.value,
                "stock_face_z": fac.stock_face_z, "face_limit_x": fac.face_limit_x,
                "finish_with_facing": fac.finish_with_facing}

    def _build_roughing_content(self, section):
        """Populate the Roughing section."""
        from PyQt5.QtWidgets import QFormLayout
        form = QFormLayout()
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(2)

        self._rough_tool_num = QSpinBox()
        self._rough_tool_num.setMinimum(1)
        self._rough_tool_num.setMaximum(99)
        self._rough_tool_num.setValue(1)
        self._rough_tool_num.setPrefix("T")
        self._rough_tool_num.setFixedHeight(32)
        form.addRow("Tool:", self._rough_tool_num)

        self._rough_doc = NumericField(NumericFieldConfig(
            min_value=0.001, max_value=1.0, decimals=4,
            default_value=0.050, suffix="dia",
        ))
        form.addRow("DOC:", self._rough_doc)

        self._rough_feed = NumericField(NumericFieldConfig(
            min_value=0.0001, max_value=0.1, decimals=4,
            default_value=0.006, suffix="ipr",
        ))
        form.addRow("Feed:", self._rough_feed)

        self._rough_strategy = QComboBox()
        self._rough_strategy.addItem("Staircase")
        self._rough_strategy.addItem("Offset Contour")
        form.addRow("Strategy:", self._rough_strategy)

        self._rough_fin_allowance = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=0.1, decimals=4,
            default_value=0.002, suffix="dia",
        ))
        form.addRow("Fin Allow:", self._rough_fin_allowance)

        # Peck row
        peck_widget = QWidget()
        peck_layout = QHBoxLayout(peck_widget)
        peck_layout.setContentsMargins(0, 0, 0, 0)
        peck_layout.setSpacing(4)
        self._rough_peck_check = QCheckBox("Peck")
        self._rough_peck_check.setStyleSheet(f"color: {COLORS['text_primary']};")
        peck_layout.addWidget(self._rough_peck_check)
        self._rough_peck_length = NumericField(NumericFieldConfig(
            min_value=0.01, max_value=5.0, decimals=3,
            default_value=0.250, suffix="in",
        ))
        self._rough_peck_length.setEnabled(False)
        peck_layout.addWidget(self._rough_peck_length)
        form.addRow("Peck:", peck_widget)

        self._rough_rpm = NumericField(NumericFieldConfig(
            min_value=50.0, max_value=5000.0, decimals=0,
            default_value=1200.0, suffix="rpm", unit_aware=False,
        ))
        form.addRow("RPM:", self._rough_rpm)

        section.add_layout(form)

    def _build_finishing_content(self, section):
        """Populate the Finishing section."""
        from PyQt5.QtWidgets import QFormLayout
        form = QFormLayout()
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(2)

        self._finish_tool_num = QSpinBox()
        self._finish_tool_num.setMinimum(1)
        self._finish_tool_num.setMaximum(99)
        self._finish_tool_num.setValue(1)
        self._finish_tool_num.setPrefix("T")
        self._finish_tool_num.setFixedHeight(32)
        form.addRow("Tool:", self._finish_tool_num)

        self._finish_passes = NumericField(NumericFieldConfig(
            min_value=1.0, max_value=10.0, decimals=0,
            default_value=1.0, suffix="", unit_aware=False,
        ))
        form.addRow("Cutting passes:", self._finish_passes)

        self._finish_doc = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=20.0, decimals=6,
            default_value=0.002, suffix="dia",   # = allowance 0.002 / 1 pass
        ))
        self._finish_doc.setReadOnly(True)
        self._finish_doc.setToolTip("Finish allowance divided by cutting passes; spring pass is excluded.")
        form.addRow("DOC (calculated):", self._finish_doc)

        self._finish_feed = NumericField(NumericFieldConfig(
            min_value=0.0001, max_value=0.05, decimals=4,
            default_value=0.003, suffix="ipr",
        ))
        form.addRow("Feed:", self._finish_feed)

        self._finish_rpm = NumericField(NumericFieldConfig(
            min_value=50.0, max_value=5000.0, decimals=0,
            default_value=1200.0, suffix="rpm", unit_aware=False,
        ))
        form.addRow("RPM:", self._finish_rpm)

        self._finish_spring_pass = QCheckBox("Spring pass")
        self._finish_spring_pass.setToolTip(
            "Repeat the final finish pass at zero DOC to remove deflection.\n"
            "The last pass runs twice — second time with no additional cut."
        )
        self._finish_spring_pass.setStyleSheet(f"color: {COLORS['text_primary']};")
        form.addRow("", self._finish_spring_pass)

        section.add_layout(form)

    def _build_profile_content(self, section):
        """Populate the Profile Segments section.

        Corner Breaks toggle (top) switches between the segment builder and
        the corner-break tool panel; both fill the section's height.
        """
        from PyQt5.QtWidgets import QSizePolicy
        from gui.components.corner_break_panel import CornerBreakPanel

        self._btn_cb_tool = QPushButton("Corner Breaks")
        self._btn_cb_tool.setCheckable(True)
        self._btn_cb_tool.setToolTip(
            "Corner-break tool: pick vertices on the graph, then apply a chamfer "
            "or fillet. Click again to return to the segment builder.")
        self._btn_cb_tool.setStyleSheet(
            f"QPushButton {{ background: {COLORS['bg_surface']}; "
            f"border: 1px solid {COLORS['border_normal']}; border-radius: 5px; }}"
            f"QPushButton:checked {{ background: {COLORS['btn_primary']}; "
            f"border-color: {COLORS['border_focused']}; }}")
        section.add_widget(self._btn_cb_tool)

        self._segment_list = SegmentListWidget()
        # Make the segment list expand to fill available space
        self._segment_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        section.add_widget(self._segment_list)

        self._cb_panel = CornerBreakPanel()
        self._cb_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._cb_panel.setVisible(False)
        section.add_widget(self._cb_panel)

        # Builder and tool panel take the height (only one is visible).
        section.content_layout().setStretch(1, 1)
        section.content_layout().setStretch(2, 1)

    def _build_right_panel(self) -> QWidget:
        """Build the right panel — the proven SimViewerWidget.

        G-code panel starts hidden until Generate or Open loads data.
        """
        from gui.components.sim_viewer import SimViewerWidget
        self._sim_viewer = SimViewerWidget()
        # Keep _graph_widget reference for backward compat (preview uses it)
        self._graph_widget = self._sim_viewer._graph
        # Start with G-code panel hidden (full graph view)
        self._sim_viewer._splitter.setSizes([1000, 0])
        self._sim_viewer._gcode_collapsed = True
        self._sim_viewer._btn_toggle_code.setText("Show Code")
        return self._sim_viewer

    def _build_file_ops_section(self) -> QWidget:
        """Build the file operations row: Open, Save, Save As."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        btn_style = (
            f"QPushButton {{"
            f"  background-color: {COLORS['bg_panel']};"
            f"  color: {COLORS['text_primary']};"
            f"  border: 1px solid {COLORS['border_normal']};"
            f"  border-radius: 3px;"
            f"  padding: 4px 10px;"
            f"  min-height: 30px;"
            f"  font-size: {FONTS['small_size']}pt;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: {COLORS['btn_primary_hover']};"
            f"  border-color: {COLORS['border_focused']};"
            f"}}"
        )

        self._btn_file_open = QPushButton("Open")
        self._btn_file_open.setToolTip("Open program file")
        self._btn_file_open.setStyleSheet(btn_style)
        layout.addWidget(self._btn_file_open)

        self._btn_file_save = QPushButton("Save")
        self._btn_file_save.setToolTip("Save program file")
        self._btn_file_save.setStyleSheet(btn_style)
        layout.addWidget(self._btn_file_save)

        self._btn_file_save_as = QPushButton("Save As")
        self._btn_file_save_as.setToolTip("Save program file as...")
        self._btn_file_save_as.setStyleSheet(btn_style)
        layout.addWidget(self._btn_file_save_as)

        layout.addStretch()

        # File path label
        self._program_file_label = QLabel("")
        self._program_file_label.setStyleSheet(
            f"color: {COLORS['text_subtle']};"
            f" font-size: {FONTS['small_size']}pt;"
        )
        layout.addWidget(self._program_file_label)

        return row

    # ------------------------------------------------------------------
    # Signal Connections
    # ------------------------------------------------------------------

    def _connect_signals(self):
        """Wire up all internal signals."""
        # Block type change
        self._block_type_combo.currentIndexChanged.connect(self._on_block_type_changed)

        # Block list signals
        self._block_list.block_selected.connect(self._on_block_selected)
        self._block_list.block_added.connect(self._on_block_added)
        self._block_list.block_deleted.connect(self._on_block_deleted)

        # Threading/grooving panel changes
        self._threading_panel.params_changed.connect(self._on_field_changed)
        self._threading_panel.side_changed.connect(self._on_thread_side_changed)
        self._grooving_panel.params_changed.connect(self._on_field_changed)
        self._parting_panel.params_changed.connect(self._on_field_changed)
        self._drilling_panel.params_changed.connect(self._on_field_changed)

        # Stock fields
        self._stock_diameter.value_changed.connect(self._on_field_changed)
        self._stock_x_start.value_changed.connect(self._on_field_changed)
        self._stock_z_start.value_changed.connect(self._on_field_changed)
        self._stock_back_z.value_changed.connect(self._on_field_changed)
        self._stock_x_park.value_changed.connect(self._on_field_changed)
        self._stock_z_park.value_changed.connect(self._on_field_changed)
        self._stock_pilot_hole.value_changed.connect(self._on_field_changed)

        # Facing fields (issue #26)
        self._face_profile.toggled.connect(self._refresh_facing_rows)
        self._face_profile.toggled.connect(self._on_field_changed)
        self._face_roughing.toggled.connect(self._refresh_facing_rows)
        self._face_roughing.toggled.connect(self._on_field_changed)
        self._finish_with_facing.toggled.connect(self._on_finish_with_facing_toggled)
        self._face_feed.currentIndexChanged.connect(self._on_field_changed)
        self._face_stock_z.value_changed.connect(self._on_field_changed)
        self._face_limit_x.value_changed.connect(self._on_field_changed)
        for field in (self._rect_xs, self._rect_xe, self._rect_zs, self._rect_ze):
            field.value_changed.connect(self._on_field_changed)

        # Roughing fields
        self._rough_doc.value_changed.connect(self._on_field_changed)
        self._rough_feed.value_changed.connect(self._on_field_changed)
        self._rough_strategy.currentIndexChanged.connect(self._on_field_changed)
        self._rough_fin_allowance.value_changed.connect(self._on_field_changed)
        self._rough_peck_check.toggled.connect(self._on_peck_toggled)
        self._rough_peck_length.value_changed.connect(self._on_field_changed)
        self._rough_rpm.value_changed.connect(self._on_field_changed)

        # Finishing fields
        self._finish_passes.value_changed.connect(self._on_field_changed)
        self._finish_passes.value_changed.connect(self._refresh_finish_doc)
        self._rough_fin_allowance.value_changed.connect(self._refresh_finish_doc)
        self._finish_spring_pass.toggled.connect(self._on_field_changed)
        self._finish_feed.value_changed.connect(self._on_field_changed)
        self._finish_rpm.value_changed.connect(self._on_field_changed)

        # Segment list
        self._segment_list.segments_changed.connect(self._on_segments_changed)
        self._segment_list.corner_breaks_changed.connect(lambda *_: self._on_segments_changed(self.get_segments()))
        self._segment_list.selection_changed.connect(self._on_segment_selection_changed)
        self._segment_list.set_mode_provider(lambda: self._get_machining_mode() != "id")

        # Corner-break tool (Esc anywhere on the Program tab leaves it)
        self._btn_cb_tool.toggled.connect(self._on_cb_tool_toggled)
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence
        self._cb_esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._cb_esc.setContext(Qt.WidgetWithChildrenShortcut)
        self._cb_esc.activated.connect(
            lambda: self._btn_cb_tool.setChecked(False) if self._btn_cb_tool.isChecked() else None)
        self._cb_panel.selection_changed.connect(self._on_cb_panel_selection)
        self._cb_panel.apply_requested.connect(self._on_cb_apply)
        self._cb_panel.remove_requested.connect(self._on_cb_remove)
        self._segment_list.segments_changed.connect(lambda *_: self._refresh_cb_state())
        self._segment_list.corner_breaks_changed.connect(lambda *_: self._refresh_cb_state())
        # which tool cuts the final contour (and so its nose radius) follows these
        self._rough_fin_allowance.value_changed.connect(lambda *_: self._refresh_cb_state())
        self._rough_tool_num.valueChanged.connect(lambda *_: self._refresh_cb_state())
        self._finish_tool_num.valueChanged.connect(lambda *_: self._refresh_cb_state())
        self._graph_widget.scene().sigMouseClicked.connect(self._on_graph_clicked_cb)
        # Vertex dots hide while a simulation plays and come back when it stops.
        self._sim_viewer.playing_changed.connect(lambda _playing: self._sync_cb_overlay())

        # Generate button
        self._generate_btn.clicked.connect(self._on_generate_clicked)

        # File operations
        self._btn_file_open.clicked.connect(self._on_file_open)
        self._btn_file_save.clicked.connect(self._on_file_save)
        self._btn_file_save_as.clicked.connect(self._on_file_save_as)

    # ------------------------------------------------------------------
    # Event Handlers
    # ------------------------------------------------------------------

    def _on_block_type_changed(self, index: int):
        """Handle block type combo change — show/hide sections for the selected type."""
        is_id = index == 1  # "ID Profile"
        is_profile = index in (0, 1)  # OD or ID Profile
        is_threading = index == 2
        is_grooving = index == 3

        # Pilot hole (ID profile only)
        self._pilot_hole_label.setVisible(is_id)
        self._stock_pilot_hole.setVisible(is_id)

        # Show/hide profile-specific sections
        self._section_stock.setVisible(is_profile)
        self._section_facing.setVisible(is_profile)
        self._section_roughing.setVisible(is_profile)
        self._section_finishing.setVisible(is_profile)
        self._section_profile.setVisible(is_profile)

        # Show/hide threading section
        self._section_threading.setVisible(is_threading)

        # Show/hide grooving/parting sections
        self._section_grooving.setVisible(is_grooving)
        self._section_parting.setVisible(False)  # Parting is a separate block type in the list

        # Drilling has no entry in this legacy combo; a combo change is never a
        # drilling selection, so the drilling section is always hidden here.
        self._section_drilling.setVisible(False)
        self._refresh_facing_rows()

        self._on_field_changed()

    def _on_thread_side_changed(self, internal: bool):
        """The threading panel's OD / ID field sets the block type."""
        block = self._block_list.get_block_by_id(self._active_block_id)
        if block is not None and block.is_threading:
            self._block_list.update_block_type(
                block.block_id, "threading_id" if internal else "threading_od")

    def _on_block_selected(self, block_id: int):
        """Handle block selection in the block list — save current, restore new."""
        block = self._block_list.get_block_by_id(block_id)
        if block is None:
            return

        # Save current block's field data before switching
        self._save_active_block_data()

        # Update the active block ID
        self._active_block_id = block_id

        # Map block_type to combo index
        type_to_index = {
            "od_profile": 0,
            "id_profile": 1,
            "threading_od": 2,
            "threading_id": 2,
            "grooving_od": 3,
            "grooving_id": 3,
            "parting": 3,
            "drilling": 0,          # hidden legacy combo has no drilling item
        }
        idx = type_to_index.get(block.block_type, 0)
        # Block the combo signal to avoid recursion
        self._block_type_combo.blockSignals(True)
        self._block_type_combo.setCurrentIndex(idx)
        self._block_type_combo.blockSignals(False)
        # Section visibility is driven by the BLOCK TYPE, not the 4-item legacy
        # combo index, so a drilling block (which the combo cannot represent)
        # shows its own section and hides the others.
        is_id = block.block_type == "id_profile"
        is_profile = block.is_profile
        is_threading = block.is_threading
        is_grooving = block.is_grooving
        is_drilling = block.is_drilling

        self._pilot_hole_label.setVisible(is_id)
        self._stock_pilot_hole.setVisible(is_id)
        self._section_stock.setVisible(is_profile)
        self._section_facing.setVisible(is_profile)
        self._section_roughing.setVisible(is_profile)
        self._section_finishing.setVisible(is_profile)
        self._section_profile.setVisible(is_profile)
        self._section_threading.setVisible(is_threading)
        self._section_grooving.setVisible(is_grooving)
        self._section_parting.setVisible(False)
        self._section_drilling.setVisible(is_drilling)

        # Restore the new block's saved field data
        self._restore_block_data(block)

    def _save_active_block_data(self):
        """Save current field values into the active block's params_data."""
        if self._active_block_id < 0:
            return
        block = self._block_list.get_block_by_id(self._active_block_id)
        if block is None:
            return

        if block.is_profile:
            block.params_data = {
                "stock": self.get_stock_values(),
                "roughing": self.get_roughing_values(),
                "finishing": self.get_finishing_values(),
                "segments": self.get_segments(),
                "corner_breaks": self.get_corner_breaks(),
                "facing": self.get_facing_values(),
            }
            # list label shows the roughing tool (tool changes follow the
            # writer's loaded tool, not this number - campaign A2a)
            rt = block.params_data["roughing"].get("tool_number")
            if rt and block.tool_number != rt:
                self._block_list.update_block_tool(block.block_id, rt)
        elif block.is_threading:
            block.params_data = self._threading_panel.get_values()
            # the panel's Tool field is the block's tool (list label, tool change)
            if block.tool_number != self._threading_panel.get_tool_number():
                self._block_list.update_block_tool(
                    block.block_id, self._threading_panel.get_tool_number())
        elif block.is_grooving:
            if block.block_type == "parting":
                block.params_data = self._parting_panel.get_values()
            else:
                block.params_data = self._grooving_panel.get_values()
            # the panel's Tool field is the block's tool (campaign A2b)
            gt = block.params_data.get("tool_number")
            if gt and block.tool_number != gt:
                self._block_list.update_block_tool(block.block_id, gt)
        elif block.is_drilling:
            block.params_data = self._drilling_panel.get_values()
            # the panel's Tool field is the block's tool (list label, tool change)
            if block.tool_number != self._drilling_panel.get_tool_number():
                self._block_list.update_block_tool(
                    block.block_id, self._drilling_panel.get_tool_number())

    def _restore_block_data(self, block):
        """Restore field values from a block's params_data into the UI."""
        data = block.params_data
        if block.is_threading and not data:
            self._threading_panel.set_side(block.block_type == "threading_id")
        if block.is_grooving and block.block_type != "parting":
            self._grooving_panel.set_internal(block.block_type == "grooving_id")
        if not data and not block.is_profile:
            return

        if block.is_profile:
            stock = data.get("stock", {})
            roughing = data.get("roughing", {})
            finishing = data.get("finishing", {})
            # Missing optional fields use widget defaults, never values left by
            # a different program or previously selected block.
            for key, field in (
                ("diameter", self._stock_diameter), ("x_start", self._stock_x_start),
                ("z_start", self._stock_z_start), ("x_park", self._stock_x_park),
                ("z_park", self._stock_z_park), ("pilot_hole_dia", self._stock_pilot_hole),
            ):
                field.set_value(stock.get(key, field._config.default_value))
            for key, field in (
                ("doc_dia", self._rough_doc), ("feed", self._rough_feed),
                ("fin_allowance", self._rough_fin_allowance), ("spindle_rpm", self._rough_rpm),
            ):
                field.set_value(roughing.get(key, field._config.default_value))
            strategy = roughing.get("strategy", "staircase").replace("_", " ").title()
            self._rough_strategy.setCurrentText(strategy)
            self._rough_peck_check.setChecked(bool(roughing.get("peck_enabled", False)))
            self._rough_peck_length.set_value(roughing.get("peck_length") or self._rough_peck_length._config.default_value)
            rough_tool = int(roughing.get("tool_number", block.tool_number))
            self._rough_tool_num.setValue(rough_tool)
            self._finish_tool_num.setValue(int(finishing.get("tool_number", rough_tool)))
            for key, field in (
                ("passes", self._finish_passes), ("feed", self._finish_feed),
                ("spindle_rpm", self._finish_rpm),
            ):
                field.set_value(finishing.get(key, field._config.default_value))

            # Restore segments
            segments = data.get("segments", [])
            corner_breaks = data.get("corner_breaks", [])
            self._segment_list.set_segments(segments, corner_breaks)
            self._refresh_operation_z_end(segments)
            self._finish_spring_pass.setChecked(bool(finishing.get("spring_pass", False)))
            self._refresh_finish_doc()
            facing = data.get("facing")
            if not isinstance(facing, dict):
                # Saved before issue #26: what its X Start / Z Start meant, read
                # from the fields as just restored (they are what Generate uses).
                facing = self._legacy_facing_dict(
                    {"x_start": self._stock_x_start.value(), "z_start": self._stock_z_start.value(),
                     "diameter": self._stock_diameter.value(),
                     "pilot_hole_dia": self._stock_pilot_hole.value()},
                    {"fin_allowance": self._rough_fin_allowance.value()},
                    segments, block.block_type == "id_profile")
            self._set_facing_values(facing)

        elif block.is_threading:
            self._threading_panel.set_values(data, block.block_type == "threading_id")
        elif block.is_grooving:
            if block.block_type == "parting":
                self._parting_panel.set_values(data)
            else:
                self._grooving_panel.set_values(data)
        elif block.is_drilling:
            self._drilling_panel.set_values(data)

    def _on_block_added(self, block_type: str):
        """Handle a new block being added to the list."""
        block = self._block_list.get_selected_block()
        if block:
            self._on_field_changed()

    def _on_block_deleted(self, block_id: int):
        """Handle a block being removed from the list."""
        self._on_field_changed()

    def _on_field_changed(self, *args):
        """Any input field changed — transition to BUILDING, then check READY."""
        if self._state in (ProgramState.IDLE, ProgramState.BUILDING,
                           ProgramState.READY, ProgramState.DISPLAYING,
                           ProgramState.PLAYING):
            # Clear toolpath when leaving DISPLAYING/PLAYING
            if self._state in (ProgramState.DISPLAYING, ProgramState.PLAYING):
                self._sim_viewer._sim_stop()
            self.set_state(ProgramState.BUILDING)
            # Debounce validation and preview
            QTimer.singleShot(100, self._check_ready)
            QTimer.singleShot(50, self._validate_inline)
            QTimer.singleShot(150, self._update_preview)

    def _on_segments_changed(self, segments: list):
        """Profile segments changed — auto-populate Z End from most negative Z."""
        self._refresh_operation_z_end(segments)
        self._on_field_changed()

    def _refresh_operation_z_end(self, segments=None):
        from pipeline.model_builder import profile_from_fields
        from geometry.zone_builder import contour_z_end
        if segments is None:
            segments = self.get_segments()
        if not segments:
            self._stock_z_end.set_value(0.0)
            self._stock_z_end.setText("—")
            return
        try:
            profile = profile_from_fields(segments, self._get_machining_mode(), self.get_corner_breaks())
            self._stock_z_end.set_value(contour_z_end(profile))
            self._stock_z_end.setToolTip("Derived from the active block contour, including arc extrema.")
        except (ValueError, RuntimeError) as exc:
            self._stock_z_end.set_value(0.0)
            self._stock_z_end.setText("Invalid contour")
            self._stock_z_end.setToolTip(str(exc))

    def _refresh_finish_doc(self, *_):
        from models.params import FinishingParams
        value = self._finish_passes.value()
        try:
            if not float(value).is_integer():
                raise ValueError("Finish passes must be a positive integer.")
            doc = FinishingParams.doc_from_allowance(self._rough_fin_allowance.value(), int(value))
            self._finish_doc.set_value(doc)
        except ValueError as exc:
            self._finish_doc.setText("Invalid finish settings")
            self._finish_doc.setToolTip(str(exc))

    def _on_segment_selection_changed(self, seg_index: int):
        """Segment selection changed in the builder — highlight on graph.

        Leaving an arc row that is two pieces (same X start and end, or bulging
        past its end diameters) splits it into two rows, so the list shows what
        will be cut (geometry/arc_entry.py; owner decision 2026-11-11). Done on
        leaving the row, never while typing in it. Generation splits anyway."""
        left = self._selected_segment_index
        self._selected_segment_index = seg_index
        if left >= 0 and left != seg_index and self._split_arc_row(left, seg_index):
            return
        self._update_preview()

    def _with_split_note(self, text: str, state) -> str:
        """Status text plus the last arc-split note while editing (cleared by
        Generate), so the operator sees why a row became two."""
        notes = getattr(self, "_arc_split_notes", [])
        if notes and state in (ProgramState.BUILDING, ProgramState.READY):
            n = len(notes)
            return f"{text} — arc{'s' if n > 1 else ''} split into two (hover for details)"
        return text

    def _preview_finished_rings(self, segments_to_draw, stock_r):
        """The drawn finished part as one closed ring of (Z, X radius): the
        preview's own profile points, closed to the axis (OD) or to the stock
        diameter (ID)."""
        pts = []
        for seg_z, seg_x in segments_to_draw:
            for z, x in zip(seg_z, seg_x):
                if not pts or abs(pts[-1][0] - z) > 1e-12 or abs(pts[-1][1] - x) > 1e-12:
                    pts.append((z, x))
        if len(pts) < 2:
            return []
        edge = stock_r if self._get_machining_mode() == "id" else 0.0
        return [[(pts[0][0], edge)] + pts + [(pts[-1][0], edge), (pts[0][0], edge)]]

    def _show_cut_sections(self) -> None:
        """Shade face / roughing / cleanup+finish / finished / uncut for every
        profile block, computed from its G-code through LinuxCNC's interpreter,
        plus any program error the check finds. If that can't run, say so and
        shade only the uncut regions (never a guessed picture)."""
        from validation.cut_regions import compute_sections, CutRegionsUnavailable, geom_rings
        from shapely.ops import unary_union
        from validation.rapid_collision import (HIT_ERROR, check_program_rapids, operator_findings,
                                                program_material, reference_tool_findings)
        parts = {k: [] for k in ("face", "rough", "cleanup", "finish", "finished", "uncut",
                                 "gouge", "not_removed")}
        self._program_errors = list(getattr(self, "_thread_errors", []))
        # F9: reference tools (QCTP master) are left out of the checks below -
        # said in a note; one marked as reference but with a cutting geometry
        # is refused.
        ref_errors, ref_notes = reference_tool_findings(getattr(self, "_program_tools", {}))
        self._program_errors.extend(ref_errors)
        self._generate_notes.extend(ref_notes)
        try:
            for gcode_text, plan_result, outlines in getattr(self, "_section_inputs", []):
                sec = compute_sections(gcode_text, plan_result, outlines)
                for k in parts:
                    parts[k].append(getattr(sec, k))
                # The program as LinuxCNC runs it may not cut into the part
                # (a gouge - incl. an arc LinuxCNC would run as a full circle)
                # nor rapid into material that is still there (2026-11-12).
                for note in sec.notes:
                    (self._program_errors if "cuts into the finished part" in note
                     else self._generate_notes).append(note)
            # Rapids: the WHOLE program as LinuxCNC runs it, in order, with the
            # material carried from block to block (campaign A4b/A4d) - tool
            # changes, block-to-block moves, threads and grooves included.
            combined = getattr(self, "_combined_for_check", "")
            if combined:
                material = program_material(
                    [pr for _g, pr, _o in getattr(self, "_section_inputs", [])],
                    getattr(self, "_program_ops", []))
                reports = check_program_rapids(combined, getattr(self, "_program_tools", {}),
                                               material)
                errors, notes = operator_findings(reports)
                self._program_errors.extend(errors)
                self._generate_notes.extend(notes)
                # only the errors are hatched red; harmless brushes are a note
                parts["gouge"].extend(r.hit_geom for r in reports
                                      if r.hit_geom is not None and r.hit_depth > HIT_ERROR)
        except CutRegionsUnavailable as exc:
            # FAIL CLOSED (campaign A4c): this is the gouge / rapid-collision
            # check on the G-code as LinuxCNC runs it. If it can't run, the
            # program is shown but NOT handed to Edit/Run.
            self._program_errors.append(
                f"The gouge / rapid check could not run, so the program was not checked: {exc}")
            self._sim_viewer.set_uncut_overlay(getattr(self, "_uncut_outlines", []))
            return
        except Exception as exc:                      # shading never crashes Generate ...
            logger.exception("cut sections failed")
            # ... but an unchecked program is never passed on (A4c)
            self._program_errors.append(
                f"The gouge / rapid check failed with an internal error, so the program was "
                f"not checked: {exc}")
            self._sim_viewer.set_uncut_overlay(getattr(self, "_uncut_outlines", []))
            return
        rings = {k: geom_rings(unary_union(v)) if v else [] for k, v in parts.items()}
        self._sim_viewer.set_sections(rings)
        self._last_cut_rings = rings

    def _split_arc_row(self, row_index: int, then_select: int) -> bool:
        """Split segment row `row_index` if it is a two-piece arc. Deferred to
        the event loop (we are inside the table's selection signal)."""
        from geometry.arc_entry import split_rows
        segs = self._segment_list.get_segments()
        if not (0 < row_index < len(segs)):
            return False
        new_segs, new_breaks, notes = split_rows(
            segs, self._segment_list.get_corner_breaks(), self._get_machining_mode(),
            only=row_index)
        if not notes:
            return False
        target = then_select + 1 if then_select > row_index else then_select

        def apply():
            try:
                import sip
            except ImportError:
                from PyQt5 import sip
            if sip.isdeleted(self) or sip.isdeleted(self._segment_list):
                return                    # the tab went away before the event loop ran
            self._selected_segment_index = target
            self._segment_list.set_segments(new_segs, new_breaks)
            if target >= 0:
                self._segment_list.select_segment(target)
            self._arc_split_notes = list(notes)
            self._status_label.setText(self._with_split_note(self._status_label.text(), self._state))
            self._status_label.setToolTip("\n\n".join(notes))
            self._update_preview()
        QTimer.singleShot(0, apply)
        return True

    def _on_peck_toggled(self, checked: bool):
        """Enable/disable peck length field based on checkbox."""
        self._rough_peck_length.setEnabled(checked)
        self._on_field_changed()

    def _on_generate_clicked(self):
        """Generate button clicked — execute all visible blocks and combine output.

        Iterates all enabled+visible blocks in order. Profile blocks run the
        full pipeline. Threading/grooving blocks run their respective planners.
        Tool changes (M0 + M6) are inserted between blocks with different tools.
        """
        if self._state not in (ProgramState.READY, ProgramState.BUILDING):
            return

        self.set_state(ProgramState.GENERATING)
        self.generate_requested.emit()
        # Until this Generate succeeds there is no program for the current
        # fields (campaign C1: a blocked Generate left the previous program
        # here, and Save wrote it next to the new JSON).
        self._last_gcode_text = ""

        # Save the currently displayed block's data before generating
        self._save_active_block_data()

        stage = "block_iteration"
        try:
            blocks = self._block_list.get_blocks()
            # Filter to visible + enabled blocks
            active_blocks = [b for b in blocks if b.enabled and b.visible]

            if not active_blocks:
                self._status_label.setText("No visible blocks to generate")
                self._status_label.setStyleSheet(
                    f"color: {COLORS['status_warning']}; font-size: {FONTS['small_size']}pt;"
                )
                self.set_state(ProgramState.READY)
                return

            # Generate each block into ONE program written by ONE writer
            # (debug campaign Phase 1): unique N/O numbers; % and M2 only at the
            # file's ends; every block but the last ends at park; tool changes
            # follow the tool actually loaded (writer.loaded_tool).
            all_gcode_sections = []
            self._generate_notes = []
            self._thread_errors = []
            self._uncut_outlines = []
            self._section_inputs = []          # (standalone gcode, plan_result, uncut outlines) per profile block
            self._arc_split_notes = []
            self._program_tools = {}           # every tool the program loads (whole-program check)
            self._program_ops = []             # (internal, dia, lowest Z) of thread/groove blocks
            first_plan_result = None
            writer = GCodeWriter()
            env = self._program_envelope(active_blocks)
            last_idx = len(active_blocks) - 1

            for block_idx, block in enumerate(active_blocks):
                stage = f"block_{block_idx + 1}_{block.block_type}"
                first, last = block_idx == 0, block_idx == last_idx
                marker = (f"; === BLOCK {block_idx + 1}: {block.display_label} "
                          f"[{block.block_type}] ===")

                if block.is_profile:
                    # Profile block — run the full pipeline
                    n_outlines = len(self._uncut_outlines)
                    gcode_text, plan_result, standalone = self._generate_profile_block(
                        block, writer, first=first, last=last)
                    if gcode_text is None:
                        # Error occurred — already displayed to user
                        self.set_state(ProgramState.READY)
                        return
                    if first_plan_result is None:
                        first_plan_result = plan_result
                    self._program_tools[plan_result.tool.tool_number] = plan_result.tool
                    if getattr(plan_result, "finish_tool", None) is not None:
                        self._program_tools[plan_result.finish_tool.tool_number] = plan_result.finish_tool
                    if first:
                        gcode_text = gcode_text.replace("%\n", "%\n" + marker + "\n", 1)
                    else:
                        gcode_text = marker + "\n" + gcode_text
                    all_gcode_sections.append(gcode_text)
                    # the per-block LinuxCNC checks run on the block as a complete
                    # program of its own (validation/cut_regions.py)
                    self._section_inputs.append(
                        (standalone, plan_result, list(self._uncut_outlines[n_outlines:])))
                else:
                    clear_x = env["id_clear_x"] if self._block_is_internal(block) else env["od_clear_x"]
                    if block.is_threading:
                        gcode_lines = self._generate_threading_block(
                            block, writer, clear_x=clear_x, first=first, marker=marker, env=env)
                    elif block.is_drilling:
                        # the hole's axis is the clear line: in front of the face
                        # it is air, behind it the drill's own hole
                        clear_x = 0.0
                        gcode_lines = self._generate_drilling_block(
                            block, writer, first=first, marker=marker, env=env)
                    else:
                        gcode_lines = self._generate_grooving_block(
                            block, writer, clear_x=clear_x, first=first, marker=marker, env=env)
                    if last:
                        gcode_lines.extend(writer.write_program_end(
                            env["park_x"], env["park_z"], clear_x))
                    else:
                        gcode_lines.append("; --- block end: return to park ---")
                        gcode_lines.extend(writer.depart_via_clear_line(
                            clear_x, env["park_x"], env["park_z"]))
                    all_gcode_sections.append("\n".join(gcode_lines) + "\n")

            combined_gcode = "\n".join(sec.rstrip("\n") for sec in all_gcode_sections) + "\n"
            # F9: the program itself says which tools Generate could not check
            # (reference tools), so the note travels with it to Edit/Run.
            ref_lines = "".join(
                f"; NOTE: T{n} is a reference tool - its moves were NOT gouge/rapid-checked\n"
                for n, t in sorted(self._program_tools.items()) if t.is_reference)
            if ref_lines and combined_gcode.startswith("%\n"):
                combined_gcode = "%\n" + ref_lines + combined_gcode[2:]
            self._combined_for_check = combined_gcode

            # Load into viewer using the combined G-code
            stage = "graph_convert"
            from outputs.graph_adapter import convert_from_moves
            parsed_moves = parse_gcode(combined_gcode)
            if parsed_moves:
                graph_data = convert_from_moves(parsed_moves)
            else:
                graph_data = graph_convert(first_plan_result)

            stage = "sim_load"
            from gui.components.sim_viewer import build_sim_moves
            sim_moves, sim_note = build_sim_moves(combined_gcode)
            self._sim_viewer.load(graph_data, combined_gcode, sim_moves, sim_note)

            if hasattr(self, '_profile_contour_segments') and self._profile_contour_segments:
                self._sim_viewer.set_profile_overlay(self._profile_contour_segments)
            # Drawn profile (above) AND what the program cuts: shaded sections
            # from the G-code as LinuxCNC runs it (validation/cut_regions.py)
            self._show_cut_sections()

            if getattr(self, "_program_errors", None):
                # Shown (hatched red on the graph) but NOT handed on to Edit / Run.
                self.set_state(ProgramState.DISPLAYING)
                n = len(self._program_errors)
                self._status_label.setText(
                    f"✖ Program NOT sent to Edit/Run - {n} problem{'s' if n > 1 else ''} "
                    f"(hover for details)")
                self._status_label.setToolTip("\n\n".join(self._program_errors))
                self._status_label.setStyleSheet(
                    f"color: {COLORS['status_error']}; font-size: {FONTS['small_size']}pt;")
                QMessageBox.critical(
                    self, "Program not sent to Edit/Run",
                    "Checking the G-code as LinuxCNC will run it found:\n\n- "
                    + "\n- ".join(self._program_errors)
                    + "\n\nThe places are hatched red on the graph. This is an engine fault "
                      "or a setup the engine can't cut safely - please report it.")
                return

            # Emit signals
            self._last_gcode_text = combined_gcode
            self.gcode_generated.emit(combined_gcode)
            if first_plan_result:
                self.plan_result_ready.emit(first_plan_result)

            self.set_state(ProgramState.DISPLAYING)

            block_count = len(active_blocks)
            ready = (f"Program ready — {block_count} block{'s' if block_count > 1 else ''}, "
                     f"{len(sim_moves)} moves")
            # Cycle-time estimate from the program as LinuxCNC runs it (validation/cycle_time.py)
            self._cycle_estimate = None
            try:
                from validation.cycle_time import estimate_for_machine
                self._cycle_estimate = estimate_for_machine(combined_gcode)
                ready += f" — {self._cycle_estimate.text()}"
            except Exception:
                logger.exception("cycle-time estimate failed")
            notes = getattr(self, "_generate_notes", [])
            if notes:
                # Not an error: the program runs. The part differs from the
                # drawing (e.g. a corner radius set by the tool nose).
                self._status_label.setText(
                    f"⚠ {ready} — {len(notes)} note{'s' if len(notes) > 1 else ''} "
                    f"(hover for details)")
                self._status_label.setToolTip("\n\n".join(notes + self._estimate_details()))
                self._status_label.setStyleSheet(
                    f"color: {COLORS['status_warning']}; font-size: {FONTS['small_size']}pt;")
            else:
                self._status_label.setText(ready)
                self._status_label.setToolTip("\n\n".join(self._estimate_details()))
                self._status_label.setStyleSheet(
                    f"color: {COLORS['text_secondary']}; font-size: {FONTS['small_size']}pt;"
                )

        except Exception as e:
            import traceback as tb_module
            tb_str = tb_module.format_exc()
            logger.error("Generation failed at stage '%s': %s\n%s", stage, e, tb_str)

            error_msg = str(e) if str(e) else type(e).__name__
            self._status_label.setText(f"Error: {error_msg[:80]}")
            self._status_label.setStyleSheet(
                f"color: {COLORS['status_error']}; font-size: {FONTS['small_size']}pt;"
            )

            from gui.components.error_dialog import GenerationErrorDialog
            dlg = GenerationErrorDialog(self)
            dlg.show_exception(e, tb_str, stage=stage)

            self.set_state(ProgramState.READY)

    def _estimate_details(self) -> list:
        est = getattr(self, "_cycle_estimate", None)
        if est is None:
            return []
        from validation.cycle_time import details
        return [details(est)]

    def _generate_profile_block(self, block, writer, first=True, last=True):
        """Generate a profile block through the full pipeline.

        Returns (program_text, plan_result, standalone_text) or (None, None, None)
        on error. program_text is written by the program's shared ``writer``
        (first/last decide the % / preamble / M2 framing); standalone_text is
        the block as a complete program of its own, for the per-block checks.
        """
        data = block.params_data
        facing_only = bool(data) and isinstance(data.get("facing"), dict) \
            and not data["facing"].get("profile", True)
        if not data or (not data.get("segments") and not facing_only):
            self._status_label.setText(f"Error: Block '{block.display_label}' has no segments")
            self._status_label.setStyleSheet(
                f"color: {COLORS['status_error']}; font-size: {FONTS['small_size']}pt;"
            )
            return None, None, None

        stock = data.get("stock", {})
        roughing = data.get("roughing", {})
        finishing = data.get("finishing", {})
        segments = data.get("segments", [])
        corner_breaks = data.get("corner_breaks", [])

        # Resolve tool
        tool_num = roughing.get("tool_number", block.tool_number)
        tool_def = None
        if self._tool_resolver:
            # The tool table is authoritative: never substitute another tool or
            # a built-in default (TNR would silently differ from the machine).
            tool_def = self._require_tool(tool_num, block, "roughing")
        if tool_def is None:
            tool_def = self._active_tool
        if tool_def is None:
            tool_def = ToolDef(
                tool_number=tool_num,
                nose_radius=0.016, tip_angle=80.0, edge_length=0.375,
                orientation=ToolOrientation.OD_FRONT_RIGHT,
                direction=ToolDirection.RIGHT,
                tool_type=ToolType.TURNING,
                description=f"T{tool_num}",
            )

        # Determine mode from block type
        mode = "id" if block.block_type == "id_profile" else "od"

        # Finish allowance 0 (owner ruling 2026-12-09, issue #31): the final
        # contour is cut with the ROUGHING tool at the roughing feed and speed.
        # The finish panel's tool, feed and speed are not used, so they are not
        # resolved, checked or required here: a stale or unsuitable finish tool
        # saved in the block must not stop Generate (PR #32 review).
        zero_allowance = float(roughing.get("fin_allowance", 0.010)) == 0.0

        profile, stock_def, roughing_params, finishing_params = build_from_fields(
            segments=segments,
            stock_dia=stock.get("diameter", 1.0),
            x_start=stock.get("x_start", 0.0),
            z_start=stock.get("z_start", 0.1),
            z_end=stock.get("z_end", -1.0),
            stock_back_z=self._stock_back_z.value(),
            mode=mode,
            pilot_hole_dia=stock.get("pilot_hole_dia", 0.0),
            doc_dia=roughing.get("doc_dia", 0.030),
            feed=roughing.get("feed", 0.005),
            strategy=roughing.get("strategy", "staircase"),
            fin_allowance=roughing.get("fin_allowance", 0.010),
            peck_enabled=roughing.get("peck_enabled", False),
            peck_length=roughing.get("peck_length", None),
            spindle_rpm=roughing.get("spindle_rpm", 1200.0),
            finish_passes=finishing.get("passes", 1),
            finish_doc_dia=finishing.get("doc_dia", 0.002),
            finish_feed=(roughing.get("feed", 0.005) if zero_allowance
                         else finishing.get("feed", 0.003)),
            finish_spring_pass=bool(finishing.get("spring_pass", False)),
            tool_def=tool_def,
            x_park=stock.get("x_park", 3.0),
            z_park=stock.get("z_park", 3.0),
            corner_breaks=corner_breaks,
            facing=_facing_params(data.get("facing"), stock),
        )

        # Resolve finish tool
        finish_tool_def = None
        finish_tool_num = finishing.get("tool_number", tool_num)
        ignored_finish_tool = (finish_tool_num if zero_allowance
                               and finish_tool_num != tool_def.tool_number else None)
        # The same rule as the preview (_final_contour_nose_radius).
        contour_tool_num = final_contour_tool(
            float(roughing.get("fin_allowance", 0.010)), tool_def.tool_number, finish_tool_num)
        # A facing-only block cuts with its one tool (issue #26 rev 3).
        if contour_tool_num != tool_def.tool_number and not facing_only:
            if self._tool_resolver:
                finish_tool_def = self._require_tool(finish_tool_num, block, "finishing")
            if finish_tool_def is None:
                finish_tool_def = ToolDef(
                    tool_number=finish_tool_num,
                    nose_radius=0.008, tip_angle=35.0, edge_length=0.375,
                    orientation=ToolOrientation.OD_FRONT_RIGHT,
                    direction=ToolDirection.RIGHT,
                    tool_type=ToolType.TURNING,
                    description=f"Finish T{finish_tool_num}",
                )

        for role, td in (("roughing", tool_def), ("finishing", finish_tool_def)):
            if td is not None:
                self._check_tool_suits_mode(td, mode, block, role)

        pipeline_result = pipeline_execute(
            profile=profile, stock=stock_def, tool=tool_def,
            roughing_params=roughing_params, finishing_params=finishing_params,
            finish_tool=finish_tool_def,
        )

        if pipeline_result.status not in (PipelineStatus.SUCCESS, PipelineStatus.SUCCESS_WITH_WARNINGS):
            errors = [v for v in pipeline_result.validations if v.severity.value == "error"]
            first_msg = errors[0].message if errors else "Pipeline blocked"
            self._status_label.setText(f"Error in '{block.display_label}': {first_msg}")
            self._status_label.setStyleSheet(
                f"color: {COLORS['status_error']}; font-size: {FONTS['small_size']}pt;"
            )
            from gui.components.error_dialog import GenerationErrorDialog
            dlg = GenerationErrorDialog(self)
            dlg.show_validation_errors(pipeline_result.validations, stage=f"pipeline ({block.display_label})")
            return None, None, None

        plan_result = pipeline_result.plan_result
        # Allowance 0: one Generate note naming what of the finish panel is not
        # used (the pipeline's note), plus a saved finish tool if there is one.
        if zero_allowance:
            note = next((v.message for v in pipeline_result.validations
                         if v.severity.value == "warning"
                         and v.message.startswith("Finish allowance 0")), None)
            if note is not None:
                if ignored_finish_tool is not None:
                    note += (f" The finish tool saved in this block (T{ignored_finish_tool}) "
                             f"is ignored; T{tool_def.tool_number} cuts the final contour.")
                self._generate_notes.append(f"{block.display_label}: {note}")
        # Material the tool can't reach is left uncut (geometry/tool_reach.py):
        # tell the operator where, why and which insert would reach it.
        for v in pipeline_result.validations:
            if v.category == "tool_reach" and v.severity.value == "warning":
                self._generate_notes.append(f"{block.display_label}: {v.message}")
                if v.outline:
                    self._uncut_outlines.append(v.outline)
        block_writer = GCodeWriter()
        standalone = block_writer.write(plan_result, unit_mode=unit_state.mode.value)
        for note in block_writer.notes:
            logger.warning("Generate note (%s): %s", block.display_label, note)
            self._generate_notes.append(f"{block.display_label}: {note}")
        gcode_text = writer.write(plan_result, unit_mode=unit_state.mode.value,
                                  program_start=first, program_end=last)
        return gcode_text, plan_result, standalone

    def _generate_threading_block(self, block, writer, clear_x=None, first=False,
                                  marker="", env=None):
        """G-code lines for a threading block (field-driven, owner plan 2026-11-12).

        Plan errors (Z speed, pilot, taper, ...) go to the Generate checks and
        stop the hand-off to Edit / Run; warnings become Generate notes."""
        from models import thread_data
        from planners.threading_planner import ThreadingPlanner
        from validation.cycle_time import _limits

        data = block.params_data
        if not data:
            return [f"; === THREADING BLOCK (no parameters set) ==="]
        internal = block.block_type == "threading_id"
        fields, notes = thread_data.from_saved(data, internal)
        for note in notes:
            self._generate_notes.append(f"{block.display_label}: {note}")
        params = thread_data.params_from_fields(fields, internal)
        block.tool_number = params.tool_number          # the panel's Tool field
        tool_def = self._resolve_tool_for_block(block)
        self._refuse_reference_tool(tool_def, "threading")
        self._refuse_wrong_tool_type(tool_def, "ID thread" if internal else "OD thread")
        if internal:
            self._refuse_od_tool_in_bore(tool_def, block, "ID thread", "threading")
            self._refuse_below_pilot(block, "ID thread", min(params.start_z, params.end_z),
                                     thread_tool=tool_def)
        try:
            lim = _limits(self._ini_path())
        except OSError as exc:
            self._thread_errors.append(
                f"{block.display_label}: can't read the Z limits from industry-cam.ini ({exc}) - "
                f"the threading speed can't be checked")
            return [f"; === THREADING ({params.designation}) NOT GENERATED - see the checks ==="]
        vz, az = lim.vz, lim.az
        plan = ThreadingPlanner().plan_thread(params, vz, az, tool=tool_def)
        for w in plan.warnings:
            self._generate_notes.append(f"{block.display_label}: {w}")
        if plan.errors:
            self._thread_errors.extend(f"{block.display_label}: {e}" for e in plan.errors)
            return [f"; === THREADING ({params.designation}) NOT GENERATED - see the checks ==="]

        self._program_tools[tool_def.tool_number] = tool_def
        self._program_ops.append((internal, params.pilot_dia if internal else
                                  max(params.x_start, params.x_end),
                                  min(params.start_z, params.end_z)))
        lines = self._block_entry(writer, tool_def, params.spindle_rpm, first, marker, env)
        lines.extend(writer.write_threading_block(
            params, plan, tool_def, unit_mode=unit_state.mode.value, clear_x=clear_x))
        return lines

    def _block_entry(self, writer, tool_def, rpm, first, marker, env):
        """Program start (first block) or tool change (only when the loaded tool
        differs), then the block marker. The tool is already at park."""
        env = env or {"park_x": 3.0, "park_z": 3.0}
        lines = []
        if first:
            lines.extend(writer.write_program_start(
                tool_def, rpm, env["park_x"], env["park_z"], unit_mode=unit_state.mode.value))
        if marker:
            lines.append(marker)
        if not first and writer.loaded_tool != tool_def.tool_number:
            lines.extend(writer.write_tool_change(
                tool_def, rpm, park_x=env["park_x"], park_z=env["park_z"]))
        return lines

    @staticmethod
    def _block_is_internal(block) -> bool:
        if block.block_type in ("grooving_id", "threading_id", "id_profile"):
            return True
        return bool((block.params_data or {}).get("is_internal", False))

    def _program_envelope(self, blocks) -> dict:
        """Clear lines and park for thread/groove approaches and departures.

        od_clear_x: outside the largest stock OD (and any groove/thread
        diameter) + .050; id_clear_x: inside the smallest pilot hole / ID
        groove or thread diameter - .050. Park from the first profile block.
        """
        clearance = 0.050
        ods, ids, park = [], [], None
        for b in blocks:
            d = b.params_data or {}
            if b.is_profile:
                st = d.get("stock", {})
                if st.get("diameter"):
                    ods.append(float(st["diameter"]))
                if st.get("pilot_hole_dia"):
                    ids.append(float(st["pilot_hole_dia"]))
                if park is None:
                    park = (float(st.get("x_park", 3.0)), float(st.get("z_park", 3.0)))
            elif b.is_grooving:
                sd = d.get("start_diameter")
                if sd:
                    (ids if self._block_is_internal(b) else ods).append(float(sd))
            elif b.is_threading:
                for key in ("major_diameter", "pilot_dia", "minor_diameter"):
                    v = d.get(key)
                    if v:
                        (ids if self._block_is_internal(b) else ods).append(float(v))
        park = park or (3.0, 3.0)
        return {
            "od_clear_x": (max(ods) if ods else 1.0) + clearance,
            "id_clear_x": max(0.0, (min(ids) if ids else 0.0) - clearance),
            "park_x": park[0], "park_z": park[1],
        }

    def _ini_path(self):
        import os
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "industry-cam.ini")

    def _generate_grooving_block(self, block, writer, clear_x=None, first=False,
                                 marker="", env=None):
        """Generate G-code lines for a grooving/parting block."""
        from models.program import GroovingParams

        data = block.params_data
        if not data:
            return [f"; === GROOVING BLOCK (no parameters set) ==="]

        # the panel's Tool field is the block's tool (campaign A2b)
        if data.get("tool_number"):
            block.tool_number = int(data["tool_number"])
        tool_def = self._resolve_tool_for_block(block)
        internal = block.block_type == "grooving_id"
        self._refuse_reference_tool(tool_def, "grooving")
        self._refuse_wrong_tool_type(tool_def, "ID groove" if internal else "OD groove")
        if internal:
            self._refuse_od_tool_in_bore(tool_def, block, "ID groove", "grooving")
        from validation.pre_planning_validator import validate_grooving_tool
        groove_width = abs(float(data.get("z_start", -0.5)) - float(data.get("z_end", -0.625)))
        errors = validate_grooving_tool(tool_def, block.display_label, internal, groove_width)
        if errors:
            raise ValueError(f"{errors[0].message} {errors[0].recommendation}")
        params = GroovingParams(
            groove_type=data.get("groove_type", "single"),
            is_internal=block.block_type == "grooving_id",
            z_start=data.get("z_start", -0.5),
            z_end=data.get("z_end", -0.625),
            groove_depth=data.get("groove_depth", 0.100),
            start_diameter=data.get("start_diameter", 1.0),
            peck_enabled=data.get("peck_enabled", True),
            peck_depth=data.get("peck_depth", 0.030),
            peck_retract=data.get("peck_retract", 0.010),
            feed=data.get("feed", 0.002),
            spindle_rpm=data.get("spindle_rpm", 800),
            tool_number=block.tool_number,
            # F18: always the tool table's blade (validate_grooving_tool refused
            # a non-grooving tool, a missing width and a too-narrow groove)
            blade_width=tool_def.blade_width,
        )
        # ONE groove result (audit 1.1): the tool table's blade width, the
        # point the Q names, the programmed plunge Z and the blade's physical
        # Z interval at each plunge. The writer emits it and the pilot-depth
        # check measures it; neither recomputes it.
        from planners.grooving_planner import groove_plunges
        from models.tool import groove_point, groove_touch_off
        plunges = groove_plunges(params, tool_def)
        if internal:
            self._refuse_below_pilot(block, "ID groove", groove=plunges)
        self._program_tools[tool_def.tool_number] = tool_def
        self._program_ops.append((params.is_internal, float(params.start_diameter),
                                  min(float(params.z_start), float(params.z_end))))
        lines = self._block_entry(writer, tool_def, data.get("spindle_rpm", 800),
                                  first, marker, env)

        stock_dia = data.get("start_diameter", 1.0) + 0.25   # legacy; clear_x wins
        label = block.display_label
        q = plunges.orientation
        self._generate_notes.append(
            f"{label}: T{tool_def.tool_number} Q{q} - the program drives the blade's "
            f"{groove_point(q)}; {groove_touch_off(q)}. Blade width "
            f"{plunges.blade_width:.4f} from the tool table.")
        saved_w = data.get("blade_width")        # files saved before F18 carry a panel width
        if saved_w is not None and abs(float(saved_w) - plunges.blade_width) > 1e-4:
            self._generate_notes.append(
                f"{label}: the blade width {float(saved_w):.4f} saved with this groove is "
                f"ignored; T{tool_def.tool_number}'s tool-table blade width "
                f"{plunges.blade_width:.4f} is used.")
        lines.extend(writer.write_grooving_block(
            params, plunges, tool_def, stock_dia=stock_dia,
            unit_mode=unit_state.mode.value, clear_x=clear_x,
        ))
        return lines

    def _generate_drilling_block(self, block, writer, first=False, marker="", env=None):
        """G-code lines for an on-center axial drilling block, written into the
        program's one writer (campaign Phase 1): program start or a tool change
        only when the loaded tool differs, then the canned-cycle motion (rapid
        to X0 at park Z, along the centreline to Z start, the pecks, back to
        Z start); the caller departs along the centreline to park.

        No stock: the path needs none. Fails closed on a missing tool, a tool
        that can't drill on center, or nonsense input (planners/drilling_planner),
        with the raw error chained."""
        from models.program import DrillingParams
        from planners.drilling_planner import DrillingPlanner

        data = block.params_data
        if not data:
            raise ValueError(
                f"Drilling block '{block.display_label}' has no parameters. Select the "
                f"block, check its Drilling Parameters, then generate again.")
        # the panel's Tool field is the block's tool (campaign A2b)
        if data.get("tool_number"):
            block.tool_number = int(data["tool_number"])
        tool_def = self._resolve_tool_for_block(block)        # refuses a missing tool
        params = DrillingParams.from_saved(data, block.tool_number)
        if data.get("load_note"):            # converted from the pre-rework format
            self._generate_notes.append(f"{block.display_label}: {data['load_note']}")
        try:
            moves = DrillingPlanner().plan(params, tool_def)
        except ValueError as exc:
            raise ValueError(f"Drilling block '{block.display_label}': {exc}") from exc
        self._program_tools[tool_def.tool_number] = tool_def
        lines = self._block_entry(writer, tool_def, params.spindle_rpm, first, marker, env)
        lines.extend(writer.write_drilling_block(
            params, moves, tool_def, unit_mode=unit_state.mode.value))
        return lines

    @staticmethod
    def _refuse_reference_tool(tool_def, kind: str) -> None:
        """Stop Generate, before planning, when a groove or thread block has a
        Reference tool (F9). Its moves are left out of the gouge / rapid checks,
        so its plunges would post unchecked; only profile blocks (the owner's
        reference programs) may use one. Drilling refuses it in its planner."""
        if tool_def.is_reference:
            raise ValueError(
                f"T{tool_def.tool_number} is a reference tool; reference tools are only "
                f"allowed in profile blocks, whose moves are not gouge-checked. Pick a real "
                f"{kind} tool.")

    @staticmethod
    def _refuse_wrong_tool_type(tool_def, block_kind: str) -> None:
        """Stop Generate, before planning, when a groove or thread block has a
        Tools-tab type that clearly can't do it (a drill, the other side's
        grooving blade): validation.pre_planning_validator.validate_block_tool_type."""
        from validation.pre_planning_validator import validate_block_tool_type
        errors = validate_block_tool_type(tool_def, block_kind)
        if errors:
            raise ValueError(errors[0].message)

    @staticmethod
    def _refuse_od_tool_in_bore(tool_def, block, operation: str, role: str) -> None:
        """Stop Generate, before planning, when an inside block has an OD tool
        (validation.pre_planning_validator.validate_id_block_tool, F5)."""
        from validation.pre_planning_validator import validate_id_block_tool
        errors = validate_id_block_tool(tool_def, block.display_label, operation, role)
        if errors:
            raise ValueError(f"{errors[0].message} {errors[0].recommendation}")

    @staticmethod
    def _refuse_below_pilot(block, operation: str, end_z: float = 0.0, thread_tool=None,
                            groove=None) -> None:
        """Stop Generate, before the block is written, when an ID groove or ID
        thread reaches below its own Pilot Depth (F6). Both are measured from
        the Z the G-code prints: a groove from the blade interval of its
        deepest plunge (planners.grooving_planner.groove_plunges, the same
        result the writer emits); a thread from its Z end and its insert's
        reach (validation.pre_planning_validator.validate_id_groove/
        thread_pilot_depth)."""
        from validation.pre_planning_validator import (validate_id_groove_pilot_depth,
                                                       validate_id_thread_pilot_depth)
        # a file's value was checked on load (_load_program_data); the fields
        # only hold blank or a Z of 0 or below
        pilot = (block.params_data or {}).get("pilot_depth")
        if groove is not None:
            errors = validate_id_groove_pilot_depth(block.display_label, groove, pilot,
                                                    unit_state.mode.value)
        else:
            errors = validate_id_thread_pilot_depth(thread_tool, block.display_label, end_z,
                                                    pilot, unit_state.mode.value)
        if errors:
            raise ValueError(f"{errors[0].message} {errors[0].recommendation}")

    def _check_tool_suits_mode(self, tool_def, mode: str, block, role: str) -> None:
        """Refuse a tool that cannot cut this side of the part.

        Owner slip 2026-11-09: a boring bar (T1, Q3) was selected for an OD
        profile and the program generated without complaint. The orientation
        says which way the cutting corner points; Q5/Q7/Q9 (pointing along Z,
        round) are not checked.
        """
        from models.tool import ToolType, ToolDirection, ID_ORIENTATIONS
        if tool_def.is_reference:
            # F9: a reference tool (QCTP master) has no edge, hand or side to
            # check here. Its moves are left out of the gouge / rapid checks and
            # Generate says so; a "reference" tool WITH a cutting geometry is
            # refused there (validation.rapid_collision.reference_tool_findings).
            return
        q = int(getattr(tool_def.orientation, "value", tool_def.orientation) or 0)
        name = f"T{tool_def.tool_number}"
        # campaign D9 (2026-12-08): a tool with no hand (card type Custom,
        # Grooving, Threading, Knurling) gets a G40 contour - its nose radius
        # is never compensated and tapers / arcs come out off size.
        # campaign D8: with no edge angles (I/J both 0) geometry/tool_reach
        # skips its check, so the insert's back edge could rub or gouge a flank
        # falling toward the chuck with no warning.
        if (abs(getattr(tool_def, "front_angle", 0.0)) < 1e-9
                and abs(getattr(tool_def, "back_angle", 0.0)) < 1e-9):
            from models.tool import reference_insert_warning
            hint = (" " + reference_insert_warning(tool_def.tool_number)
                    if tool_def.reference_insert_on_real_tool else "")
            raise ValueError(
                f"{name} ({role}) has no edge angles in the tool table (I and J are 0), so "
                f"the engine can't tell which flanks of block '{block.display_label}' it can "
                f"reach. Enter the insert's front and back angles for {name} in the Tools tab."
                + hint)
        if tool_def.direction == ToolDirection.NEUTRAL and tool_def.nose_radius > 1e-4:
            raise ValueError(
                f"{name} ({role}) has no cutting hand (its Tools-tab type is not Turning "
                f"RH/LH or Boring Bar), so its R{tool_def.nose_radius:.4f} nose can't be "
                f"compensated and block '{block.display_label}' would cut tapers and arcs off "
                f"size. Set {name}'s type in the Tools tab, or choose a turning / boring tool.")
        if mode == "od" and (tool_def.tool_type == ToolType.BORING or q in ID_ORIENTATIONS):
            raise ValueError(
                f"{name} ({role}) is an inside/boring tool (Q{q}) but block "
                f"'{block.display_label}' is an OD profile. Choose an OD turning tool.")
        if mode == "id":
            self._refuse_od_tool_in_bore(tool_def, block, "ID profile", role)

    def _require_tool(self, tool_number: int, block, role: str):
        """Resolve a tool from the Tools tab table or fail generation clearly."""
        tool_def = self._tool_resolver(tool_number)
        if tool_def is None:
            raise ValueError(
                f"Tool T{tool_number} ({role}) for block '{block.display_label}' is not in "
                f"the tool table. Add it in the Tools tab or choose another tool, then "
                f"regenerate.")
        return tool_def

    def _resolve_tool_for_block(self, block):
        """Look up ToolDef for a block from the tool table."""
        tool_def = None
        if self._tool_resolver:
            tool_def = self._require_tool(block.tool_number, block, "block")
        if tool_def is None:
            from models.tool import ToolType as TT
            tool_def = ToolDef(
                tool_number=block.tool_number,
                nose_radius=0.0, tip_angle=60.0, edge_length=0.375,
                orientation=ToolOrientation.OD_FRONT_RIGHT,
                direction=ToolDirection.RIGHT,
                tool_type=TT.TURNING,
                description=f"T{block.tool_number}",
            )
        return tool_def

    # ------------------------------------------------------------------
    # State Machine Logic
    # ------------------------------------------------------------------

    def _check_ready(self):
        """Check if all required fields are valid → transition to READY."""
        if self._state != ProgramState.BUILDING:
            return

        if self._all_fields_valid():
            self.set_state(ProgramState.READY)

    def _all_fields_valid(self) -> bool:
        """Return True if all required fields have valid values."""
        # Check all numeric fields are valid
        numeric_fields = [
            self._stock_diameter, self._stock_x_start,
            self._stock_z_start, self._stock_z_end, self._stock_back_z,
            self._stock_x_park, self._stock_z_park,
            self._face_stock_z, self._face_limit_x,
            self._rough_doc, self._rough_feed, self._rough_fin_allowance,
            self._rough_rpm,
            self._finish_passes, self._finish_doc, self._finish_feed,
            self._finish_rpm,
        ]

        # A facing-only block has no contour, so no Operation Z End; it has its
        # rectangle instead (issue #26)
        if not self._face_profile.isChecked():
            numeric_fields.remove(self._stock_z_end)
            numeric_fields += [self._rect_xs, self._rect_xe, self._rect_zs, self._rect_ze]

        # Include pilot hole if in ID mode
        if self._block_type_combo.currentIndex() == 1:
            numeric_fields.append(self._stock_pilot_hole)

        # Include peck length if peck is enabled
        if self._rough_peck_check.isChecked():
            numeric_fields.append(self._rough_peck_length)

        for field in numeric_fields:
            if not field.is_valid():
                return False

        # Must have at least one profile segment (not a facing-only block)
        segments = self._segment_list.get_segments()
        if len(segments) < 1 and self._face_profile.isChecked():
            return False

        return True

    def _update_ui_for_state(self):
        """Update UI elements based on current state."""
        state = self._state

        # Generate button — enabled in BUILDING or READY
        self._generate_btn.setEnabled(state in (ProgramState.READY, ProgramState.BUILDING))

        # Status label
        status_messages = {
            ProgramState.IDLE: "Define profile and parameters to begin",
            ProgramState.BUILDING: "Editing parameters...",
            ProgramState.READY: "Ready to generate",
            ProgramState.GENERATING: "Generating toolpath...",
            ProgramState.DISPLAYING: "Toolpath ready — use playback controls",
            ProgramState.PLAYING: "Playing...",
        }
        self._status_label.setText(self._with_split_note(status_messages.get(state, ""), state))

        # Generate button text during generation
        if state == ProgramState.GENERATING:
            self._generate_btn.setText("Generating...")
            self._generate_btn.setEnabled(False)
        else:
            self._generate_btn.setText("Generate Toolpath")

    # ------------------------------------------------------------------
    # File Operations
    # ------------------------------------------------------------------

    def _on_file_open(self):
        """Open a conversational program file (JSON) or G-code file.

        G-code files (.ngc, .nc, .gcode, .tap) are parsed and displayed
        directly on the graph with sim playback.
        Conversational files (.json, .cam) populate the input fields.
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Program",
            "",
            "All Supported (*.json *.cam *.ngc *.nc *.gcode *.tap);;"
            "Conversational (*.json *.cam);;"
            "G-code (*.ngc *.nc *.gcode *.tap);;"
            "All Files (*)",
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()

        if ext in ('.ngc', '.nc', '.gcode', '.tap'):
            # G-code file — parse and display on graph
            self._open_gcode_file(path)
        else:
            # Conversational program file (JSON)
            self._open_conversational_file(path)

    def _open_gcode_file(self, path: str):
        """Load a G-code file, parse it, and display on the graph with sim."""
        try:
            gcode_text = self._read_text_file(path)

            moves = parse_gcode(gcode_text)
            if not moves:
                QMessageBox.information(
                    self, "No Moves",
                    "No motion commands found in the G-code file.",
                )
                return

            # Convert to graph data and load into SimViewerWidget
            from outputs.graph_adapter import convert_from_moves
            from gui.components.sim_viewer import build_sim_moves
            graph_data = convert_from_moves(moves)
            sim_moves, sim_note = build_sim_moves(gcode_text)
            self._sim_viewer.load(graph_data, gcode_text, sim_moves, sim_note)

            # Emit G-code to Edit tab
            self._last_gcode_text = gcode_text
            self.gcode_generated.emit(gcode_text)

            # Update state
            self.set_state(ProgramState.DISPLAYING)
            self._program_file_path = path
            self._program_file_label.setText(os.path.basename(path))
            self._program_file_label.setToolTip(path)
            self._status_label.setText(
                f"Loaded G-code: {len(moves)} moves from {os.path.basename(path)}"
            )
            self._status_label.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: {FONTS['small_size']}pt;"
            )

        except Exception as e:
            QMessageBox.warning(self, "Load Error", f"Failed to load G-code:\n{e}")

    def _open_conversational_file(self, path: str):
        """Load a conversational program file (JSON) into the input fields."""
        import json
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self._load_program_data(data)
            self._program_file_path = path
            self._program_file_label.setText(os.path.basename(path))
            self._program_file_label.setToolTip(path)
        except json.JSONDecodeError as e:
            QMessageBox.warning(
                self, "Load Error",
                f"{os.path.basename(path)} is not readable as a program file.\n\n"
                f"The file is JSON, but line {e.lineno} column {e.colno} is wrong: "
                f"{e.msg}.\n\nIf it was hand-edited, that is where to look.")
        except Exception as e:
            QMessageBox.warning(self, "Load Error", f"Failed to load:\n{e}")

    def _on_file_save(self):
        """Save program to current file path, or prompt Save As."""
        if self._program_file_path:
            self._write_program_file(self._program_file_path)
        else:
            self._on_file_save_as()

    def _on_file_save_as(self):
        """Save program to a new file."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Program As",
            "",
            "Program Files (*.json);;All Files (*)",
        )
        if not path:
            return
        if not path.endswith('.json'):
            path += '.json'
        self._write_program_file(path)
        self._program_file_path = path
        self._program_file_label.setText(os.path.basename(path))
        self._program_file_label.setToolTip(path)

    def _write_program_file(self, path: str):
        """Serialize current program state to JSON and save G-code as .ngc companion.

        Saves two files:
            - <name>.json — conversational program parameters (reloadable)
            - <name>.ngc — G-code output (loadable by Run tab)

        Multi-block format: saves all blocks with their params_data.
        """
        import json

        # Save the active block's current field state first
        self._save_active_block_data()

        # Serialize all blocks
        blocks = self._block_list.get_blocks()
        blocks_data = []
        for block in blocks:
            block_entry = {
                "block_id": block.block_id,
                "block_type": block.block_type,
                "tool_number": block.tool_number,
                "enabled": block.enabled,
                "label": block.label,
                "visible": block.visible,
                "params": block.params_data,
            }
            blocks_data.append(block_entry)

        data = {
            "version": 2,
            "stock_back_face_z": self._stock_back_z.value(),
            "active_block_id": self._active_block_id,
            "blocks": blocks_data,
        }

        new_json = json.dumps(data, indent=2)
        try:
            with open(path, encoding='utf-8') as f:
                old_json = f.read()
        except OSError:
            old_json = None
        try:
            _atomic_write(path, new_json)
        except Exception as e:
            QMessageBox.warning(self, "Save Error", f"Failed to save program:\n{e}")
            return

        # Companion .ngc (campaign C1): only a program generated from exactly
        # these fields - any edit since Generate returns the tab to BUILDING.
        # Written by atomic replace, so LinuxCNC never reads a half-written file.
        ngc_path = os.path.splitext(path)[0] + '.ngc'
        fresh = bool(self._last_gcode_text) and self._state in (
            ProgramState.DISPLAYING, ProgramState.PLAYING)
        if fresh:
            try:
                _atomic_write(ngc_path, self._last_gcode_text)
                logger.info("Saved G-code companion: %s", ngc_path)
            except Exception as e:
                QMessageBox.warning(
                    self, "Save Warning",
                    f"Program saved, but G-code file failed:\n{e}",
                )
        elif os.path.exists(ngc_path) and old_json is not None and old_json.strip() != new_json.strip():
            # The part changed but there is no program for it: the old .ngc
            # next to it would cut the OLD part. Move it aside (not deleted).
            stale = ngc_path + ".stale"
            try:
                os.replace(ngc_path, stale)
                logger.warning("Program changed without a new Generate: %s -> %s", ngc_path, stale)
                QMessageBox.warning(
                    self, "G-code not saved",
                    f"{os.path.basename(path)} was saved, but there is no generated program for "
                    f"these settings.\n\nThe old {os.path.basename(ngc_path)} cut the previous "
                    f"version, so it was renamed to {os.path.basename(stale)}.\n\n"
                    "Generate, then Save again to write the G-code.")
            except OSError as e:
                QMessageBox.warning(
                    self, "G-code is out of date",
                    f"{os.path.basename(ngc_path)} is from an earlier version of this program "
                    f"and could not be renamed ({e}). Do not run it - Generate and Save again.")

    def _load_program_data(self, data: dict):
        """Restore legacy or multi-block conversation, including the edited block."""
        from copy import deepcopy
        from models.program import ProgramBlock
        from gui.components.block_list import BLOCK_TYPE_INFO
        from outputs.graph_adapter import GraphData
        if not isinstance(data, dict):
            raise ValueError(
                f"This file holds a JSON {type(data).__name__}, not a saved program "
                "(which is a JSON object with a 'blocks' list).")
        version = data.get("version", 1)
        if version not in (1, 2):
            raise ValueError(
                f"This program file is version {version!r}; this application reads "
                "versions 1 and 2. It was most likely saved by a newer build.")
        if version == 1:
            if not isinstance(data.get("segments"), list):
                raise ValueError(
                    "This version-1 file has no 'segments' list, so it carries no "
                    "profile to load. Its top-level keys are: "
                    + (", ".join(sorted(map(str, data))) or "(none)"))
            legacy_type = data.get("block_type", "ID Profile" if data.get("stock", {}).get("mode") == "id" else "OD Profile")
            type_map = {"OD Profile": "od_profile", "ID Profile": "id_profile",
                        "od_profile": "od_profile", "id_profile": "id_profile"}
            if legacy_type not in type_map:
                raise ValueError(f"Unsupported legacy profile type: {legacy_type}")
            blocks_data = [dict(block_id=1, block_type=type_map[legacy_type],
                                tool_number=data.get("roughing", {}).get("tool_number", 1), params=data)]
        else:
            blocks_data = data.get("blocks")
            if not isinstance(blocks_data, list):
                found = ("nothing" if blocks_data is None
                         else f"a {type(blocks_data).__name__}")
                raise ValueError(
                    f"This version-2 file should hold a list of blocks under 'blocks', "
                    f"but there is {found} there. Its top-level keys are: "
                    + (", ".join(sorted(map(str, data))) or "(none)"))
        blocks = []
        ids = set()
        for index, entry in enumerate(blocks_data):
            if not isinstance(entry, dict):
                raise ValueError(
                    f"Block {index + 1} of {len(blocks_data)} is a "
                    f"{type(entry).__name__}, not a block object.")
            block_id = entry.get("block_id", index + 1)
            if type(block_id) is not int or block_id < 0:
                raise ValueError(
                    f"Block {index + 1} of {len(blocks_data)} has block_id="
                    f"{block_id!r}; it must be a whole number of 0 or greater.")
            if block_id in ids:
                raise ValueError(
                    f"Block {index + 1} of {len(blocks_data)} reuses block_id="
                    f"{block_id}, which an earlier block already has.")
            ids.add(block_id)
            block_type = entry.get("block_type", "od_profile")
            if block_type not in BLOCK_TYPE_INFO:
                raise ValueError(
                    f"Block {index + 1} (id {block_id}) has block_type={block_type!r}, "
                    "which this version does not know. Known types: "
                    + ", ".join(sorted(BLOCK_TYPE_INFO)))
            params = entry.get("params", {})
            if not isinstance(params, dict):
                raise ValueError(
                    f"Block {index + 1} (id {block_id}) has params as a "
                    f"{type(params).__name__}; it must be an object of settings.")
            if block_type in ("od_profile", "id_profile"):
                for key in ("stock", "roughing", "finishing"):
                    if key in params and not isinstance(params[key], dict):
                        raise ValueError(
                            f"Block {index + 1} (id {block_id}): '{key}' is a "
                            f"{type(params[key]).__name__}; it must be an object of "
                            "settings.")
                if not isinstance(params.get("segments", []), list):
                    raise ValueError(
                        f"Block {index + 1} (id {block_id}): 'segments' is a "
                        f"{type(params['segments']).__name__}; it must be a list of "
                        "profile points.")
                strategy = params.get("roughing", {}).get("strategy", "staircase")
                if strategy not in ("staircase", "offset_contour"):
                    raise ValueError(
                        f"Block {index + 1} (id {block_id}) was saved with roughing "
                        f"strategy {strategy!r}, which this version cannot run. "
                        "Supported strategies: staircase, offset_contour.")
            pilot = params.get("pilot_depth")
            if pilot is not None and not (
                    block_type in ("grooving_id", "threading_id")
                    and isinstance(pilot, (int, float)) and not isinstance(pilot, bool)
                    and math.isfinite(pilot) and pilot <= 0.0):
                # F6: never guess a hand-edited pilot (a field would clamp or blank it)
                raise ValueError(
                    f"Block {index + 1} (id {block_id}) has pilot_depth={pilot!r}. Only an "
                    "ID groove or ID thread has a Pilot Depth, and it is the Z of the pilot's "
                    "bottom: 0 or negative, or left out for a pilot drilled through.")
            block = ProgramBlock(block_id=block_id, block_type=block_type,
                tool_number=entry.get("tool_number", 1), enabled=entry.get("enabled", True),
                label=entry.get("label", ""), visible=entry.get("visible", True))
            block.params_data = deepcopy(params)
            if block.is_drilling and "r_plane" in params:
                # saved before the 2026-12-09 rework: convert once, here, with
                # the block's tool (a depth to full diameter needs its point)
                from models.program import migrate_legacy_drilling
                tn = int(params.get("tool_number") or block.tool_number)
                tool = self._tool_resolver(tn) if self._tool_resolver else None
                block.params_data = migrate_legacy_drilling(params, tool)
            blocks.append(block)
        selected = next((b for b in blocks if b.block_id == data.get("active_block_id")), None)
        if selected is None:
            selected = next((b for b in blocks if b.enabled and b.visible and b.params_data
                and (not b.is_profile or b.params_data.get("segments"))), None)
        if selected is None and blocks:
            selected = next((b for b in blocks if b.enabled and b.visible), blocks[0])
        depths = [b.params_data.get("stock", {}).get("back_face_z",
                  b.params_data.get("stock", {}).get("z_end", -1.0)) for b in blocks if b.is_profile]
        back_face = data.get("stock_back_face_z", min(depths, default=-1.0))
        # Suppress selection callbacks while replacing models. In particular,
        # never save fields from the old program into a new block with the same ID.
        self._active_block_id = -1
        self._stock_back_z.set_value(back_face)
        with QSignalBlocker(self._block_list):
            self._block_list.set_blocks(blocks)
            if selected is not None:
                self._block_list.select_block(selected.block_id)
        if selected is not None:
            self._on_block_selected(selected.block_id)
        else:
            self._block_type_combo.setCurrentIndex(0)
            blank = ProgramBlock(block_id=0, block_type="od_profile")
            blank.params_data = dict(stock={}, roughing={}, finishing={}, segments=[])
            self._restore_block_data(blank)
        # A JSON open restores conversation; it must not retain another program's
        # cached output or save it as the newly loaded program's companion .ngc.
        self._last_gcode_text = ""
        self._profile_contour_segments = []
        self._selected_segment_index = -1
        collapsed = self._sim_viewer._gcode_collapsed
        self._sim_viewer.load(GraphData(), "", [])
        self._sim_viewer._sim_stop()
        if collapsed:
            self._sim_viewer._splitter.setSizes([1000, 0])
            self._sim_viewer._gcode_collapsed = True
            self._sim_viewer._btn_toggle_code.setText("Show Code")
        self.set_state(ProgramState.BUILDING if blocks else ProgramState.IDLE)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _od_corner_result(self, segments=None, corner_breaks=None):
        """Engine corner-break result (geometry + per-vertex reports) for the
        current profile (OD or ID), or None for an incomplete profile."""
        mode = self._get_machining_mode()
        if mode not in ("od", "id"):
            return None
        if segments is None:
            segments = self._segment_list.get_segments()
        if corner_breaks is None:
            corner_breaks = self._segment_list.get_corner_breaks()
        if not segments:
            return None
        # One edit asks for this several times (preview, vertex status); the
        # kernel solve costs ~3 ms per break, so keep the last one.
        key = repr((mode, segments, corner_breaks))
        cached = getattr(self, "_od_corner_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            from pipeline.model_builder import profile_from_fields
            from geometry.corner_breaks_od import build_od_corner_coords
            profile = profile_from_fields(segments, mode, corner_breaks)
            result = build_od_corner_coords(profile)
        except Exception:
            logger.debug("Corner-break solve failed for preview", exc_info=True)
            result = None
        self._od_corner_cache = (key, result)
        return result

    def _outline_rows(self, segments, corner_breaks) -> list:
        """The active block's outline per row (see _engine_outline)."""
        return _engine_outline(segments, corner_breaks, self._get_machining_mode(),
                               self._od_corner_result(segments, corner_breaks))

    def _sharp_vertex_points(self):
        """(points, prev, next) in graph coordinates (z, r) for every vertex
        V1..V(n-1) = point indices 0..n-2. prev of V1 is the implied face
        start on the centreline."""
        segs = self._segment_list.get_segments()
        pts = [(float(s.get("z", 0.0)), float(s.get("x", 0.0)) / 2.0) for s in segs]
        if len(pts) < 2:
            return [], [], []
        verts = pts[:-1]
        prev = [(pts[0][0], 0.0)] + pts[:-2]
        nxt = pts[1:]
        return verts, prev, nxt

    def _refresh_cb_state(self):
        """Recompute engine status per vertex: row badges always, and the
        tool's vertex list when the tool is on."""
        segs = self._segment_list.get_segments()
        breaks = self._segment_list.get_corner_breaks()
        result = self._od_corner_result(segs, breaks)
        reports = {r.vertex - 1: r for r in (result.reports if result else [])}
        self._flag_fillets_within_nose_radius(result, reports)
        notes = {i: (r.status, r.message) for i, r in reports.items()}
        self._segment_list.set_vertex_notes(notes)
        if not self._btn_cb_tool.isChecked():
            return
        kinds = {}
        if result is not None:
            try:
                from pipeline.model_builder import profile_from_fields
                from geometry.corner_breaks_od import od_vertex_kinds
                kinds = od_vertex_kinds(profile_from_fields(
                    segs, self._get_machining_mode(), breaks))
            except Exception:
                kinds = {}
        rows = []
        for i in range(max(0, len(segs) - 1)):
            rep = reports.get(i)
            badge = SegmentListWidget.break_badge(breaks[i] if i < len(breaks) else None)
            if rep is not None:
                status, msg = rep.status, rep.message
            else:
                status, msg = "ok", ""
            rows.append({"index": i, "z": float(segs[i].get("z", 0.0)),
                         "x_dia": float(segs[i].get("x", 0.0)),
                         "corner": kinds.get(i, ""),
                         "badge": badge, "status": status, "message": msg})
        self._cb_panel.set_vertices(rows)

    def _final_contour_tool_num(self) -> int:
        """The tool that cuts the final contour, by the same rule as Generate
        (models.params.final_contour_tool): the roughing tool at allowance 0."""
        return final_contour_tool(self._rough_fin_allowance.value(),
                                  self._rough_tool_num.value(), self._finish_tool_num.value())

    def _final_contour_nose_radius(self) -> float:
        """Nose radius of the tool that cuts the final contour (0 if unknown)."""
        if not self._tool_resolver:
            return 0.0
        try:
            tool = self._tool_resolver(self._final_contour_tool_num())
        except Exception:
            tool = None
        return float(getattr(tool, "nose_radius", 0.0) or 0.0)

    def _flag_fillets_within_nose_radius(self, result, reports: dict) -> None:
        """Mark concave fillets the final-contour tool cannot follow (the
        finishing tool; the roughing tool at allowance 0).

        The writer cuts a concave fillet with R <= the nose radius as a sharp
        corner (the nose leaves its own radius there); say so on the vertex
        before Generate. Reports are updated in place (status 'tool radius').
        """
        tnr = self._final_contour_nose_radius()
        tool_label = f"T{self._final_contour_tool_num()}"
        if result is None or tnr <= 0:
            return
        for i, rep in reports.items():
            if rep.break_type != "fillet" or rep.corner != "concave" \
                    or rep.status in ("skipped", "unvalidated"):
                continue
            g = result.geometry.get(i)
            radius = g.radius if g is not None and g.radius > 0 else rep.requested
            if radius > tnr + 0.0001:
                continue
            extra = (f"{rep.label}: concave R{radius:.4f} is not larger than the nose radius "
                     f"({tnr:.4f}) of {tool_label}, the tool that cuts the final contour. "
                     f"It will be cut as a sharp inside "
                     f"corner: the tool leaves R{tnr:.4f} there, not R{radius:.4f}.")
            rep.message = f"{rep.message}\n{extra}" if rep.message else extra
            rep.status = "tool radius"

    CB_TOOL_LABEL_OFF = "Corner Breaks"
    CB_TOOL_LABEL_ON = "Done - Back to Segment Builder  (Esc)"

    def _on_cb_tool_toggled(self, on: bool):
        # The same button leaves the tool: say so while it is on.
        self._btn_cb_tool.setText(self.CB_TOOL_LABEL_ON if on else self.CB_TOOL_LABEL_OFF)
        self._segment_list.setVisible(not on)
        self._cb_panel.setVisible(on)
        if not on:
            self._cb_selected = []
        self._refresh_cb_state()
        self._update_preview()
        self._sync_cb_overlay()

    def _cb_overlay_blocked(self) -> bool:
        """True while a simulation is playing: no dots, no picking."""
        viewer = getattr(self, "_sim_viewer", None)
        return bool(viewer is not None and viewer.is_playing())

    def _remove_cb_overlay(self):
        for item in self._cb_overlay_items:
            try:
                self._graph_widget.removeItem(item)
            except Exception:
                pass                             # already gone with a plot clear
        self._cb_overlay_items = []

    def _sync_cb_overlay(self):
        """Show the tool's ghost profile and vertex dots whenever the tool is
        open and no simulation is playing, including over a generated
        toolpath. In BUILDING/READY the preview redraw owns the overlay."""
        if self._state in (ProgramState.BUILDING, ProgramState.READY):
            return
        self._remove_cb_overlay()
        if not self._btn_cb_tool.isChecked() or self._cb_overlay_blocked():
            return
        import pyqtgraph as pg
        self._draw_cb_overlay(pg)

    def _on_cb_panel_selection(self, indices: list):
        self._cb_selected = list(indices)
        self._draw_cb_selection()

    def _apply_vertex_breaks(self, new_breaks: list, touched: list):
        """Store the breaks, then pop up a note for every vertex the engine
        had to adjust: the ones just edited, and any other vertex whose
        status changed because of them."""
        segs = self._segment_list.get_segments()
        before = self._od_corner_result(segs, self._segment_list.get_corner_breaks())
        before_status = {r.vertex - 1: r.status for r in (before.reports if before else [])}
        self._segment_list.set_vertex_breaks(new_breaks)
        after = self._od_corner_result(segs, new_breaks)

        def notes_for(result):
            out = []
            for rep in (result.reports if result else []):
                i = rep.vertex - 1
                if rep.status != "ok" and (i in touched or before_status.get(i) != rep.status):
                    out.append(rep)
            return out

        notes = notes_for(after)
        # NX-style is the default. If fillets were cut short (leaving a kink),
        # offer to smooth them: roll each onto its earlier neighbour.
        smoothable = [r for r in (after.smoothable if after else []) if r in notes]
        if smoothable:
            listing = "\n\n".join(r.message for r in notes)
            answer = QMessageBox.question(
                self, "Corner breaks trimmed",
                f"{listing}\n\nSmooth the trimmed fillet"
                f"{'s' if len(smoothable) > 1 else ''} "
                f"({', '.join(r.label for r in smoothable)})?\n\n"
                "Yes: the fillet keeps its radius and rolls onto the earlier break "
                "(tangent, no kink; the earlier break is shortened or extended).\n"
                "No: keep it cut short (NX style).",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer == QMessageBox.Yes:
                breaks = self._segment_list.get_corner_breaks()
                for r in smoothable:
                    if breaks[r.vertex - 1]:
                        breaks[r.vertex - 1]["trim"] = "smooth"
                self._segment_list.set_vertex_breaks(breaks)
                result = self._od_corner_result(segs, breaks)
                QMessageBox.information(self, "Corner breaks smoothed",
                                        "\n\n".join(r.message for r in notes_for(result)))
            return
        if notes:
            QMessageBox.information(self, "Corner breaks adjusted",
                                    "\n\n".join(r.message for r in notes))

    def _on_cb_apply(self, kind: str, size: float):
        idx = [i for i in self._cb_selected]
        if not idx:
            QMessageBox.information(self, "Corner breaks",
                                    "Select one or more vertices first (click them on "
                                    "the graph or in the list).")
            return
        if not size or size <= 0:
            QMessageBox.warning(self, "Corner breaks", "Enter a size greater than zero.")
            return
        breaks = self._segment_list.get_corner_breaks()
        for i in idx:
            if i < len(breaks):
                breaks[i] = ({"type": "chamfer", "size": size, "angle": 45.0, "radius": 0.0}
                             if kind == "chamfer" else
                             {"type": "fillet", "radius": size, "size": 0.0, "angle": 45.0})
        self._apply_vertex_breaks(breaks, idx)

    def _on_cb_remove(self):
        breaks = self._segment_list.get_corner_breaks()
        for i in self._cb_selected:
            if i < len(breaks):
                breaks[i] = None
        self._apply_vertex_breaks(breaks, list(self._cb_selected))

    def _draw_cb_overlay(self, pg):
        """Tool on: faint sharp profile, every vertex as a small dot, selected
        vertices as larger highlighted dots. Called from _update_preview."""
        from PyQt5.QtGui import QColor
        verts, prev, _nxt = self._sharp_vertex_points()
        if not verts:
            return
        segs = self._segment_list.get_segments()
        # The sharp profile as the engine builds it (true arcs), no breaks.
        sharp = [(zz, r) for _, pts in _engine_outline(segs, None, self._get_machining_mode(), None)
                 for r, zz in pts]
        ghost = QColor(COLORS['text_secondary'])
        ghost.setAlpha(150)
        from pyqtgraph.Qt import QtCore as _QtCore
        line = self._graph_widget.plot([p[0] for p in sharp], [p[1] for p in sharp],
                                       pen=pg.mkPen(ghost, width=1, style=_QtCore.Qt.DashLine))
        line.setZValue(4)
        dots = pg.ScatterPlotItem([p[0] for p in verts], [p[1] for p in verts], size=9,
                                  pen=pg.mkPen(COLORS['text_primary']),
                                  brush=pg.mkBrush(COLORS['bg_surface']))
        dots.setZValue(8)
        self._graph_widget.addItem(dots)
        sel = pg.ScatterPlotItem([], [], size=17, pen=pg.mkPen('#FFFFFF', width=2),
                                 brush=pg.mkBrush(COLORS['status_info']))
        sel.setZValue(9)
        self._graph_widget.addItem(sel)
        self._cb_overlay_items = [line, dots, sel]
        self._draw_cb_selection()

    def _draw_cb_selection(self):
        if len(self._cb_overlay_items) < 3:
            return
        sel_item = self._cb_overlay_items[2]
        verts, _p, _n = self._sharp_vertex_points()
        chosen = [verts[i] for i in self._cb_selected if i < len(verts)]
        try:
            sel_item.setData([p[0] for p in chosen], [p[1] for p in chosen])
        except RuntimeError:
            self._cb_overlay_items = []          # item was cleared with the plot

    def _on_graph_clicked_cb(self, ev):
        """Tool on: pick a vertex (pixel tolerance + tie-breakers); Ctrl adds /
        removes; a plain click on empty space clears the selection."""
        if not self._btn_cb_tool.isChecked() or ev.button() != Qt.LeftButton or ev.double():
            return
        if self._cb_overlay_blocked():
            return
        from PyQt5.QtCore import QPointF
        from gui.components.vertex_picking import pick_vertex
        verts, prev, nxt = self._sharp_vertex_points()
        if not verts:
            return
        vb = self._graph_widget.getViewBox()

        def scr(p):
            q = vb.mapViewToScene(QPointF(p[0], p[1]))
            return (q.x(), q.y())

        click = (ev.scenePos().x(), ev.scenePos().y())
        picked = pick_vertex(click, [scr(p) for p in verts], [scr(p) for p in prev],
                             [scr(p) for p in nxt], self._cb_selected)
        if len(picked) > 1:
            picked = self._choose_vertex(picked)
        ctrl = bool(ev.modifiers() & Qt.ControlModifier)
        sel = list(self._cb_selected)
        if not picked:
            if not ctrl:
                sel = []
        elif ctrl:
            v = picked[0]
            sel = [i for i in sel if i != v] if v in sel else sel + [v]
        else:
            sel = [picked[0]]
        ev.accept()
        self._cb_panel.set_selected(sorted(sel))

    def _choose_vertex(self, candidates: list) -> list:
        """Last-resort chooser when vertices are on top of each other."""
        from PyQt5.QtGui import QCursor
        from PyQt5.QtWidgets import QMenu
        menu = QMenu(self)
        actions = {menu.addAction(f"V{i + 1}"): i for i in candidates}
        chosen = menu.exec_(QCursor.pos())
        return [actions[chosen]] if chosen in actions else []

    def _get_machining_mode(self) -> str:
        """Return 'od' or 'id' based on block type selection."""
        if self._block_type_combo.currentIndex() == 1:
            return "id"
        return "od"

    @staticmethod
    def _read_text_file(path: str) -> str:
        """Read a text file, trying UTF-8 first then falling back to Latin-1."""
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return f.read()
        except UnicodeDecodeError:
            with open(path, 'r', encoding='latin-1') as f:
                return f.read()

    # ------------------------------------------------------------------
    # Preview & Validation
    # ------------------------------------------------------------------

    def _update_preview(self):
        """Real-time profile preview: the engine's own outline (see
        _outline_rows), corner breaks included, plus stock, finished part and
        the selected-row highlight. Only draws in BUILDING or READY state (no
        toolpath loaded). The kernel solve is ~1-2 ms without breaks, ~3 ms
        per corner break (2026-11-12, lathe PC).
        """
        if self._state not in (ProgramState.BUILDING, ProgramState.READY):
            return

        segments = self._segment_list.get_segments()
        if not segments:
            return

        import math
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore as _QtCore

        corner_breaks = self._segment_list.get_corner_breaks()

        # The profile line is the ENGINE's own outline (2026-11-12): the kernel
        # edges the zone builder machines - corner breaks, quadrant arcs, arc
        # sides - sampled by geometry.zone_builder.sample_outline. The preview
        # does no geometry of its own, so it cannot disagree with the cut.
        segments_to_draw: List[tuple] = []
        current_z: List[float] = []
        current_x: List[float] = []
        all_z: List[float] = []
        all_x: List[float] = []
        # Per Program-tab row: (start_idx, end_idx) into current_x/current_z,
        # for highlighting the selected row.
        ranges: dict = {}
        for row, pts in self._outline_rows(segments, corner_breaks):
            first_new = len(current_x)
            for k, (r, zz) in enumerate(pts):
                if k == 0 and current_x and abs(current_x[-1] - r) < 1e-12 \
                        and abs(current_z[-1] - zz) < 1e-12:
                    continue                      # piece starts where the last ended
                current_x.append(r)
                current_z.append(zz)
            all_x.extend(r for r, _ in pts)
            all_z.extend(zz for _, zz in pts)
            lo, hi = ranges.get(row, (first_new, len(current_x)))
            ranges[row] = (min(lo, first_new), len(current_x))
        seg_point_ranges: List[tuple] = []
        for row in range(len(segments)):
            seg_point_ranges.append(ranges.get(row, (len(current_x), len(current_x))))
        # Flush remaining line sub-path
        if len(current_z) > 1:
            segments_to_draw.append((current_z, current_x))

        # Store for profile overlay in toolpath display
        self._profile_contour_segments = segments_to_draw

        if not all_z:
            return

        # Clear and redraw
        self._graph_widget.clear()
        self._graph_widget._setup_crosshair()

        try:
            stock_dia = self._stock_diameter.value()
            # The bar's front: Stock face Z when the block faces it, else Z0 (the
            # face is already there; issue #26).
            faces = self._face_roughing.isChecked() or self._finish_with_facing.isChecked()
            z_start = max(self._face_stock_z.value(), 0.0) if faces else 0.0
            if not self._face_profile.isChecked():          # facing-only: Z start
                z_start = max(self._rect_zs.value(), 0.0)
            z_end = self._stock_back_z.value()
            stock_r = stock_dia / 2.0

            if stock_r > 0 and z_start != z_end:
                # Stock rectangle (dashed outline)
                stock_pen = pg.mkPen(COLORS['graph_stock'], width=1, style=_QtCore.Qt.DashLine)
                stock_z = [z_end, z_start, z_start, z_end, z_end]
                stock_x = [0.0, 0.0, stock_r, stock_r, 0.0]
                self._graph_widget.plot(stock_z, stock_x, pen=stock_pen)

            # Profile segments (bold white) — each sub-path is its own PlotCurveItem
            # to avoid pyqtgraph bounding-box rendering artifacts.
            # Alpha=254 (not 255) disables pyqtgraph's segmented line optimization
            # which causes ghost line artifacts (pyqtgraph issue #2178).
            from PyQt5.QtGui import QColor
            profile_color = QColor(COLORS['graph_profile'])
            profile_color.setAlpha(254)
            profile_pen = pg.mkPen(profile_color, width=2)
            for seg_z, seg_x in segments_to_draw:
                self._graph_widget.plot(seg_z, seg_x, pen=profile_pen)

            # Finished part (steel) under the profile, built from the very same
            # points as the profile line, so edge and line can't disagree. Only
            # the finished part while editing; all sections after Generate.
            self._graph_widget._section_items = {}          # clear() removed them
            self._graph_widget.set_sections(
                {"finished": self._preview_finished_rings(segments_to_draw, stock_r)})

            # Draw OTHER visible profile blocks' profiles (dimmer, behind active)
            self._draw_other_block_profiles(pg)

            # Highlight selected segment with a brighter, slightly thicker pen
            sel_idx = self._selected_segment_index
            if (0 <= sel_idx < len(seg_point_ranges)
                    and len(current_z) > 1):
                start_i, end_i = seg_point_ranges[sel_idx]
                # Include the previous point for continuity (the segment
                # starts from where the prior one ended)
                draw_start = max(0, start_i - 1) if start_i > 0 else start_i
                if end_i > draw_start:
                    hi_z = current_z[draw_start:end_i]
                    hi_x = current_x[draw_start:end_i]
                    highlight_color = QColor(COLORS['status_info'])
                    highlight_color.setAlpha(254)
                    highlight_pen = pg.mkPen(highlight_color, width=3)
                    item = self._graph_widget.plot(hi_z, hi_x, pen=highlight_pen)
                    item.setZValue(6)  # Above normal profile

            # Corner-break tool overlay (sharp profile ghost + vertex dots)
            self._cb_overlay_items = []
            if self._btn_cb_tool.isChecked():
                self._draw_cb_overlay(pg)

            # X=0 centerline (subtle, behind profile)
            z_min = min(all_z) if all_z else z_end
            z_max = max(all_z) if all_z else z_start
            # Extend slightly beyond part
            z_extent = z_max - z_min
            cl_z_min = z_min - z_extent * 0.1
            cl_z_max = z_max + z_extent * 0.1
            cl_pen = pg.mkPen('#60809A', width=1, style=_QtCore.Qt.DashDotLine)
            self._graph_widget.plot([cl_z_min, cl_z_max], [0, 0], pen=cl_pen)

            # Auto-fit
            self._graph_widget.getViewBox().autoRange()
        except Exception:
            pass  # Preview is best-effort, never block UI

    def _other_block_outline(self, segments, breaks, mode) -> list:
        """_engine_outline for a block that is not being edited (cached)."""
        cache = self.__dict__.setdefault("_other_outline_cache", {})
        key = repr((mode, segments, breaks))
        if key not in cache:
            result = None
            try:
                from pipeline.model_builder import profile_from_fields
                from geometry.corner_breaks_od import build_od_corner_coords
                result = build_od_corner_coords(profile_from_fields(segments, mode, breaks))
            except Exception:
                logger.debug("Corner-break solve failed for another block", exc_info=True)
            if len(cache) > 32:
                cache.clear()
            cache[key] = _engine_outline(segments, breaks, mode, result)
        return cache[key]

    def _draw_other_block_profiles(self, pg):
        """Draw profile lines for all OTHER visible profile blocks (dimmer style).

        Called during _update_preview to show all visible profiles simultaneously,
        not just the active block's.
        """
        from PyQt5.QtGui import QColor

        blocks = self._block_list.get_blocks()
        active_id = self._active_block_id

        # Dimmer pen for non-active profiles
        dim_color = QColor(COLORS['graph_profile'])
        dim_color.setAlpha(100)
        dim_pen = pg.mkPen(dim_color, width=1.5)

        for block in blocks:
            # Skip the active block (already drawn in bold), hidden blocks, and non-profile blocks
            if block.block_id == active_id:
                continue
            if not block.visible or not block.enabled:
                continue
            if not block.is_profile:
                continue

            # Get saved segments for this block
            data = block.params_data
            if not data:
                continue
            segments = data.get("segments", [])
            if not segments:
                continue

            # The block's own engine outline (corner breaks, arcs), like the
            # active block's; cached per block content.
            mode = (data.get("stock") or {}).get("mode", "od")
            breaks = data.get("corner_breaks") or [None] * (len(segments) - 1)
            z_pts, x_pts = [], []
            for _, pts in self._other_block_outline(segments, breaks, mode):
                for r, zz in pts:
                    if not z_pts or (zz, r) != (z_pts[-1], x_pts[-1]):
                        z_pts.append(zz)
                        x_pts.append(r)

            if len(z_pts) > 1:
                self._graph_widget.plot(z_pts, x_pts, pen=dim_pen)

    def _validate_inline(self):
        """Show/clear validation errors as user types.

        Checks each numeric field's is_valid() and highlights the first error
        in the status label.
        """
        if self._state not in (ProgramState.BUILDING, ProgramState.IDLE):
            return

        # Ordered list of (field, label) for validation
        field_labels = [
            (self._stock_diameter, "Stock Diameter"),
            (self._stock_z_start, "Approach Z"),
            (self._face_stock_z, "Stock face Z"),
            (self._face_limit_x, "Face limit X"),
            (self._stock_z_end, "Operation Z End"),
            (self._stock_back_z, "Stock Back Face"),
            (self._rough_doc, "Roughing DOC"),
            (self._rough_feed, "Roughing Feed"),
            (self._rough_fin_allowance, "Finish Allowance"),
            (self._rough_rpm, "Spindle RPM"),
            (self._finish_passes, "Finish Passes"),
            (self._finish_doc, "Finish DOC"),
            (self._finish_feed, "Finish Feed"),
        ]

        # Include pilot hole if in ID mode
        if self._block_type_combo.currentIndex() == 1:
            field_labels.append((self._stock_pilot_hole, "Pilot Hole Ø"))

        # Include peck length if peck is enabled
        if self._rough_peck_check.isChecked():
            field_labels.append((self._rough_peck_length, "Peck Length"))

        # Find first invalid field
        for field_widget, label in field_labels:
            if not field_widget.is_valid():
                self._status_label.setText(f"⚠ {label}: value out of range")
                self._status_label.setStyleSheet(
                    f"color: {COLORS['status_warning']}; font-size: {FONTS['small_size']}pt;"
                )
                return

        # All fields valid — clear error display
        if self._state == ProgramState.BUILDING:
            self._status_label.setText(self._with_split_note("Editing parameters...", self._state))
            self._status_label.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: {FONTS['small_size']}pt;"
            )
