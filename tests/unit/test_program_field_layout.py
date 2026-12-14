"""Every field the campaign added to the Program and Tools tabs is reachable
and readable on the lathe's screen (audit 3.6, 2026-12-11).

The lathe shows the GUI maximized on a 1920x1080 panel at 96 DPI; the main
window's client area there is 1918x1034 (the size the other whole-window
layout tests use). Covered:

* Program tab, Facing section: Profile (on and off), Face roughing, Roughing
  feed, Stock face Z, Face limit X, Finish with Facing, and the facing-only
  rectangle X start / X end / Z start / Z end;
* Program tab, Grooving Parameters on OD and ID groove blocks: every row, with
  the read-only Blade Width showing each text it can show;
* Program tab, Drilling Parameters: Tool, RPM, Feed, Z Start, Z End, Peck Style
  and the rows each peck style adds;
* Tools tab: the IC / W label and field on every cutting tool's card.

Nothing here names a pixel position. Each section's fields are found by walking
its QFormLayouts (the Tools-tab card by walking its layouts), and every field
found must hold the same invariants:

1. visible when its section is expanded (and the walk finds every field the
   section is expected to show in that state, so a field that disappears fails);
2. reachable: the window still fits the screen, and scrolling the tab's own
   scroll area to the field brings it wholly inside the scroll viewport, which
   is itself inside the window (the column scrolls vertically only, so a field
   cut off at the right can never be reached);
3. not overlapped by any other field or label of its section, and inside its
   section (sections do not overlap each other either);
4. readable: a label or check box is at least its size hint (its text is never
   cut off), a combo box or spin box at least its size hint (its longest entry
   fits), a line edit's text box holds the widest value the field accepts;
5. at least its minimum size.

These are pixel measurements, so they need the lathe's fonts (fonts-inter,
fonts-jetbrains-mono, fonts-dejavu-core): on an offscreen Qt with no font
database (the Windows twin) every text measures nonsense and the module skips.
The lathe-twin CI installs those fonts and runs it. Production code is not
changed to pass: a real layout bug is marked xfail(strict=True) with what was
measured, for the owner to decide.
"""

import copy
import os

import pytest

os.environ.setdefault("QT_FONT_DPI", "96")

from PyQt5.QtCore import QPoint, QRect  # noqa: E402
from PyQt5.QtGui import QFont, QFontInfo  # noqa: E402
from PyQt5.QtWidgets import (  # noqa: E402
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QStyle,
    QStyleOptionFrame,
    QWidget,
)

from tests.fixture_paths import TEST_TOOL_TABLE  # noqa: E402
from tests.integration.test_multiblock_drilling import _drill  # noqa: E402
from tests.integration.test_multiblock_program import (  # noqa: E402
    OD_SEGS,
    _groove,
    _profile,
)

_app = QApplication.instance() or QApplication([])

CLIENT = (1918, 1034)       # maximized client area on the lathe's 1920x1080 screen


def _real_fonts() -> bool:
    return bool(QFontInfo(QFont()).family())


pytestmark = pytest.mark.skipif(
    not _real_fonts(), reason="needs real fonts: every check is a pixel measurement")


def _settle(n=4):
    for _ in range(n):
        _app.processEvents()


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

BLOCKS = [
    _profile(1, OD_SEGS),
    _groove(2, tool=5),
    _groove(3, tool=6, internal=True, start_dia=0.4, z_start=-0.2, z_end=-0.3, depth=0.04),
    _drill(4),
]


@pytest.fixture(scope="module")
def win():
    from gui.colors import STYLESHEET
    from gui.main_window import MainWindow
    from tools.tool_table_io import load_tool_table
    _app.setStyleSheet(STYLESHEET)          # as main() does
    w = MainWindow()
    w.resize(*CLIENT)
    w.show()
    # The frozen fixture table: grooving tools T5 (OD) / T6 (ID), T4 a turning tool.
    w.tools_tab.set_cards(load_tool_table(TEST_TOOL_TABLE))
    w.tools_tab.tools_reloaded.emit()
    w.tab_widget.setCurrentWidget(w.program_tab)
    w.program_tab._load_program_data({"version": 2, "blocks": copy.deepcopy(BLOCKS)})
    _settle()
    yield w
    w._status_timer.stop()
    w._cycle_btn_timer.stop()
    w.close()
    w.deleteLater()
    _app.setStyleSheet("")
    _settle()


