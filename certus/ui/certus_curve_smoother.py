#!/usr/bin/env python3
"""
CERTUS Curve Smoother - Spectral Data Smoothing only
"""

from __future__ import annotations

__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

import logging
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, setup_module_logging
from certus.ui.certus_base_app import CertusBaseApp
from certus.ui.certus_measurement_excel_ui import open_measurement_excel_interactive, read_measurement_excel
from certus.ui.certus_ui import (
    CertusLogPanel,
    CertusScientificPlot,
    CertusTheme,
    attach_excel_clipboard_context_menu,
    create_header_logo_widget,
    create_styled_button,
    create_styled_label,
    init_certus_app,
    install_standard_shortcuts,
    set_certus_window_icon,
    wrap_scientific_plot_with_toolbar,
)
from certus.ui.certus_ui_utils import notify
from certus.utils.certus_atomic_io import atomic_excel_writer
from certus.utils.certus_qsettings import certus_settings
from certus.utils.certus_spectral_preproc import smooth_dataframe_auto, smooth_spectrum_auto
from certus.utils.errors import describe_error

logger = setup_module_logging("CERTUS_CURVE_SMOOTHER")


class DetachedPlotWindow(QMainWindow):
    def __init__(
        self,
        title: str,
        x: np.ndarray,
        y_raw: np.ndarray,
        y_clean: np.ndarray,
        color: str,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"Detail: {title}")
        self.resize(800, 500)
        self.setStyleSheet(f"background-color: {CertusTheme.BACKGROUND};")
        set_certus_window_icon(self)
        main_w = QWidget()
        self.setCentralWidget(main_w)
        layout = QVBoxLayout(main_w)
        layout.setContentsMargins(10, 10, 10, 10)
        lbl = create_styled_label(f"Isolating: {title}", style="subtitle", color=color)
        layout.addWidget(lbl)
        pw = CertusScientificPlot(title=f"Isolating: {title}")
        pw.addLegend(offset=(10, 10))
        pw.showGrid(x=True, y=True, alpha=0.3)
        pw.setLabel("bottom", "Wavelength (nm)")
        pw.setLabel("left", "Amplitude")
        pw.getAxis("bottom").setPen(pg.mkPen(color=CertusTheme.TEXT_SUB))
        pw.getAxis("left").setPen(pg.mkPen(color=CertusTheme.TEXT_SUB))
        pen_clean = pg.mkPen(color=color, width=2.5)
        c_raw = pg.mkColor(color)
        c_raw.setAlpha(120)
        pw.plot(
            x,
            y_raw,
            pen=None,
            symbol="+",
            symbolSize=5,
            symbolPen=pg.mkPen(color=c_raw, width=1),
            name=f"{title} (Raw)",
        )
        pw.plot(x, y_clean, pen=pen_clean, name=f"{title} (Clean)")
        pw.autoRange()
        attach_excel_clipboard_context_menu(pw)
        layout.addWidget(wrap_scientific_plot_with_toolbar(self, pw))


