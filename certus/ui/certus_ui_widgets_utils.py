import logging
from typing import Any, ClassVar

from PyQt6.QtCore import (
    QEasingCurve,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from certus.core.certus_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
    load_theme_config,
    save_theme_config,
)
from certus.ui.certus_io_ui import CERTUS_UI_STRINGS
from certus.ui.certus_theme import CertusTheme
from certus.ui.certus_ui_utils import apply_certus_theme, set_certus_window_icon, update_global_plot_config
from certus.ui.certus_ui_widgets_factory import create_header_logo_widget, create_log_widget
from certus.utils.certus_qsettings import certus_settings
from certus.utils.certus_ux import Typography


class CertusToast(QLabel):
    """Non-modal transient notification auto-hiding after duration_ms."""

    #: Level -> (fill, ink on that fill), both NAMES of palette colours: the ink is a colour of its own, so it follows its fill with
    #: the theme. A literal white was 2.54 / 1.92 / 2.77:1 on the dark fills, and the warning's dark grey was 3.17:1 even on the light one.
    _LEVELS: ClassVar[dict[str, tuple[str, str]]] = {
        "info": ("PRIMARY", "PRIMARY_TEXT"),
        "success": ("SUCCESS", "SUCCESS_LABEL"),
        "warning": ("WARNING", "WARNING_LABEL"),
        "error": ("DANGER", "DANGER_LABEL"),
    }

    def __init__(self, parent: QWidget, text: str, level: str = "info", duration_ms: int = 2800) -> None:
        super().__init__(parent)
        color_key, ink_key = self._LEVELS.get(level, self._LEVELS["info"])
        bg = getattr(CertusTheme, color_key, CertusTheme.PRIMARY)
        fg = getattr(CertusTheme, ink_key, CertusTheme.PRIMARY_TEXT)
        self.setText(text)
        self.setStyleSheet(
            f"background: {bg}; color: {fg}; padding: 8px 14px; border-radius: 6px; font-weight: 600; font-size: {Typography.BODY_LG}pt;"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()
        QTimer.singleShot(duration_ms, self.close)

    def _reposition(self) -> None:
        p = self.parent()
        if not isinstance(p, QWidget):
            return
        margin = 18
        x = p.width() - self.width() - margin
        y = p.height() - self.height() - margin - 22
        self.move(max(margin, x), max(margin, y))

class CertusStatusPill(QLabel):
    """Compact status badge: 'Ready', 'Running', 'Done', 'Error'. Same API as QLabel."""

    def __init__(self, text: str = "Ready", level: str = "ready", parent=None) -> None:
        super().__init__(text, parent)
        self._level = level
        self.setWordWrap(True)
        self._apply()

    def _levels(self) -> dict:
        # "22" and "55" were meant as alpha bytes (13 % and 33 %) and appended to the colour: Qt reads eight digits as
        # #aarrggbb, so the fill was a brown at 8 % under a green label. `tint` writes the alpha where Qt reads it.
        tint = CertusTheme.tint
        return {
            "ready": (tint(CertusTheme.SUCCESS, 0.13), CertusTheme.SUCCESS, tint(CertusTheme.SUCCESS, 0.33)),
            "running": (tint(CertusTheme.PRIMARY, 0.13), CertusTheme.PRIMARY, tint(CertusTheme.PRIMARY, 0.33)),
            "done": (tint(CertusTheme.SECONDARY, 0.13), CertusTheme.TEXT_MAIN, CertusTheme.BORDER),
            "error": (tint(CertusTheme.DANGER, 0.13), CertusTheme.DANGER, tint(CertusTheme.DANGER, 0.33)),
            "warning": (tint(CertusTheme.WARNING, 0.13), CertusTheme.TEXT_MAIN, tint(CertusTheme.WARNING, 0.33)),
            "default": (CertusTheme.SURFACE_HOVER, CertusTheme.TEXT_SUB, CertusTheme.BORDER),
        }

    def set_level(self, level: str) -> None:
        self._level = level
        self._apply()

    def setText(self, text: str | None) -> None:
        super().setText(text)

    def _apply(self) -> None:
        bg, fg, border = self._levels().get(self._level, self._levels()["default"])
        self.setStyleSheet(
            f"background: {bg}; color: {fg}; border: 1px solid {border}; "
            f"border-radius: 6px; padding: 4px 10px; font-size: {Typography.BODY_LG}pt; font-weight: 600;"
        )

class CertusThemeToggle(QPushButton):
    theme_changed = pyqtSignal(str)  # type: ignore[call-arg]

    def __init__(self, parent=None) -> None:

        super().__init__(parent)

        self.setFixedSize(32, 32)

        # Chrome: the theme toggle sits second in the tab chain, right after the
        # help button, and neither belongs before the operator's first field.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setProperty("certus_chrome", True)

        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.clicked.connect(self.toggle)

        self.update_appearance()

    def update_appearance(self) -> None:

        mode = load_theme_config()

        # Both branches used to be the empty string, so this 32x32 round button
        # rendered as an empty circle in all eleven windows. U+25D0/U+25D1 stay
        # inside the BMP: an emoji outside it renders as a tofu box depending on
        # the installed font.
        self.setText("◐" if mode == "light" else "◑")

        self.setToolTip("Switch to dark theme" if mode == "light" else "Switch to light theme")

        # The caption is a glyph: the reader says the tooltip, and it must say the CURRENT action after a toggle.
        self.setAccessibleName(self.toolTip())

        # The size is written in the sheet too: the sheet of the suite gives every push button a padding and a minimum
        # height that beat setFixedSize, stretched the toggle to 32x46 and left no room for its glyph (A10: nine windows
        # out of ten, measured 2026-11-12). 30 px of content and a 1 px border make the 32 px of setFixedSize.
        self.setStyleSheet(f"""
            QPushButton {{
                background: {CertusTheme.SURFACE};
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 16px;
                font-size: {Typography.H2}pt;
                padding: 0px; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;
            }}
            QPushButton:hover {{
                border-color: {CertusTheme.PRIMARY};
                background: {CertusTheme.SURFACE_HOVER};
            }}
        """)

    def toggle(self, checked=False) -> None:

        mode = load_theme_config()

        new_mode = "dark" if mode == "light" else "light"

        save_theme_config(new_mode)

        CertusTheme.configure(new_mode)

        self.update_appearance()

        update_global_plot_config(new_mode == "dark")

        CertusTheme.apply_to_app(QApplication.instance(), new_mode == "dark")

        # The sheets set ON widgets carry their colours by name: they take the new palette now.
        CertusTheme.refresh_widget_sheets()

        self.theme_changed.emit(new_mode)

        # Internal refresh Logic

        w = self.window()

        # 🔴 ALWAYS rebuild the window sheet, THEN let the window add its own.
        # This used to be an if/else on hasattr(w, the theme hook) -- and the
        # base application class DEFINES that hook as a no-op, so the test was
        # true for every window and the else branch was dead code. A window
        # that did not override the hook therefore got nothing at all: the
        # palette switched and its stylesheet was never rebuilt. Measured
        # 2026-09-08 on INDEX SPLINE, the only window in that case.
        apply_certus_theme(w)

        # Then every component that knows how to repaint itself. A stylesheet set
        # ON A WIDGET is an f-string evaluated once, so rebuilding the window sheet
        # above does not reach it. Measured 2026-09-08 before this loop existed:
        # 20 such widgets on DESIGN and 29 on STRAT kept the old palette after one
        # click, CertusCard alone accounting for 6 and 19 of them.
        for child in w.findChildren(QWidget):
            refresher = getattr(child, "refresh_theme", None)
            if callable(refresher):
                try:
                    refresher()
                except RuntimeError:
                    # Widget already destroyed: nothing to repaint.
                    continue

        if hasattr(w, "_apply_theme"):
            w._apply_theme()

#: What the two arrows of a tab bar say when the mouse rests on them.
TAB_SCROLL_NAMES = {"ScrollLeftButton": "Previous tabs", "ScrollRightButton": "Next tabs"}


def name_tab_scroll_buttons(root: QWidget) -> None:
    """Give a tooltip to the scroll arrows Qt adds to a tab bar whose tabs do not fit (U13).

    At 1280x720 logical (1920x1080 at 150 %) the tabs of DESIGN and INDEX SPLINE no longer fit, and Qt shows two
    arrows of its own, without a tooltip (their accessible names, « Scroll Left/Right », are Qt's and are kept).
    """
    every = [root] if isinstance(root, QTabWidget) else []
    for tabs in every + root.findChildren(QTabWidget):
        tb = tabs.tabBar()
        for arrow in (tb.findChildren(QToolButton) if tb is not None else ()):
            name = TAB_SCROLL_NAMES.get(arrow.objectName())
            if name:
                arrow.setToolTip(name)


class AutoShrinkTitleLabel(QLabel):
    """A label that shrinks its font size to prevent being cut off."""
    def __init__(self, text: str, default_size: int = 16, min_size: int = 9, color: str = CertusTheme.TEXT_MAIN, weight: int | str = 800, parent=None):
        super().__init__(text, parent)
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QSizePolicy
        
        self._default_size = default_size
        self._min_size = min_size
        self._color = color
        self._weight = weight
        self._current_rendered_size = default_size
        # Expanding, not MinimumExpanding: the hint of a wrapping label follows the shape of its text (a shorter title can
        # have a wider one), and it must not be the least this label accepts. It shrinks and wraps down to its longest word.
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setWordWrap(True)
        self._update_style(default_size)

    def _update_style(self, size: int) -> None:
        if self._current_rendered_size == size and self.styleSheet():
            return
        self._current_rendered_size = size
        self.setStyleSheet(f"font-weight: {self._weight}; color: {self._color}; font-size: {size}px; background: transparent;")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        rect = self.contentsRect()
        if rect.width() <= 0 or rect.height() <= 0:
            return
            
        current_size = self._default_size
        font = self.font()
        from PyQt6.QtGui import QFontMetrics
        
        while current_size >= self._min_size:
            font.setPixelSize(current_size)
            fm = QFontMetrics(font)
            # Use 1000 for height to simulate infinite available height during measurement
            bound = fm.boundingRect(0, 0, rect.width(), 1000, Qt.TextFlag.TextWordWrap, self.text())
            if bound.height() <= rect.height():
                break
            current_size -= 1

        # When no size fits, the loop leaves one pixel UNDER the floor: the floor is a floor (U9).
        self._update_style(max(current_size, self._min_size))

#: Minimum height of a click target, matching the suite-wide floor checked by
#: tests/ui/test_ux_button_min_height.py.
BUTTON_MIN_HEIGHT_PX = 24


class CertusLogPanel(QWidget):
    """

    Shared log panel: header with title + Copy button, and a read-only log QTextEdit.

    Use .log_text to connect to queue handler or append messages.

    """

    copied = pyqtSignal()  # type: ignore[call-arg]

    def __init__(
        self,
        title: str = "LOGS",
        visible: bool = True,
        height: int | None = None,
        parent=None,
    ) -> None:

        super().__init__(parent)

        self._panel_header = None
        self.refresh_theme()

        layout = QVBoxLayout(self)

        layout.setContentsMargins(0, 0, 0, 0)

        layout.setSpacing(0)

        header = QWidget()

        header.setFixedHeight(28)

        self._panel_header = header
        self.refresh_theme()

        hl = QHBoxLayout(header)

        hl.setContentsMargins(5, 0, 5, 0)

        lbl = QLabel(title)

        lbl.setStyleSheet(f"font-weight: bold; color: {CertusTheme.TEXT_SUB}; font-size: {Typography.BODY_LG}pt;")

        hl.addWidget(lbl)

        hl.addStretch()

        btn_copy = QPushButton(CERTUS_UI_STRINGS["copy_logs"])

        btn_copy.setToolTip("Copy all logs to clipboard")

        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)

        # The suite applies a 24 px floor to click targets. This panel predates
        # the harness that measures it, so its button stayed at 21 px in the two
        # modules that were never audited.
        btn_copy.setMinimumHeight(BUTTON_MIN_HEIGHT_PX)

        btn_copy.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {CertusTheme.PRIMARY}; font-weight: 700; padding: 2px 6px; border-radius: 8px; }} QPushButton:hover {{ color: {CertusTheme.TEXT_MAIN}; background: {CertusTheme.SURFACE_HOVER}; }}"
        )

        btn_copy.clicked.connect(self._on_copy)

        hl.addWidget(btn_copy)

        layout.addWidget(header)

        self.log_text = create_log_widget(visible=visible, height=height)

        layout.addWidget(self.log_text)

        # The flag used to reach the inner text widget only, leaving the panel
        # itself on screen: the HUB showed an empty 'PROCESS LAUNCH LOGS' header
        # while its own toggle button was unchecked.
        # 🔴 LAST, and it has to be. Qt marks as HIDDEN any child added to an
        # ALREADY VISIBLE parent, so calling this before addWidget left log_text
        # hidden inside a shown panel.
        self.setVisible(visible)

    def refresh_theme(self) -> None:
        """Re-apply the panel's own stylesheets after a theme change.

        Both sheets are f-strings evaluated once, at construction, so neither
        follows a later switch. The header is held for that reason alone.
        """
        self.setStyleSheet(f"background-color: {CertusTheme.SURFACE};")
        header = getattr(self, "_panel_header", None)
        if header is not None:
            header.setStyleSheet(
                f"background-color: {CertusTheme.SURFACE}; border-bottom: 1px solid {CertusTheme.BORDER};"
            )

    def _on_copy(self) -> None:

        text = self.log_text.toPlainText()

        if text:
            app: Any = QApplication.instance()

            if app and app.clipboard():
                app.clipboard().setText(text)

        self.copied.emit()

    def copy_to_clipboard(self) -> None:
        """Copy log content to clipboard. Emits copied after."""

        self._on_copy()

