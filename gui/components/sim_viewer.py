"""Simulation viewer widget — extracted from proven _visual_test_arc.py.

Provides: SimViewer (QWidget), GCodePanel, SimMove, parse_gcode_for_sim.

This is the EXACT architecture that worked during debug testing:
  G-code text → parse_gcode_for_sim (stamps line_idx) → interpolated path → timer playback
  Playback emits line_idx → GCodePanel highlights that line.
  Smooth motion via pre-computed dense interpolated path (80 pts/inch feed, 20 pts/inch rapid).
  Arcs interpolated along actual arc geometry.

Usage:
    viewer = SimViewerWidget()
    viewer.load(graph_data, gcode_text, sim_moves)
"""

import math
from dataclasses import dataclass
from typing import List, Optional

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QComboBox, QSlider, QSplitter, QPlainTextEdit,
    QTextEdit,
)
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QTextCursor, QColor, QTextCharFormat

from gui.components.graph_widget import MachiningGraphWidget
from gui.colors import COLORS, FONTS
from gui.components.elided_label import ElidedLabel
from outputs.graph_adapter import GraphData
from models.moves import MoveType


# ---------------------------------------------------------------------------
# SimMove — each parsed motion with its source line index
# ---------------------------------------------------------------------------

@dataclass
class SimMove:
    """A single simulation move with source line tracking."""
    move_type: str       # "rapid", "feed", "arc_cw", "arc_ccw"
    start_x: float       # diameter
    start_z: float
    end_x: float         # diameter
    end_z: float
    line_idx: int        # 0-based G-code source line number
    feed_rate: float = 0.0
    center_i: float = 0.0
    center_k: float = 0.0
    # From LinuxCNC's interpreter (build_sim_moves): the controlled-point path
    # (r, z) evenly spaced, and (outline, note) of the tool this move runs with.
    points: Optional[list] = None
    graphic: Optional[tuple] = None
    path: Optional[tuple] = None          # the interpreter's own points (material sweep)


# ---------------------------------------------------------------------------
# The sim from LinuxCNC's interpreter (tool-graphic plan 2026-11-13, T4)
# ---------------------------------------------------------------------------

_PER_INCH = {"rapid": 20, "feed": 80, "arc": 80, "thread": 80}


def build_sim_moves(gcode_text: str, tool_table: Optional[str] = None, config=None):
    """(sim moves, note) for gcode_text as LinuxCNC will run it
    (validation/sim_path): cutter comp applied, G76 / G33 passes as LinuxCNC
    makes them, each move drawn with the tool it runs with (outline from the
    same tool table the interpreter read). note says what the sim can't show:
    the interpreter stopping early (path up to there), or - with no rs274
    installed (not the lathe) - that the path is the plain G-code, uncompensated.

    INI and tool table: config (hal/machine_config.MachineConfig; default the
    active one) - LinuxCNC's own files online, the repo's offline. Online with
    an unreadable config the simulation is unavailable (plain G-code path,
    said in the note), never the repo files. tool_table overrides the table.
    """
    from validation.sim_path import interpreter_available, sim_path
    if config is None:
        from hal.machine_config import active_machine_config
        config = active_machine_config()
    if not config.usable:
        return (parse_gcode_for_sim(gcode_text),
                f"Simulation unavailable - {config.note()}. Path is the plain G-code, "
                f"without cutter comp")
    if not interpreter_available():
        return (parse_gcode_for_sim(gcode_text),
                "Approximate: LinuxCNC's interpreter is not installed - path without cutter comp")
    tool_table = tool_table or config.tool_table_path
    path = sim_path(gcode_text, config.ini_path, tool_table)
    graphics = _sim_graphics(path.segments, tool_table)
    moves = []
    for seg in path.segments:
        (r0, z0), (r1, z1) = seg.pts[0], seg.pts[-1]
        moves.append(SimMove(
            move_type=seg.kind, start_x=2 * r0, start_z=z0, end_x=2 * r1, end_z=z1,
            line_idx=seg.line_idx, points=seg.resampled(_PER_INCH[seg.kind]),
            graphic=graphics[(seg.tool, seg.tool_offset)], path=seg.pts))
    note = f"LinuxCNC's interpreter stops here: {path.problem}" if path.problem else ""
    return moves, note


def _sim_graphics(segments, tool_table: str) -> dict:
    """(tool, offset) -> (outline or None, note), one outline per tool."""
    from gui.components.tool_graphic_item import graphic_for
    from tools.tool_table_io import load_tool_table
    try:
        cards = {c.tool_number: c for c in load_tool_table(tool_table)}
        table_note = ""
    except (OSError, ValueError, KeyError) as exc:
        cards, table_note = {}, f"tool table unreadable: {exc}"
    out = {}
    for seg in segments:
        key = (seg.tool, seg.tool_offset)
        if key in out:
            continue
        card = cards.get(seg.tool)
        if table_note and seg.tool > 0:
            out[key] = (None, table_note)
            continue
        # no G43 after the change: the controlled point is the spindle's
        # reference, which is the tool's tip only for a zero offset
        offset = seg.tool_offset if seg.tool_offset is not None else (0.0, 0.0)
        out[key] = graphic_for(card, seg.tool, offset, tol=6e-5)
    return out


# ---------------------------------------------------------------------------
# Parser — stamps each move with line_idx
# ---------------------------------------------------------------------------