class CurveSmootherGUI(CertusBaseApp):
    """SMOOTHER on the suite's base window: theme at construction, session kept on disk (chantier 18a)."""

    APP_NAME = "CERTUS-SMOOTHER"
    APP_TITLE = "Precision Spectral Smoothing"
    DEFAULT_WIDTH = 1200
    DEFAULT_HEIGHT = 750

    class _UILogHandler(logging.Handler):
        def __init__(self, append_fn):
            super().__init__(level=logging.INFO)
            self._append_fn = append_fn
            self.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%H:%M:%S"))

        def emit(self, record: logging.LogRecord) -> None:
            try:
                self._append_fn(self.format(record))
            except NUMERICAL_FAULT_EXCEPTIONS:
                pass

    def __init__(self) -> None:
        super().__init__()  # title, icon, geometry and the theme preference, before any widget
        self.setStyleSheet(f"background-color: {CertusTheme.BACKGROUND};")
        self.df: pd.DataFrame | None = None
        self.file_path = ""
        self.detached_windows: list[QMainWindow] = []
        self.settings = certus_settings("CERTUS_SUITE", "CurveSmoother")
        self.last_dir = self.settings.value("last_dir", "")
        self.current_level = "Medium"
        self._setup_ui()
        self._attach_ui_log_handler()
        self._build_status_bar()
        self._finalize_init()

    def _attach_ui_log_handler(self) -> None:
        if not hasattr(self, "log_panel") or self.log_panel is None:
            return
        underlying_logger: Any = getattr(logger, "logger", logger)
        for h in underlying_logger.handlers:
            if isinstance(h, CurveSmootherGUI._UILogHandler):
                return
        h = CurveSmootherGUI._UILogHandler(self.log_panel.log_text.append)
        h.setLevel(logging.INFO)
        underlying_logger.addHandler(h)
        self.log("UI log bridge attached (INFO+).", "INFO")

    def log(self, message: str, level: str = "INFO") -> None:
        level_u = str(level).upper().strip()
        _map = {
            "DEBUG": logger.debug,
            "INFO": logger.info,
            "WARNING": logger.warning,
            "ERROR": logger.error,
            "SUCCESS": logger.info,
        }
        _map.get(level_u, logger.info)(message)

    def _setup_ui(self) -> None:
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        header = create_header_logo_widget(
            "CERTUS CURVE SMOOTHER",
            "Precision Spectral Smoothing",
            logo_width=200,
            module_name="SMOOTHER",
        )
        layout.addWidget(header)
        content = QWidget()
        c_layout = QVBoxLayout(content)
        c_layout.setContentsMargins(
            CertusTheme.SPACING_XL,
            CertusTheme.SPACING_XL,
            CertusTheme.SPACING_XL,
            CertusTheme.SPACING_XL,
        )
        tools_frame = QFrame()
        tools_frame.setStyleSheet(
            f"background-color: {CertusTheme.SURFACE}; border-radius: {CertusTheme.RADIUS_LG}px; "
            f"border: 1px solid {CertusTheme.BORDER};"
        )
        tools_layout = QVBoxLayout(tools_frame)
        tools_layout.setContentsMargins(
            CertusTheme.SPACING_MD,
            CertusTheme.SPACING_MD,
            CertusTheme.SPACING_MD,
            CertusTheme.SPACING_MD,
        )

        row1 = QHBoxLayout()
        row2 = QHBoxLayout()
        tools_layout.addLayout(row1)
        tools_layout.addLayout(row2)

        self.btn_load = create_styled_button("Load Data (.xlsx/.xls)", variant="primary")
        self.btn_load.clicked.connect(self.load_file)
        self.btn_load.setToolTip("Load a spectral data file. Each column is plotted as a curve.")
        self.combo_mode = QComboBox()
        self.combo_mode.setMinimumWidth(160)
        self.combo_mode.setStyleSheet(
            f"color: {CertusTheme.TEXT_MAIN}; background: {CertusTheme.BACKGROUND}; "
            f"border: 1px solid {CertusTheme.BORDER}; padding: 4px; border-radius: 4px;"
        )
        self.combo_mode.addItems(["Low", "Medium", "High"])
        self.combo_mode.setCurrentIndex(1)
        self.combo_mode.setEnabled(False)
        self.combo_mode.currentIndexChanged.connect(self.auto_tune)
        self.combo_mode.setToolTip(
            "Smoothing strength. Low preserves narrow features, High suppresses more noise. "
            "The filter parameters are then tuned automatically on the loaded data."
        )
        self.lbl_computed_params = create_styled_label("   [ Level: Medium ]", color=CertusTheme.TEXT_SUB)
        self.chk_raw = QCheckBox("Show Raw Traces")
        self.chk_raw.setChecked(True)
        self.chk_raw.stateChanged.connect(self.update_plot)
        self.chk_raw.setToolTip("Overlay the unsmoothed measurements on the plot.")
        self.combo_isolate = QComboBox()
        self.combo_isolate.setMinimumWidth(150)
        self.combo_isolate.setStyleSheet(
            f"color: {CertusTheme.TEXT_MAIN}; background: {CertusTheme.BACKGROUND}; "
            f"border: 1px solid {CertusTheme.BORDER}; padding: 4px; border-radius: 4px;"
        )
        self.combo_isolate.setToolTip("Curve to open in the isolated view.")
        self.btn_isolate = create_styled_button("View Isolated", variant="outline")
        self.btn_isolate.clicked.connect(self.open_isolated_view)
        self.btn_isolate.setToolTip("Open the curve selected on the left in its own window.")
        self.btn_isolate.setEnabled(False)
        self.btn_help = create_styled_button("Quick guide", variant="outline")
        self.btn_help.clicked.connect(self.show_help)
        self.btn_help.setToolTip("Show a short usage reminder (F1).")
        self.btn_save = create_styled_button("Save Clean Data", variant="secondary")
        self.btn_save.clicked.connect(self.save_file)
        self.btn_save.setToolTip("Write the smoothed curves to a new file. The source file is left untouched.")
        self.btn_save.setEnabled(False)

        row1.addWidget(self.btn_load)
        row1.addSpacing(15)
        row1.addWidget(create_styled_label("Filtering Mode:", style="bold", color=CertusTheme.TEXT_SUB))
        row1.addWidget(self.combo_mode)
        row1.addWidget(self.lbl_computed_params)
        row1.addStretch()
        row1.addWidget(self.btn_help)

        row2.addWidget(create_styled_label("Isolate Graph:", style="bold", color=CertusTheme.TEXT_SUB))
        row2.addWidget(self.combo_isolate)
        row2.addWidget(self.btn_isolate)
        row2.addWidget(self.chk_raw)
        row2.addStretch()
        row2.addWidget(self.btn_save)

        c_layout.addWidget(tools_frame)

        self.plot_widget = CertusScientificPlot()
        self.plot_widget.addLegend(offset=(10, 10))
        self.plot_widget.setLabel("bottom", "Wavelength (nm)", **{"color": CertusTheme.TEXT_MAIN, "font-size": "11pt"})
        self.plot_widget.setLabel("left", "Amplitude", **{"color": CertusTheme.TEXT_MAIN, "font-size": "11pt"})
        self.plot_widget.showGrid(x=True, y=True, alpha=0.2)
        self._empty_notice = None
        self._show_empty_notice()
        self.plot_widget.getAxis("bottom").setPen(pg.mkPen(color=CertusTheme.BORDER))
        self.plot_widget.getAxis("left").setPen(pg.mkPen(color=CertusTheme.BORDER))
        self.plot_widget.setStyleSheet(
            f"border: 1px solid {CertusTheme.BORDER}; border-radius: {CertusTheme.RADIUS_LG}px;"
        )
        attach_excel_clipboard_context_menu(self.plot_widget)
        c_layout.addWidget(wrap_scientific_plot_with_toolbar(self, self.plot_widget))
        self.log_panel = CertusLogPanel(title="LOGS", visible=True, height=170)
        c_layout.addWidget(self.log_panel)
        layout.addWidget(content)

        # `click()` and not the slot: a button that is greyed out (no data loaded yet) does nothing, and so does its key.
        install_standard_shortcuts(
            self, save=self.btn_save.click, load=self.btn_load.click, help=self.btn_help.click
        )
        # Inside the function: a utility does not import the interface at module level (the layering ratchet).
        from certus.ui.certus_a11y import install_accessible_names

        install_accessible_names(self)  # the two combo boxes have a tooltip and no label

    def _smooth_y(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        y_smoothed, _info = smooth_spectrum_auto(x, y, level=self.current_level)
        return y_smoothed

    @staticmethod
    def _chart_colors() -> list[str]:
        return [
            CertusTheme.BRAND_DESIGN,
            CertusTheme.SUCCESS,
            CertusTheme.BRAND_INDEX,
            CertusTheme.WARNING,
            "#9b59b6",
            "#34495e",
            CertusTheme.BRAND_METAL,
        ]

    def load_file(self) -> None:
        try:
            result = open_measurement_excel_interactive(
                self,
                start_dir=self.last_dir or "",
                caption="Open Data",
                round_wavelength_decimals=1,
            )
            if result is None:
                return
            df, path, self.last_dir = result
            self.settings.setValue("last_dir", self.last_dir)
            self._adopt_data(df, path)
            logger.info("Loaded %s successfully.", path)
        # OSError is not in NUMERICAL_FAULT_EXCEPTIONS, and the commonest failure
        # of all is an OSError: the operator still has the workbook open in Excel,
        # which raises PermissionError. The save path already covers it (see the
        # writer below); without it here, that case escaped as a raw traceback.
        except (*NUMERICAL_FAULT_EXCEPTIONS, OSError) as e:
            logger.error("Failed to load measurement sheet: %s", e)
            QMessageBox.critical(self, "Error", f"Failed to load measurement sheet:\n{describe_error(e)}")

    def _maybe_run_first_time_tour(self) -> None:
        """No welcome tour at opening: the base window brings SMOOTHER the theme and the session, nothing else (18a)."""

    def _adopt_data(self, df: pd.DataFrame, path: str) -> None:
        """Make `df`, read from `path`, the data on screen: the loading button and a resumed session both end here."""
        self.df = df
        self.file_path = path
        self.combo_isolate.clear()
        self.combo_isolate.addItems(df.columns[1:].tolist())
        self.btn_save.setEnabled(True)
        self.btn_isolate.setEnabled(True)
        self.combo_mode.setEnabled(True)
        self.auto_tune()

    # -- What SMOOTHER saves (chantier 18a): the source workbook and how it is smoothed and shown ----------------------

    def _collect_config(self) -> dict:
        return {
            "source_file": str(self.file_path or ""),
            "smoothing_level": self.combo_mode.currentText(),
            "show_raw": bool(self.chk_raw.isChecked()),
            "isolated_curve": self.combo_isolate.currentText(),
        }

    def _apply_config(self, config: dict) -> None:
        """Settings first, then the workbook, read again from its path: a file moved since keeps the settings."""
        level = str(config.get("smoothing_level", "") or "")
        if level in ("Low", "Medium", "High"):
            self.combo_mode.setCurrentText(level)
            self.current_level = level
        self.chk_raw.setChecked(bool(config.get("show_raw", True)))
        source = str(config.get("source_file", "") or "")
        if not source:
            return
        if not Path(source).is_file():
            logger.warning("Session: the workbook %s is no longer there; settings kept, no data loaded.", source)
            return
        try:
            df = read_measurement_excel(source, self, round_wavelength_decimals=1)
        except (*NUMERICAL_FAULT_EXCEPTIONS, OSError) as e:
            logger.error("Session: failed to read %s: %s", source, e)
            return
        if df is None:
            return
        self._adopt_data(df, source)
        isolated = str(config.get("isolated_curve", "") or "")
        if isolated in df.columns[1:]:
            self.combo_isolate.setCurrentText(isolated)
        logger.info("Session: %s loaded again.", source)

    def show_help(self) -> None:
        help_text = (
            "<h3>CERTUS Curve Smoother</h3>"
            "<p>Load spectra, choose a smoothing level, visualize and save smoothed curves to "
            "<b>clean_measurements</b>.</p>"
        )
        QMessageBox.information(self, "Help", help_text)  # asked for (F1): a document, not an interruption

    def auto_tune(self) -> None:
        if self.df is None:
            return
        self.current_level = self.combo_mode.currentText()
        self.lbl_computed_params.setText(f"   [ Level: {self.current_level} ]")
        self.lbl_computed_params.setStyleSheet(f"color: {CertusTheme.SUCCESS}; font-weight: bold;")
        self.update_plot()

    def _show_empty_notice(self) -> None:
        """Say the plot is empty.

        With no data, the axes still graduate 0 to 1 - Qt's default range, not a
        measurement. Unlabelled, that reads as data.
        """
        # The card of the suite (U10), the one every empty plot carries; it lifts by itself when a curve holds data.
        if getattr(self, "_empty_card", None) is None:
            from certus.ui.certus_empty_state import attach_plot_empty_state

            self._empty_card = attach_plot_empty_state(
                self.plot_widget,
                icon_name="sliders",
                title="No data loaded",
                description="Use Load Data to open a spectrum file.",
            )

    def update_plot(self) -> None:
        if self.df is None:
            self._show_empty_notice()
            return
        self.plot_widget.clear()
        # clear() drops every item, the notice included.
        self._empty_notice = None
        x = self.df.iloc[:, 0].values
        y_raw = self.df.iloc[:, 1:].values.T
        colors = self._chart_colors()
        show_raw = self.chk_raw.isChecked()
        for i, col in enumerate(self.df.columns[1:]):
            color = colors[i % len(colors)]
            y_clean = self._smooth_y(x, y_raw[i])
            if show_raw:
                c_raw = pg.mkColor(color)
                c_raw.setAlpha(80)
                self.plot_widget.plot(
                    x,
                    y_raw[i],
                    pen=None,
                    symbol="+",
                    symbolSize=3,
                    symbolPen=pg.mkPen(color=c_raw, width=1),
                    name=f"{col} (Raw)",
                )
            self.plot_widget.plot(
                x,
                y_clean,
                pen=pg.mkPen(color=color, width=2),
                name=f"{col} (Clean)",
            )

    def open_isolated_view(self) -> None:
        if self.df is None:
            return
        col = self.combo_isolate.currentText()
        if not col:
            return
        x = self.df.iloc[:, 0].values
        y = self.df[col].values
        y_clean = self._smooth_y(x, y)
        idx = self.df.columns.get_loc(col) - 1
        colors = self._chart_colors()
        color = colors[idx % len(colors)]
        win = DetachedPlotWindow(col, x, y, y_clean, color)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.destroyed.connect(
            lambda obj, w=win: self.detached_windows.remove(w) if w in self.detached_windows else None
        )
        self.detached_windows.append(win)
        win.show()

    def save_file(self) -> None:
        if self.df is None or not self.file_path:
            return
        try:
            df_clean, info = smooth_dataframe_auto(self.df, level=self.current_level)
            self.log(
                f"Auto smoothing -> level={info.get('level')} | base={info.get('window_base')} | heavy={info.get('window_heavy')} | period_k={info.get('estimated_period_k'):.6g} | noise={info.get('noise_level'):.6g}",
                "INFO",
            )
            src_p = Path(self.file_path)
            # The source workbook is never rewritten (audit 2026-11-15, M-L5e): saving into it added the sheet in place, not
            # atomically, and through pandas, which loses its charts and shapes. The smoothed data go to another file,
            # "<name>_lisse.xlsx" next to the source by default, written through a temporary file.
            beside_source = src_p.with_name(f"{src_p.stem}_lisse.xlsx")
            save_path, _ = QFileDialog.getSaveFileName(
                self,
                "Save Clean Data",
                str(beside_source),
                "Excel Files (*.xlsx);;All Files (*)",
            )
            if not save_path:
                return
            target_p = Path(save_path).resolve()
            if target_p == src_p.resolve():
                target_p = beside_source.resolve()
                self.log(f"The source workbook is never rewritten: saving to {target_p.name} next to it.", "WARNING")
            save_path = str(target_p)
            with atomic_excel_writer(target_p) as writer:
                df_clean.to_excel(writer, sheet_name="clean_measurements", index=False)
            notify(
                self,
                "Success",
                f"Saved to clean_measurements sheet in:\n{Path(save_path).name}",
            )
        except (*NUMERICAL_FAULT_EXCEPTIONS, OSError) as e:
            logger.error("Failed to save %s: %s", self.file_path, e)
            QMessageBox.critical(self, "Error", f"Failed to save:\n{describe_error(e)}")


def main() -> None:
    app = init_certus_app("CERTUS_CURVE_SMOOTHER")
    window = CurveSmootherGUI()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