class NumericAwareItem(QTableWidgetItem):
    """Sorts numerically when both cells hold a number, alphabetically otherwise.

    Overriding __lt__ is the only approach that works. QTableWidgetItem compares
    the DisplayRole, so writing the value into Qt.ItemDataRole.EditRole does not
    change the order - and it is not even harmless: on this class Qt treats
    EditRole and DisplayRole as the SAME value, so the float silently rewrites
    what the operator sees. Measured 2026-09-04: "-12,5" started displaying as
    "-12.5", the French decimal comma gone from the screen.

    The comma is accepted on input for the same reason: CERTUS shows French
    decimals in several tables.
    """

    @staticmethod
    def _as_number(item):
        try:
            return float(item.text().strip().replace(",", "."))
        except (ValueError, AttributeError):
            return None

    def __lt__(self, other) -> bool:
        mine = self._as_number(self)
        theirs = self._as_number(other)
        if mine is None or theirs is None:
            return super().__lt__(other)
        return mine < theirs


class SortKeyItem(QTableWidgetItem):
    """A cell that sorts on the number it stands for, not on how its text is spelt.

    As text "12.00 %" comes before "5.00 %", and "--" (not measured yet) before every digit.
    The key lives in ``Qt.ItemDataRole.UserRole``. A cell with no key is a cell with no figure:
    it goes after every cell that has one, whichever way the column is sorted. Two cells with
    no key (a status column, say) compare as text, as Qt does.
    """

    def __init__(self, text: str, key: float | None = None) -> None:
        super().__init__(text)
        if key is not None:
            self.setData(Qt.ItemDataRole.UserRole, key)

    def __lt__(self, other) -> bool:
        mine = self.data(Qt.ItemDataRole.UserRole)
        theirs = other.data(Qt.ItemDataRole.UserRole)
        if mine is None and theirs is None:
            return super().__lt__(other)
        if mine is None or theirs is None:
            table = self.tableWidget()
            hdr = table.horizontalHeader() if table is not None else None
            descending = hdr is not None and hdr.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
            # Qt sorts a descending column by asking the opposite question, so the answer flips with the order to keep the empty cells last.
            return mine is None if descending else theirs is None
        return mine < theirs


