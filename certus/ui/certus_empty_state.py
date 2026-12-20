"""CERTUS empty-state widget (U8).

A reusable placeholder to show inside panels that have no data yet
(empty spectra list, untouched targets table, unloaded results area,
...). Conveys three things: *what* is empty, *why*, and *how to fix it*
via an optional call-to-action button.

Design
------

- **Composition**: Lucide icon (large, muted), bold title, multi-line
  description, optional primary action button.
- **Centered**: uses spacers so the content is vertically centered in
  whatever container it lives in.
- **Themeable**: reads palette colors from :class:`CertusTheme` + Lucide
  icons from :mod:`certus_icons`.
- **Lightweight**: pure QWidget, no timers, no workers.

Public API
----------

- :class:`CertusEmptyState`: the widget class.
- :func:`build_empty_state(parent, ...)`: factory returning a ready-to-
  place widget.
- :func:`attach_empty_state_to(table_view, ...)`: helper that overlays an
  empty-state on top of an empty :class:`QTableView` / :class:`QListView`
  and hides it when the model becomes non-empty.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

DEFAULT_ICON_SIZE_PX: Final[int] = 48
DEFAULT_TITLE: Final[str] = "No data yet"
DEFAULT_DESCRIPTION: Final[str] = "Load a file or create an entry to get started."


_WIDGET_CLS = None
_OVERLAYS: dict[int, object] = {}


def _build_widget_class():
    from PyQt6.QtCore import Qt, pyqtSignal
    from PyQt6.QtGui import QCursor
    from PyQt6.QtWidgets import (
        QHBoxLayout,
        QLabel,
        QPushButton,
        QSizePolicy,
        QVBoxLayout,
        QWidget,
    )

    class CertusEmptyState(QWidget):
        """Placeholder shown when a panel has nothing to display.

        Emits :attr:`action_triggered` when the optional CTA button is
        clicked.
        """

        action_triggered = pyqtSignal()

        def __init__(
            self,
            parent: QWidget | None = None,
            *,
            icon_name: str = "inbox",
            title: str = DEFAULT_TITLE,
            description: str = DEFAULT_DESCRIPTION,
            action_label: str | None = None,
            on_action: Callable[[], None] | None = None,
            icon_size_px: int = DEFAULT_ICON_SIZE_PX,
        ):
            super().__init__(parent)  # type: ignore[arg-type]
            self.setObjectName("CertusEmptyState")
            self._on_action = on_action
            self._action_btn = None
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

            outer = QVBoxLayout(self)
            outer.setContentsMargins(28, 28, 28, 28)
            outer.setSpacing(14)
            outer.addStretch(1)

            content = QWidget(self)
            content.setObjectName("empty-content")
            content.setMaximumWidth(520)
            content.setStyleSheet("#empty-content { padding: 8px 0; }")
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.setSpacing(12)

            self.setAccessibleName(title)
            self.setToolTip(description)

            # Icon
            icon_row = QHBoxLayout()
            icon_row.addStretch(1)
            icon_label = QLabel(content)
            icon_label.setObjectName("empty-icon")
            icon_label.setFixedSize(int(icon_size_px), int(icon_size_px))
            icon_label.setStyleSheet("font-size: 20px; font-weight: 600;")
            icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            try:
                from certus.ui.certus_icons import certus_icon
                from certus.ui.certus_ui import CertusTheme

                muted = getattr(CertusTheme, "TEXT_MUTED", None) or getattr(CertusTheme, "MID", "#9CA3AF")
                ico = certus_icon(icon_name, color=muted, size=int(icon_size_px))
                pix = ico.pixmap(int(icon_size_px), int(icon_size_px))
                if pix is None or pix.isNull():
                    icon_label.setText("∅")
                else:
                    icon_label.setPixmap(pix)
            except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
                icon_label.setText("∅")
            icon_row.addWidget(icon_label)
            icon_row.addStretch(1)
            content_layout.addLayout(icon_row)

            # Title
            from certus.ui.certus_theme import CertusTheme
            from certus.utils.certus_ux import Typography

            title_lbl = QLabel(title, content)
            title_lbl.setObjectName("empty-title")
            title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title_lbl.setWordWrap(True)
            title_lbl.setStyleSheet(f"#empty-title {{ color: {CertusTheme.TEXT_MAIN}; font-size: {Typography.H3}pt; font-weight: 650; }}")  # on the scale (U9): was 13 pt
            content_layout.addWidget(title_lbl)

            # Description
            desc_lbl = QLabel(description, content)
            desc_lbl.setObjectName("empty-desc")
            desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            desc_lbl.setWordWrap(True)
            desc_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            desc_lbl.setStyleSheet(f"#empty-desc {{ color: {CertusTheme.TEXT_SUB}; font-size: {Typography.BODY}pt; }}")
            content_layout.addWidget(desc_lbl)

            # Action button
            if action_label:
                btn_row = QHBoxLayout()
                btn_row.addStretch(1)
                btn = QPushButton(action_label, self)
                btn.setObjectName("empty-cta")
                # The description above the button explains what it does; without
                # it here the button is the only one in the window with no
                # tooltip. Measured 2026-09-04: wiring the empty states into RE
                # took its btn_no_tooltip from 0 to 1, and the ratchet caught it.
                btn.setToolTip(description or action_label)
                btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
                btn.setMinimumWidth(180)
                btn.clicked.connect(self._emit_action)
                btn_row.addWidget(btn)
                btn_row.addStretch(1)
                content_layout.addLayout(btn_row)
                self._action_btn = btn

            outer.addWidget(content, alignment=Qt.AlignmentFlag.AlignHCenter)
            outer.addStretch(1)

            self.setMinimumHeight(max(240, int(icon_size_px) * 4))

            # Keep labels for later refresh
            self._title_lbl = title_lbl
            self._desc_lbl = desc_lbl
            self._icon_label = icon_label
            self._icon_name = icon_name
            self._icon_size_px = int(icon_size_px)

        # -- API -------------------------------------------------------------
        def set_title(self, title: str) -> None:
            self._title_lbl.setText(title)

        def set_description(self, description: str) -> None:
            self._desc_lbl.setText(description)
            self.setToolTip(description)

        def set_action_label(self, label: str | None) -> None:
            if self._action_btn is None:
                return
            if label:
                self._action_btn.setText(label)
                self._action_btn.setVisible(True)
                self._action_btn.setEnabled(True)
            else:
                self._action_btn.setVisible(False)
                self._action_btn.setEnabled(False)

        def has_action(self) -> bool:
            return self._action_btn is not None

        # -- Internals ------------------------------------------------------
        def _emit_action(self) -> None:
            if self._on_action is not None:
                try:
                    self._on_action()
                except (RuntimeError, AttributeError, TypeError, ValueError):
                    pass
            self.action_triggered.emit()

    return CertusEmptyState


def _get_widget_cls():
    global _WIDGET_CLS
    if _WIDGET_CLS is None:
        _WIDGET_CLS = _build_widget_class()
    return _WIDGET_CLS


# =============================================================================
# Public API
# =============================================================================


def build_empty_state(
    parent=None,
    *,
    icon_name: str = "inbox",
    title: str = DEFAULT_TITLE,
    description: str = DEFAULT_DESCRIPTION,
    action_label: str | None = None,
    on_action: Callable[[], None] | None = None,
    icon_size_px: int = DEFAULT_ICON_SIZE_PX,
):
    """Return a new :class:`CertusEmptyState` widget.

    Returns ``None`` if Qt is unavailable (never for PyQt6 environments).
    """
    Widget = _get_widget_cls()
    return Widget(
        parent,
        icon_name=icon_name,
        title=title,
        description=description,
        action_label=action_label,
        on_action=on_action,
        icon_size_px=icon_size_px,
    )


def attach_empty_state_to(
    view,
    *,
    icon_name: str = "inbox",
    title: str = DEFAULT_TITLE,
    description: str = DEFAULT_DESCRIPTION,
    action_label: str | None = None,
    on_action: Callable[[], None] | None = None,
):
    """Overlay an empty-state widget on a :class:`QAbstractItemView`.

    Automatically toggled visible/hidden by watching the model's row
    count. Returns the overlay widget (or ``None`` on failure).
    """
    if view is None:
        return None
    try:
        from PyQt6.QtCore import QEvent, QObject
    except ImportError:
        return None

    overlay = build_empty_state(
        view,
        icon_name=icon_name,
        title=title,
        description=description,
        action_label=action_label,
        on_action=on_action,
    )
    if overlay is None:
        return None
    overlay.setGeometry(0, 0, view.width(), view.height())

    class _Watcher(QObject):
        def __init__(self, v, ov):
            super().__init__(v)
            self._view = v
            self._overlay = ov
            v.installEventFilter(self)

            # Follow the MODEL, not the window size. Resize was the only trigger,
            # so between two resizes the overlay said whatever it last said.
            # Measured 2026-09-04, and the first line is the serious one:
            #     attach (0 row)  -> overlay visible = True
            #     setRowCount(5)  -> overlay visible = True   <- HIDES the data
            #     a resize        -> overlay visible = False
            #     setRowCount(0)  -> overlay visible = False  <- should return
            # A panel just filled with results stayed covered by a card saying
            # there was nothing to show.
            try:
                model = v.model()
                if model is not None:
                    model.rowsInserted.connect(self._sync)
                    model.rowsRemoved.connect(self._sync)
                    model.modelReset.connect(self._sync)
                    model.layoutChanged.connect(self._sync)
            except (AttributeError, RuntimeError, TypeError):
                # A view without a usable model keeps the resize-only behaviour.
                # This module imports no logger, and adding one for a defensive
                # branch would be more noise than signal.
                pass

            self._sync()

        def eventFilter(self, obj, event):
            if obj is self._view and event.type() == QEvent.Type.Resize:
                self._overlay.setGeometry(0, 0, self._view.width(), self._view.height())
                self._sync()
            return False

        def _sync(self):
            # Connecting to the model's signals means this slot can fire AFTER
            # the view is destroyed: Qt keeps the connection alive through the
            # model. Reading self._view.model() then raises
            # "wrapped C/C++ object ... has been deleted", which Qt prints as an
            # unhandled traceback on every teardown. Found 2026-09-05, caused by
            # the very connections added just above.
            try:
                model = self._view.model() if self._view is not None else None
            except RuntimeError:
                return
            empty = True
            try:
                empty = (model is None) or model.rowCount() == 0
            except (AttributeError, RuntimeError, TypeError):
                empty = True
            # Same reasoning as the model read above: the overlay can be gone
            # before its watcher stops being called.
            try:
                self._overlay.setVisible(bool(empty))
                if empty:
                    self._overlay.raise_()
            except RuntimeError:
                return

    watcher = _Watcher(view, overlay)
    _OVERLAYS[id(view)] = (overlay, watcher)

    _overlay_key = id(view)  # frozen now: the view is gone when the callback runs

    def _drop_overlay(*_args, key=_overlay_key):
        _OVERLAYS.pop(key, None)

    try:
        view.destroyed.connect(_drop_overlay)
    except (AttributeError, RuntimeError, TypeError):
        pass
    return overlay


#: The object name of the card laid over an empty plot; scripts/audit_ux_certus.py::empty_plots looks for it.
PLOT_EMPTY_STATE_NAME: Final[str] = "plot-empty-state"


def plot_has_data(plot_widget) -> bool:
    """True when a data item of the pyqtgraph plot holds at least one point."""
    try:
        items = plot_widget.getPlotItem().listDataItems()
    except (AttributeError, RuntimeError):
        return False
    for item in items:
        try:
            x = item.getData()[0] if hasattr(item, "getData") else None
        except (AttributeError, RuntimeError, TypeError, ValueError):
            x = None
        if x is not None and len(x) > 0:
            return True
    return False


def attach_plot_empty_state(
    plot_widget,
    *,
    icon_name: str = "line-chart",
    title: str = DEFAULT_TITLE,
    description: str = DEFAULT_DESCRIPTION,
):
    """Lay a card that says what to do over an empty pyqtgraph plot, and lift it as soon as a curve holds data (U10).

    An empty plot showed its axes from 0 to 1 and nothing else (constat C1 of the corridor plan). The card follows
    the DATA, like the overlay of a table follows its model: items added or removed, and every `setData` of a curve.
    It lets the mouse through. Returns the card, or None.
    """
    if plot_widget is None or not hasattr(plot_widget, "getPlotItem"):
        return None
    try:
        from PyQt6.QtCore import QEvent, QObject, Qt
    except ImportError:
        return None

    overlay = build_empty_state(plot_widget, icon_name=icon_name, title=title, description=description)
    if overlay is None:
        return None
    overlay.setObjectName(PLOT_EMPTY_STATE_NAME)
    # Centred at its natural width, the wrapping description was given the height of two lines for three, and lost
    # the last one ("... Calculate Field (F5)." read "... Calculate", FIELD, 2026-11-13). Wider, it takes two, measured right.
    overlay._desc_lbl.setMinimumWidth(320)
    overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    plot_item = plot_widget.getPlotItem()

    class _PlotWatcher(QObject):
        def __init__(self):
            super().__init__(plot_widget)
            plot_widget.installEventFilter(self)
            for item in plot_item.listDataItems():
                self._follow(item)
            for name in ("addItem", "removeItem", "clear", "clearPlots"):
                original = getattr(plot_item, name, None)
                if callable(original):
                    setattr(plot_item, name, self._wrap(original))
            self._sync()

        def _wrap(self, original):
            def wrapped(*args, **kwargs):
                result = original(*args, **kwargs)
                for arg in args:
                    self._follow(arg)
                self._sync()
                return result

            return wrapped

        def _follow(self, item):
            signal = getattr(item, "sigPlotChanged", None)
            if signal is not None:
                try:
                    signal.connect(self._sync)
                except (RuntimeError, TypeError):
                    pass

        def eventFilter(self, obj, event):
            if obj is plot_widget and event.type() == QEvent.Type.Resize:
                self._sync()
            return False

        def _sync(self, *_args):
            try:
                overlay.setGeometry(0, 0, plot_widget.width(), plot_widget.height())
                empty = not plot_has_data(plot_widget)
                overlay.setVisible(empty)
                if empty:
                    overlay.raise_()
            except RuntimeError:  # the plot or the card was destroyed first
                return

    overlay._certus_watcher = _PlotWatcher()
    return overlay


def detach_empty_state_from(view) -> bool:
    """Remove a previously installed overlay. Returns True on success."""
    if view is None:
        return False
    entry: Any = _OVERLAYS.pop(id(view), None)
    if entry is None:
        return False
    overlay, _watcher = entry
    try:
        overlay.setParent(None)
        overlay.deleteLater()
    except (AttributeError, RuntimeError, TypeError):
        pass
    return True


__all__ = [
    "DEFAULT_DESCRIPTION",
    "DEFAULT_ICON_SIZE_PX",
    "DEFAULT_TITLE",
    "attach_empty_state_to",
    "build_empty_state",
    "detach_empty_state_from",
]
