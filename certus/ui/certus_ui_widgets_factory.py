"""


CERTUS UI - Shared User Interface Components


============================================


Part of CERTUS Suite (Harmonized Architecture 2026)


Contains:


P0 boundary: this module is the shared UI foundation. Keep visual primitives,
shared dialogs, runtime helpers, and worker utilities clearly separated; avoid
adding feature-specific business logic here.


- CertusTheme (Colors, Fonts)


- Custom Widgets (FlashyCard, WelcomeGuide, Headers)


- specialized Plot Widgets (CertusScientificPlot)


- Threading & Worker Utilities


- Application Initialization Helpers


Domain map:
- Theme/design tokens: `CertusTheme`, stylesheet and plot style helpers.
- Visual components: cards, status pills, steppers, plot/table widgets and empty states.
- Runtime helpers: application initialization, exception handling, workers and shortcuts.
- IO/export helpers: file dialogs, last-directory persistence, clipboard and Excel/TSV export.


"""

__all__ = [
    "OPENPYXL_AVAILABLE",
    # Pro UX Design System components
    # Threading
    # App Base
    # Utilities
    # Re-exports from certus.core.certus_core
    # Flags
    "SVG_AVAILABLE",
    # Theme
    "CertusTheme",
    "SplitterCapper",
    "attach_splitter_capper",
    "create_flashy_grid",
    # Widgets
    # Factory Functions
    "create_header_logo_widget",
    "create_help_button",
    "create_info_icon",
    "create_log_widget",
    "create_styled_button",
    "open_documentation",
]


import functools
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=RuntimeWarning, message="overflow encountered in cast", module="pyqtgraph")



from typing import Any

# PyQtGraph ViewBox vs NumPy/Python 3.14  cosmetic RuntimeWarning on cast (any emitting module)


warnings.filterwarnings(
    "ignore",
    message=r"overflow encountered in cast",
    category=RuntimeWarning,
)