class ExcelTableWidget(QTableWidget):
    """Table with copy-paste, sortable columns and draggable column borders."""

    #: Subclasses holding an ordered stack (where row order IS the physics) set
    #: this to False so the operator cannot scramble the layer sequence.
    CERTUS_ALLOW_SORTING = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Measured 2026-09-03: none of the suite's 32 main-window tables could be
        # sorted, and most had no draggable column border either.
        if self.CERTUS_ALLOW_SORTING:
            self.setSortingEnabled(True)
        header = self.horizontalHeader()
        if header is not None:
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            header.setStretchLastSection(True)

    def setItem(self, row: int, column: int, item) -> None:
        """Upgrade a plain item so the column sorts by value, not by spelling.

        Call sites build ordinary QTableWidgetItem all over the suite, and
        changing every one of them would be a large diff for a property that
        belongs to the table. Only an EXACT QTableWidgetItem is replaced: a
        subclass carries behaviour we must not drop.

        Everything the caller set is carried over, and the new item is returned
        to nobody - so a caller holding a reference to the original would be
        modifying a detached item. That is why the upgrade happens here, before
        the item is ever shown, and why the copy is exhaustive.
        """
        if type(item) is QTableWidgetItem:
            upgraded = NumericAwareItem(item.text())
            upgraded.setFlags(item.flags())
            upgraded.setTextAlignment(item.textAlignment())
            upgraded.setToolTip(item.toolTip())
            upgraded.setForeground(item.foreground())
            upgraded.setBackground(item.background())
            upgraded.setFont(item.font())
            for role in (Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1):
                value = item.data(role)
                if value is not None:
                    upgraded.setData(role, value)
            item = upgraded
        super().setItem(row, column, item)

    def setRowCount(self, rows: int) -> None:
        """Suspend sorting while the table is being refilled.

        With sorting live, inserting rows one by one reorders them mid-flight and
        the displayed table stops matching the model. Callers clear the table with
        setRowCount(0) before repopulating, so that is where we disarm it.

        Re-arming is automatic: population is synchronous, so a zero-delay timer
        fires once the caller is done. No call site has to change.
        """
        if rows == 0 and self.isSortingEnabled():
            self._certus_sorting_suspended = True
            self.setSortingEnabled(False)
            QTimer.singleShot(0, self.certus_finish_population)
        super().setRowCount(rows)

    def certus_finish_population(self) -> None:
        """Re-enable sorting after a refill. Safe to call when it was never off."""
        if getattr(self, "_certus_sorting_suspended", False):
            self._certus_sorting_suspended = False
            if self.CERTUS_ALLOW_SORTING:
                try:
                    self.setSortingEnabled(True)
                except RuntimeError:  # table already destroyed
                    logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

    def certus_lock_row_order(self) -> None:
        """Forbid sorting on this instance: its row order carries meaning.

        Call it on any table holding an optical STACK. Re-ordering layers there
        would silently describe a different filter - the row order IS the physics.
        """
        self.CERTUS_ALLOW_SORTING = False
        self.setSortingEnabled(False)

    def keyPressEvent(self, e) -> None:

        if e.matches(QKeySequence.StandardKey.Paste):
            self._paste()

        elif e.matches(QKeySequence.StandardKey.Copy):
            self._copy()

        elif e.key() == Qt.Key.Key_Delete:
            self._delete()

        else:
            super().keyPressEvent(e)

    def _paste(self) -> None:

        cb = QApplication.clipboard()
        clip = cb.text() if cb is not None else ""

        if not clip:
            return

        rows = clip.split("\n")

        r = max(0, self.currentRow())

        c = max(0, self.currentColumn())

        if r + len(rows) > self.rowCount():
            self.setRowCount(r + len(rows))

        for i, row in enumerate(rows):
            vals = row.split("\t")

            for j, v in enumerate(vals):
                if c + j < self.columnCount():
                    self.setItem(r + i, c + j, QTableWidgetItem(v.strip()))

    def _copy(self) -> None:

        sel = self.selectedRanges()

        if not sel:
            return

        s = ""

        for r in range(sel[0].topRow(), sel[0].bottomRow() + 1):
            row = []

            for c in range(sel[0].leftColumn(), sel[0].rightColumn() + 1):
                it = self.item(r, c)

                row.append(it.text() if it else "")

            s += "\t".join(row) + "\n"

        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(s)

    def _delete(self) -> None:

        for it in self.selectedItems():
            it.setText("")

    def set_data(self, headers: list[str], data: list[list[str]]) -> None:
        """Standard method to populate table data."""

        self.setColumnCount(len(headers))

        self.setHorizontalHeaderLabels(headers)

        self.setRowCount(len(data))

        for r, row in enumerate(data):
            for c, val in enumerate(row):
                self.setItem(r, c, QTableWidgetItem(str(val)))

    def export_to_excel(self, filename: str) -> bool:
        """Export table content to Excel file."""

        try:
            rows = self.rowCount()

            cols = self.columnCount()

            data = []

            headers = [
                it.text()
                for c in range(cols)
                if (it := self.horizontalHeaderItem(c)) is not None
            ]

            for r in range(rows):
                row_data = []

                for c in range(cols):
                    item = self.item(r, c)

                    row_data.append(item.text() if item else "")

                data.append(row_data)

            import pandas as pd  # here, not at the top: pandas is heavy and only this export needs it

            df = pd.DataFrame(data, columns=headers)

            from certus.utils.certus_atomic_io import atomic_excel_writer  # the whole file or the old one (L5-m4)

            with atomic_excel_writer(filename) as writer:
                df.to_excel(writer, index=False)

            return True

        except NUMERICAL_FAULT_EXCEPTIONS as e:
            import traceback

            logging.error(f"Excel export failed:{e}\n{traceback.format_exc()}")

            return False