def _show_section(w, block_id, section):
    pt = w.program_tab
    w.tab_widget.setCurrentWidget(pt)
    pt._block_list.select_block(block_id)
    _settle()
    pt._section_parameters.set_expanded(True)
    section.set_expanded(True)
    _settle()
    assert section.isVisible(), f"{section._title} is not shown for block {block_id}"


# ---------------------------------------------------------------------------
# Walking a section and the invariants
# ---------------------------------------------------------------------------

def _rect(widget, root):
    return QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())


def _name(widget, label):
    if label is not None:
        return label.text()
    return widget.text() if hasattr(widget, "text") else type(widget).__name__


def _form_rows(root):
    """[(name, label widget or None, field widget)] for every shown row of every
    QFormLayout under `root`, in layout order."""
    rows, seen = [], set()
    for form in root.findChildren(QFormLayout):
        for r in range(form.rowCount()):
            items = {role: form.itemAt(r, role) for role in
                     (QFormLayout.LabelRole, QFormLayout.FieldRole, QFormLayout.SpanningRole)}
            label = items[QFormLayout.LabelRole]
            label = label.widget() if label is not None else None
            field = items[QFormLayout.FieldRole] or items[QFormLayout.SpanningRole]
            field = field.widget() if field is not None else None
            if field is None or id(field) in seen or not field.isVisible():
                continue
            seen.add(id(field))
            if label is not None and not label.isVisible():
                label = None
            rows.append((_name(field, label), label, field))
    return rows


def _line_edit_room(edit: QLineEdit) -> int:
    """Width, px, the text box gives its text: the style's contents rect less
    the text margins and Qt's 2 px horizontal margin a side."""
    opt = QStyleOptionFrame()
    edit.initStyleOption(opt)
    contents = edit.style().subElementRect(QStyle.SE_LineEditContents, opt, edit)
    m = edit.textMargins()
    return contents.width() - m.left() - m.right() - 4


def _widest_texts(edit):
    """Texts the field can show: now, the hint text when blank, and its range
    ends formatted as it formats them (NumericField, inch mode)."""
    texts = [edit.displayText(), edit.placeholderText()]
    cfg = getattr(edit, "_config", None)
    if cfg is not None:
        for v in (cfg.min_value, cfg.max_value):
            t = f"{v:.{cfg.decimals}f}"
            texts.append(f"{t} {cfg.suffix}" if cfg.suffix else t)
    return [t for t in texts if t]


def _readability_problems(name, widget):
    probs = []
    w, h = widget.width(), widget.height()
    mh = widget.minimumSizeHint()
    if w < max(widget.minimumWidth(), mh.width()) or h < max(widget.minimumHeight(), mh.height()):
        probs.append(f"{name}: {w}x{h} is below its minimum {mh.width()}x{mh.height()}")
    if isinstance(widget, (QLabel, QCheckBox, QComboBox, QAbstractSpinBox)):
        if isinstance(widget, QLabel) and widget.wordWrap():
            need_h = widget.heightForWidth(w)
            if h < need_h:
                probs.append(f"{name}: wrapped text needs {need_h} px high, has {h}")
        else:
            hint = widget.sizeHint()
            if w < hint.width() or h < hint.height():
                probs.append(f"{name}: text cut off, {w}x{h} < size hint "
                             f"{hint.width()}x{hint.height()}")
    elif isinstance(widget, QLineEdit):
        fm = widget.fontMetrics()
        room = _line_edit_room(widget)
        for text in _widest_texts(widget):
            need = fm.horizontalAdvance(text)
            if need > room:
                probs.append(f"{name}: {text!r} needs {need} px, the text box has {room}")
        if h < fm.height():
            probs.append(f"{name}: {h} px high, its text is {fm.height()}")
    return probs