def parse_gcode_for_sim(gcode_text: str) -> List[SimMove]:
    """Parse G-code into SimMoves, each stamped with its source line index.

    Recognizes G0/G1/G2/G3 motion and expands G76 threading cycles into
    their constituent rapid/feed passes for visualization.
    """
    moves: List[SimMove] = []
    x = 0.0
    z = 0.0
    feed = 0.0
    modal_motion = "G00"

    lines = gcode_text.splitlines()
    for line_idx, raw_line in enumerate(lines):
        line = raw_line
        paren = line.find("(")
        if paren >= 0:
            line = line[:paren]
        semi = line.find(";")
        if semi >= 0:
            line = line[:semi]
        line = line.strip().upper()
        if not line:
            continue

        tokens = line.split()

        # --- G76 threading cycle expansion ---
        if any(t == "G76" for t in tokens):
            expanded = _expand_g76_for_sim(tokens, x, z, line_idx)
            if expanded:
                moves.extend(expanded)
                x = expanded[-1].end_x
                z = expanded[-1].end_z
            continue

        new_motion = None
        for token in tokens:
            if token in ("G00", "G0"):
                new_motion = "G00"
            elif token in ("G01", "G1"):
                new_motion = "G01"
            elif token in ("G02", "G2"):
                new_motion = "G02"
            elif token in ("G03", "G3"):
                new_motion = "G03"
        if new_motion:
            modal_motion = new_motion

        new_x, new_z, new_f, new_i, new_k = None, None, None, None, None
        for token in tokens:
            if token[0] == "N":
                continue
            if token[0] == "X" and len(token) > 1:
                try: new_x = float(token[1:])
                except ValueError: pass
            elif token[0] == "Z" and len(token) > 1:
                try: new_z = float(token[1:])
                except ValueError: pass
            elif token[0] == "F" and len(token) > 1:
                try: new_f = float(token[1:])
                except ValueError: pass
            elif token[0] == "I" and len(token) > 1:
                try: new_i = float(token[1:])
                except ValueError: pass
            elif token[0] == "K" and len(token) > 1:
                try: new_k = float(token[1:])
                except ValueError: pass

        if new_f is not None:
            feed = new_f
        if new_x is None and new_z is None:
            continue

        end_x = new_x if new_x is not None else x
        end_z = new_z if new_z is not None else z
        if abs(end_x - x) < 0.00001 and abs(end_z - z) < 0.00001:
            continue

        if modal_motion == "G00": move_type = "rapid"
        elif modal_motion == "G01": move_type = "feed"
        # LinuxCNC G02/G03 -> internal arc type (outputs/gcode_dialect.py):
        # G02 is the internal ARC_CCW, G03 the internal ARC_CW.
        elif modal_motion == "G02": move_type = "arc_ccw"
        elif modal_motion == "G03": move_type = "arc_cw"
        else: move_type = "feed"

        moves.append(SimMove(
            move_type=move_type, start_x=x, start_z=z,
            end_x=end_x, end_z=end_z, line_idx=line_idx,
            feed_rate=feed,
            # I is a radius offset in LinuxCNC; SimMove.center_i is diameter.
            center_i=new_i * 2.0 if new_i is not None else 0.0,
            center_k=new_k if new_k is not None else 0.0,
        ))
        x = end_x
        z = end_z

    return moves


def _expand_g76_for_sim(tokens: list, current_x: float, current_z: float,
                        line_idx: int) -> List[SimMove]:
    """Expand a G76 threading cycle into SimMoves for visualization.

    G76 parameters (LinuxCNC):
        P = pitch (lead for multi-start)
        Z = thread end Z
        I = taper amount
        J = first pass depth (radius)
        K = full thread depth (radius)
        H = spring passes
        L = chamfer (threads)
        Q = compound angle (degrees)

    The tool is at (current_x, current_z) when G76 is called.
    current_x is the retract position; the cycle cuts inward from there.
    """
    # Parse G76 word values
    params = {}
    for token in tokens:
        if token == "G76":
            continue
        if len(token) > 1 and token[0].isalpha():
            try:
                params[token[0]] = float(token[1:])
            except ValueError:
                pass

    pitch = params.get('P', 0.05)
    z_end = params.get('Z', current_z - 1.0)
    first_cut_r = params.get('J', 0.005)
    full_depth_r = params.get('K', 0.020)
    spring_passes = int(params.get('H', 1))
    chamfer_threads = params.get('L', 1.0)

    safe_x = current_x
    z_start = current_z

    # Compute number of passes from first_cut and full_depth
    if first_cut_r > 0.0001:
        num_passes = max(2, int(round((full_depth_r / first_cut_r) ** 2)))
    else:
        num_passes = 6

    # Constant-area (sqrt) pass depths
    pass_depths_r = []
    for n in range(1, num_passes + 1):
        pass_depths_r.append(full_depth_r * math.sqrt(n / num_passes))

    result: List[SimMove] = []
    chamfer_z_dist = chamfer_threads * pitch

    for depth_r in pass_depths_r:
        depth_dia = depth_r * 2.0
        pass_x = safe_x - depth_dia  # External: cut inward

        # Rapid to pass depth at Z start
        result.append(SimMove(
            move_type="rapid", start_x=safe_x, start_z=z_start,
            end_x=pass_x, end_z=z_start, line_idx=line_idx,
        ))
        # Feed along thread body
        thread_body_z = z_end + chamfer_z_dist
        result.append(SimMove(
            move_type="feed", start_x=pass_x, start_z=z_start,
            end_x=pass_x, end_z=thread_body_z, line_idx=line_idx,
            feed_rate=pitch,
        ))
        # Chamfer lead-out
        if chamfer_z_dist > 0.0001:
            result.append(SimMove(
                move_type="feed", start_x=pass_x, start_z=thread_body_z,
                end_x=safe_x, end_z=z_end, line_idx=line_idx,
                feed_rate=pitch,
            ))
        # Rapid retract to Z start
        retract_z = z_end if chamfer_z_dist > 0.0001 else thread_body_z
        result.append(SimMove(
            move_type="rapid", start_x=safe_x, start_z=retract_z,
            end_x=safe_x, end_z=z_start, line_idx=line_idx,
        ))

    # Spring passes at full depth
    full_depth_dia = full_depth_r * 2.0
    spring_x = safe_x - full_depth_dia

    for _ in range(spring_passes):
        result.append(SimMove(
            move_type="rapid", start_x=safe_x, start_z=z_start,
            end_x=spring_x, end_z=z_start, line_idx=line_idx,
        ))
        thread_body_z = z_end + chamfer_z_dist
        result.append(SimMove(
            move_type="feed", start_x=spring_x, start_z=z_start,
            end_x=spring_x, end_z=thread_body_z, line_idx=line_idx,
            feed_rate=pitch,
        ))
        if chamfer_z_dist > 0.0001:
            result.append(SimMove(
                move_type="feed", start_x=spring_x, start_z=thread_body_z,
                end_x=safe_x, end_z=z_end, line_idx=line_idx,
                feed_rate=pitch,
            ))
        retract_z = z_end if chamfer_z_dist > 0.0001 else thread_body_z
        result.append(SimMove(
            move_type="rapid", start_x=safe_x, start_z=retract_z,
            end_x=safe_x, end_z=z_start, line_idx=line_idx,
        ))

    return result


# ---------------------------------------------------------------------------
# G-code Panel with line highlighting
# ---------------------------------------------------------------------------

# Running material workers, kept alive here rather than parented to a viewer:
# a QThread destroyed while running aborts the whole process ("QThread:
# Destroyed while thread is still running"), which happened when a viewer was
# deleted mid-computation (2026-12-08). The worker finishes on its own and
# drops out of this set; its result goes nowhere if the viewer is gone.
_LIVE_WORKERS: set = set()


def wait_for_material_workers(timeout_ms: int = 60000) -> None:
    """Block until every running material worker has finished (app exit, tests)."""
    for w in list(_LIVE_WORKERS):
        try:
            w.wait(timeout_ms)
        except RuntimeError:                 # already deleted
            pass


import atexit as _atexit
_atexit.register(wait_for_material_workers)


