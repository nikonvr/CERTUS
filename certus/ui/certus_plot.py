__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

import functools
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import pyqtgraph as pg
import pyqtgraph.exporters
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS
from certus.ui.certus_ui_utils import notify
from certus.utils.certus_atomic_io import atomic_open
from certus.utils.certus_ux import ClickTarget
from certus.utils.errors import describe_error

# Late imports from certus.utils.certus_export in methods to avoid circular dependency

# Avoid circular dependencies by lazy loading if needed, but since CertusTheme is defined early in certus_ui, it should be safe.


@functools.lru_cache(maxsize=1)
def get_plot_style_config() -> dict:
    """Return current theme-based config for plot styling (background, text color, grid)."""

    from certus.ui.certus_ui import CertusTheme

    return {
        "background": getattr(CertusTheme, "SURFACE", "#ffffff"),
        "text_color": getattr(CertusTheme, "TEXT_MAIN", "#212529"),
        "grid_alpha": 0.15,
        "axis_width": 1,
    }


@functools.lru_cache(maxsize=1)
def get_plot_theme_palette() -> tuple[str, str, str, str, str, str]:
    from certus.ui.certus_ui import CertusTheme

    dark_mode = bool(getattr(CertusTheme, "DARK_MODE", False))
    bg_color = "rgba(15, 23, 42, 0.95)" if dark_mode else "rgba(255, 255, 255, 0.95)"
    text_color = "#e2e8f0" if dark_mode else "#1e293b"
    border_color = "#334155" if dark_mode else "#cbd5e1"
    primary_color = getattr(CertusTheme, "PRIMARY", "#1e3a8a")
    font_family = str(getattr(CertusTheme, "FONT_FAMILY", "Inter, sans-serif")).split(",")[0].strip("'")
    return bg_color, text_color, border_color, primary_color, font_family, str(dark_mode)


def apply_certus_plot_style(plot) -> None:
    """
    Apply CERTUS theme to a single pyqtgraph PlotWidget or similar.
    Use for new plots and when theme changes.
    """
    cfg = get_plot_style_config()
    plot.setBackground(cfg["background"])
    text_color = cfg["text_color"]
    axis_pen = pg.mkPen(color=text_color, width=cfg.get("axis_width", 1))

    if hasattr(plot, "getAxis"):
        for axis_name in ["bottom", "left", "right", "top"]:
            axis = plot.getAxis(axis_name)
            if axis:
                axis.setPen(axis_pen)
                axis.setTextPen(text_color)

    plot_item = getattr(plot, "getPlotItem", lambda: None)()
    if plot_item and getattr(plot_item, "titleLabel", None):
        tl = plot_item.titleLabel
        if hasattr(tl, "setColor"):
            tl.setColor(text_color)


def apply_theme_to_plots(plots: list) -> None:
    """Apply current CertusTheme colors to pyqtgraph plots."""
    for plot in plots:
        if plot is not None:
            apply_certus_plot_style(plot)


def sanitize_xy_for_plot(x, y) -> tuple[np.ndarray, np.ndarray]:
    """
    Keep only finite (x, y) pairs.
    Avoids NaN/Inf in PyQtGraph (autoRange, Python 3.14 + round(nan), etc.).
    """
    x = np.asarray(x, dtype=float).reshape(-1)
    y = np.asarray(y, dtype=float).reshape(-1)
    n = min(int(x.size), int(y.size))
    if n == 0:
        return np.array([], dtype=float), np.array([], dtype=float)
    x = x[:n].copy()
    y = y[:n].copy()
    m = np.isfinite(x) & np.isfinite(y) & (np.abs(x) < 1e15) & (np.abs(y) < 1e15)
    return x[m], y[m]


def plot_widget_plot_finite(widget, x, y, **kwargs):
    """Equivalent to PlotWidget.plot after cleaning; uses shared add_curve when available."""
    xf, yf = sanitize_xy_for_plot(x, y)
    if xf.size == 0:
        return None
    name = kwargs.get("name", "")
    if hasattr(widget, "add_curve") and callable(widget.add_curve):
        color = kwargs.pop("color", kwargs.pop("pen", "#1e3a8a"))
        width = int(kwargs.pop("width", 2))
        style = kwargs.pop("style", Qt.PenStyle.SolidLine)
        return widget.add_curve(xf, yf, name=name, color=color, width=width, style=style, animate=False)
    return widget.plot(xf, yf, **kwargs)


