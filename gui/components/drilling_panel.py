"""On-center drilling parameter panel for the Program tab.

Only what a drill toolpath needs (owner rulings 2026-12-09, PR #20): tool,
RPM, feed (ipr), Z start (R plane), Z end (tip depth), peck style with its peck
and retract amounts, and an optional bottom dwell. Mirrors the GroovingPanel
contract: ``params_changed`` / ``get_values()`` / ``set_values()`` /
``get_tool_number()``.
"""

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFormLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from gui.colors import COLORS, FONTS
from gui.components.numeric_field import NumericField, NumericFieldConfig
from models.program import DrillingParams

# (display label, DrillingParams.peck_style)
_PECK_STYLES = [
    ("No peck (G81)", "none"),
    ("Full retract (G83)", "full_retract"),
    ("Chip break (G73)", "chip_break"),
]


class DrillingPanel(QWidget):
    """Parameter input panel for an on-center axial drilling operation.

    Signals:
        params_changed(): Emitted when any field value changes.
    """

    params_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self._form = form = QFormLayout()
        form.setSpacing(2)

        self._tool_num = QSpinBox()
        self._tool_num.setRange(1, 99)
        self._tool_num.setValue(6)
        self._tool_num.setPrefix("T")
        form.addRow("Tool:", self._tool_num)

        self._rpm = NumericField(NumericFieldConfig(
            min_value=1, max_value=3000, decimals=0, default_value=1200, suffix=" RPM"))
        form.addRow("RPM:", self._rpm)

        self._feed = NumericField(NumericFieldConfig(
            min_value=0.0001, max_value=0.050, decimals=4, default_value=0.004, suffix=' ipr'))
        form.addRow("Feed:", self._feed)

        self._z_start = NumericField(NumericFieldConfig(
            min_value=-24.0, max_value=6.0, decimals=4, default_value=0.100, suffix='"'))
        form.addRow("Z Start (R):", self._z_start)

        self._z_end = NumericField(NumericFieldConfig(
            min_value=-24.0, max_value=6.0, decimals=4, default_value=-0.500, suffix='"'))
        form.addRow("Z End (tip):", self._z_end)

        self._peck_style = QComboBox()
        for label, _ in _PECK_STYLES:
            self._peck_style.addItem(label)
        self._peck_style.setCurrentIndex(1)
        form.addRow("Peck Style:", self._peck_style)

        self._peck_amount = NumericField(NumericFieldConfig(
            min_value=0.001, max_value=2.0, decimals=4, default_value=0.100, suffix='"'))
        form.addRow("Peck Amount:", self._peck_amount)

        self._retract_amount = NumericField(NumericFieldConfig(
            min_value=0.001, max_value=1.0, decimals=4, default_value=0.010, suffix='"'))
        form.addRow("Retract Amount:", self._retract_amount)

        self._dwell = NumericField(NumericFieldConfig(
            min_value=0.0, max_value=5.0, decimals=2, default_value=0.00, suffix=" s"))
        form.addRow("Bottom Dwell:", self._dwell)

        layout.addLayout(form)
        # one-time note from loading a block saved in the pre-rework format
        self._load_note = QLabel()
        self._load_note.setWordWrap(True)
        self._load_note.setStyleSheet(
            f"color: {COLORS['status_warning']}; font-size: {FONTS['small_size']}pt;")
        self._load_note.setVisible(False)
        layout.addWidget(self._load_note)
        layout.addStretch()
        self._update_visibility()

    def _connect_signals(self):
        for field in (self._rpm, self._feed, self._z_start, self._z_end,
                      self._peck_amount, self._retract_amount, self._dwell):
            field.value_changed.connect(lambda *_: self.params_changed.emit())
        self._peck_style.currentIndexChanged.connect(self._on_style_changed)
        self._tool_num.valueChanged.connect(lambda _: self.params_changed.emit())

    def _style(self) -> str:
        return _PECK_STYLES[self._peck_style.currentIndex()][1]

    def _update_visibility(self):
        style = self._style()
        for widget, show in ((self._peck_amount, style != "none"),
                             (self._retract_amount, style == "chip_break")):
            widget.setVisible(show)
            label = self._form.labelForField(widget)
            if label is not None:
                label.setVisible(show)

    def _on_style_changed(self, _index):
        self._update_visibility()
        self.params_changed.emit()

    # ------------------------------------------------------------------
    # Public data access
    # ------------------------------------------------------------------

    def get_values(self) -> dict:
        """Field values, keyed as DrillingParams.from_saved reads them."""
        return {
            "tool_number": self._tool_num.value(),
            "spindle_rpm": self._rpm.value(),
            "feed": self._feed.value(),
            "z_start": self._z_start.value(),
            "z_end": self._z_end.value(),
            "peck_style": self._style(),
            "peck_amount": self._peck_amount.value(),
            "retract_amount": self._retract_amount.value(),
            "dwell": self._dwell.value(),
        }

    def set_values(self, data: dict):
        """Populate fields from a saved block (either format; old fields that
        the path doesn't need are ignored - DrillingParams.from_saved)."""
        p = DrillingParams.from_saved(data, data.get("tool_number", self._tool_num.value()))
        self._tool_num.setValue(p.tool_number)
        self._rpm.set_value(p.spindle_rpm)
        self._feed.set_value(p.feed)
        self._z_start.set_value(p.z_start)
        self._z_end.set_value(p.z_end)
        styles = [s for _l, s in _PECK_STYLES]
        self._peck_style.setCurrentIndex(styles.index(p.peck_style)
                                         if p.peck_style in styles else 0)
        self._peck_amount.set_value(p.peck_amount)
        self._retract_amount.set_value(p.retract_amount)
        self._dwell.set_value(p.dwell)
        # shown once: get_values() does not carry it, so the block forgets it
        # when its fields are saved back
        note = data.get("load_note", "")
        self._load_note.setText(note)
        self._load_note.setVisible(bool(note))
        self._update_visibility()

    def get_tool_number(self) -> int:
        return self._tool_num.value()