class _MaterialWorker(QThread):
    """run_material (geometry/material_sweep) off the GUI thread: it takes a
    few seconds on a long program. Shapely releases the GIL in its array
    operations, so the GUI keeps running."""
    done = pyqtSignal(int, object)

    def __init__(self, gen: int, stock, items, parent=None):
        super().__init__(parent)
        self._gen, self._stock, self._items = gen, stock, items

    def run(self):
        from validation.material_sweep import run_material
        try:
            result = run_material(self._stock, self._items)
        except Exception as exc:                      # shown to the operator, not swallowed
            result = exc
        self.done.emit(self._gen, result)


def _rings(geom):
    from validation.cut_regions import geom_rings
    return geom_rings(geom)


def material_summary(run, moves) -> str:
    """One line for the info label: what the material sweep found."""
    from validation.material_sweep import FEEDS
    hits = run.warnings
    parts = []
    for k, what, _area in hits[:3]:
        word = "insert body rubs" if what == "rub" else "rapid into stock"
        parts.append(f"{word} at line {moves[k].line_idx + 1}")
    more = f" (+{len(hits) - 3} more)" if len(hits) > 3 else ""
    blind = sorted({mv.graphic[1] for mv, c in zip(moves, run.cuts)
                    if c is None and mv.move_type in FEEDS and mv.graphic and mv.graphic[1]})
    text = ("Material: " + "; ".join(parts) + more) if parts else "Material: no rubs or rapids into stock"
    if blind:
        text += " - not tracked for " + ", ".join(blind)
    return text