class NumericTableWidgetItem(QTableWidgetItem):
    def __lt__(self, other) -> Any:

        try:
            return float(self.text()) < float(other.text())

        except (ValueError, TypeError):
            # Fallback to string comparison if not numeric

            return super().__lt__(other)

class DetachedPlotWindow(QMainWindow):
    closed_signal = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, plot_widget, parent=None, title="Detached Plot") -> None:

        super().__init__(parent)

        self.setWindowTitle(title)

        self.resize(1150, 780)

        self.setMinimumSize(520, 380)

        # Detached windows are reopened constantly during a session; remember
        # where the operator put them instead of recentring every time. Keyed on
        # the title so each chart keeps its own place.
        self._qs_geometry_key = f"detached/{title}/geometry"
        try:
            saved = certus_settings("CERTUS", "DetachedPlots").value(self._qs_geometry_key)
            if saved is not None:
                self.restoreGeometry(saved)
        except (RuntimeError, TypeError):
            logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

        self.plot_widget = plot_widget

        # Central widget container

        c = QWidget()

        self.setCentralWidget(c)

        lay = QVBoxLayout(c)

        lay.setContentsMargins(0, 0, 0, 0)

        lay.setSpacing(0)

        # Header with Logo (Systematic)

        lay.addWidget(create_header_logo_widget(title_text=title, logo_width=180))

        # Optional toolbar from the widget itself

        if hasattr(plot_widget, "get_toolbar"):
            tb = plot_widget.get_toolbar(self)

            if tb:
                lay.addWidget(tb)

        # The Plot Logic

        lay.addWidget(plot_widget)

        # Apply Theme

        apply_certus_theme(self)

        set_certus_window_icon(self)

    def closeEvent(self, e) -> None:

        try:
            certus_settings("CERTUS", "DetachedPlots").setValue(self._qs_geometry_key, self.saveGeometry())
        except (RuntimeError, TypeError, AttributeError):
            logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

        self.closed_signal.emit()

        super().closeEvent(e)

