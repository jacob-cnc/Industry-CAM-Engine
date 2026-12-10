"""Run Tab — Load, preview, and execute G-code programs.

Layout:
    Top: SimViewerWidget (graph + G-code panel with playback — proven architecture)
    Bottom bar: Machine execution controls (Open, Preview, Start, Pause, Stop, Run From Line)

Architecture:
    - Uses SimViewerWidget for toolpath preview and G-code display (same as Edit tab)
    - Uses HALBackend for real program control (open, run, pause, resume, stop)
    - Polls MachineState for current_line/motion_line to drive live highlighting
    - Works in offline mode with mock backend (preview works, execution is no-op)
"""

import os
import re
import tempfile
import logging
from typing import Optional, List

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QSettings
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QSpinBox,
    QFrame, QMessageBox, QSlider,
)

from gui.components.elided_label import ElidedLabel
from gui.colors import COLORS, FONTS
from gui.components.sim_viewer import SimViewerWidget, build_sim_moves, GCodePanel
from outputs.graph_adapter import convert_from_moves
from outputs.gcode_parser import parse as parse_gcode
from hal import get_backend
from outputs.run_from_line import (
    RunFromError, ResumePlan, build_resume_program, describe_missing_n,
    find_n_line, has_n_numbers)
from hal.interface import HALBackend, InterpState, TaskMode, TaskState

logger = logging.getLogger(__name__)