class CertusScientificPlot(pg.PlotWidget):
    """CERTUS styled PyQtGraph plot widget with smart cursor tracking.

    Features:
    - Automatic CERTUS theme styling (colors, fonts, grid)
    - Interactive cursor with crosshair and value display
    - Curve tracking with tooltips
    - Detach to new window (Ctrl+D)
    - Right-click context menu for export
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        title: str = "",
        y_label: str = "",
        x_label: str = "",
        axisItems: dict | None = None,
        **kwargs,
    ):
        from certus.ui.certus_ui import (
            CertusTheme,
        )

        super().__init__(parent, axisItems=axisItems, **kwargs)
        self._certus_init_title: str = str(title or "")
        if "clear" in self.__dict__:
            del self.clear

        apply_certus_plot_style(self)
        self.showGrid(x=True, y=True, alpha=get_plot_style_config().get("grid_alpha", 0.15))
        self.plotItem.setTitle(title, color=CertusTheme.PRIMARY, size="12pt")
        self.plotItem.setLabels(left=y_label, bottom=x_label)

        self._install_crosshair_overlay()
        self._apply_sensible_empty_range()

        self._tracked_curves: list[Any] = []
        self._certus_crosshair_label_fn: Callable[[float, Any, float], str] | None = None
        self._certus_crosshair_vertical_only: bool = False
        self._certus_mouse_moved_hook: Callable[[Any, Any, float, float, Any], None] | None = None

        self.proxy = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=60, slot=self._on_mouse_move)
        self._curves: dict[str, pg.PlotDataItem] = {}

        self._detach_shortcut = QShortcut(QKeySequence("Ctrl+Shift+D"), self)
        self._detach_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._detach_shortcut.activated.connect(self._on_detach_shortcut)

        self._copy_excel_shortcut = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._copy_excel_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._copy_excel_shortcut.activated.connect(self._on_copy_excel_shortcut)

        # Ctrl+Shift+B, not Ctrl+Shift+P: the latter is the suite-wide command
        # palette (CertusBaseApp._finalize_init). Two shortcuts sharing one
        # sequence make Qt emit activatedAmbiguously and run NEITHER, so while
        # the focus sat inside a plot both the palette and this export were dead.
        self._copy_pub_shortcut = QShortcut(QKeySequence("Ctrl+Shift+B"), self)
        self._copy_pub_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._copy_pub_shortcut.activated.connect(self._on_copy_publication_shortcut)

        self.customContextMenuRequested.connect(self._show_context_export_menu)
        self._has_auto_ranged_on_show_x = False
        self._has_auto_ranged_on_show_y = False
        self_any: Any = self
        self_any.setXRange = self._custom_setXRange
        self_any.setYRange = self._custom_setYRange
        self_any.setRange = self._custom_setRange

    @property
    def _has_auto_ranged_on_show(self) -> bool:
        return self._has_auto_ranged_on_show_x or self._has_auto_ranged_on_show_y

    @_has_auto_ranged_on_show.setter
    def _has_auto_ranged_on_show(self, val: bool) -> None:
        self._has_auto_ranged_on_show_x = val
        self._has_auto_ranged_on_show_y = val

    def _custom_setXRange(self, *args, **kwargs) -> None:
        self.plotItem.setXRange(*args, **kwargs)
        self._has_auto_ranged_on_show_x = True

    def _custom_setYRange(self, *args, **kwargs) -> None:
        self.plotItem.setYRange(*args, **kwargs)
        self._has_auto_ranged_on_show_y = True

    def _custom_setRange(self, *args, **kwargs) -> None:
        self.plotItem.setRange(*args, **kwargs)
        self._has_auto_ranged_on_show_x = True
        self._has_auto_ranged_on_show_y = True

    def setXRange(self, *args, **kwargs) -> None:
        self._custom_setXRange(*args, **kwargs)

    def mouseDoubleClickEvent(self, event) -> None:
        """Left double-click to reset the scale instantly (autoRange)."""
        if event.button() == Qt.MouseButton.LeftButton:
            try:
                self.plotItem.autoRange()
                event.accept()
                return
            except Exception:
                logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        super().mouseDoubleClickEvent(event)

    def setYRange(self, *args, **kwargs) -> None:
        self._custom_setYRange(*args, **kwargs)

    def setRange(self, *args, **kwargs) -> None:
        self._custom_setRange(*args, **kwargs)

    def has_data(self) -> bool:
        for item in self.plotItem.items:
            if isinstance(item, (pg.PlotDataItem, pg.PlotCurveItem, pg.ScatterPlotItem)):
                if hasattr(item, "getData"):
                    try:
                        xData, _yData = item.getData()
                        if xData is not None and len(xData) > 0:
                            return True
                    except Exception:
                        logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        return False

    def _trigger_auto_range(self) -> None:
        if not self.has_data():
            return
        vb = self.getViewBox()
        if vb is not None:
            auto_x = not getattr(self, "_has_auto_ranged_on_show_x", False)
            auto_y = not getattr(self, "_has_auto_ranged_on_show_y", False)
            if auto_x and auto_y:
                vb.autoRange()
                self._has_auto_ranged_on_show_x = True
                self._has_auto_ranged_on_show_y = True
            elif auto_x or auto_y:
                bounds = vb.childrenBounds()
                if bounds is not None:
                    x_range, y_range = bounds
                    if auto_x and x_range is not None and x_range[0] is not None and x_range[1] is not None:
                        vb.setXRange(x_range[0], x_range[1], padding=None)
                        self._has_auto_ranged_on_show_x = True
                    if auto_y and y_range is not None and y_range[0] is not None and y_range[1] is not None:
                        vb.setYRange(y_range[0], y_range[1], padding=None)
                        self._has_auto_ranged_on_show_y = True

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self._trigger_auto_range()

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self._has_auto_ranged_on_show = False

    def plot(self, *args, **kwargs) -> pg.PlotDataItem:
        item = self.plotItem.plot(*args, **kwargs)
        if self.isVisible():
            self._trigger_auto_range()
        return item

    def _on_copy_excel_shortcut(self) -> None:
        self._copy_excel_tsv(show_message=True)

    def _on_copy_publication_shortcut(self) -> None:
        self._copy_publication_tsv(show_message=True)

    def _show_context_export_menu(self, pos) -> None:
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
        )

        menu = QMenu(self)
        act_copy = menu.addAction(CERTUS_UI_STRINGS["copy_excel_tsv"])
        act_copy.setToolTip("Ctrl+Shift+C - TSV for Excel")
        act_copy_pub = menu.addAction(CERTUS_UI_STRINGS["copy_pub_tsv"])
        act_copy_pub.setToolTip("Ctrl+Shift+B - fixed-point TSV for publication tables")
        menu.addSeparator()
        act_csv = menu.addAction("Export CSV")
        act_tsv = menu.addAction("Export TSV")
        act_tsv_pub = menu.addAction("Export TSV (Publication)")

        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen == act_copy:
            self._on_copy_excel_shortcut()
        elif chosen == act_copy_pub:
            self._on_copy_publication_shortcut()
        elif chosen == act_csv:
            self._export_csv()
        elif chosen == act_tsv:
            self._export_tsv()
        elif chosen == act_tsv_pub:
            self._export_tsv_publication()

    def _copy_excel_tsv(self, show_message: bool = True) -> None:
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
        )
        from certus.utils.certus_export import copy_plot_to_clipboard_excel

        ok = copy_plot_to_clipboard_excel(self)
        if not show_message:
            return
        parent = self.window() or None
        if ok:
            notify(
                parent,
                CERTUS_UI_STRINGS["export"],
                CERTUS_UI_STRINGS["copy_excel_ok"],
            )
        else:
            QMessageBox.warning(
                parent,
                CERTUS_UI_STRINGS["export"],
                CERTUS_UI_STRINGS["copy_excel_failed"],
            )

    @staticmethod
    def _to_publication_tsv(df: pd.DataFrame, *, x_decimals: int = 6, y_decimals: int = 8) -> str:
        """Stable fixed-point TSV for publication workflows."""
        if df is None or df.empty:
            return ""
        cols = list(df.columns)
        parts: list[str] = ["\t".join(str(c) for c in cols)]
        arr = df.to_numpy()
        for row in arr:
            out_row: list[str] = []
            for i, v in enumerate(row):
                c = str(cols[i])
                if pd.isna(v):
                    out_row.append("")
                    continue
                if isinstance(v, (float, np.floating, int, np.integer)):
                    fv = float(v)
                    if c.endswith("_x"):
                        out_row.append(f"{fv:.{x_decimals}f}")
                    elif c.endswith("_y"):
                        out_row.append(f"{fv:.{y_decimals}f}")
                    else:
                        out_row.append(f"{fv:.{y_decimals}f}")
                else:
                    out_row.append(str(v))
            parts.append("\t".join(out_row))
        return "\n".join(parts) + "\n"

    def _copy_publication_tsv(self, show_message: bool = True) -> None:
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
        )
        from certus.utils.certus_export import plot_dataframe_from_widget

        df = plot_dataframe_from_widget(self)
        ok = bool(df is not None and not df.empty)
        if ok:
            tsv = self._to_publication_tsv(df)
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(tsv)
        if not show_message:
            return
        parent = self.window() or None
        if ok:
            notify(
                parent,
                CERTUS_UI_STRINGS["export"],
                CERTUS_UI_STRINGS["copy_pub_ok"],
            )
        else:
            QMessageBox.warning(
                parent,
                CERTUS_UI_STRINGS["export"],
                CERTUS_UI_STRINGS["copy_excel_failed"],
            )

    def _on_detach_shortcut(self) -> None:
        self._trigger_detach_host(self.window())

    def _trigger_detach_host(self, context_widget: QWidget | None) -> None:
        """Goes up to CertusBaseApp.open_detached_certus_plot."""
        p: QWidget | None = context_widget if context_widget is not None else self.window()
        for _ in range(40):
            if p is None:
                break
            if hasattr(p, "open_detached_certus_plot"):
                plot_title = str(getattr(self, "_certus_init_title", "") or "").strip()
                if not plot_title:
                    try:
                        tl_cb = self.plotItem.titleLabel
                        if tl_cb is not None:
                            plot_title = str(getattr(tl_cb, "text", "") or "").strip()
                    except (
                        ValueError,
                        TypeError,
                        RuntimeError,
                        AttributeError,
                        KeyError,
                        IndexError,
                        FileNotFoundError,
                    ):
                        plot_title = ""
                p.open_detached_certus_plot(self, title=(plot_title or None))
                return
            p = p.parentWidget()

    def _install_crosshair_overlay(self) -> None:
        pen = pg.mkPen(color="#94a3b8", width=1, style=Qt.PenStyle.DashLine)
        self.vLine = pg.InfiniteLine(angle=90, movable=False, pen=pen)
        self.hLine = pg.InfiniteLine(angle=0, movable=False, pen=pen)
        self.addItem(self.vLine, ignoreBounds=True)
        self.addItem(self.hLine, ignoreBounds=True)
        self.info_label = pg.TextItem(anchor=(0, 1), html="")
        self.addItem(self.info_label, ignoreBounds=True)

    def _apply_sensible_empty_range(self, padding: float = 0.05) -> None:
        self.plotItem.setXRange(0.0, 1.0, padding=padding)
        try:
            y_log = self.plotItem.ctrl.logYCheck.isChecked()
        except NUMERICAL_FAULT_EXCEPTIONS:
            y_log = False
        if y_log:
            self.plotItem.setYRange(1e-6, 1e-2, padding=padding)
        else:
            self.plotItem.setYRange(0.0, 1.0, padding=padding)

    @staticmethod
    def _interp_y_sorted_curve(xd: np.ndarray, yd: np.ndarray, x: float) -> float | None:
        xd = np.asarray(xd, dtype=np.float64).ravel()
        yd = np.asarray(yd, dtype=np.float64).ravel()
        m = np.isfinite(xd) & np.isfinite(yd)
        if int(np.count_nonzero(m)) < 2:
            return None
        xs = xd[m]
        ys = yd[m]
        order = np.argsort(xs, kind="mergesort")
        xs = xs[order]
        ys = ys[order]
        xv = float(x)
        if xv < float(xs[0]) or xv > float(xs[-1]):
            return None
        return float(np.interp(xv, xs, ys))

    def _pen_width_plotdata(self, it: pg.PlotDataItem) -> int:
        try:
            p = it.opts.get("pen")
            if p is None:
                return 1
            if isinstance(p, dict):
                return int(p.get("width", 1) or 1)
            w = getattr(p, "width", None)
            if callable(w):
                return int(w())
            return int(w or 1)
        except NUMERICAL_FAULT_EXCEPTIONS:
            return 1

    def _y_snap_crosshair(self, x: float, y_mouse: float) -> float | None:
        def best_y(pred) -> float | None:
            best_d = float("inf")
            best_yv: float | None = None
            for it in self.plotItem.listDataItems():
                if not pred(it):
                    continue
                xd, yd = it.getData()
                if xd is None or yd is None:
                    continue
                yi = self._interp_y_sorted_curve(xd, yd, x)
                if yi is None or not np.isfinite(yi):
                    continue
                d = abs(float(yi) - float(y_mouse))
                if d < best_d:
                    best_d = d
                    best_yv = float(yi)
            return best_yv

        yp = best_y(lambda it: bool(getattr(it, "_certus_crosshair_primary", False)))
        if yp is not None:
            return yp
        yp = best_y(lambda it: self._pen_width_plotdata(it) >= 2)
        if yp is not None:
            return yp
        return best_y(lambda it: True)

    def _on_mouse_move(self, evt):
        pos = evt[0]
        if self.plotItem.sceneBoundingRect().contains(pos):
            mouse_point = self.plotItem.vb.mapSceneToView(pos)
            x, y = mouse_point.x(), mouse_point.y()
            if not (np.isfinite(x) and np.isfinite(y)):
                return
            self.vLine.setPos(x)
            y_show = self._y_snap_crosshair(x, y)
            y_cursor = y_show if y_show is not None else y
            vertical_only = bool(getattr(self, "_certus_crosshair_vertical_only", False))
            if vertical_only:
                self.hLine.setVisible(False)
                label_y = float(y)
            else:
                self.hLine.setVisible(True)
                self.hLine.setPos(y_cursor)
                label_y = float(y_cursor)

            bg_color, text_color, border_color, primary_color, font_family, _ = get_plot_theme_palette()

            fn = getattr(self, "_certus_crosshair_label_fn", None)
            if callable(fn):
                custom_text = fn(x, y_show, y)
                if custom_text.strip().startswith("<div") or "<span" in custom_text:
                    html_text = custom_text
                else:
                    html_text = f"""
                    <div style="background-color: {bg_color}; 
                                color: {text_color}; 
                                border: 1px solid {border_color}; 
                                border-radius: 6px; 
                                padding: 6px 10px; 
                                font-family: {font_family}; 
                                font-size: 9pt;">
                        {custom_text.replace(chr(10), "<br/>")}
                    </div>
                    """
            else:
                tracked_infos = []
                for item in getattr(self, "_tracked_curves", []):
                    curve = item["curve"]
                    if hasattr(curve, "getData"):
                        x_data, y_data = curve.getData()
                    else:
                        x_data, y_data = getattr(curve, "xData", None), getattr(curve, "yData", None)

                    if x_data is not None and y_data is not None and len(x_data) > 1:
                        y_val = self._interp_y_sorted_curve(x_data, y_data, x)
                        if y_val is not None:
                            unit = item.get("unit", "")
                            unit_str = f" {unit}" if unit else ""
                            tracked_infos.append(
                                f"<b>{item['name']}:</b> <span style='color: {primary_color}; font-weight: bold;'>{y_val:.4f}</span>{unit_str}"
                            )

                if not tracked_infos:
                    if y_show is not None:
                        tracked_infos.append(f"<b>Value:</b> {y_show:.4f}")
                    else:
                        tracked_infos.append(f"<b>Y:</b> {y:.4f}")

                tracked_text = "<br/>".join(tracked_infos)
                html_text = f"""
                <div style="background-color: {bg_color}; 
                            color: {text_color}; 
                            border: 1px solid {border_color}; 
                            border-radius: 6px; 
                            padding: 6px 10px; 
                            font-family: {font_family}; 
                            font-size: 9pt;
                            line-height: 1.3;">
                    <span style="color: #64748b; font-weight: bold; font-size: 8pt;">X: {x:.2f}</span><br/>
                    <hr style="border: 0; border-top: 1px solid {border_color}; margin: 4px 0;"/>
                    {tracked_text}
                </div>
                """

            self.info_label.setHtml(html_text)

            try:
                xr = self.plotItem.vb.viewRange()[0]
                yr = self.plotItem.vb.viewRange()[1]
                x_lo, x_hi = float(xr[0]), float(xr[1])
                y_lo, y_hi = float(yr[0]), float(yr[1])

                x_anchor = 1.15 if (x > x_lo + 0.75 * (x_hi - x_lo)) else -0.15
                y_anchor = -0.15 if (label_y > y_lo + 0.75 * (y_hi - y_lo)) else 1.15
                self.info_label.setAnchor((x_anchor, y_anchor))
            except Exception:
                self.info_label.setAnchor((0, 1))

            self.info_label.setPos(x, label_y)
            hook = getattr(self, "_certus_mouse_moved_hook", None)
            if callable(hook):
                hook(self, pos, x, y, y_show)

    def set_labels(self, x_label: str, y_label: str, title: str = ""):
        self.plotItem.setLabels(bottom=x_label, left=y_label)
        if title:
            self._certus_init_title = str(title)
            self.plotItem.setTitle(title)

    def add_curve(
        self,
        x: np.ndarray,
        y: np.ndarray,
        name: str,
        color: Any = "#1e3a8a",
        width: int = 2,
        style: Qt.PenStyle = Qt.PenStyle.SolidLine,
        animate: bool = True,
    ) -> pg.PlotDataItem:
        try:
            x, y = sanitize_xy_for_plot(x, y)
            if x.size == 0 or y.size == 0:
                logging.warning(f"add_curve: no finite points for {name}")
                return None
            from PyQt6.QtGui import QPen

            if isinstance(color, QPen):
                pen = color
            else:
                pen = pg.mkPen(color=color, width=width, style=style)
            curve = self.plot(x, y, pen=pen, name=name)
            self._curves[name] = curve
            if animate and x.size >= 2:
                self._animate_curve_reveal(curve, x, y, pen=pen, name=name)
            return curve
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            logging.error(f"add_curve failed for {name}: {e} (x type={type(x)}, y type={type(y)})")
            raise

    def update_curve(self, name: str, x: np.ndarray, y: np.ndarray, animate: bool = True):
        if name in self._curves:
            xf, yf = sanitize_xy_for_plot(x, y)
            curve = self._curves[name]
            if animate and xf.size >= 2:
                pen = curve.opts.get("pen", None)
                self._animate_curve_reveal(curve, xf, yf, pen=pen, name=name)
            else:
                curve.setData(xf, yf)
            if self.isVisible():
                self._trigger_auto_range()

    def remove_curve(self, name: str):
        if name in self._curves:
            try:
                self.removeItem(self._curves[name])
            except NUMERICAL_FAULT_EXCEPTIONS:
                pass
            del self._curves[name]

    def _animate_curve_reveal(self, curve, x: np.ndarray, y: np.ndarray, *, pen=None, name: str = "") -> None:
        """Animate a curve from left to right using a short reveal effect."""
        try:
            curve.setData([], [])
            n = int(x.size)
            if n < 2:
                curve.setData(x, y)
                return
            steps = min(24, max(8, n // 24))
            indices = np.unique(np.linspace(2, n, steps, dtype=int))
            if indices.size == 0 or indices[-1] != n:
                indices = np.append(indices, n)

            idx_state = {"i": 0}

            def _step() -> None:
                try:
                    i = idx_state["i"]
                    if i >= len(indices):
                        curve.setData(x, y)
                        return
                    end = int(indices[i])
                    curve.setData(x[:end], y[:end], pen=pen)
                    idx_state["i"] = i + 1
                    QTimer.singleShot(16, _step)
                except RuntimeError, AttributeError, ValueError, TypeError:
                    pass

            QTimer.singleShot(0, _step)
        except Exception as exc:
            logging.debug("curve animation skipped for %s: %s", name or "curve", exc)
            curve.setData(x, y)

    def clear_curves(self):
        for name in list(self._curves.keys()):
            self.remove_curve(name)

    def clear(self):
        self.clear_curves()
        self.plotItem.clear()
        self._certus_mouse_moved_hook = None
        self._install_crosshair_overlay()
        self._apply_sensible_empty_range()

    def clear_tracking(self):
        self._tracked_curves.clear()

    def add_tracked_curve(self, curve, name: str, unit: str = ""):
        self._tracked_curves.append({"curve": curve, "name": name, "unit": unit})

    def add_curve_for_tracking(self, curve, name: str, unit: str = ""):
        self.add_tracked_curve(curve, name, unit)

    def get_toolbar(self, parent_widget: QWidget) -> QToolBar:
        from certus.ui.certus_ui import CERTUS_UI_STRINGS, CertusTheme

        toolbar = QToolBar(parent_widget)
        toolbar.setStyleSheet(
            f"QToolBar {{ background: {CertusTheme.SURFACE_HOVER}; border-bottom: 1px solid {CertusTheme.BORDER}; spacing: 5px; }} "
            f"QToolButton {{ padding: 4px; border-radius: 3px; }} "
            f"QToolButton:hover {{ background-color: {CertusTheme.BORDER}; }}"
        )
        act_reset: Any = toolbar.addAction(" Reset")
        act_reset.triggered.connect(self.plotItem.autoRange)
        act_detach: Any = toolbar.addAction(" Detach")
        act_detach.setToolTip("Large resizable window (Ctrl+Shift+D)")
        act_detach.triggered.connect(functools.partial(self._trigger_detach_host, parent_widget))
        toolbar.addSeparator()

        act_copy_data: Any = toolbar.addAction(" Copy data")
        act_copy_data.setToolTip("Copy all displayed plot data to clipboard (Excel TSV)")
        act_copy_data.triggered.connect(self._on_copy_excel_shortcut)

        act_copy_pub: Any = toolbar.addAction(" Pub copy")
        act_copy_pub.setToolTip("Copy publication-ready TSV (fixed decimals)")
        act_copy_pub.triggered.connect(self._on_copy_publication_shortcut)

        act_csv_quick: Any = toolbar.addAction(" CSV")
        act_csv_quick.setToolTip("Export all displayed plot data to CSV")
        act_csv_quick.triggered.connect(self._export_csv)

        toolbar.addSeparator()

        export_btn = QToolButton()
        export_btn.setText(" Export")
        # The only button of this toolbar without one. It went unnoticed because
        # the harness measures VISIBLE widgets and INDEX opened on a tab that
        # hid the whole plot toolbar (step 2.11). Measured 2026-09-05.
        export_btn.setToolTip("Export the plot or its data: PNG, SVG, CSV or TSV.")
        export_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(export_btn)
        act_png: Any = menu.addAction(" PNG")
        act_png.triggered.connect(self._export_png)
        act_svg: Any = menu.addAction(" SVG")
        act_svg.triggered.connect(self._export_svg)
        act_csv: Any = menu.addAction(" CSV")
        act_csv.triggered.connect(self._export_csv)
        act_tsv: Any = menu.addAction(" TSV")
        act_tsv.triggered.connect(self._export_tsv)
        act_tsv_pub: Any = menu.addAction(" TSV (Publication)")
        act_tsv_pub.triggered.connect(self._export_tsv_publication)

        act_copy = menu.addAction(CERTUS_UI_STRINGS["copy_excel_tsv"])
        act_copy.setToolTip("Ctrl+Shift+C - TSV for Excel")
        act_copy.triggered.connect(self._on_copy_excel_shortcut)

        act_copy_pub = menu.addAction(CERTUS_UI_STRINGS["copy_pub_tsv"])
        act_copy_pub.setToolTip("Ctrl+Shift+B - fixed-point TSV for publication tables")
        act_copy_pub.triggered.connect(self._on_copy_publication_shortcut)

        export_btn.setMenu(menu)
        toolbar.addWidget(export_btn)
        # "CSV" was 42 px and "Reset" 52: a caption of three letters or more gets the click
        # target of the suite's other buttons, not the width of its own letters.
        for button in toolbar.findChildren(QToolButton):
            if button.text().strip():
                button.setMinimumWidth(ClickTarget.MIN_WIDTH)
        return toolbar

    def _export_png(self):
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
            get_certus_last_dir,
            get_export_settings,
            set_certus_last_dir,
        )

        filename, _ = QFileDialog.getSaveFileName(
            None, "Export PNG", str(Path(get_certus_last_dir() or ".") / "plot.png"), "PNG (*.png)"
        )
        if filename:
            set_certus_last_dir(filename)
            try:
                exporter = pg.exporters.ImageExporter(self.plotItem)
                opts = get_export_settings()
                exporter.parameters()["width"] = opts.get("width", 1920)
                if opts.get("height"):
                    exporter.parameters()["height"] = opts["height"]
                exporter.export(filename)
                notify(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export"],
                    f"{CERTUS_UI_STRINGS['export_ok']} : {Path(filename).name}",
                )
            except NUMERICAL_FAULT_EXCEPTIONS as e:
                logging.error(f"PNG export failed:{e}")
                QMessageBox.warning(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export_failed"],
                    f"PNG : {describe_error(e)}",
                )

    def _export_svg(self):
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
            get_certus_last_dir,
            set_certus_last_dir,
        )

        filename, _ = QFileDialog.getSaveFileName(
            None, "SVG export", str(Path(get_certus_last_dir() or ".") / "plot.svg"), "SVG (*.svg)"
        )
        if filename:
            set_certus_last_dir(filename)
            try:
                exporter = pg.exporters.SVGExporter(self.plotItem)
                exporter.export(filename)
                notify(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export"],
                    f"{CERTUS_UI_STRINGS['export_ok']} : {Path(filename).name}",
                )
            except NUMERICAL_FAULT_EXCEPTIONS as e:
                logging.error(f"SVG export failed:{e}")
                QMessageBox.warning(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export_failed"],
                    f"SVG : {describe_error(e)}",
                )

    def _export_csv(self):
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
            get_certus_last_dir,
            set_certus_last_dir,
        )

        filename, _ = QFileDialog.getSaveFileName(
            None, "CSV export", str(Path(get_certus_last_dir() or ".") / "plot_data.csv"), "CSV (*.csv)"
        )
        if not filename:
            return
        set_certus_last_dir(filename)
        try:
            from certus.utils.certus_export import plot_dataframe_from_widget

            df = plot_dataframe_from_widget(self)
            if df is None or df.empty:
                QMessageBox.warning(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export"],
                    CERTUS_UI_STRINGS["no_data"],
                )
                return
            import datetime

            meta = f"# CERTUS export {datetime.datetime.now().isoformat(timespec='seconds')}\n"
            with atomic_open(filename, "w", encoding="utf-8") as f:
                f.write(meta)
                df.to_csv(f, index=False)
            notify(
                self.window() or None,
                CERTUS_UI_STRINGS["export"],
                f"{CERTUS_UI_STRINGS['export_ok']} : {Path(filename).name}",
            )
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            import traceback

            logging.error(f"CSV export failed:{e}\n{traceback.format_exc()}")
            QMessageBox.warning(
                self.window() or None,
                CERTUS_UI_STRINGS["export_failed"],
                f"CSV : {describe_error(e)}",
            )

    def _export_tsv(self):
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
            get_certus_last_dir,
            set_certus_last_dir,
        )

        filename, _ = QFileDialog.getSaveFileName(
            None, "TSV export", str(Path(get_certus_last_dir() or ".") / "plot_data.tsv"), "TSV (*.tsv)"
        )
        if not filename:
            return
        set_certus_last_dir(filename)
        try:
            from certus.utils.certus_export import plot_dataframe_from_widget

            df = plot_dataframe_from_widget(self)
            if df is None or df.empty:
                QMessageBox.warning(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export"],
                    CERTUS_UI_STRINGS["no_data"],
                )
                return
            import datetime

            meta = f"# CERTUS export {datetime.datetime.now().isoformat(timespec='seconds')}\n"
            with atomic_open(filename, "w", encoding="utf-8") as f:
                f.write(meta)
                df.to_csv(f, index=False, sep="\t", lineterminator="\n")
            notify(
                self.window() or None,
                CERTUS_UI_STRINGS["export"],
                f"{CERTUS_UI_STRINGS['export_ok']} : {Path(filename).name}",
            )
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            import traceback

            logging.error(f"TSV export failed:{e}\n{traceback.format_exc()}")
            QMessageBox.warning(
                self.window() or None,
                CERTUS_UI_STRINGS["export_failed"],
                f"TSV : {describe_error(e)}",
            )

    def _export_tsv_publication(self):
        from certus.ui.certus_ui import (
            CERTUS_UI_STRINGS,
            get_certus_last_dir,
            set_certus_last_dir,
        )

        filename, _ = QFileDialog.getSaveFileName(
            None,
            "TSV export (Publication)",
            str(Path(get_certus_last_dir() or ".") / "plot_data_publication.tsv"),
            "TSV (*.tsv)",
        )
        if not filename:
            return
        set_certus_last_dir(filename)
        try:
            from certus.utils.certus_export import plot_dataframe_from_widget

            df = plot_dataframe_from_widget(self)
            if df is None or df.empty:
                QMessageBox.warning(
                    self.window() or None,
                    CERTUS_UI_STRINGS["export"],
                    CERTUS_UI_STRINGS["no_data"],
                )
                return
            import datetime

            meta = f"# CERTUS publication export {datetime.datetime.now().isoformat(timespec='seconds')}\n"
            with atomic_open(filename, "w", encoding="utf-8") as f:
                f.write(meta)
                f.write(self._to_publication_tsv(df))
            notify(
                self.window() or None,
                CERTUS_UI_STRINGS["export"],
                f"{CERTUS_UI_STRINGS['export_ok']} : {Path(filename).name}",
            )
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            import traceback

            logging.error(f"TSV publication export failed:{e}\n{traceback.format_exc()}")
            QMessageBox.warning(
                self.window() or None,
                CERTUS_UI_STRINGS["export_failed"],
                f"TSV publication: {describe_error(e)}",
            )


def wrap_scientific_plot_with_toolbar(main_window: QMainWindow, plot: CertusScientificPlot) -> QWidget:
    """Places a toolbar (zoom reset, detach, export) above the plot."""
    outer = QWidget()
    lay = QVBoxLayout(outer)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    tb = plot.get_toolbar(main_window)
    if tb is not None:
        lay.addWidget(tb)
    lay.addWidget(plot)
    return outer


def clone_plot_widget(original: Any, title_override: str | None = None) -> CertusScientificPlot:
    """
    Creates a deep visual copy of a CertusScientificPlot or PlotWidget.
    Preserves curves, scatter points, colors, symbols, and labels.
    """
    if original is None:
        return cast("Any", None)
    plot_item = getattr(original, "plotItem", None)
    title = title_override or ""
    if not title and plot_item and hasattr(plot_item, "titleLabel"):
        t_lbl = plot_item.titleLabel
        title = t_lbl.text if hasattr(t_lbl, "text") else str(t_lbl)

    y_label, x_label = "", ""
    if plot_item:
        ax_l = plot_item.getLabel("left")
        if ax_l:
            y_label = ax_l.text
        ax_b = plot_item.getLabel("bottom")
        if ax_b:
            x_label = ax_b.text

    clone = CertusScientificPlot(None, title=title, y_label=str(y_label), x_label=str(x_label))

    if hasattr(original, "viewRange"):
        vr = original.viewRange()
        clone.setXRange(vr[0][0], vr[0][1], 0)
        clone.setYRange(vr[1][0], vr[1][1], 0)

    if plot_item:
        to_skip = []
        if hasattr(original, "vLine"):
            to_skip.append(original.vLine)
        if hasattr(original, "hLine"):
            to_skip.append(original.hLine)
        if hasattr(original, "info_label"):
            to_skip.append(original.info_label)
        if hasattr(original, "info_bg"):
            to_skip.append(original.info_bg)
        for item in plot_item.items:
            if item in to_skip:
                continue
            if isinstance(item, pg.PlotDataItem):
                x, y = item.getData()
                if x is None or y is None:
                    continue
                opts = item.opts.copy()
                if "pen" not in opts and hasattr(item, "pen") and item.pen:
                    opts["pen"] = item.pen
                clone.plot(x, y, **opts)
            elif isinstance(item, pg.ScatterPlotItem):
                x, y = item.getData()
                if x is None or y is None:
                    continue
                opts = {}
                if hasattr(item, "opts"):
                    opts = item.opts
                pen = opts.get("pen")
                brush = opts.get("brush")
                size = opts.get("size", 10)
                s_clone = pg.ScatterPlotItem(x, y, pen=pen, brush=brush, size=size)
                clone.addItem(s_clone)

    if plot_item and hasattr(plot_item, "ctrl"):
        clone.setLogMode(
            x=plot_item.ctrl.logXCheck.isChecked(),
            y=plot_item.ctrl.logYCheck.isChecked(),
        )
        clone.showGrid(
            x=plot_item.ctrl.xGridCheck.isChecked(),
            y=plot_item.ctrl.yGridCheck.isChecked(),
        )
    return clone


ScientificPlotRefined = CertusScientificPlot