def _reach_problems(name, widget, scroll, window):
    """The tab's scroll area can bring `widget` wholly into view, inside the window."""
    probs = []
    if window.size().width() > CLIENT[0] or window.size().height() > CLIENT[1]:
        probs.append(f"window grew to {window.width()}x{window.height()}, past the screen")
    if not scroll.widget().isAncestorOf(widget):
        return probs + [f"{name}: not inside the tab's scroll area"]
    scroll.ensureWidgetVisible(widget, 0, 0)
    _settle(2)
    vp = scroll.viewport()
    r = _rect(widget, vp)
    if not vp.rect().contains(r):
        probs.append(f"{name}: at {r.x()},{r.y()} {r.width()}x{r.height()} after scrolling to it, "
                     f"the viewport is {vp.width()}x{vp.height()}")
    if not window.rect().contains(_rect(vp, window)):
        probs.append(f"{name}: the scroll viewport {_rect(vp, window)} is outside the window")
    return probs


def _overlap_problems(items, inside, root):
    """No two of `items` [(name, widget)] overlap; all lie inside `inside`."""
    probs = []
    rects = [(n, _rect(wd, root)) for n, wd in items]
    box = _rect(inside, root)
    for i, (n, r) in enumerate(rects):
        if not box.contains(r):
            probs.append(f"{n}: {r} reaches outside its section {box}")
        for m, s in rects[i + 1:]:
            if r.intersects(s):
                o = r.intersected(s)
                probs.append(f"{n} and {m} overlap by {o.width()}x{o.height()} px")
    return probs


def _check_section(w, section, expected):
    """All invariants for every shown field of `section`; `expected` is the set
    of row names it must show (field label, or check-box text)."""
    pt = w.program_tab
    rows = _form_rows(section)
    names = [n for n, _l, _f in rows]
    missing = set(expected) - set(names)
    assert not missing, f"{section._title}: not shown: {sorted(missing)} (shown: {names})"
    items = []
    for name, label, field in rows:
        shown_as = name.rstrip(":")
        items.append((shown_as if label is None else shown_as + " field", field))
        if label is not None:
            items.append((shown_as + " label", label))
    probs = _overlap_problems(items, section, pt._left_scroll.widget())
    # Sections of the column never overlap one another.
    shown = [s for s in pt._section_parameters.findChildren(type(section)) if s.isVisible()]
    probs += _overlap_problems([(s._title, s) for s in shown], pt._section_parameters,
                               pt._left_scroll.widget())
    for name, wd in items:
        assert wd.isVisible(), f"{name} is hidden"
        probs += _readability_problems(name, wd)
        probs += _reach_problems(name, wd, pt._left_scroll, w)
    assert not probs, f"{section._title}:\n  " + "\n  ".join(probs)


# ---------------------------------------------------------------------------
# Facing (profile blocks)
# ---------------------------------------------------------------------------

FACING_CASES = {
    # (Profile, Face roughing, Finish with Facing): rows the section shows
    "profile, rough + finish with facing": (
        (True, True, True),
        {"Profile", "Face roughing", "Roughing feed:", "Stock face Z:", "Face limit X:",
         "Finish with Facing"}),
    "profile, no face roughing": (
        (True, False, True),
        {"Profile", "Face roughing", "Stock face Z:", "Face limit X:", "Finish with Facing"}),
    "profile, nothing on the face": (
        (True, False, False),
        {"Profile", "Face roughing", "Finish with Facing"}),
    "profile off (facing-only), rough": (
        (False, True, True),
        {"Profile", "X start:", "X end:", "Z start:", "Z end:", "Face roughing",
         "Roughing feed:"}),
    "profile off (facing-only), skim": (
        (False, False, True),
        {"Profile", "X start:", "X end:", "Z start:", "Z end:", "Face roughing"}),
}


@pytest.mark.parametrize("case", list(FACING_CASES))
def test_facing_fields_are_reachable_and_readable(win, case):
    (profile, rough, fwf), expected = FACING_CASES[case]
    pt = win.program_tab
    _show_section(win, 1, pt._section_facing)
    for box, on in ((pt._face_profile, profile), (pt._face_roughing, rough),
                    (pt._finish_with_facing, fwf)):
        box.setChecked(on)
    _settle()
    try:
        _check_section(win, pt._section_facing, expected)
    finally:
        for box in (pt._face_profile, pt._face_roughing, pt._finish_with_facing):
            box.setChecked(True)
        _settle()