class SkeletonLoaderWidget(QWidget):
    """
    A premium skeleton loader widget with a smooth horizontal shimmer effect.
    Simulates loading of dashboards, charts, or tables (P0 UX action plan).
    """
    def __init__(self, parent=None, shape: str = "chart") -> None:
        super().__init__(parent)
        self.shape = shape  # "chart", "table", "dashboard", "cards"
        self._shimmer_offset = -0.5
        
        from PyQt6.QtCore import QTimeLine
        self._timeline = QTimeLine(1400, self)
        self._timeline.setFrameRange(0, 100)
        self._timeline.setLoopCount(0)  # Loop infinitely
        self._timeline.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._timeline.frameChanged.connect(self._update_shimmer)
        self._timeline.start()

    def _update_shimmer(self, frame: int) -> None:
        self._shimmer_offset = -0.5 + (frame / 100.0) * 2.0
        self.update()

    def paintEvent(self, event) -> None:
        from PyQt6.QtCore import QRectF, Qt
        from PyQt6.QtGui import QBrush, QLinearGradient, QPainter, QPainterPath
        
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        from certus.ui.certus_ui import CertusTheme
        is_dark = getattr(CertusTheme, "DARK_MODE", False)
        
        base_color = QColor("#1e293b") if is_dark else QColor("#e2e8f0")
        shimmer_color = QColor("#334155") if is_dark else QColor("#f1f5f9")
        
        w = float(self.width())
        h = float(self.height())
        
        grad = QLinearGradient(self._shimmer_offset * w, 0, (self._shimmer_offset + 0.4) * w, h)
        grad.setColorAt(0.0, base_color)
        grad.setColorAt(0.45, base_color)
        grad.setColorAt(0.5, shimmer_color)
        grad.setColorAt(0.55, base_color)
        grad.setColorAt(1.0, base_color)
        
        brush = QBrush(grad)
        painter.setBrush(brush)
        painter.setPen(Qt.PenStyle.NoPen)
        
        if self.shape == "chart":
            axis_pen = QColor("#334155") if is_dark else QColor("#cbd5e1")
            from PyQt6.QtGui import QPen
            painter.setPen(QPen(axis_pen, 1))
            painter.drawLine(40, int(h - 40), int(w - 40), int(h - 40))
            painter.drawLine(40, 40, 40, int(h - 40))
            
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(brush)
            path = QPainterPath()
            path.moveTo(40, h - 40)
            path.cubicTo(w * 0.25, h * 0.45, w * 0.5, h * 0.75, w * 0.75, h * 0.3)
            path.lineTo(w - 40, h - 40)
            path.closeSubpath()
            painter.drawPath(path)
            
        elif self.shape == "table":
            row_height = 20
            spacing = 8
            y = 15
            while y + row_height < h:
                painter.drawRoundedRect(QRectF(15, y, w * 0.2, row_height), 4, 4)
                painter.drawRoundedRect(QRectF(w * 0.25, y, w * 0.3, row_height), 4, 4)
                painter.drawRoundedRect(QRectF(w * 0.6, y, w * 0.15, row_height), 4, 4)
                painter.drawRoundedRect(QRectF(w * 0.8, y, w * 0.15 - 15, row_height), 4, 4)
                y += row_height + spacing
                
        elif self.shape == "cards":
            card_w = (w - 30) / 2
            card_h = (h - 30) / 2
            if card_w > 10 and card_h > 10:
                painter.drawRoundedRect(QRectF(10, 10, card_w, card_h), 8, 8)
                painter.drawRoundedRect(QRectF(20 + card_w, 10, card_w, card_h), 8, 8)
                painter.drawRoundedRect(QRectF(10, 20 + card_h, card_w, card_h), 8, 8)
                painter.drawRoundedRect(QRectF(20 + card_w, 20 + card_h, card_w, card_h), 8, 8)
        else:
            painter.drawRoundedRect(QRectF(10, 10, w - 20, h - 20), 8, 8)