class RunTab(QWidget):
    """G-code program execution tab.

    Features:
        - Open and display G-code files
        - Toolpath preview via SimViewerWidget (proven playback architecture)
        - Current-line highlighting synchronized to machine execution
        - Start / Pause / Resume / Stop controls
        - Run-from-line with line number input
        - Live tool position dot during execution
    """

    program_loaded = pyqtSignal(str)  # Emitted with file path when loaded

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._backend: HALBackend = get_backend()
        self._gcode_text: str = ""
        self._gcode_path: str = ""
        self._active = False
        self._last_motion_line = -1
        self._is_running = False
        # Run-from: the resume program LinuxCNC is running (None = the source
        # file itself) and the file currently opened in LinuxCNC.
        self._resume_plan: Optional[ResumePlan] = None
        self._backend_file: str = ""
        self._uses_n_numbers = False
        # Completion needs proof the program actually started: right after
        # program_run the polled state can still show not-busy (stale MANUAL
        # snapshot), which used to end the run at once and drop the run-from
        # line mapping. Until busy is seen, wait up to _START_GRACE polls.
        self._seen_busy = False
        self._polls_since_start = 0
        self._syncing_overrides = False

        self._build_ui()
        self._connect_signals()

        # Poll timer for live updates during execution
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.setInterval(100)  # 10 Hz
        # Tool graphic (tool-graphic plan 2026-11-13): the spindle tool's
        # outline, moved at ~30 Hz from a side-effect-free position read.
        self._tool_card_resolver = None
        self._tool_graphic_key = None
        self._tool_graphic_rev = 0
        self._graphic_timer = QTimer(self)
        self._graphic_timer.setInterval(33)
        self._graphic_timer.timeout.connect(self._on_graphic_tick)

    # =================================================================
    # UI Construction
    # =================================================================

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # --- Main content: SimViewerWidget (graph + gcode + sim playback) ---
        self._sim_viewer = SimViewerWidget(show_gcode_panel=True)
        layout.addWidget(self._sim_viewer, stretch=1)

        # --- Overrides, single block, optional stop ---
        layout.addWidget(self._build_override_bar())

        # --- Bottom control bar: machine execution controls ---
        bar = self._build_control_bar()
        layout.addWidget(bar)

    # Feed override 1-200 % ([DISPLAY] MAX_FEED_OVERRIDE = 2.0); rapid 1-100 %
    # (LinuxCNC caps rapid override at 100 %: rapids already run at the axes'
    # maximum velocity). The X / Z MPGs change the same overrides while a
    # program runs (industry-cam.hal section 11); the sliders follow them.
    FEED_RANGE = (1, 200)
    RAPID_RANGE = (1, 100)

    def _build_override_bar(self) -> QWidget:
        """Feed / rapid override sliders and the single block / optional stop
        toggles (owner 2026-11-12, first-article prove-out)."""
        bar = QFrame()
        bar.setStyleSheet(f"QFrame {{ background-color: {COLORS['bg_panel']};"
                          f" border-top: 1px solid {COLORS['border_normal']}; }}")
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(10)
        label_style = (f"color: {COLORS['text_primary']}; font-weight: bold;"
                       f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};")

        def slider(name, rng, tip):
            title = QLabel(name)
            title.setStyleSheet(f"color: {COLORS['text_secondary']};")
            sl = QSlider(Qt.Horizontal)
            sl.setRange(*rng)
            sl.setValue(100)
            sl.setSingleStep(1)
            sl.setPageStep(10)
            sl.setMinimumWidth(220)
            sl.setFixedHeight(36)
            sl.setToolTip(tip)
            value = QLabel("100%")
            value.setMinimumWidth(52)
            value.setStyleSheet(label_style)
            reset = QPushButton("100%")
            reset.setFixedHeight(32)
            reset.setToolTip(f"{name} override back to 100%")
            for w in (title, sl, value, reset):
                row.addWidget(w)
            return sl, value, reset

        self._feed_slider, self._feed_value, feed_reset = slider(
            "Feed", self.FEED_RANGE,
            "Feed override 1-200%. While a program runs, the X handwheel changes it too "
            "(1% per detent).")
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setStyleSheet(f"color: {COLORS['border_normal']};")
        row.addWidget(sep)
        self._rapid_slider, self._rapid_value, rapid_reset = slider(
            "Rapid", self.RAPID_RANGE,
            "Rapid override 1-100% (LinuxCNC can't go above 100%: rapids already run at "
            "full axis speed). While a program runs, the Z handwheel changes it too.")
        self._feed_slider.valueChanged.connect(self._on_feed_slider)
        self._rapid_slider.valueChanged.connect(self._on_rapid_slider)
        feed_reset.clicked.connect(lambda: self._feed_slider.setValue(100))
        rapid_reset.clicked.connect(lambda: self._rapid_slider.setValue(100))

        row.addStretch()
        toggle_style = (
            f"QPushButton {{ background-color: {COLORS['bg_surface']}; color: {COLORS['text_primary']};"
            f" border: 1px solid {COLORS['border_normal']}; border-radius: 4px; padding: 4px 12px; }}"
            f"QPushButton:checked {{ background-color: {COLORS['status_warning']};"
            f" color: #1A1A1A; font-weight: bold; }}")
        settings = QSettings("IndustryCAM", "run")
        self._btn_single = QPushButton("Single Block")
        self._btn_single.setCheckable(True)
        self._btn_single.setFixedHeight(36)
        self._btn_single.setStyleSheet(toggle_style)
        self._btn_single.setToolTip(
            "On: Cycle Start (screen or green button) runs ONE block at a time. Turning it on "
            "while running stops after the current block. Resume runs on normally.")
        self._btn_optional = QPushButton("Optional Stop (M1)")
        self._btn_optional.setCheckable(True)
        self._btn_optional.setFixedHeight(36)
        self._btn_optional.setStyleSheet(toggle_style)
        self._btn_optional.setToolTip(
            "On: the program stops at each M1 - before each block's first cut and before the "
            "finish pass (measure, adjust wear). Cycle Start continues.")
        self._btn_single.setChecked(settings.value("single_block", False, type=bool))
        self._btn_optional.setChecked(settings.value("optional_stop", False, type=bool))
        self._btn_single.toggled.connect(self._on_single_block_toggled)
        self._btn_optional.toggled.connect(self._on_optional_stop_toggled)
        row.addWidget(self._btn_single)
        row.addWidget(self._btn_optional)
        # tell HAL / LinuxCNC the remembered state now
        self._backend.set_single_block(self._btn_single.isChecked())
        self._backend.set_optional_stop(self._btn_optional.isChecked())
        return bar

    # --- overrides -----------------------------------------------------

    def _on_feed_slider(self, v: int):
        self._feed_value.setText(f"{v}%")
        if not self._syncing_overrides:
            self._backend.set_feed_override(v / 100.0)

    def _on_rapid_slider(self, v: int):
        self._rapid_value.setText(f"{v}%")
        if not self._syncing_overrides:
            self._backend.set_rapid_override(v / 100.0)

    def _sync_overrides(self, state):
        """Follow LinuxCNC's overrides (the MPGs change them during a run),
        unless the operator is dragging that slider."""
        self._syncing_overrides = True
        try:
            for sl, value, rng in ((self._feed_slider, state.feed_override, self.FEED_RANGE),
                                   (self._rapid_slider, state.rapid_override, self.RAPID_RANGE)):
                if sl.isSliderDown():
                    continue
                pct = int(round(value * 100.0))
                if pct != sl.value():
                    sl.setValue(max(rng[0], min(rng[1], pct)))
                    # a MPG can take an override below the slider's 1 %: show it
                    if pct < rng[0]:
                        (self._feed_value if sl is self._feed_slider else self._rapid_value).setText(f"{pct}%")
        finally:
            self._syncing_overrides = False

    # --- single block / optional stop ------------------------------------

    def _on_single_block_toggled(self, on: bool):
        QSettings("IndustryCAM", "run").setValue("single_block", on)
        self._backend.set_single_block(on)
        state = self._backend.state
        if on and state.program_busy and state.interp_state != InterpState.PAUSED:
            self._backend.program_step()          # stop after the current block
            logger.info("Single block on mid-run: stopping after the current block")

    def _on_optional_stop_toggled(self, on: bool):
        QSettings("IndustryCAM", "run").setValue("optional_stop", on)
        self._backend.set_optional_stop(on)

    def _build_control_bar(self) -> QWidget:
        """Build the machine execution control bar at the bottom."""
        bar = QWidget()
        bar.setFixedHeight(56)
        bar.setStyleSheet(f"background-color: {COLORS['bg_panel']};")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(8, 4, 8, 4)
        bar_layout.setSpacing(6)

        btn_style = (
            f"QPushButton {{ background-color: {COLORS['bg_surface']};"
            f" color: {COLORS['text_primary']}; border: 1px solid {COLORS['border_normal']};"
            f" border-radius: 4px; padding: 4px 12px; min-height: 36px;"
            f" font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {COLORS['btn_primary_hover']}; }}"
            f"QPushButton:disabled {{ color: {COLORS['text_disabled']};"
            f" background-color: {COLORS['bg_panel']}; }}"
        )

        # Open file
        self._btn_open = QPushButton("Open")
        self._btn_open.setStyleSheet(btn_style)
        self._btn_open.setToolTip("Open a G-code file (.ngc, .nc, .gcode)")
        bar_layout.addWidget(self._btn_open)

        # Preview toolpath
        self._btn_preview = QPushButton("Preview")
        self._btn_preview.setStyleSheet(btn_style)
        self._btn_preview.setToolTip("Parse and display the toolpath preview")
        self._btn_preview.setEnabled(False)
        bar_layout.addWidget(self._btn_preview)

        # Separator
        sep1 = QFrame()
        sep1.setFrameShape(QFrame.VLine)
        sep1.setStyleSheet(f"color: {COLORS['border_normal']};")
        bar_layout.addWidget(sep1)

        # Start
        self._btn_start = QPushButton("Cycle Start")
        self._btn_start.setStyleSheet(
            f"QPushButton {{ background-color: {COLORS['status_ok']};"
            f" color: {COLORS['bg_base']}; border: none;"
            f" border-radius: 4px; padding: 4px 12px; min-height: 36px;"
            f" font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: #6FB8A8; }}"
            f"QPushButton:disabled {{ color: {COLORS['text_disabled']};"
            f" background-color: {COLORS['bg_panel']}; }}"
        )
        self._btn_start.setEnabled(False)
        bar_layout.addWidget(self._btn_start)

        # Pause / Resume
        self._btn_pause = QPushButton("Pause")
        self._btn_pause.setStyleSheet(btn_style)
        self._btn_pause.setEnabled(False)
        bar_layout.addWidget(self._btn_pause)

        # Stop
        self._btn_stop = QPushButton("Stop")
        self._btn_stop.setStyleSheet(
            f"QPushButton {{ background-color: {COLORS['btn_danger']};"
            f" color: {COLORS['text_primary']}; border: none;"
            f" border-radius: 4px; padding: 4px 12px; min-height: 36px;"
            f" font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: #A52535; }}"
            f"QPushButton:disabled {{ color: {COLORS['text_disabled']};"
            f" background-color: {COLORS['bg_panel']}; }}"
        )
        self._btn_stop.setEnabled(False)
        bar_layout.addWidget(self._btn_stop)

        # Separator
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.VLine)
        sep2.setStyleSheet(f"color: {COLORS['border_normal']};")
        bar_layout.addWidget(sep2)

        # Run from line
        self._lbl_from = QLabel("From line:")
        self._lbl_from.setStyleSheet(f"color: {COLORS['text_secondary']};")
        bar_layout.addWidget(self._lbl_from)

        # Fixed generous range: the value is an N block number (N10, N20 ...)
        # for numbered programs, so it routinely exceeds the file's line count.
        # Validity is checked at Run From, not by clamping while typing.
        self._line_spin = QSpinBox()
        self._line_spin.setMinimum(1)
        self._line_spin.setMaximum(999999)
        self._line_spin.setValue(1)
        self._line_spin.setFixedWidth(110)
        self._line_spin.setFixedHeight(36)
        bar_layout.addWidget(self._line_spin)

        self._btn_run_from = QPushButton("Run From")
        self._btn_run_from.setStyleSheet(btn_style)
        self._btn_run_from.setEnabled(False)
        self._btn_run_from.setToolTip("Start execution from the specified line")
        bar_layout.addWidget(self._btn_run_from)

        bar_layout.addStretch()

        # Status indicators
        self._status_state = QLabel("IDLE")
        self._status_state.setStyleSheet(
            f"color: {COLORS['status_info']}; font-weight: bold;"
            f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};"
        )
        bar_layout.addWidget(self._status_state)

        sep3 = QLabel("|")
        sep3.setStyleSheet(f"color: {COLORS['border_normal']};")
        bar_layout.addWidget(sep3)

        self._status_line = QLabel("Line: —")
        self._status_line.setStyleSheet(
            f"color: {COLORS['text_secondary']};"
            f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};"
        )
        self._status_line.setMinimumWidth(80)
        bar_layout.addWidget(self._status_line)

        # Cycle-time estimate (validation/cycle_time.py): total when loaded,
        # time left while running.
        self._status_time = QLabel("")
        self._status_time.setStyleSheet(
            f"color: {COLORS['text_secondary']};"
            f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};")
        self._status_time.setMinimumWidth(90)
        bar_layout.addWidget(self._status_time)

        sep4 = QLabel("|")
        sep4.setStyleSheet(f"color: {COLORS['border_normal']};")
        bar_layout.addWidget(sep4)

        self._status_file = QLabel("No file loaded")
        self._status_file.setStyleSheet(
            f"color: {COLORS['text_disabled']}; font-size: 9pt;"
        )
        self._status_file.setMaximumWidth(300)
        bar_layout.addWidget(self._status_file)

        # Last LinuxCNC error for this program (e.g. a soft-limit rejection at
        # cycle start) — cleared on the next start. Full text in tooltip.
        self._status_error = ElidedLabel("", min_width=120)
        self._status_error.setStyleSheet(
            f"color: {COLORS['text_primary']}; background-color: {COLORS['status_error']};"
            f" border-radius: 4px; padding: 2px 6px; font-size: 9pt;"
        )
        self._status_error.setVisible(False)
        bar_layout.addWidget(self._status_error, stretch=1)

        return bar

    # =================================================================
    # Signal Connections
    # =================================================================

    def _connect_signals(self):
        self._btn_open.clicked.connect(self._on_open)
        self._btn_preview.clicked.connect(self._on_preview)
        self._btn_start.clicked.connect(self._on_start)
        self._btn_pause.clicked.connect(self._on_pause_resume)
        self._btn_stop.clicked.connect(self._on_stop)
        self._btn_run_from.clicked.connect(self._on_run_from_line)

    # =================================================================
    # Public API
    # =================================================================

    def set_active(self, active: bool):
        """Start/stop polling based on tab visibility.

        Campaign C4: while a program runs, polling continues when the tab is
        hidden - completion detection, the resume-file -> source reopen and
        the live material all depend on it. It stops once the run ends.
        """
        self._active = active
        if active:
            self._poll_timer.start()
            self._graphic_timer.start()
            self._check_source_on_disk()
        elif not self._is_running:
            self._poll_timer.stop()
            self._graphic_timer.stop()

    def set_tool_card_resolver(self, resolver):
        """resolver(tool_number) -> ToolCardData or None (the Tools tab)."""
        self._tool_card_resolver = resolver
        self.refresh_tool_graphic()

    def refresh_tool_graphic(self):
        """Rebuild the tool graphic on the next poll (tool table edited / reloaded)."""
        self._tool_graphic_rev += 1

    # spindle turning: measured RPM above this (manual spindle, encoder)
    _CUT_RPM = 5.0

    def _on_graphic_tick(self):
        sample = self._backend.motion_sample()
        if sample is None:
            return
        x_dia, z, motion_type = sample
        self._sim_viewer.move_live_tool(x_dia / 2.0, z)
        if self._is_running:
            # material removal (tool-graphic plan T5): the spindle tool swept
            # between samples, only while the spindle turns on a feed / arc move
            state = self._backend.state
            cutting = (abs(state.spindle.speed) > self._CUT_RPM
                       and motion_type in (2, 3))         # MOTION_TYPE_FEED, _ARC
            self._sim_viewer.live_material_sample(x_dia / 2.0, z, cutting)
            self._live_flush = getattr(self, "_live_flush", 0) + 1
            if self._live_flush % 3 == 0:                 # redraw ~10x a second
                self._sim_viewer.flush_live_material()

    def _update_tool_graphic(self, state):
        from gui.components.tool_graphic_item import graphic_for
        t = state.tool_in_spindle
        key = (t, round(state.tool_offset_x, 9), round(state.tool_offset_z, 9),
               self._tool_graphic_rev)
        if key == self._tool_graphic_key:
            return
        self._tool_graphic_key = key
        card = self._tool_card_resolver(t) if (self._tool_card_resolver and t > 0) else None
        outline, note = graphic_for(card, t, (state.tool_offset_x, state.tool_offset_z))
        self._sim_viewer.set_live_tool_outline(outline, note)

    _TOOL_CHECK_RE = re.compile(
        r";\s*--- tool check: program generated for T(\d+) D([0-9.]+) Q(\d+)")

    def tool_table_problems(self) -> List[str]:
        """Compare the program's expected tools with LinuxCNC's loaded table.

        The writer records each tool it used ('; --- tool check: ...'). Comp
        and offsets use LinuxCNC's table at run time, so a missing tool or a
        changed nose diameter / orientation would change the cut. Returns
        human-readable problems (empty = OK or not checkable offline).
        """
        if not self._gcode_text or not hasattr(self._backend, "get_tool_entry"):
            return []
        # G21 with or without an N number, outside comments (campaign E7)
        metric = bool(re.search(r"^[^;(\n]*\bG21\b", self._gcode_text, re.M))
        problems, seen = [], set()
        for m in self._TOOL_CHECK_RE.finditer(self._gcode_text):
            t, dia, q = int(m.group(1)), float(m.group(2)), int(m.group(3))
            if (t, dia, q) in seen:
                continue
            seen.add((t, dia, q))
            if metric:
                dia /= 25.4
            entry = self._backend.get_tool_entry(t)
            if entry is None:
                problems.append(f"T{t} is not in LinuxCNC's tool table.")
                continue
            live_dia, live_q = entry
            if abs(live_dia - dia) > 0.00005 or live_q != q:
                problems.append(
                    f"T{t}: program expects D{dia:.4f} Q{q}, LinuxCNC has "
                    f"D{live_dia:.4f} Q{live_q}.")
        return problems

    def _warn_tool_problems(self, problems: List[str], at_start: bool) -> bool:
        """Show tool problems. At cycle start, ask to continue (default No)."""
        text = ("The tool table does not match what this program was generated "
                "for:\n\n  " + "\n  ".join(problems) +
                "\n\nFix the tool table (Tools tab) and regenerate the program. "
                "The program will also pause at the tool check if run as is.")
        logger.warning("Tool check: %s", "; ".join(problems))
        self.show_error("Tool table mismatch - " + " ".join(problems))
        if not at_start:
            QMessageBox.warning(self, "Tool table mismatch", text)
            return True
        answer = QMessageBox.question(
            self, "Tool table mismatch", text + "\n\nRun anyway?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def show_error(self, msg: str):
        """Show a LinuxCNC error in the Run tab status bar until the next start."""
        self._status_error.setText(f"! {msg}")
        self._status_error.setVisible(True)

    def clear_error(self):
        self._status_error.setText("")
        self._status_error.setVisible(False)

    def load_file(self, path: str):
        """Load a G-code file programmatically (e.g., from Edit tab)."""
        if not os.path.isfile(path):
            return
        self._load_gcode_file(path)

    # =================================================================
    # File Loading
    # =================================================================

    def _on_open(self):
        """Open file dialog to select a G-code program."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open G-code Program",
            "",
            "G-code Files (*.ngc *.nc *.gcode *.tap);;All Files (*)",
        )
        if path:
            self._load_gcode_file(path)

    def _load_gcode_file(self, path: str):
        """Load and display a G-code file."""
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                self._gcode_text = f.read()
        except OSError as e:
            QMessageBox.warning(self, "File Error", f"Cannot read file:\n{e}")
            return

        self._gcode_path = path
        self._source_sig = self._file_signature(path)
        filename = os.path.basename(path)

        line_count = self._gcode_text.count('\n') + 1
        self._uses_n_numbers = has_n_numbers(self._gcode_text)
        self._lbl_from.setText("From N:" if self._uses_n_numbers else "From line:")
        self._line_spin.setToolTip(
            "Block number to start from (the N number shown in the program)"
            if self._uses_n_numbers else "File line number to start from")

        # Tell the backend to open the file (for actual execution)
        self._resume_plan = None
        self._backend_file = path if self._backend.program_open(path) else ""

        # Update UI state
        self._btn_start.setEnabled(True)
        self._btn_preview.setEnabled(True)
        self._btn_run_from.setEnabled(True)
        self._status_file.setText(filename)
        self._update_estimate()
        self._status_file.setToolTip(path)
        self._status_file.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: 9pt;"
        )

        # Auto-preview on load
        self._on_preview()

        problems = self.tool_table_problems()
        if problems:
            self._warn_tool_problems(problems, at_start=False)

        self.program_loaded.emit(path)
        logger.info("Loaded G-code: %s (%d lines)", filename, line_count)

    # =================================================================
    # Preview — uses the same proven pattern as Edit tab
    # =================================================================

    def _on_preview(self):
        """Parse G-code and load into the SimViewerWidget (proven architecture)."""
        if not self._gcode_text.strip():
            return

        try:
            # Parse for the graph display (returns List[ToolMove])
            moves = parse_gcode(self._gcode_text)
            if not moves:
                QMessageBox.information(
                    self, "No Moves",
                    "No motion commands found in the G-code.",
                )
                return

            # Build graph data from moves
            graph_data = convert_from_moves(moves)

            # Parse for sim (with line_idx tracking for highlighting)
            sim_moves, sim_note = build_sim_moves(self._gcode_text)

            # Load everything into the SimViewerWidget
            self._sim_viewer.load(graph_data, self._gcode_text, sim_moves, sim_note)

            logger.info("Preview loaded: %d moves, %d sim moves",
                        len(moves), len(sim_moves))

        except Exception as e:
            QMessageBox.warning(
                self, "Preview Error",
                f"Could not parse G-code for preview:\n{e}",
            )

    # =================================================================
    # Program Control
    # =================================================================

    def cycle_start(self, source: str = "screen") -> str:
        """Cycle Start with state-dependent behaviour (green button + screen).

        paused            -> resume where it stopped (never line 1)
        program has work  -> ignored
        nothing queued    -> start the loaded program at line 1
        Returns what happened: "resumed", "ignored", "started", "no-program",
        "machine-off", "cancelled", "failed" or "reloaded" (file changed on disk:
        reloaded for the operator to check, not started).
        """
        self._backend.poll()          # decide on fresh state, not the 5 Hz cache
        state = self._backend.state
        if state.interp_state == InterpState.PAUSED or getattr(state, "paused", False):
            if self._btn_single.isChecked():
                self._backend.program_step()
                logger.info("Cycle start (%s): single block step", source)
                return "stepped"
            self._backend.program_resume()
            self._btn_pause.setText("Pause")
            logger.info("Cycle start (%s): resume", source)
            return "resumed"
        if state.program_busy:
            logger.info("Cycle start (%s): ignored, program running", source)
            return "ignored"
        if not state.machine_on:
            self.show_error("Machine is off - turn it on before cycle start")
            return "machine-off"
        if not self._gcode_path:
            self.show_error("No program loaded - open one in the Run tab")
            return "no-program"
        if self._check_source_on_disk("Cycle Start"):
            return "reloaded"
        return self._start_from_line(0, source)

    def _on_start(self):
        """On-screen Cycle Start — same behaviour as the green button."""
        self.cycle_start("screen")

    # -----------------------------------------------------------------
    # Program file changed on disk (campaign C3)
    # -----------------------------------------------------------------
    # Program/Edit saves replace the file. LinuxCNC keeps the copy it opened,
    # and this tab kept its own text: Cycle Start ran the OLD program while
    # preview, tool check and the Run-From resume program used the old text.
    @staticmethod
    def _file_signature(path: str):
        import hashlib
        try:
            with open(path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return None

    def _source_changed(self) -> bool:
        if not self._gcode_path:
            return False
        return self._file_signature(self._gcode_path) != getattr(self, "_source_sig", None)

    def _check_source_on_disk(self, before: str = "") -> bool:
        """Reload the program if its file changed since it was loaded.
        Returns True when it reloaded (or the file is gone) - the caller must
        NOT start: the operator should look at the new program first."""
        if self._is_running or not self._source_changed():
            return False
        name = os.path.basename(self._gcode_path)
        if not os.path.isfile(self._gcode_path):
            self.show_error(f"{name} no longer exists - nothing started")
            return True
        logger.warning("%s changed on disk - reloading before %s", self._gcode_path,
                       before or "showing it")
        self._load_gcode_file(self._gcode_path)
        msg = f"{name} changed on disk and was reloaded - check the preview"
        if before:
            msg += f", then press {before} again"
        self.show_error(msg)
        return True

    def _ensure_source_loaded(self) -> bool:
        """Make sure LinuxCNC has the source program open (not a resume file)."""
        self._resume_plan = None
        if self._backend_file == self._gcode_path:
            return True
        if self._backend.program_open(self._gcode_path):
            self._backend_file = self._gcode_path
            return True
        self.show_error("Could not reopen the program in LinuxCNC - is it still running?")
        return False

    def _start_from_line(self, line: int, source: str) -> str:
        self.clear_error()
        problems = self.tool_table_problems()
        if problems and not self._warn_tool_problems(problems, at_start=True):
            return "cancelled"
        if not self._ensure_source_loaded():
            return "failed"
        # Optional stop as the Run tab shows it, every start (never LinuxCNC's default).
        self._backend.set_optional_stop(self._btn_optional.isChecked())
        if self._btn_single.isChecked() and line == 0:
            success = self._backend.program_step()
        else:
            success = self._backend.program_run(start_line=line)
        if success:
            self._set_running_state()
            logger.info("Cycle start (%s): program started at line %d", source, line + 1)
            return "started"
        what = "single block" if (self._btn_single.isChecked() and line == 0) else "run"
        logger.warning("Cycle start (%s): LinuxCNC refused the %s command at line %d "
                       "(task_mode=%s interp_state=%s)", source, what, line + 1,
                       self._backend.state.task_mode, self._backend.state.interp_state)
        self.show_error(
            f"LinuxCNC did not start the program - it refused the {what} command. "
            "Check the LinuxCNC error line and /tmp/lcnc_gui.log.")
        return "failed"

    def _on_pause_resume(self):
        """Toggle pause/resume."""
        state = self._backend.state
        if state.interp_state == InterpState.PAUSED or state.paused:
            self._backend.program_resume()
            self._btn_pause.setText("Pause")
        else:
            self._backend.program_pause()
            self._btn_pause.setText("Resume")

    def _on_stop(self):
        """Stop program execution."""
        self._backend.program_stop()
        self._set_idle_state()

    def _resolve_start_index(self) -> Optional[int]:
        """0-based source line for the From box, or None (error shown)."""
        value = self._line_spin.value()
        if self._uses_n_numbers:
            idx = find_n_line(self._gcode_text, value)
            if idx is None:
                self.show_error(f"N{value} is not in this program")
                QMessageBox.warning(self, "Run From",
                                    describe_missing_n(self._gcode_text, value))
            return idx
        lines = self._gcode_text.count('\n') + 1
        if value > lines:
            self.show_error(f"Line {value} is past the end ({lines} lines)")
            QMessageBox.warning(
                self, "Run From",
                f"Line {value} is past the end of this program - it has "
                f"{lines} lines.")
            return None
        return value - 1

    def _on_run_from_line(self):
        """Start from a chosen block with the program's modal state restored.

        LinuxCNC's native start-line skips the earlier blocks' tool change,
        G43, spindle and feed, so a resume program (restore preamble + the
        source from the chosen block) is built, confirmed and run instead.
        """
        if not self._gcode_path:
            return
        self.clear_error()
        # Fresh state, and only from a stopped, powered machine (campaign C5:
        # this used the 5 Hz cache and relied on the button being disabled).
        self._backend.poll()
        state = self._backend.state
        if not state.machine_on:
            self.show_error("Machine is off - turn it on before Run From")
            return
        if state.program_busy or state.paused:
            self.show_error("A program is running or paused - stop it before Run From")
            return
        if self._check_source_on_disk("Run From"):
            return
        idx = self._resolve_start_index()
        if idx is None:
            return
        first_block = next((i for i, l in enumerate(self._gcode_text.splitlines())
                            if re.match(r"\s*N?\d*\s*[GMTSFXZ]", l, re.I)), 0)
        if idx <= first_block:
            self._start_from_line(0, "run-from")
            return

        try:
            plan = build_resume_program(self._gcode_text, idx,
                                        tool_in_spindle=state.tool_in_spindle)
        except RunFromError as exc:
            self.show_error(f"Cannot run from here: {exc}")
            QMessageBox.warning(self, "Cannot run from this line", str(exc))
            return

        if not self._confirm_resume(plan, state):
            return
        problems = self.tool_table_problems()
        if problems and not self._warn_tool_problems(problems, at_start=True):
            return

        path = self._write_resume_file(plan)
        if path is None:
            return
        if not self._backend.program_open(path):
            self.show_error(
                f"LinuxCNC did not load the resume program ({os.path.basename(path)}). "
                "Nothing has been started. See /tmp/lcnc_gui.log for which file it "
                "has open.")
            return
        self._backend_file = path
        self._resume_plan = plan
        self._backend.set_optional_stop(self._btn_optional.isChecked())
        started = (self._backend.program_step() if self._btn_single.isChecked()
                   else self._backend.program_run(start_line=0))
        if started:
            self._set_running_state()
            logger.info("Run from source line %d via %s", idx + 1, path)
        else:
            logger.warning(
                "Run from line %d: LinuxCNC refused to start %s "
                "(task_mode=%s interp_state=%s); reopening the source program",
                idx + 1, path, self._backend.state.task_mode,
                self._backend.state.interp_state)
            self.show_error(
                f"LinuxCNC did not start the resume program for line {idx + 1}. "
                "Nothing is running and the original program has been reloaded.")
            self._ensure_source_loaded()

    def _confirm_resume(self, plan: ResumePlan, state) -> bool:
        st = plan.state
        lines = self._gcode_text.splitlines()
        label = (re.match(r"\s*(N\d+)", lines[plan.start_index]) or [None, None])[1] \
            or f"line {plan.start_index + 1}"
        expected = (f"X{st.x:.4f} Z{st.z:.4f}" if st.x is not None and st.z is not None
                    else "unknown (earlier move used machine coordinates)")
        text = (
            f"Start at {label}:\n    {plan.first_line.strip()}\n\n"
            "Restored before it (lines above it are NOT run):\n    "
            + "\n    ".join(self._preamble_summary(plan.preamble))
            + f"\n\nProgram expects the tool at: {expected}\n"
            f"Tool is now at: X{state.x.position:.4f} Z{state.z.position:.4f}\n\n"
            "The first move goes in a STRAIGHT LINE from where the tool is now. "
            "Jog to a clear position near the expected point first.")
        if plan.notes:
            text += "\n\nNotes:\n    " + "\n    ".join(plan.notes)
        answer = QMessageBox.question(self, "Run From - confirm", text + "\n\nStart?",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    @staticmethod
    def _preamble_summary(preamble: List[str]) -> List[str]:
        """Preamble as short lines; the O-word tool check shown as one line."""
        out, in_check = [], False
        for line in preamble:
            code = line.split("(")[0].strip()
            if re.match(r"o\S+\s+if\b", code, re.I):
                in_check = True
                out.append("tool table check (pauses on mismatch)")
            elif re.match(r"o\S+\s+endif\b", code, re.I):
                in_check = False
            elif code and not in_check:
                out.append(code)
        return out

    def _write_resume_file(self, plan: ResumePlan) -> Optional[str]:
        folder = os.path.join(tempfile.gettempdir(), "industry-cam-run-from")
        stem = os.path.splitext(os.path.basename(self._gcode_path))[0]
        path = os.path.join(folder, f"{stem} - from line {plan.start_index + 1}.ngc")
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(plan.program_text)
        except OSError as exc:
            self.show_error(f"Cannot write resume program: {exc}")
            return None
        return path

    _START_GRACE = 30   # polls (100 ms each) to wait for the program to go busy

    def _set_running_state(self):
        """Update UI for running state."""
        self._is_running = True
        self._seen_busy = False
        self._polls_since_start = 0
        self._btn_start.setEnabled(False)
        self._btn_pause.setEnabled(True)
        self._btn_stop.setEnabled(True)
        self._btn_run_from.setEnabled(False)
        self._btn_open.setEnabled(False)
        self._btn_preview.setEnabled(False)
        self._btn_pause.setText("Pause")
        plan = getattr(self, "_resume_plan", None)
        self._sim_viewer.start_live_material(plan.start_index if plan is not None else 0)
        self._live_flush = 0

    def _set_idle_state(self):
        """Update UI for idle state."""
        self._sim_viewer.flush_live_material()
        if getattr(self, "_estimate", None) is not None:
            self._status_time.setText(f"Est. {self._estimate.text()}")
        self._is_running = False
        has_file = bool(self._gcode_path)
        self._btn_start.setEnabled(has_file)
        self._btn_pause.setEnabled(False)
        self._btn_stop.setEnabled(False)
        self._btn_run_from.setEnabled(has_file)
        self._btn_open.setEnabled(True)
        self._btn_preview.setEnabled(has_file)
        self._btn_pause.setText("Pause")
        self._sim_viewer._graph.highlight_next_segment(-1)
        if self._resume_plan is not None:
            # Put the source program back so Start/preview use it, not the
            # resume file. If LinuxCNC is still stopping this fails quietly and
            # the next start reopens it (_ensure_source_loaded).
            self._resume_plan = None
            if self._backend.program_open(self._gcode_path):
                self._backend_file = self._gcode_path

    # =================================================================
    # Polling — Live Updates During Execution
    # =================================================================

    def _update_estimate(self):
        """Estimate the loaded program's cycle time (shown until it runs)."""
        self._estimate = None
        self._status_time.setText("")
        self._status_time.setToolTip("")
        if not self._gcode_text:
            return
        # The INI / tool table LinuxCNC runs (audit 1.4); never the repo's while online.
        from hal.machine_config import active_machine_config
        cfg = active_machine_config()
        if not cfg.usable:
            self._status_time.setText("Est. unavailable")
            self._status_time.setToolTip(cfg.note())
            return
        try:
            from validation.cycle_time import details, estimate
            self._estimate = estimate(self._gcode_text, cfg.ini_path, cfg.tool_table_path)
        except Exception:
            logger.exception("cycle-time estimate failed")
            return
        self._status_time.setText(f"Est. {self._estimate.text()}")
        self._status_time.setToolTip(details(self._estimate) + "\n" + cfg.note())

    def _show_time_left(self, source_line_1based: int):
        est = getattr(self, "_estimate", None)
        if est is None or source_line_1based <= 0:
            return
        from validation.cycle_time import fmt_duration
        left = est.remaining_after_line.get(source_line_1based - 1)
        if left is not None:
            self._status_time.setText(f"~{fmt_duration(left)} left")

    def _poll(self):
        """Timer callback — update line highlighting and status from machine state."""
        state = self._backend.state
        self._sync_overrides(state)

        # Update interpreter state display. The interpreter goes IDLE once it
        # has read the whole file while motion is still executing, so show
        # RUNNING whenever the program still has work (program_busy).
        interp_name = state.interp_state.value.upper()
        if state.program_busy and state.interp_state == InterpState.IDLE:
            interp_name = "RUNNING"
        if not state.program_busy and state.interp_state == InterpState.IDLE:
            color = COLORS['text_disabled']
        elif state.interp_state == InterpState.PAUSED:
            color = COLORS['status_warning']
        else:
            color = COLORS['status_ok']
        self._status_state.setText(interp_name)
        self._status_state.setStyleSheet(
            f"color: {color}; font-weight: bold;"
            f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};"
        )

        # Update current line display and highlighting
        motion_line = state.motion_line
        if self._resume_plan is not None and motion_line > 0:
            # LinuxCNC reports lines of the resume file; show source lines.
            motion_line = self._resume_plan.source_line(motion_line)
        if motion_line != self._last_motion_line:
            self._last_motion_line = motion_line
            if motion_line > 0:
                # motion_line is 1-based from LinuxCNC, sim_line_changed expects 0-based
                self._sim_viewer.sim_line_changed.emit(motion_line - 1)
                self._status_line.setText(f"Line: {motion_line}")
                self._show_time_left(motion_line)
            else:
                self._sim_viewer.sim_line_changed.emit(-1)
                self._status_line.setText("Line: —")

        # Detect program completion (was running, now nothing left to do)
        if self._is_running:
            self._polls_since_start += 1
            if state.program_busy:
                self._seen_busy = True
            elif self._seen_busy or self._polls_since_start > self._START_GRACE:
                self._set_idle_state()
                if not self._active:                 # kept polling only for the run (C4)
                    self._poll_timer.stop()
                    self._graphic_timer.stop()

        # Update button state for pause
        if state.interp_state == InterpState.PAUSED:
            self._btn_pause.setText("Resume")
        elif state.interp_state == InterpState.READING:
            self._btn_pause.setText("Pause")

        # Live tool position (work coords, X diameter -> radius) — always shown so
        # the graph reflects where the machine is; toolpath reveal while a
        # program has work (interp may be IDLE mid-cut, see program_busy).
        x_r = state.x.position / 2.0
        z = state.z.position
        self._update_tool_graphic(state)
        if state.program_busy:
            self._sim_viewer.update_live_position(motion_line, x_r, z)
        elif not self._sim_viewer.is_playing():
            self._sim_viewer.show_machine_position(x_r, z)