# ---------------------------------------------------------------------------
# Grooving: every row, and each text the read-only Blade Width can show
# ---------------------------------------------------------------------------

GROOVE_ROWS = {"Z Start (left):", "Z End (right):", "Depth (dia):", "Start Dia:",
               "Bottom Dia:", "Groove Width:", "Peck grooving", "Peck Depth:",
               "Peck Retract:", "Feed:", "RPM:", "Tool:", "Blade Width:", "Plunges (calc):"}

# tool number -> what Blade Width says (fixture table)
BLADE_TOOLS = {
    "OD grooving tool": 5,      # 0.0500" (T5, tool table)
    "ID grooving tool": 6,
    "turning tool": 4,          # T4 is not a grooving tool
    "not in the table": 42,     # T42 not in the tool table
}


@pytest.mark.parametrize("side", ["od", "id"])
@pytest.mark.parametrize("tool", list(BLADE_TOOLS))
def test_groove_fields_and_blade_width_are_readable(win, side, tool):
    pt = win.program_tab
    block_id = 2 if side == "od" else 3
    _show_section(win, block_id, pt._section_grooving)
    panel = pt._grooving_panel
    before = panel._tool_num.value()
    panel._tool_num.setValue(BLADE_TOOLS[tool])
    _settle()
    try:
        blade = panel._blade_width_label
        assert type(blade) is QLabel        # a read-only display, not an input
        text = blade.text()
        n = BLADE_TOOLS[tool]
        assert (f"(T{n}, tool table)" in text) if "grooving" in tool else text.startswith(f"T{n} ")
        expected = GROOVE_ROWS | ({"Pilot Depth:"} if side == "id" else set())
        _check_section(win, pt._section_grooving, expected)
    finally:
        panel._tool_num.setValue(before)
        _settle()


# ---------------------------------------------------------------------------
# Drilling
# ---------------------------------------------------------------------------

DRILL_ROWS = {"Tool:", "RPM:", "Feed:", "Z Start (R):", "Z End (tip):", "Peck Style:",
              "Bottom Dwell:"}
PECK_ROWS = {0: set(), 1: {"Peck Amount:"}, 2: {"Peck Amount:", "Retract Amount:"}}


@pytest.mark.parametrize("style", [0, 1, 2], ids=["G81", "G83", "G73"])
def test_drilling_fields_are_reachable_and_readable(win, style):
    pt = win.program_tab
    _show_section(win, 4, pt._section_drilling)
    combo = pt._drilling_panel._peck_style
    before = combo.currentIndex()
    combo.setCurrentIndex(style)
    _settle()
    try:
        _check_section(win, pt._section_drilling, DRILL_ROWS | PECK_ROWS[style])
    finally:
        combo.setCurrentIndex(before)
        _settle()


# ---------------------------------------------------------------------------
# Tools tab: IC / W on every cutting tool's card
# ---------------------------------------------------------------------------

def _layout_widgets(layout: QLayout):
    """Widgets a layout places (recursing into nested layouts)."""
    out = []
    for i in range(layout.count()):
        item = layout.itemAt(i)
        if item.widget() is not None:
            out.append(item.widget())
        elif item.layout() is not None:
            out.extend(_layout_widgets(item.layout()))
    return out


def _card_widgets(card):
    """Every shown widget the card's layouts place, nested containers opened."""
    out = []
    todo = _layout_widgets(card.layout())
    while todo:
        wd = todo.pop(0)
        if not wd.isVisible():
            continue
        inner = wd.layout()
        if inner is not None and wd is not card and type(wd) is QWidget:
            todo.extend(_layout_widgets(inner))     # a plain container row
        else:
            out.append(wd)
    return out


def _extra_cards():
    """One card of every cutting tool type beyond the fixture table's, plus one
    whose insert note is long (unreadable ISO code, no cutting geometry)."""
    from tools.tool_card_data import REFERENCE_TYPE, TOOL_TYPES, ToolCardData
    cards = []
    for i, tool_type in enumerate(t for t in TOOL_TYPES if t != REFERENCE_TYPE):
        cards.append(ToolCardData(
            tool_number=20 + i, tool_type=tool_type, insert_code="Custom", orientation=9,
            description=tool_type, nose_radius=0.016, front_angle=95.0, back_angle=175.0,
            x_offset=0.0, z_offset=0.0, x_wear=0.0, z_wear=0.0, blade_width=0.05,
            iso_code="CNMG432", ic=0.5))
    cards.append(ToolCardData(
        tool_number=40, tool_type="Custom", insert_code="Custom", orientation=1,
        description="long insert note", nose_radius=0.0, front_angle=0.0, back_angle=0.0,
        x_offset=0.0, z_offset=0.0, x_wear=0.0, z_wear=0.0, iso_code="NOT-AN-ISO-CODE"))
    return cards