from PyQt6.QtCore import (
    QEvent,
    QObject,
    QSize,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStyle,
    QTextEdit,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

# Check optional dependencies
# Import Core
from certus.core.certus_core import (
    get_resource_path,
)
from certus.ui.certus_qt_svg import SVG_AVAILABLE

if SVG_AVAILABLE:
    from PyQt6.QtSvgWidgets import QSvgWidget


# OPENPYXL_AVAILABLE imported from certus.core.certus_core (Single Source of Truth)


from certus.core.certus_core import OPENPYXL_AVAILABLE
from certus.ui.certus_theme import CertusTheme
from certus.ui.certus_ui_utils import open_documentation
from certus.utils.certus_ux import ClickTarget, Typography

# =============================================================================






def create_flashy_grid(cards: list) -> QWidget:
    """

    Creates a standardized 2x2 grid for FlashyCards (Why CERTUS? tab).

    Args:

        cards: List of 4 FlashyCard widgets.

    """

    w = QWidget()

    layout = QGridLayout(w)

    layout.setSpacing(20)

    layout.setContentsMargins(30, 30, 30, 30)

    if len(cards) >= 1:
        layout.addWidget(cards[0], 0, 0)

    if len(cards) >= 2:
        layout.addWidget(cards[1], 0, 1)

    if len(cards) >= 3:
        layout.addWidget(cards[2], 1, 0)

    if len(cards) >= 4:
        layout.addWidget(cards[3], 1, 1)

    return w

def create_log_widget(visible: bool = False, height: int | None = None) -> QTextEdit:
    """

    Creates a standardized log text widget.

    Args:

        visible: Initial visibility state.

        height: Optional max height.

    Returns:

        Configured QTextEdit

    """

    log_text = QTextEdit()

    log_text.setReadOnly(True)

    doc = log_text.document()
    if doc is not None:
        doc.setMaximumBlockCount(5000)

    log_text.setStyleSheet(CertusTheme.get_log_stylesheet())

    log_text.setVisible(visible)

    if height:
        log_text.setMaximumHeight(height)

    return log_text

def create_header_logo_widget(
    title_text: str | None = None,
    subtitle_text: str | None = None,
    module_name: str | None = None,
    logo_width: int = 180,
    **kwargs,
) -> QWidget:

    w = QWidget()
    w.setMinimumHeight(60)
    w.setObjectName("CertusHeader")
    w.setStyleSheet(
        f"#CertusHeader {{ background: {CertusTheme.SURFACE}; border-bottom: 1px solid {CertusTheme.BORDER}; }}"
    )
    layout = QHBoxLayout(w)
    layout.setContentsMargins(18, 8, 18, 8)

    # Logo (compact lockup in narrow headers so the acronym never blurs; falls back to full certus.svg)
    compact_path = get_resource_path("assets/brand/certus_compact.svg")
    logo_path = compact_path if Path(compact_path).exists() else get_resource_path("certus.svg")
    if SVG_AVAILABLE and Path(logo_path).exists():
        from certus.ui.certus_icons import set_themed_logo

        logo = QSvgWidget()
        set_themed_logo(logo, logo_path)  # its words follow the theme (audit A10, U13)
        # `logo_width` is the size it takes when there is room; the header may give some back before the panel
        # that holds it has to clip a button (measured 2026-10-02: a fixed logo made the header 442-453 px wide).
        logo.setMaximumSize(logo_width, 40)
        logo.setMinimumSize(int(logo_width * 0.45), 22)
        layout.addWidget(logo)
    else:
        lbl = QLabel("CERTUS")
        lbl.setStyleSheet(f"font-weight: 800; color: {CertusTheme.PRIMARY}; font-size: 20px;")
        layout.addWidget(lbl)

    # The header sits at the top of the control panel and sets its minimum width. The Help button is 60 px
    # (ClickTarget.MIN_WIDTH) where it was 45, and the header gives the 15 px back by the space after the logo,
    # 5 px where it was 20, so that the panel is not wider (left_min_px of tests/ui/ux_baseline*.json).
    if title_text:
        from certus.ui.certus_ui_widgets_utils import AutoShrinkTitleLabel
        layout.addSpacing(5)
        vbox = QVBoxLayout()
        vbox.setSpacing(0)
        vbox.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        
        lbl_title = AutoShrinkTitleLabel(
            title_text, 
            default_size=16, 
            # Floors in px. 9 and 8 px painted METAL's header at 6.0 and 5.2 pt, under the smallest size of the scale
            # (Typography.CAPTION, 8 pt; measured 2026-11-13). 12 px is 9 pt, 11 px is 8 pt: below, the label wraps.
            min_size=12,
            color=CertusTheme.TEXT_MAIN, 
            weight=800
        )
        vbox.addWidget(lbl_title)

        if subtitle_text:
            lbl_sub = AutoShrinkTitleLabel(
                subtitle_text, 
                default_size=12, 
                min_size=11,
                color=CertusTheme.TEXT_SUB, 
                weight=500
            )
            vbox.addWidget(lbl_sub)

        layout.addLayout(vbox)

    layout.addStretch()

    if module_name:
        # Help Button

        btn_help = QToolButton()

        btn_help.setText("Help")
        btn_help.setToolTip(f"Open documentation for {module_name} (F1)")
        # Window chrome must not hold the keyboard focus. Measured 2026-09-05:
        # this button was the FIRST focusable widget of every window, so pressing
        # Space on a freshly opened module opened the documentation, and the tab
        # chain started here instead of at the first field. F1 and the mouse
        # still reach it.
        btn_help.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_help.setProperty("certus_chrome", True)

        app_style = QApplication.style()
        if app_style is not None:
            btn_help.setIcon(app_style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxQuestion))

        btn_help.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)

        btn_help.setFixedSize(ClickTarget.MIN_WIDTH, 45)

        btn_help.setIconSize(QSize(18, 18))

        btn_help.setStyleSheet(f"""

            QToolButton {{

                background: transparent;

                border: none;

                color: {CertusTheme.TEXT_SUB};

                font-size: {Typography.BODY}pt;

            }}

            QToolButton:hover {{

                background: {CertusTheme.SURFACE_HOVER};

                border-radius: 4px;

                color: {CertusTheme.PRIMARY};

            }}

        """)

        btn_help.clicked.connect(functools.partial(open_documentation, module_name))

        layout.addWidget(btn_help)

    return w

def create_styled_button(text: str, variant: str = "primary", icon: QIcon | None = None, parent=None) -> QPushButton:
    """Creates a standardized styled button."""

    btn = QPushButton(text, parent)

    if icon:
        btn.setIcon(icon)

    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    btn.setStyleSheet(CertusTheme.get_button_style(variant))

    return btn

def create_workflow_hint(steps: list[str]) -> QLabel:
    """The static guide of a window's workflow: its steps, numbered and joined by arrows, in the hint style (U7, B1).

    DESIGN, RE, METAL and STRAT wrote it by hand, with two separators (arrows, middle dots) and three styles. It guides,
    it does not follow the progress: INDEX SPLINE's `CertusStepper` is a navigation control, another component.
    """
    label = QLabel("  →  ".join(f"{number} {step}" for number, step in enumerate(steps, 1)))
    label.setWordWrap(True)
    label.setStyleSheet(CertusTheme.get_hint_text_style())
    return label