class GCodePanel(QPlainTextEdit):
    """Read-only G-code display with line highlighting."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        font = QFont(FONTS["mono_family"], 10)
        font.setStyleHint(QFont.Monospace)
        self.setFont(font)
        self.setStyleSheet(
            f"QPlainTextEdit {{"
            f"  background-color: {COLORS['bg_panel']};"
            f"  color: {COLORS['text_primary']};"
            f"  border: none;"
            f"}}"
        )
        self._current_line = -1

    def highlight_line(self, line_idx: int):
        """Highlight a specific line (0-based) and scroll to keep it centered."""
        if line_idx == self._current_line:
            return
        self._current_line = line_idx

        if line_idx < 0:
            self.setExtraSelections([])
            return

        doc = self.document()
        if line_idx >= doc.blockCount():
            return

        block = doc.findBlockByNumber(line_idx)
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)

        selection = QTextEdit.ExtraSelection()
        highlight_color = QColor("#4a90d9")
        highlight_color.setAlpha(100)
        fmt = QTextCharFormat()
        fmt.setBackground(highlight_color)
        fmt.setForeground(QColor("#FFFFFF"))
        fmt.setProperty(QTextCharFormat.FullWidthSelection, True)
        selection.format = fmt
        selection.cursor = cursor

        self.setExtraSelections([selection])

        # Scroll to keep highlighted line in the CENTER of the viewport
        scroll_cursor = QTextCursor(block)
        self.setTextCursor(scroll_cursor)
        self.centerCursor()


# ---------------------------------------------------------------------------
# SimViewerWidget — the proven viewer as an embeddable QWidget
# ---------------------------------------------------------------------------

class SimViewerWidget(QWidget):
    """Graph + G-code panel with timer-driven smooth playback.

    Drop-in widget version of the proven _visual_test_arc.py SimViewer.
    Embed in any tab layout. Call load() to populate with data.

    Args:
        show_gcode_panel: If True (default), shows the G-code text panel on the right.
            Set to False when the parent already has its own editor (e.g., Edit tab).
    """

    sim_line_changed = pyqtSignal(int)
    editor_toggle_requested = pyqtSignal()
    playing_changed = pyqtSignal(bool)   # True when playback starts, False when it stops

    # Path steps advanced per 16 ms frame for each speed label. Halved
    # 2026-11-10 (owner): "1x" now runs at the former 0.5x rate, etc.
    SPEED_STEPS = {"0.25x": 0.5, "0.5x": 1.0, "1x": 2.0, "2x": 4.0, "5x": 8.0, "10x": 16.0}

    def __init__(self, parent=None, show_gcode_panel: bool = True):
        super().__init__(parent)
        self._show_gcode_panel = show_gcode_panel
        self._sim_moves: List[SimMove] = []
        self._sim_note = ""
        # material removal (T5): sim result, worker generation, live cut
        self._material = None
        self._material_note = ""
        self._material_gen = 0
        self._material_worker = None
        self._material_visible = True
        self._move_start: List[int] = []
        self._body_cache: dict = {}
        self._shown_material_key = None
        self._live_material = None            # polygon while a real program cuts
        self._live_pending: list = []
        self._live_prev = None
        self._sim_step = 0
        self._sim_timer = QTimer(self)
        self._sim_timer.timeout.connect(self._sim_advance)
        self._sim_speed = 16  # ms per frame (~60fps)
        self._steps_per_tick = self.SPEED_STEPS["1x"]  # may be fractional
        self._step_accum = 0.0                          # carries fractional steps

        self._path: List[tuple] = []
        self._path_len = 0

        self._material_enabled: bool = False  # DISABLED — material sim not accurate yet

        # SimMove-to-tool_moves index mapping (built in load())
        self._sim_to_toolmoves: dict = {}
        # G-code line_idx (0-based) → sim_move index (built in load())
        self._line_to_sim_idx: dict = {}

        self._setup_ui()

    def load(self, graph_data: GraphData, gcode_text: str, sim_moves: List[SimMove],
             note: str = ""):
        """Load data into the viewer. Call after pipeline or file open.
        note: shown under the graph (build_sim_moves)."""
        self._sim_moves = sim_moves
        self._sim_note = note
        self._sim_step = 0

        # Pre-compute interpolated path
        self._path = self._build_interpolated_path(sim_moves)
        self._path_len = len(self._path)

        # Build SimMove-to-tool_moves index mapping
        if any(mv.points is not None for mv in sim_moves):
            self._sim_to_toolmoves = self._map_by_line(sim_moves, gcode_text, graph_data)
        else:
            self._sim_to_toolmoves = self._build_sim_to_toolmoves_mapping(
                sim_moves, graph_data
            )

        # Build G-code line_idx → sim_move index for live execution tracking
        self._line_to_sim_idx = {sm.line_idx: i for i, sm in enumerate(sim_moves)}
        # Sorted list of motion line indices for nearest-preceding lookup
        self._sorted_motion_lines = sorted(self._line_to_sim_idx.keys())

        # Load graph
        self._graph.set_graph_data(graph_data)

        # Load G-code panel (if present) and auto-expand it
        if self._gcode_panel:
            self._gcode_panel.setPlainText(gcode_text)
            # Show the G-code panel if it was hidden
            if self._gcode_collapsed and self._splitter:
                self._splitter.setSizes([700, 350])
                self._btn_toggle_code.setText("Hide Code")
                self._gcode_collapsed = False

        # Update slider
        self._slider.setMaximum(self._path_len - 1 if self._path_len > 0 else 0)
        self._frame_label.setText(f"0 / {self._path_len}")
        self._info_label.setText(self._idle_text())

        self._start_material(gcode_text)

        # Show all toolpath by default after generating
        self._sim_show_all()

    def is_playing(self) -> bool:
        """True while the offline preview animation is running."""
        timer = getattr(self, "_timer", None) or getattr(self, "_sim_timer", None)
        return bool(timer is not None and timer.isActive())

    def show_machine_position(self, x_r: float, z: float):
        """Show the machine's current position (work coords, X radius) without
        touching toolpath reveal — used when no program is running."""
        self._graph.set_tool_position(x_r, z, live=True)

    def set_live_tool_outline(self, outline, note: str = ""):
        """The spindle tool for live positions (see GraphWidget)."""
        self._graph.set_live_tool_outline(outline, note)

    def move_live_tool(self, x_r: float, z: float):
        """Fast graphics refresh: move only the live tool (no reveal)."""
        if not self.is_playing():
            self._graph.set_tool_position(x_r, z, live=True)

    def update_live_position(self, motion_line_1based: int, x_r: float, z: float):
        """Update tool dot and toolpath reveal for live machine execution.

        Called from the Run tab poll loop. Maps the LinuxCNC motion_line
        (1-based G-code line number) to a toolpath segment index, reveals
        all segments up to that point, and previews the next segment.

        Uses nearest-preceding lookup when the exact motion_line doesn't
        correspond to a parsed SimMove (e.g., LinuxCNC reports a non-motion
        line, or the line number is between two motion lines).
        """
        import bisect

        self._graph.set_tool_position(x_r, z, live=True)

        if motion_line_1based <= 0 or not self._line_to_sim_idx:
            return

        line_0 = motion_line_1based - 1
        sim_idx = self._line_to_sim_idx.get(line_0)

        # If no exact match, find the nearest preceding motion line via bisect
        if sim_idx is None and self._sorted_motion_lines:
            pos = bisect.bisect_right(self._sorted_motion_lines, line_0) - 1
            if pos >= 0:
                nearest_line = self._sorted_motion_lines[pos]
                sim_idx = self._line_to_sim_idx.get(nearest_line)

        if sim_idx is None:
            return

        toolmoves_idx = self._sim_to_toolmoves.get(sim_idx)
        if toolmoves_idx is None:
            # Find the highest mapped index at or below sim_idx
            mapped = [tm for sm, tm in self._sim_to_toolmoves.items() if sm <= sim_idx]
            if mapped:
                toolmoves_idx = max(mapped)
            else:
                return

        self._graph.reveal_toolpath_up_to(toolmoves_idx)
        self._graph.highlight_next_segment(toolmoves_idx + 1)

    def _map_by_line(self, sim_moves: List[SimMove], gcode_text: str,
                     graph_data: GraphData) -> dict:
        """Interpreter moves -> drawn toolpath segments, by source line.

        The drawn toolpath is the PROGRAMMED path (outputs/gcode_parser), so it
        is matched to the program's own lines by endpoint (as before), and each
        interpreter move - compensated, or one of many G76 passes - takes the
        segment of the line it came from."""
        plain = parse_gcode_for_sim(gcode_text)
        line_tm: dict = {}
        for si, tm in self._build_sim_to_toolmoves_mapping(plain, graph_data).items():
            ln = plain[si].line_idx
            line_tm[ln] = max(tm, line_tm.get(ln, tm))
        return {i: line_tm[mv.line_idx] for i, mv in enumerate(sim_moves) if mv.line_idx in line_tm}

    def _build_sim_to_toolmoves_mapping(
        self, sim_moves: List[SimMove], graph_data: GraphData
    ) -> dict:
        """Build a mapping from SimMove indices to tool_moves indices.

        Correlates endpoint coordinates (X, Z) between SimMove path entries
        and PlanResult.tool_moves entries (via graph_data.playback_frames).

        Handles cases where SimMove count differs from tool_moves count due to
        G-code comments, tool changes, and M-codes producing SimMoves without
        corresponding tool_moves (or vice versa).

        Returns:
            dict[int, int]: Mapping from SimMove index to tool_moves index.
                Only contains entries for SimMoves that have a matching tool_move.
        """
        mapping: dict = {}

        if not sim_moves or not graph_data or not graph_data.playback_frames:
            return mapping

        # playback_frames[i] corresponds to tool_moves[i]
        # Each has .x (radius) and .z
        frames = graph_data.playback_frames

        # Coordinate tolerance for matching endpoints (in inches)
        COORD_TOL = 0.001

        # Use a greedy forward-matching approach:
        # Walk through SimMoves and tool_moves in order, matching by endpoint.
        # This preserves ordering and handles extra SimMoves (comments/M-codes
        # that produce motion) or missing ones gracefully.
        tm_idx = 0  # Current position in tool_moves (playback_frames)
        n_frames = len(frames)

        for sim_idx, sm in enumerate(sim_moves):
            if tm_idx >= n_frames:
                break

            # SimMove endpoint in radius coordinates
            sm_x_r = sm.end_x / 2.0
            sm_z = sm.end_z

            # Check if current tool_move matches this SimMove's endpoint
            frame = frames[tm_idx]
            dx = abs(sm_x_r - frame.x)
            dz = abs(sm_z - frame.z)

            if dx < COORD_TOL and dz < COORD_TOL:
                mapping[sim_idx] = tm_idx
                tm_idx += 1
            else:
                # Look ahead in tool_moves for a match (handles cases where
                # tool_moves has entries that don't correspond to any SimMove)
                found = False
                for lookahead in range(1, min(5, n_frames - tm_idx)):
                    f = frames[tm_idx + lookahead]
                    if (abs(sm_x_r - f.x) < COORD_TOL and
                            abs(sm_z - f.z) < COORD_TOL):
                        # Skip unmatched tool_moves and map to this one
                        tm_idx = tm_idx + lookahead
                        mapping[sim_idx] = tm_idx
                        tm_idx += 1
                        found = True
                        break
                # If no match found, this SimMove has no corresponding tool_move
                # (e.g., it's from a G-code line that the planner didn't produce)

        return mapping

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        if self._show_gcode_panel:
            # Splitter: graph (left) + gcode panel (right, collapsible)
            self._splitter = QSplitter(Qt.Horizontal)
            layout.addWidget(self._splitter, stretch=1)

            self._graph = MachiningGraphWidget()
            self._splitter.addWidget(self._graph)

            self._gcode_panel = GCodePanel()
            self._splitter.addWidget(self._gcode_panel)

            self._splitter.setCollapsible(0, False)
            self._splitter.setCollapsible(1, True)
            self._splitter.setSizes([700, 350])
            self._gcode_collapsed = False
        else:
            # No G-code panel — just the graph
            self._graph = MachiningGraphWidget()
            layout.addWidget(self._graph, stretch=1)
            self._gcode_panel = None
            self._splitter = None
            self._gcode_collapsed = True  # effectively always collapsed

        # Connect line signal (only if panel exists)
        if self._gcode_panel:
            self.sim_line_changed.connect(self._gcode_panel.highlight_line)

        # Section legend (shown once sections are drawn), then the controls bar
        self._legend = self._build_section_legend()
        layout.addWidget(self._legend)
        bar = self._build_controls()
        layout.addWidget(bar)

    _SECTION_KEYS = ("finished", "finish", "cleanup", "rough", "face", "uncut")

    def _build_section_legend(self) -> QWidget:
        """One checkbox per shaded section, colour swatch in front, remembered
        between sessions. Program errors (red hatch) always show."""
        from PyQt5.QtWidgets import QCheckBox, QLabel
        from PyQt5.QtGui import QPixmap, QColor, QIcon
        from PyQt5.QtCore import QSettings
        from gui.components.graph_widget import MachiningGraphWidget as _G
        w = QWidget()
        w.setStyleSheet(f"background-color: {COLORS['bg_panel']};")
        row = QHBoxLayout(w)
        row.setContentsMargins(8, 2, 8, 2)
        row.setSpacing(14)
        lab = QLabel("Shading:")
        lab.setStyleSheet(f"color: {COLORS['text_secondary']};")
        row.addWidget(lab)
        self._section_boxes = {}
        settings = QSettings("IndustryCAM", "graph")
        for key in self._SECTION_KEYS:
            label, ckey, _ = _G.SECTION_STYLES[key]
            pm = QPixmap(14, 14)
            import pyqtgraph as pg
            c = pg.mkColor(COLORS[ckey])                # #RRGGBBAA, as the graph reads it
            c.setAlpha(255)
            pm.fill(c)
            box = QCheckBox(label)
            box.setIcon(QIcon(pm))
            box.setStyleSheet(f"color: {COLORS['text_primary']};")
            on = settings.value(f"section_{key}", True, type=bool)
            box.setChecked(on)
            box.toggled.connect(lambda v, k=key: self._on_section_toggled(k, v))
            row.addWidget(box)
            self._section_boxes[key] = box
        row.addStretch(1)
        w.setVisible(False)
        return w

    def _on_section_toggled(self, key: str, on: bool):
        from PyQt5.QtCore import QSettings
        try:
            QSettings("IndustryCAM", "graph").setValue(f"section_{key}", on)
        except Exception:
            pass
        self._graph.set_section_visible(key, on)

    def set_sections(self, sections: dict):
        """Shaded sections after Generate (validation/cut_regions.py)."""
        visible = {k: b.isChecked() for k, b in self._section_boxes.items()}
        self._graph.set_sections(sections, visible)
        present = {k for k, v in sections.items() if v}
        for k, b in self._section_boxes.items():
            b.setVisible(k in present)
        self._legend.setVisible(bool(present))

    def _build_controls(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(48)
        bar.setStyleSheet(f"background-color: {COLORS['bg_panel']};")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(6, 4, 6, 4)
        bar_layout.setSpacing(4)

        btn_style = (
            f"QPushButton {{ background-color: {COLORS['bg_surface']};"
            f" color: {COLORS['text_primary']}; border: 1px solid {COLORS['border_normal']};"
            f" border-radius: 4px; padding: 4px 5px; min-height: 28px;"
            f" font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {COLORS['btn_primary_hover']}; }}"
        )

        self._btn_play = QPushButton("Play")
        self._btn_play.setStyleSheet(btn_style)
        self._btn_play.clicked.connect(self._toggle_play)
        bar_layout.addWidget(self._btn_play)

        btn_reset = QPushButton("Reset")
        btn_reset.setStyleSheet(btn_style)
        btn_reset.clicked.connect(self._sim_stop)
        bar_layout.addWidget(btn_reset)

        btn_back = QPushButton("< Step")
        btn_back.setStyleSheet(btn_style)
        btn_back.clicked.connect(self._step_back)
        bar_layout.addWidget(btn_back)

        btn_fwd = QPushButton("Step >")
        btn_fwd.setStyleSheet(btn_style)
        btn_fwd.clicked.connect(self._step_fwd)
        bar_layout.addWidget(btn_fwd)

        btn_end = QPushButton("Show All")
        btn_end.setStyleSheet(btn_style)
        btn_end.clicked.connect(self._sim_show_all)
        bar_layout.addWidget(btn_end)

        self._btn_toggle_code = QPushButton("Hide Code")
        self._btn_toggle_code.setStyleSheet(btn_style)
        self._btn_toggle_code.clicked.connect(self._toggle_gcode_panel)
        if self._show_gcode_panel:
            bar_layout.addWidget(self._btn_toggle_code)
        else:
            self._btn_toggle_code.hide()

        # "Hide Editor" button — shown only when there's no internal gcode panel
        # (i.e., Edit tab mode where the parent has its own editor)
        self._btn_toggle_editor = QPushButton("Hide Editor")
        self._btn_toggle_editor.setStyleSheet(btn_style)
        self._btn_toggle_editor.clicked.connect(self._on_toggle_editor_clicked)
        if not self._show_gcode_panel:
            bar_layout.addWidget(self._btn_toggle_editor)
        else:
            self._btn_toggle_editor.hide()

        self._btn_toggle_rapids = QPushButton("Hide Rapids")
        self._btn_toggle_rapids.setStyleSheet(btn_style)
        self._btn_toggle_rapids.clicked.connect(self._toggle_rapids)
        bar_layout.addWidget(self._btn_toggle_rapids)
        self._rapids_visible = True

        self._btn_toggle_profile = QPushButton("Hide Profile")
        self._btn_toggle_profile.setStyleSheet(btn_style)
        self._btn_toggle_profile.clicked.connect(self._toggle_profile)
        bar_layout.addWidget(self._btn_toggle_profile)

        self._btn_toggle_material = QPushButton("Hide Material")
        self._btn_toggle_material.setStyleSheet(btn_style)
        self._btn_toggle_material.clicked.connect(self._toggle_material)
        bar_layout.addWidget(self._btn_toggle_material)
        self._profile_visible = True

        speed_label = QLabel("Speed:")
        speed_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        bar_layout.addWidget(speed_label)
        self._speed_combo = QComboBox()
        self._speed_combo.addItems(["0.25x", "0.5x", "1x", "2x", "5x", "10x"])
        self._speed_combo.setCurrentIndex(2)
        self._speed_combo.currentTextChanged.connect(self._on_speed)
        bar_layout.addWidget(self._speed_combo)

        self._slider = QSlider(Qt.Horizontal)
        self._slider.setMinimum(0)
        self._slider.setMaximum(0)
        self._slider.valueChanged.connect(self._on_slider)
        bar_layout.addWidget(self._slider, stretch=1)

        self._frame_label = QLabel("0 / 0")
        self._frame_label.setStyleSheet(
            f"color: {COLORS['text_primary']};"
            f" font-family: {FONTS['mono_family']}, {FONTS['fallback_mono']};"
            f" font-size: 10pt; min-width: 80px;"
        )
        bar_layout.addWidget(self._frame_label)

        # ElidedLabel instead of a 240 px min-width QLabel: per-move info text
        # can be long and must not widen the window.
        self._info_label = ElidedLabel("Ready", min_width=120)
        self._info_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 9pt;"
        )
        bar_layout.addWidget(self._info_label, stretch=1)

        return bar

    def _toggle_gcode_panel(self):
        """Toggle the G-code panel between collapsed and visible."""
        if self._splitter is None:
            return
        if self._gcode_collapsed:
            self._splitter.setSizes([700, 350])
            self._btn_toggle_code.setText("Hide Code")
            self._gcode_collapsed = False
        else:
            self._splitter.setSizes([1000, 0])
            self._btn_toggle_code.setText("Show Code")
            self._gcode_collapsed = True

    def _on_toggle_editor_clicked(self):
        """Emit signal for parent to toggle its editor panel."""
        self.editor_toggle_requested.emit()
        # Flip button text
        if self._btn_toggle_editor.text() == "Hide Editor":
            self._btn_toggle_editor.setText("Show Editor")
        else:
            self._btn_toggle_editor.setText("Hide Editor")

    def _toggle_rapids(self):
        """Toggle rapid move lines on/off."""
        if self._rapids_visible:
            self._graph.set_rapids_visible(False)
            self._btn_toggle_rapids.setText("Show Rapids")
            self._rapids_visible = False
        else:
            self._graph.set_rapids_visible(True)
            self._btn_toggle_rapids.setText("Hide Rapids")
            self._rapids_visible = True

    def _toggle_profile(self):
        """Toggle profile contour overlay on/off."""
        if self._profile_visible:
            self._graph.set_profile_visible(False)
            self._btn_toggle_profile.setText("Show Profile")
            self._profile_visible = False
        else:
            self._graph.set_profile_visible(True)
            self._btn_toggle_profile.setText("Hide Profile")
            self._profile_visible = True

    def set_uncut_overlay(self, outlines: list):
        """Shade material left uncut (the tool can't reach it); shown and hidden
        with the profile overlay."""
        self._graph.set_uncut_overlay(outlines)
        self._graph.set_profile_visible(getattr(self, "_profile_visible", True))

    def set_profile_overlay(self, segments: list):
        """Set profile contour data for overlay display.

        Args:
            segments: List of (z_coords, x_coords) tuples from profile preview.
        """
        self._profile_segments = segments
        self._graph.set_profile_overlay(segments)
        # Show profile by default — user can toggle off
        self._graph.set_profile_visible(True)
        self._profile_visible = True
        self._btn_toggle_profile.setText("Hide Profile")

    # --- Path interpolation (identical to proven _visual_test_arc.py) ---

    def _build_interpolated_path(self, sim_moves: List[SimMove]) -> List[tuple]:
        """Pre-compute dense interpolated path for smooth tool dot motion."""
        POINTS_PER_INCH_FEED = 80
        POINTS_PER_INCH_RAPID = 20
        MIN_POINTS = 3

        path = []
        self._move_start = []
        for i, mv in enumerate(sim_moves):
            self._move_start.append(len(path))
            if mv.points is not None:                 # interpreter path, already spaced
                path.extend((r, z, i) for r, z in mv.points)
                continue
            sx_r = mv.start_x / 2.0
            sz = mv.start_z
            ex_r = mv.end_x / 2.0
            ez = mv.end_z

            is_rapid = mv.move_type == "rapid"
            is_arc = mv.move_type in ("arc_cw", "arc_ccw")
            density = POINTS_PER_INCH_RAPID if is_rapid else POINTS_PER_INCH_FEED

            if is_arc and (abs(mv.center_i) > 0.0001 or abs(mv.center_k) > 0.0001):
                ci_r = mv.center_i / 2.0
                ck = mv.center_k
                cx_r = sx_r + ci_r
                cz = sz + ck
                radius = math.sqrt((sx_r - cx_r)**2 + (sz - cz)**2)
                if radius > 0.0001:
                    angle_start = math.atan2(sz - cz, sx_r - cx_r)
                    angle_end = math.atan2(ez - cz, ex_r - cx_r)
                    diff = angle_end - angle_start

                    # Sweep from the INTERNAL arc type (the parser maps LinuxCNC
                    # G02/G03 onto it, see outputs/gcode_dialect.py). Labels below
                    # are the historical internal names, not the G-code word.
                    # In G18 (ZX plane), G02 = CW viewed from +Y = negative angular
                    # sweep in our display coords (X-radius right, Z up).
                    # G03 = CCW = positive angular sweep.
                    if mv.move_type == "arc_cw":
                        # G02: negative sweep (CW in display)
                        if diff > 0:
                            diff -= 2 * math.pi
                    else:
                        # G03: positive sweep (CCW in display)
                        if diff < 0:
                            diff += 2 * math.pi

                    arc_length = abs(diff) * radius
                    n_pts = max(MIN_POINTS, int(arc_length * density))
                    for j in range(n_pts):
                        t = j / float(n_pts - 1) if n_pts > 1 else 0.0
                        angle = angle_start + diff * t
                        px = cx_r + radius * math.cos(angle)
                        pz = cz + radius * math.sin(angle)
                        path.append((px, pz, i))
                    continue

            dist = math.sqrt((ex_r - sx_r)**2 + (ez - sz)**2)
            n_pts = max(MIN_POINTS, int(dist * density))
            for j in range(n_pts):
                t = j / float(n_pts - 1) if n_pts > 1 else 0.0
                px = sx_r + (ex_r - sx_r) * t
                pz = sz + (ez - sz) * t
                path.append((px, pz, i))

        if sim_moves:
            last = sim_moves[-1]
            path.append((last.end_x / 2.0, last.end_z, len(sim_moves) - 1))

        return path

    # --- Material removal (tool-graphic plan 2026-11-13, T5) ---

    def _stock_geom(self, gcode_text: str):
        """The bar from the program header, or None (no header: not guessed)."""
        from outputs.program_header import stock_from_header
        from validation.material_sweep import stock_box
        st = stock_from_header(gcode_text)
        self._stock_face_note = "" if (st is None or st.face_known) else \
            " (bar face taken at Z Start - program has no 'Stock Face Z' line)"
        return None if st is None else stock_box(*st.rect())

    def _start_material(self, gcode_text: str):
        self._material_gen += 1
        self._material = None
        self._shown_material_key = None
        self._graph.clear_material()
        self._stock = self._stock_geom(gcode_text)
        moves = self._sim_moves
        if not any(mv.path is not None for mv in moves):
            self._material_note = ""                     # plain G-code path: no tool shapes
            return
        if self._stock is None:
            self._material_note = "Material: no stock in the program header"
            return
        items = [(mv.move_type, mv.graphic[0] if mv.graphic else None, mv.path or ())
                 for mv in moves]
        self._material_note = "Material: computing..."
        worker = _MaterialWorker(self._material_gen, self._stock, items, None)
        worker.done.connect(self._on_material_done)
        _LIVE_WORKERS.add(worker)
        worker.finished.connect(lambda w=worker: _LIVE_WORKERS.discard(w))
        worker.finished.connect(worker.deleteLater)
        self._material_worker = worker
        worker.start()

    def _on_material_done(self, gen: int, result):
        if gen != self._material_gen:
            return                                        # a newer program was loaded
        self._material_worker = None
        if isinstance(result, Exception):
            self._material_note = f"Material: could not compute ({result})"
            self._update_info_idle()
            return
        self._material = result
        self._material_note = material_summary(result, self._sim_moves) + self._stock_face_note
        hits = []
        for _k, _what, area in result.warnings:
            hits.extend(_rings(area))
        self._graph.set_material(_rings(result.stock), hits)
        self._shown_material_key = None
        self._show_sim_material()
        self._update_info_idle()

    def material_note(self) -> str:
        return self._material_note

    def _update_info_idle(self):
        at_end = self._path and self._sim_step >= self._path_len - 1
        if not self.is_playing() and (at_end or not (self._sim_step > 0 and self._path)):
            self._info_label.setText(self._idle_text())

    def _idle_text(self) -> str:
        return " | ".join(t for t in (self._sim_note, self._material_note) if t) or "Ready"

    def _body(self, outline):
        from validation.material_sweep import outline_polygon
        key = id(outline)
        if key not in self._body_cache:
            self._body_cache[key] = (outline, outline_polygon(outline))
        return self._body_cache[key][1]

    def material_at_step(self, step: int):
        """The bar at path step `step` (sim result; None before it is ready).
        Within a move that cuts, the part of the move done so far is swept
        on the spot; at a move's end it is the precomputed state."""
        run = self._material
        if run is None or not self._path:
            return None
        if step <= 0:
            return run.stock
        step = min(step, self._path_len - 1)
        k = self._path[step][2]
        if k >= len(run.after):
            return run.after[-1]
        cut = run.cuts[k]
        start = self._move_start[k] if k < len(self._move_start) else 0
        last = (self._move_start[k + 1] - 1) if k + 1 < len(self._move_start) else self._path_len - 1
        if cut is None or cut.removed.is_empty or step >= last:
            return run.after[k]
        from validation.material_sweep import apply_sweeps, step_hulls
        pts = [(r, z) for r, z, _i in self._path[start:step + 1]]
        if len(pts) < 2:
            return run.before(k)
        body = self._body(self._sim_moves[k].graphic[0])
        return apply_sweeps(run.before(k), step_hulls(body, pts))

    def _show_sim_material(self):
        if self._live_material is not None or self._material is None:
            return
        step = self._sim_step if self._sim_step > 0 else 0
        k = self._path[min(step, self._path_len - 1)][2] if (self._path and step > 0) else -1
        key = (step,) if (k >= 0 and self._material.cuts[k] is not None
                          and not self._material.cuts[k].removed.is_empty) else ("move", k)
        if key == self._shown_material_key:
            return
        self._shown_material_key = key
        geom = self.material_at_step(step)
        if geom is not None:
            self._graph.set_material(_rings(geom))

    def _toggle_material(self):
        self._material_visible = not self._material_visible
        self._graph.set_material_visible(self._material_visible)
        self._btn_toggle_material.setText("Hide Material" if self._material_visible else "Show Material")

    # live cut (Run tab): the spindle tool swept between feedback samples

    def start_live_material(self, from_line: int = 0):
        """A real program started: the bar is whole again - or, running from
        source line `from_line` (0-based), as the sim leaves it before that line."""
        stock = getattr(self, "_stock", None)
        if from_line > 0 and self._material is not None:
            k = next((i for i, mv in enumerate(self._sim_moves) if mv.line_idx >= from_line),
                     len(self._sim_moves))
            stock = self._material.before(k) if k < len(self._material.after) else self._material.after[-1]
        self._live_material = stock
        self._live_pending = []
        self._live_prev = None
        if stock is not None:
            self._graph.set_material(_rings(stock), [])

    def live_material_sample(self, x_r: float, z: float, cutting: bool):
        """One feedback sample. cutting: spindle turning and a feed / arc move
        executing - only then does the swept insert remove material."""
        from validation.material_sweep import step_hulls
        prev, self._live_prev = self._live_prev, (x_r, z)
        if self._live_material is None or prev is None or not cutting:
            return
        outline = self._graph._live_tool[0]
        if outline is None or prev == (x_r, z):
            return
        self._live_pending.extend(step_hulls(self._body(outline), [prev, (x_r, z)]))

    def flush_live_material(self):
        """Apply the samples so far and redraw (called ~10x a second)."""
        from validation.material_sweep import apply_sweeps
        if self._live_material is None or not self._live_pending:
            return
        self._live_material = apply_sweeps(self._live_material, self._live_pending)
        self._live_pending = []
        if not self.is_playing():
            self._graph.set_material(_rings(self._live_material))

    def end_live_material(self):
        """Back to the sim's material (the operator plays / steps the sim)."""
        if self._live_material is None:
            return
        self._live_material = None
        self._shown_material_key = None
        self._show_sim_material()

    # --- Playback controls ---

    def _toggle_play(self):
        if self._sim_timer.isActive():
            self._sim_timer.stop()
            self._btn_play.setText("Play")
            self.playing_changed.emit(False)
        else:
            # If already at the end, auto-reset to beginning before playing
            if self._sim_step >= self._path_len - 1:
                self._sim_step = 0
                self._graph.hide_all_toolpath()
                if self._material_enabled:
                    self._graph.set_material_to_stock()
            self._step_accum = 0.0
            self.end_live_material()
            self._sim_timer.start(self._sim_speed)
            self._btn_play.setText("Pause")
            self.playing_changed.emit(True)

    def _sim_stop(self):
        was_playing = self._sim_timer.isActive()
        self._sim_timer.stop()
        self._btn_play.setText("Play")
        if was_playing:
            self.playing_changed.emit(False)
        self._sim_step = 0
        self._graph.hide_all_toolpath()
        self._emit_line()
        self._update_display()
        if self._material_enabled:
            self._graph.set_material_to_stock()

    def _step_fwd(self):
        if self._sim_step < self._path_len - 1:
            current_move = self._path[min(self._sim_step, self._path_len - 1)][2]
            for i in range(self._sim_step + 1, self._path_len):
                if self._path[i][2] != current_move:
                    self._sim_step = i
                    break
            else:
                self._sim_step = self._path_len - 1
            self._emit_line()
            self._update_display()

    def _step_back(self):
        if self._sim_step > 0:
            current_move = self._path[self._sim_step][2]
            for i in range(self._sim_step - 1, -1, -1):
                if self._path[i][2] != current_move:
                    self._sim_step = i
                    break
            else:
                self._sim_step = 0
            self._emit_line()
            self._update_display()

    def _sim_show_all(self):
        was_playing = self._sim_timer.isActive()
        self._sim_timer.stop()
        self._btn_play.setText("Play")
        if was_playing:
            self.playing_changed.emit(False)
        self._sim_step = self._path_len - 1
        self._graph.show_all_toolpath()
        self._emit_line()
        self._update_display()
        self._info_label.setText(self._idle_text())
        if self._material_enabled:
            self._graph.set_material_to_final()

    def _sim_advance(self):
        if self._sim_step >= self._path_len - 1:
            self._sim_timer.stop()
            self._btn_play.setText("Play")
            self.playing_changed.emit(False)
            return
        # Fractional speeds (0.25x = half a step per frame) accumulate.
        self._step_accum += self._steps_per_tick
        whole = int(self._step_accum)
        if whole < 1:
            return
        self._step_accum -= whole
        self._sim_step = min(self._sim_step + whole, self._path_len - 1)
        self._emit_line()
        self._update_display()

    def _on_speed(self, text):
        self._steps_per_tick = self.SPEED_STEPS.get(text, self.SPEED_STEPS["1x"])

    def _on_slider(self, value):
        if not self._sim_timer.isActive():
            self._sim_step = value
            self._emit_line()
            self._update_display()

            # Update material state for slider scrubbing
            if self._material_enabled:
                ms = self._graph._graph_data.material_states if self._graph._graph_data else None
                if ms:
                    # Determine current move_index from the interpolated path
                    move_index = 0
                    if self._path and self._sim_step < len(self._path):
                        _, _, move_index = self._path[self._sim_step]

                    # Find last completed pass at or before current move_index
                    last_completed = -1
                    for i, ps in enumerate(ms.pass_states):
                        if ps.move_end <= move_index:
                            last_completed = i

                    if last_completed >= 0:
                        self._graph.set_material_state(last_completed)
                    else:
                        self._graph.set_material_to_stock()

    # --- Sync ---

    def _emit_line(self):
        if self._sim_step > 0 and self._path:
            _, _, move_idx = self._path[min(self._sim_step, self._path_len - 1)]
            if move_idx < len(self._sim_moves):
                self.sim_line_changed.emit(self._sim_moves[move_idx].line_idx)
            else:
                self.sim_line_changed.emit(-1)
        else:
            self.sim_line_changed.emit(-1)

    def _update_display(self):
        if self._sim_step > 0 and self._path:
            x_r, z, move_idx = self._path[min(self._sim_step, self._path_len - 1)]
            mv = self._sim_moves[move_idx] if move_idx < len(self._sim_moves) else None
            self._graph.set_tool_position(x_r, z, sim_graphic=mv.graphic if mv else None)
            # Reveal toolpath segments up to current move
            # Convert sim_moves index to tool_moves index (toolpath_segments align with tool_moves)
            toolpath_idx = self._sim_to_toolmoves.get(move_idx, None)
            if toolpath_idx is not None:
                self._graph.reveal_toolpath_up_to(toolpath_idx)
            else:
                # No direct mapping — find the highest mapped index at or below move_idx
                mapped = [tm for sm, tm in self._sim_to_toolmoves.items() if sm <= move_idx]
                if mapped:
                    self._graph.reveal_toolpath_up_to(max(mapped))
        else:
            self._graph.set_tool_position(0, 0)

        self._slider.blockSignals(True)
        self._slider.setValue(self._sim_step)
        self._slider.blockSignals(False)

        self._frame_label.setText(f"{self._sim_step} / {self._path_len}")

        if self._sim_step > 0 and self._path:
            x_r, z, move_idx = self._path[min(self._sim_step, self._path_len - 1)]
            if move_idx < len(self._sim_moves):
                mv = self._sim_moves[move_idx]
                self._info_label.setText(
                    f"{mv.move_type:5s}  X{x_r*2:.4f}  Z{z:.4f}  "
                    f"(line {mv.line_idx + 1})"
                )
            else:
                self._info_label.setText("")
        else:
            self._info_label.setText(self._idle_text())

        self._show_sim_material()

        # --- Material removal state update ---
        if self._material_enabled and self._sim_step > 0 and self._path:
            self._update_material_state(move_idx)

    def _update_material_state(self, move_idx: int):
        """Update material polygon display based on current move index.

        Uses the pre-computed sim_to_toolmoves mapping to convert the SimMove
        index to a tool_moves index, then checks move_states for a pre-computed
        polygon at that index. If found, renders it directly for per-move
        granularity. Otherwise falls back to pass-state logic.

        This fixes sub-condition 1 (move_states not rendered) and sub-condition 4
        (index misalignment) from the bug specification.
        """
        graph_data = self._graph._graph_data
        if not graph_data or not graph_data.material_states:
            return

        # Map SimMove index to tool_moves index using pre-computed mapping
        tool_moves_idx = self._sim_to_toolmoves.get(move_idx)

        # If no mapping exists for this SimMove (e.g., G-code comment, M-code),
        # skip material update (similar to rapid move behavior)
        if tool_moves_idx is None:
            return

        # Get the toolpath segment using the MAPPED tool_moves index
        segments = graph_data.toolpath_segments
        if tool_moves_idx >= len(segments):
            return

        segment = segments[tool_moves_idx]

        # Skip material updates during rapid moves (preservation: requirement 3.3)
        if segment.move_type == MoveType.RAPID:
            return

        # Check if pre-computed move_states entry exists for this tool_moves index
        move_states = graph_data.material_states.move_states
        if tool_moves_idx in move_states:
            # Render the pre-computed per-move polygon directly
            # This provides per-move granularity instead of snapping to pass states
            self._graph.render_move_state(move_states[tool_moves_idx])
            return

        # Fallback: no move_states entry (pass boundary or edge case)
        # Use existing pass-state logic (preservation: requirements 3.1, 3.2)
        pass_states = graph_data.material_states.pass_states
        target_pass_index = segment.pass_index

        # Find the PassState matching this pass_index and compute progress
        for ps_idx, ps in enumerate(pass_states):
            if ps.pass_index == target_pass_index:
                # Compute progress within this pass (0.0 to 1.0)
                move_range = ps.move_end - ps.move_start
                if move_range > 0:
                    progress = (tool_moves_idx - ps.move_start) / float(move_range)
                    progress = max(0.0, min(1.0, progress))
                else:
                    progress = 1.0
                self._graph.set_partial_material(ps_idx, progress)
                return

        # If no matching pass found, show the last completed pass state
        # (tool_moves_idx is beyond all known passes)
        if pass_states:
            self._graph.set_material_state(len(pass_states) - 1)