def test_tools_tab_ic_w_is_reachable_and_readable(win):
    from gui.components.tool_geometry_row import ToolGeometryRow
    from tools.tool_card_data import REFERENCE_TYPE, TOOL_TYPES, is_reference_card
    from tools.tool_table_io import load_tool_table
    tt = win.tools_tab
    win.tab_widget.setCurrentWidget(tt)
    fixture, extra = load_tool_table(TEST_TOOL_TABLE), _extra_cards()
    # The expected cards, by identity: every fixture card and every extra card.
    # A fixture card added later is in this set (and checked); one whose number
    # collides with an extra card fails here instead of silently replacing it.
    clash = {c.tool_number for c in fixture} & {c.tool_number for c in extra}
    assert not clash, f"fixture tool numbers {sorted(clash)} collide with the extra cards"
    expected = {c.tool_number: c for c in fixture + extra}
    cutting = {n for n, c in expected.items() if not is_reference_card(c)}
    # One card of every cutting tool type, so a type that disappears fails.
    want_types = {t for t in TOOL_TYPES if t != REFERENCE_TYPE}
    have_types = {expected[n].tool_type for n in cutting}
    assert want_types <= have_types, f"no card of type {sorted(want_types - have_types)}"
    tt.set_cards(fixture + extra)
    _settle()
    try:
        cards = [c for c in tt.findChildren(ToolGeometryRow) if c.isVisible()]
        shown = [c.get_data().tool_number for c in cards]
        assert sorted(shown) == sorted(expected), (
            f"cards shown {sorted(shown)}, expected {sorted(expected)}")
        for card in cards:
            data = card.get_data()
            assert data.tool_type == expected[data.tool_number].tool_type, (
                f"T{data.tool_number} shows type {data.tool_type!r}, "
                f"expected {expected[data.tool_number].tool_type!r}")
        probs, checked = [], set()
        for card in cards:
            t = card.get_data().tool_number
            ic_label = next(lb for lb in card.findChildren(QLabel) if lb.text() == "IC / W:")
            if t not in cutting:                 # Reference tool: no insert fields
                assert not card._params_container.isVisible(), f"T{t}: Reference shows IC / W"
                assert not ic_label.isVisible()
                continue
            checked.add(t)
            mine = [(f"T{t} IC / W label", ic_label), (f"T{t} IC / W field", card._ic_field)]
            others = [wd for wd in _card_widgets(card) if wd not in (ic_label, card._ic_field)]
            for name, wd in mine:
                assert wd.isVisible(), f"{name} is hidden"
                probs += _readability_problems(name, wd)
                probs += _reach_problems(name, wd, tt._scroll_area, win)
                r = _rect(wd, card)
                if not card.rect().contains(r):
                    probs.append(f"{name}: {r} reaches outside its card {card.rect()}")
                for o in others:
                    if wd.isAncestorOf(o) or o.isAncestorOf(wd):
                        continue
                    s = _rect(o, card)
                    if r.intersects(s):
                        oo = r.intersected(s)
                        probs.append(f"{name} and {type(o).__name__} "
                                     f"{getattr(o, 'text', lambda: '')()!r} overlap by "
                                     f"{oo.width()}x{oo.height()} px")
            if card._ic_field.geometry().intersects(ic_label.geometry()):
                probs.append(f"T{t}: IC / W label and field overlap")
        assert checked == cutting, f"IC / W not checked on T{sorted(cutting - checked)}"
        assert not probs, "Tools tab:\n  " + "\n  ".join(probs)
    finally:
        tt.set_cards(load_tool_table(TEST_TOOL_TABLE))
        win.tab_widget.setCurrentWidget(win.program_tab)
        _settle()