class InfoButton(QPushButton):
    """A "?" that shows the help of its field on a click, on Enter and on Space, not only on hover.

    The METAL field helps took the keyboard focus and had no receiver of `clicked`, and were 16 or 20 px wide
    (UX audit 2026-11-18, item 4): the keyboard reached a button that said nothing, and the mouse barely hit it.
    """

    #: The side of the active area: at least the 24 px of a pointer target (WCAG 2.5.8).
    SIDE_PX = 28

    def __init__(self, tooltip: str, parent=None) -> None:
        super().__init__("?", parent)
        self.setToolTip(tooltip)
        self.setAccessibleName("Help")
        self.setAccessibleDescription(tooltip)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self.SIDE_PX, self.SIDE_PX)
        self.clicked.connect(self.show_help)

    def show_help(self) -> None:
        QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()), self.toolTip(), self)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


def create_info_icon(tooltip: str, parent=None) -> QPushButton:
    """A "?" field help: a 28 px target that shows ``tooltip`` on hover, click, Enter and Space."""

    btn = InfoButton(tooltip, parent)

    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    # A sheet's min-height outranks setFixedSize: the theme's button height (44 px) made the 16 px "?" a 16 x 44
    # bar that ran over the next row. The sheet itself holds the side.
    side = InfoButton.SIDE_PX - 2  # the 1 px border on each side

    btn.setStyleSheet(f"""

        QPushButton {{

            background: {CertusTheme.SURFACE_HOVER};

            color: {CertusTheme.TEXT_SUB};

            border-radius: 14px;

            min-width: {side}px;

            max-width: {side}px;

            min-height: {side}px;

            max-height: {side}px;

            padding: 0px;

            font-weight: bold;

            border: 1px solid {CertusTheme.BORDER};

        }}

        QPushButton:hover {{

            background: {CertusTheme.INFO};

            color: {CertusTheme.INFO_LABEL};

            border-color: {CertusTheme.INFO};

        }}

    """)

    return btn

def create_help_button(module_name: str) -> QToolButton:

    btn = QToolButton()

    btn.setText("?")

    # Chrome, like the "Help" button above: reachable by F1 and by the mouse,
    # never by default focus.
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setProperty("certus_chrome", True)

    btn.setFixedSize(24, 24)

    btn.setStyleSheet(f"""

        QToolButton {{

            background: {CertusTheme.SECONDARY}; color: {CertusTheme.SECONDARY_LABEL}; border-radius: 12px; font-weight: bold;

        }}

        QToolButton:hover {{ background: {CertusTheme.PRIMARY}; color: {CertusTheme.PRIMARY_TEXT}; }}

    """)

    btn.clicked.connect(functools.partial(open_documentation, module_name))

    return btn

def create_styled_label(text: str, style: str = "normal", color: str | None = None, parent=None) -> QLabel:
    """Creates a styled label (Ported from HUB for DRY)."""

    lbl = QLabel(text, parent)

    font_size = CertusTheme.FONT_SIZE_BASE

    weight = QFont.Weight.Normal

    if style == "bold":
        weight = QFont.Weight.Bold

        font_size += 2

    elif style == "subtitle":
        weight = QFont.Weight.Medium

    lbl.setFont(QFont(CertusTheme.FONT_FAMILY.split(",")[0].strip("'"), font_size, weight))

    if color:
        lbl.setStyleSheet(f"color: {color};")

    return lbl

def create_colored_label(text: str, color: str, font_size: int = 11, weight: int = 50) -> QLabel:
    """Creates a simple colored label with custom font specs."""

    lbl = QLabel(text)

    lbl.setFont(QFont(CertusTheme.FONT_FAMILY.split(",")[0].strip("'"), font_size, weight))

    if color:
        lbl.setStyleSheet(f"color: {color};")

    return lbl

def create_top_actions_bar(
    parent,
    save_func,
    load_func,
    export_func=None,
    help_func=None,
    action_tooltips: dict[str, str] | None = None,
) -> QWidget:
    """Creates a standardized top action bar with Save, Load, and optional Export/Help buttons.

    Args:

        parent: Parent widget (usually self)

        save_func: Callback for Save

        load_func: Callback for Load

        export_func: Callback for Export (optional)

        help_func: Callback for Help (optional)

        action_tooltips: Optional overrides for button tooltips (keys: Save, Load, Export, Help).

    Returns:

        QWidget: The action bar widget"""

    container = QWidget()

    layout = QHBoxLayout(container)

    layout.setContentsMargins(10, 5, 10, 5)

    layout.setSpacing(5)

    def _create_btn(text, func, icon, tooltip) -> Any:

        btn = QPushButton(text)

        btn.setIcon(parent.style().standardIcon(icon))

        btn.setToolTip(tooltip)

        btn.clicked.connect(func)

        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Chrome, like the help button and the theme toggle. Measured 2026-09-05:
        # once Help stopped taking the focus, it fell on THIS bar - 'Save' in
        # DESIGN and FIELD, 'Export' in RE - so Space still fired an action the
        # operator had not chosen. Ctrl+S / Ctrl+O / Ctrl+E and the mouse reach
        # these; the tab chain should start at the first field instead.
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setProperty("certus_chrome", True)
        btn.setMinimumWidth(ClickTarget.MIN_WIDTH)

        btn.setStyleSheet(f"""
            QPushButton {{
                background: {CertusTheme.SURFACE};
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 10px;
                padding: 6px 10px;
                color: {CertusTheme.TEXT_SUB};
                font-size: {Typography.BODY_LG}pt;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background: {CertusTheme.SURFACE_HOVER};
                color: {CertusTheme.PRIMARY};
                border-color: {CertusTheme.PRIMARY};
            }}
            QPushButton:pressed {{
                background: {CertusTheme.BORDER};
            }}
        """)

        return btn

    _tip_default: dict[str, str] = {
        "Save": "Save current configuration to a file.",
        "Load": "Load configuration from a file.",
        "Export": "Export current results.",
        "Help": "Open documentation for this module.",
    }

    if action_tooltips:
        _tip_default.update({k: v for k, v in action_tooltips.items() if v})

    # Define buttons configuration

    # (Text, Callback, Icon, ToolTip key)

    btns = [
        ("Save", save_func, QStyle.StandardPixmap.SP_DialogSaveButton, "Save"),
        ("Load", load_func, QStyle.StandardPixmap.SP_DialogOpenButton, "Load"),
    ]

    if export_func:
        btns.append(("Export", export_func, QStyle.StandardPixmap.SP_DialogApplyButton, "Export"))

    # No "Help" here: the window chrome already carries one, reachable by F1,
    # and it opens the SAME documentation. Two buttons with one word for one
    # destination left the operator guessing which was broken.

    for text, func, icon, tip_key in btns:
        if func:  # Only add if callback provided
            layout.addWidget(_create_btn(text, func, icon, _tip_default.get(tip_key, "")))

    layout.addStretch()

    return container


class SplitterCapper(QObject):
    """Caps the left control panel of a horizontal QSplitter at a relative fraction of the window."""

    def __init__(self, splitter: QSplitter, max_ratio: float = 0.34, parent: QObject | None = None) -> None:
        super().__init__(parent or splitter)
        self.splitter = splitter
        self.max_ratio = max_ratio

    def eventFilter(self, obj: QObject, event: Any) -> bool:
        if obj is self.splitter and event.type() in (QEvent.Type.Paint, QEvent.Type.LayoutRequest):
            win = self.splitter.window()
            if getattr(win, "_layout_restored_from_settings", False):
                return False
            sizes = self.splitter.sizes()
            total = sum(sizes)
            if total > 0:
                cap = int(total * self.max_ratio)
                lp = self.splitter.widget(0)
                floor = max(lp.minimumSizeHint().width(), 0) if lp is not None else 0
                target = max(cap, floor)
                if sizes and sizes[0] > target:
                    self.splitter.setSizes([target, total - target])
        return False


def attach_splitter_capper(splitter: QSplitter, max_ratio: float = 0.34) -> SplitterCapper:
    """Installs a SplitterCapper on the given splitter to enforce plot area >= 65% on compact displays."""
    capper = SplitterCapper(splitter, max_ratio=max_ratio, parent=splitter)
    splitter.installEventFilter(capper)
    return capper


class CertusBooleanField(QCheckBox):
    """A check box that reads and writes like the text field it replaces.

    Seven STRAT settings were on/off switches typed into a text box labelled
    "(0/1)". Nothing stopped an operator entering 2, "oui", or a blank.

    Swapping in a plain ``QCheckBox`` would have been worse: the settings layer
    reads every widget through ``.text()``, and a check box returns its LABEL
    there. The engine would have silently fallen back to a default while the
    screen showed the operator's choice. This subclass therefore keeps the
    ``.text()`` / ``.setText()`` contract, in "1" / "0" form.

    It also re-emits ``textChanged``: the machine-model card recomputes its
    summary on every keystroke so that what the screen shows is what the run
    will do, and a widget without that signal breaks the window at build time.
    """

    textChanged = pyqtSignal(str)  # type: ignore[call-arg]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.toggled.connect(self._emit_text_changed)

    def _emit_text_changed(self, _checked: bool = False) -> None:
        self.textChanged.emit(self.text())

    def text(self) -> str:  # Qt override
        return "1" if self.isChecked() else "0"

    def setText(self, value) -> None:  # Qt override
        raw = str(value).strip().lower()
        self.setChecked(raw not in ("", "0", "false", "no", "off"))

    def setReadOnly(self, read_only) -> None:
        """QLineEdit compatibility: a read-only switch cannot be toggled.

        Callers disable settings this way; a check box has no read-only mode,
        so the equivalent is to stop accepting input.
        """
        self.setEnabled(not bool(read_only))
