"""METAL: the Qt base application and the shared plot set-up of the two METAL apps (moved out of
certus.metal.certus_metal_common, A8b / D26: the computation stays below the interface layer)."""

import functools
import logging
import os
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QEvent, QObject, Qt, QThread, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QStyle,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from certus.core.certus_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
    get_resource_path,
)
from certus.core.certus_metrology import ValidationStatus
from certus.metal.certus_metal_common import normalize_metal_progress_payload
from certus.metal.certus_metal_defaults import (
    DEFAULT_EM_MAX,
    DEFAULT_EM_MIN,
    DEFAULT_EXCEL_FILENAME,
    DEFAULT_MAXITER,
    DEFAULT_MIN_KNOT_DISTANCE,
    DEFAULT_MUTATION_MAX,
    DEFAULT_MUTATION_MIN,
    DEFAULT_NK_MAX,
    DEFAULT_NK_MIN,
    DEFAULT_NUM_KNOTS,
    DEFAULT_POPSIZE,
    DEFAULT_RECOMBINATION,
    DEFAULT_TOL,
    DEFAULT_UPDATING,
    DEFAULT_WORKERS,
)
from certus.ui.certus_metal_workflow_mixin import MetalBaseWorkflowMixin
from certus.ui.certus_plot import CertusScientificPlot
from certus.ui.certus_ui import (
    DATA_FILES_FILTER_EXTENDED,
    CertusActionBar,
    CertusBaseApp,
    CertusCard,
    CertusLogPanel,
    CertusStatusPill,
    CertusTheme,
    CertusThemeToggle,
    DetachedPlotWindow,
    EnhancedProgressWidget,
    apply_certus_theme,
    clone_plot_widget,
    confirm_stop_with_timeout,
    create_header_logo_widget,
    create_styled_button,
    enable_file_drop,
    format_count_kmg,
    get_export_config,
    install_standard_shortcuts,
    open_data_file_and_read,
    open_documentation,
    open_dropped_file,
    show_toast,
    stop_worker_and_thread,
)
from certus.ui.certus_ui_widgets_factory import create_info_icon, create_workflow_hint
from certus.utils.certus_data import (
    ReportSection,
    build_standard_report,
    read_data_file_robust,
)
from certus.utils.certus_load_summary import build_summary_plain_text, show_load_summary_dialog
from certus.utils.certus_services import IndexFitRequest, IndexFitService
from certus.utils.certus_ux import OBJ, build_premium_overrides


def setup_common_metal_plots(app) -> None:
    """Create the common METAL `n & k` tab widgets and wiring."""

    app.clues_plot = CertusScientificPlot(
        app,
        "Optimized Metal Optical Constants (n, k)",
        "Refractive Index (n)",
        "Wavelength (nm)",
    )

    app.p1 = app.clues_plot.getPlotItem()

    app.p2 = pg.ViewBox()

    app.p1.showAxis("right")

    app.p1.scene().addItem(app.p2)

    app.p1.getAxis("right").linkToView(app.p2)

    app.p2.setXLink(app.p1)

    app.p1.getAxis("left").setLabel(
        "Refractive Index (n)",
        color=CertusTheme.CHART_PRIMARY,
    )

    app.p1.getAxis("right").setLabel(
        "Extinction Coefficient (k)",
        color=CertusTheme.CHART_DANGER,
    )

    app.n_curve = pg.PlotCurveItem(pen=pg.mkPen(CertusTheme.CHART_PRIMARY, width=2))

    app.k_curve = pg.PlotCurveItem(pen=pg.mkPen(CertusTheme.CHART_DANGER, width=2, style=Qt.PenStyle.DashLine))

    app.p1.addItem(app.n_curve)

    app.p2.addItem(app.k_curve)

    def _sync_p2_geometry(*_args) -> None:
        try:
            if app.p1 is None or app.p2 is None or app.p1.vb is None:
                return
            scene_rect = app.p1.vb.sceneBoundingRect()
            if scene_rect.isValid() and scene_rect.width() > 0 and scene_rect.height() > 0:
                app.p2.setGeometry(scene_rect)
        except NUMERICAL_FAULT_EXCEPTIONS:
            return

    app.p1.vb.sigResized.connect(_sync_p2_geometry)

    app.tabs.addTab(app.clues_plot, "n, k")


class MetalBaseApp(MetalBaseWorkflowMixin, CertusBaseApp):
    """Base Class for Metal Characterization Apps (Single & Bilayer).

    Provides shared UI layout, file loading, and export logic."""

    # Module ID for help (override in subclass)

    MODULE_ID = "METAL"

    _LOCAL_OPTIM_PHASE = "local"

    def _on_optim_progress(self, data: dict) -> None:
        """Update the shared progress and keep the latest batch metrics."""
        data = normalize_metal_progress_payload(data)
        iteration = int(data["iteration"])
        mse = float(data.get("mse", 0.0))
        rmse = float(cast("Any", data.get("current_rmse", np.sqrt(mse) if mse > 0 else 0.0)))
        best_cost = float(data["best_cost"])
        best_rmse = float(cast("Any", data.get("best_rmse", np.sqrt(best_cost) if best_cost > 0 else 0.0)))
        mode = str(data["mode"]).lower()
        evals = int(data["evaluation_count"])
        elapsed_s = float(data["elapsed_s"])
        max_iter = int(data["max_iteration"])
        progress_pct = int(data["progress_pct"])

        self._auto_batch_last_progress = {
            "iteration": iteration,
            "mse": mse,
            "current_rmse": rmse,
            "best_rmse": best_rmse,
            "best_cost": best_cost,
            "evaluation_count": evals,
            "elapsed_s": elapsed_s,
            "mode": mode,
            "max_iteration": max_iter,
            "params": data.get("params"),
        }
        if getattr(self, "_auto_batch_mode", False):
            if best_rmse > 0 and np.isfinite(best_rmse):
                current = getattr(self, "_auto_batch_best_rmse", None)
                self._auto_batch_best_rmse = best_rmse if current is None else min(float(current), best_rmse)
            if best_cost > 0 and np.isfinite(best_cost):
                current = getattr(self, "_auto_batch_best_mse", None)
                self._auto_batch_best_mse = best_cost if current is None else min(float(current), best_cost)

        self._update_optim_progress_labels(data, rmse, iteration)
        self.progress_widget.update(
            iteration=iteration,
            max_iter=max_iter,
            evals=evals,
            phase="PGLOBAL" if mode == "global" else self._LOCAL_OPTIM_PHASE,
            extra_info=f"RMSE: {rmse:.6f} | Best RMSE: {best_rmse:.6f} | Time {int(elapsed_s)}s",
            progress_pct=progress_pct,
        )

    def _update_optim_progress_labels(self, data: dict, rmse: float, iteration: int) -> None:
        """Update optional window-specific progress labels."""

    def _uninstall_all_skeletons(self) -> None:
        """Uninstall all skeleton overlays from plots."""
        try:
            from certus.ui.certus_ui import remove_skeleton_loader
            for plot_attr in ["mse_plot", "reflectance_plot", "diel_plot"]:
                p = getattr(self, plot_attr, None)
                if p:
                    remove_skeleton_loader(p)
        except Exception as e:
            logging.getLogger("CERTUS").debug("Failsafe removing skeleton loaders: %s", e)

    def __init__(self, app_name="CERTUS-METAL", app_title="Metal Characterization") -> None:

        super().__init__()

        self.APP_NAME = app_name
        self.APP_TITLE = app_title
        self._apply_window_title()  # the base class titled the window before it had its name

        # Shared State

        self.target_data = None

        self.mse_data: dict[str, list[Any]] = {"iterations": [], "errors": []}

        self.rmse_history: list[Any] = []

        self._last_target_file = None

        # Setup Logger

        self._setup_logger(self.APP_NAME)

        # Apply Theme (Shared styles)

        self._apply_theme()

        # Build UI

        self.setup_ui()

        # Finalize

        self._finalize_init()

        # Initialize detached plots tracking

        self.detached_plot_windows = {}

    def _load_defaults(self) -> None:
        """Load default values for METAL applications"""

        # Reset file selection

        self.target_data = None

        self._last_target_file = None

        # Reset optimization data

        self.mse_data = {"iterations": [], "errors": []}

        self.rmse_history = []

        self.beam_stats = None

        # Reset UI elements

        if hasattr(self, "btn_load"):
            # Reset file selection display

            pass  # File button doesn't show filename

        # Reset parameter fields to defaults

        if hasattr(self, "widgets"):
            # Common metal defaults

            default_params = {"eM_min": "5.0", "eM_max": "50.0", "eL_nominal": "100.0", "eL_variation": "20.0"}

            for param, default_value in default_params.items():
                if param in self.widgets:
                    self.widgets[param].setText(default_value)

    def _create_labeled_input(self, label_text, widget, tooltip_text=None) -> Any:
        """Creates a horizontal layout with Label [Info] Widget (Shared)"""

        layout = QHBoxLayout()

        layout.setContentsMargins(0, 0, 0, 0)

        layout.setSpacing(10)

        lbl = QLabel(label_text)

        if tooltip_text:
            lbl.setToolTip(tooltip_text)

            widget.setToolTip(tooltip_text)

        layout.addWidget(lbl)

        if tooltip_text:
            layout.addWidget(create_info_icon(tooltip_text))

        layout.addStretch()

        layout.addWidget(widget)

        return layout

    def update_lambda_filters(self) -> None:
        """Updates wavelength filters (Shared)"""

        if self.target_data is not None:
            # handle both dict (SINGLE) and array (BILAYER potentially)

            # MetalBaseApp.load_target_file stores numpy array in self.target_data usually?

            # Wait, SINGLE stores dict {'lambda':..., 'R':...}

            # BILAYER stores numpy array via on_file_loaded hook?

            # Let's verify SINGLE vs BILAYER storage.

            # SINGLE: self.target_data = {'lambda': wls, 'R': ...}

            # BILAYER: self.target_data is stored as numpy array in base, but maybe overwritten?

            # Let's check BILAYER again.

            # BILAYER on_file_loaded: (data) -> assigns to self.target_data['lambda']? No.

            # Standardization required.

            # SINGLE uses dict. BILAYER uses?

            # Logic needs to handle both or standardize.

            # For now, safe check:

            l_data = None

            if isinstance(self.target_data, dict) and "lambda" in self.target_data:
                l_data = self.target_data["lambda"]

            elif isinstance(self.target_data, np.ndarray) and len(self.target_data.shape) > 1:
                l_data = self.target_data[:, 0]

            if l_data is not None:
                min_l = l_data.min()

                max_l = l_data.max()

                if "lmin_filter" in self.widgets:
                    self.widgets["lmin_filter"].setText(f"{min_l:.1f}")

                if "lmax_filter" in self.widgets:
                    self.widgets["lmax_filter"].setText(f"{max_l:.1f}")

    def _get_param_bounds(self, name) -> tuple:
        """Gets parameter bounds (Shared)"""

        # Assumes self.widgets[name_min] and self.widgets[name_max] exist

        p_min = float(self.widgets[f"{name}_min"].text())

        p_max = float(self.widgets[f"{name}_max"].text())

        if p_min == p_max:
            p_max += 1e-9

        return (p_min, p_max)

    def detach_current_plot(self) -> None:
        """Detaches current plot (Shared)"""

        current_widget = self.tabs.currentWidget()

        if current_widget is None:
            return

        current_index = self.tabs.currentIndex()

        plot_name = f"plot_{current_index}"

        plot_title = self.tabs.tabText(current_index)

        if plot_name in self.detached_plot_windows:
            if self.detached_plot_windows[plot_name].isVisible():
                self.detached_plot_windows[plot_name].raise_()

                return

        try:
            # Shared helper for cloning

            detached_plot_copy = clone_plot_widget(current_widget, title_override=plot_title)

            if detached_plot_copy is None:
                return  # Or log error

            detached_window = DetachedPlotWindow(detached_plot_copy, parent=self, title=plot_title)

            detached_window.closed_signal.connect(functools.partial(self.reattach_plot, plot_name))

            self.detached_plot_windows[plot_name] = detached_window

            detached_window.show()

        except NUMERICAL_FAULT_EXCEPTIONS as e:
            self.logger.error(f"Error creating detached window: {e}", exc_info=True)

    def reattach_plot(self, plot_name: str) -> None:
        """Reattaches detached plot (Shared)"""

        if plot_name in self.detached_plot_windows:
            detached_window = self.detached_plot_windows[plot_name]

            detached_window.deleteLater()

            del self.detached_plot_windows[plot_name]

    def _apply_theme(self) -> None:
        """Applies Certus theme with shared overrides"""

        plots = [
            getattr(self, "reflectance_plot", None),
            getattr(self, "mse_plot", None),
            getattr(self, "diel_plot", None),
            getattr(self, "clues_plot", None),
        ]

        # Filter None

        plots = [p for p in plots if p is not None]

        apply_certus_theme(
            self,
            plots=plots,
            overrides=f"""
            {build_premium_overrides()}
            """,
        )

        # Update extra widgets if they exist

        if hasattr(self, "progress_widget"):
            cast("Any", self.progress_widget.style()).unpolish(self.progress_widget)

            cast("Any", self.progress_widget.style()).polish(self.progress_widget)

    def setup_ui(self) -> None:
        """Builds a premium METAL layout with clear workflow hierarchy."""

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_split = self.main_splitter
        self.setCentralWidget(self.main_splitter)

        # === LEFT PANEL: Workflow / Controls ===
        left_panel_widget = QWidget()
        left_panel_widget.setMinimumWidth(340)
        left_panel_outer = QVBoxLayout(left_panel_widget)
        left_panel_outer.setContentsMargins(0, 0, 0, 0)
        left_panel_outer.setSpacing(0)

        self._create_header(left_panel_outer)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_panel_outer.addWidget(scroll_area, 1)

        left_panel = QWidget()
        scroll_area.setWidget(left_panel)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(10)

        workflow_card = CertusCard("Workflow")
        workflow_hint = create_workflow_hint(['Load data', 'Configure model', 'Run analysis', 'Review & export'])
        workflow_card.body.addWidget(workflow_hint)
        left_layout.addWidget(workflow_card)

        self.params_widget = QWidget()
        self.params_layout = QGridLayout(self.params_widget)
        self.params_layout.setContentsMargins(0, 0, 0, 0)
        self.params_layout.setHorizontalSpacing(10)
        self.params_layout.setVerticalSpacing(10)
        self._setup_parameter_grid(self.params_layout)
        self._install_parameter_grid_reflow()

        params_card = CertusCard("Parameters")
        params_card.body.setContentsMargins(10, 8, 10, 10)
        params_card.body.addWidget(self.params_widget)
        left_layout.addWidget(params_card)
        left_layout.addStretch()

        actions_card = CertusCard("Actions")
        actions_card.body.setContentsMargins(10, 8, 10, 10)
        actions_layout = QVBoxLayout()
        actions_layout.setContentsMargins(0, 0, 0, 0)
        self._create_action_buttons(actions_layout)
        actions_card.body.addLayout(actions_layout)
        left_panel_outer.addWidget(actions_card, 0)

        self.main_splitter.addWidget(left_panel_widget)

        # === RIGHT PANEL: Results / Plots ===
        self.right_splitter = QSplitter(Qt.Orientation.Vertical)

        plot_container = QWidget()
        plot_layout = QVBoxLayout(plot_container)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.setSpacing(12)

        plot_header = QWidget()
        plot_header.setStyleSheet(f"background: {CertusTheme.SURFACE}; border-bottom: 1px solid {CertusTheme.BORDER};")
        ph_layout = QHBoxLayout(plot_header)
        ph_layout.setContentsMargins(6, 2, 6, 2)
        detach_btn = create_styled_button("⬡  Detach Plot", "secondary")
        detach_btn.setFixedHeight(24)
        detach_btn.setToolTip("Detach the current plot tab into a separate floating window.")
        detach_btn.clicked.connect(self.detach_current_plot)
        ph_layout.addWidget(detach_btn)
        ph_layout.addStretch()
        plot_layout.addWidget(plot_header)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        self._setup_plots()
        plot_layout.addWidget(self.tabs)

        self.right_splitter.addWidget(plot_container)

        self.log_panel = CertusLogPanel(title="LOGS", visible=True, height=120, parent=self)
        self._log_panel = self.log_panel
        self.log_container = self.log_panel
        self.log_text = self.log_panel.log_text
        self.right_splitter.addWidget(self.log_panel)

        self.right_splitter.setSizes([900, 0])
        self.right_splitter.setCollapsible(0, False)
        self.main_splitter.addWidget(self.right_splitter)
        # NO stretch factor here, deliberately: pinning the left panel makes it
        # claim its full minimumSizeHint (442-453 px) at 1366x768, which costs
        # 3 points of plot area. Measured 2026-09-04 against tests/ui/ux_baseline_1366.json.
        self.main_splitter.setSizes([440, 1080])

        self._create_status_bar()

        install_standard_shortcuts(
            self,
            save=getattr(self, "save_config", None),
            load=getattr(self, "load_config", None),
            run=getattr(self, "start_optimization", None),
            stop=getattr(self, "stop_optimization", None),
            help=lambda: open_documentation(getattr(self, "MODULE_ID", "CERTUS_METAL")),
            toggle_logs=lambda: self.btn_details.setChecked(not self.btn_details.isChecked()),
        )

        def _on_data_drop(paths) -> None:
            if paths and hasattr(self, "load_target_file"):
                open_dropped_file(self, paths[0], self.load_target_file)

        enable_file_drop(self, _on_data_drop, extensions=("csv", "xlsx", "xls", "txt"))

    def _get_log_widget(self) -> Any:
        """Override to return the log text widget."""

        return getattr(self, "log_text", None)

    def _create_header(self, layout) -> None:
        """Shared header with Logo & Help using standardized widget"""

        # Pass self.APP_TITLE as subtitle if desired, or a generic one

        header = create_header_logo_widget(
            title_text=self.APP_NAME.replace("CERTUS_", "").replace("_", " "),
            subtitle_text=self.APP_TITLE,
            module_name=self.MODULE_ID,
        )

        self.btn_theme = CertusThemeToggle(header)

        cast("Any", header.layout()).addWidget(self.btn_theme)

        layout.addWidget(header)

    def _setup_parameter_grid(self, layout) -> None:
        """Override to add param groups"""

        pass

    def _install_parameter_grid_reflow(self) -> None:
        """Stack the parameter cards in one column when the panel is too narrow.

        The grid is built two cards wide (Physical | Material, Output | Live).
        That fits the 554 px panel of a 1920 px window and does NOT fit the
        384 px it gets at 1366x768. Measured 2026-09-04 at that size: the grid
        demanded 469 px, so 143 px of METAL_SINGLE and 24 px of METAL_BILAYER
        sat outside the viewport - and since the scroll area sets
        ScrollBarAlwaysOff, nothing on screen said the content was there.

        Re-adding the same widgets in one column costs vertical space, which the
        panel already scrolls, and costs nothing horizontally.
        """
        # BILAYER nests its own QGridLayout inside params_layout via addLayout,
        # so the cards are not direct children of params_layout. Take whichever
        # grid actually holds them.
        grid = self._find_parameter_grid(self.params_layout)
        self._param_grid = grid
        items = []
        if grid is not None:
            for i in range(grid.count()):
                widget = grid.itemAt(i).widget()
                if widget is not None:
                    row, col, row_span, col_span = grid.getItemPosition(i)
                    items.append((widget, row, col, row_span, col_span))
        self._param_grid_items = items
        self._param_grid_columns = 2
        self._param_grid_two_col_min = 0
        self._param_grid_reflowing = False
        self.params_widget.installEventFilter(self)

    @staticmethod
    def _find_parameter_grid(layout, _depth: int = 0):
        """The QGridLayout holding the parameter cards, however it was nested.

        SINGLE adds the cards straight into params_layout. BILAYER builds its own
        QGridLayout, wraps it in a bare QWidget and adds THAT, so the grid is a
        child widget's layout rather than a sub-layout - searching only
        sub-layouts found nothing and the reflow stayed inert.
        """
        from PyQt6.QtWidgets import QGridLayout

        if layout is None or _depth > 4:
            return None
        if isinstance(layout, QGridLayout) and sum(
            1 for i in range(layout.count()) if (it := layout.itemAt(i)) is not None and it.widget() is not None
        ) >= 2:
            return layout
        for i in range(layout.count()):
            item = layout.itemAt(i)
            found = MetalBaseApp._find_parameter_grid(item.layout(), _depth + 1)
            if found is not None:
                return found
            widget = item.widget()
            if widget is not None:
                found = MetalBaseApp._find_parameter_grid(widget.layout(), _depth + 1)
                if found is not None:
                    return found
        return None

    def _parameter_panel_overflow(self) -> int:
        """How many pixels of the panel sit outside its viewport, if any."""
        from PyQt6.QtWidgets import QScrollArea

        node = self.params_widget.parentWidget()
        while node is not None:
            if isinstance(node, QScrollArea):
                bar = node.horizontalScrollBar()
                return int(bar.maximum()) if bar is not None else 0
            node = node.parentWidget()
        return 0

    def _parameter_panel_viewport_width(self) -> int:
        """Width the cards actually get, i.e. the scroll area's viewport."""
        from PyQt6.QtWidgets import QScrollArea

        node = self.params_widget.parentWidget()
        while node is not None:
            if isinstance(node, QScrollArea):
                return cast("Any", node.viewport()).width()
            node = node.parentWidget()
        return self.params_widget.width()

    def eventFilter(self, obj, event) -> bool:
        """Reflow the parameter grid when its own width changes."""
        if obj is getattr(self, "params_widget", None) and event.type() == QEvent.Type.Resize:
            self._reflow_parameter_grid()
        return super().eventFilter(obj, event)

    def _reflow_parameter_grid(self) -> None:
        items = getattr(self, "_param_grid_items", None)
        if not items or self._param_grid_reflowing:
            return

        # Remember what two columns actually demand; it is only observable while
        # the grid IS in two columns.
        grid = self._param_grid
        if grid is None:
            return

        # Drive this from the overflow the panel ACTUALLY has, not from the
        # grid's own minimum: on BILAYER the grid asks 350 px inside a 384 px
        # viewport - it "fits" - while the card margins around it push the panel
        # 24 px past the edge. The scrollbar's maximum is the only figure that
        # accounts for every margin between the cards and the viewport.
        viewport = self._parameter_panel_viewport_width()
        overflow = self._parameter_panel_overflow()
        if self._param_grid_columns == 2:
            if overflow > 0:
                # Remember the width at which two columns stopped fitting, so the
                # way back is a measurement rather than a guessed threshold.
                self._param_grid_two_col_min = viewport + overflow
                wanted = 1
            else:
                wanted = 2
        else:
            needed = self._param_grid_two_col_min
            wanted = 2 if (needed > 0 and viewport >= needed) else 1
        if wanted == self._param_grid_columns:
            return

        self._param_grid_reflowing = True
        try:
            while grid.count():
                grid.takeAt(0)
            if wanted == 2:
                for widget, row, col, row_span, col_span in items:
                    grid.addWidget(widget, row, col, row_span, col_span)
                grid.setColumnStretch(0, 1)
                grid.setColumnStretch(1, 1)
            else:
                for index, (widget, *_position) in enumerate(items):
                    grid.addWidget(widget, index, 0, 1, 1)
                grid.setColumnStretch(0, 1)
                grid.setColumnStretch(1, 0)
            self._param_grid_columns = wanted
        finally:
            self._param_grid_reflowing = False

    def _setup_plots(self) -> None:
        """Override to add tabs"""

        pass

    def on_toggle_details(self, checked) -> None:

        self.log_container.setVisible(checked)

        h = self.right_splitter.height()

        if checked:
            self.right_splitter.setSizes([int(h * 0.8), int(h * 0.2)])

        else:
            self.right_splitter.setSizes([h, 0])

    # === SHARED UI COMPONENT FACTORIES ===

    def _create_group_box(self, title) -> tuple:

        c = CertusCard(title)

        lay = c.body

        lay.setSpacing(10)

        lay.setContentsMargins(8, 12, 8, 8)

        return c, lay

    def _create_divider(self) -> QWidget:
        """Create a subtle horizontal divider for premium grouping."""

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Plain)
        line.setStyleSheet(f"color: {CertusTheme.BORDER}; background: {CertusTheme.BORDER};")
        line.setFixedHeight(1)
        return line

    def _create_input_group(self) -> Any:

        c, lay = self._create_group_box("Input Data")

        self.btn_load = create_styled_button(" Load File...", "secondary")
        self.btn_load.setToolTip(
            "Load a data file (CSV or Excel) containing columns:\n"
            "λ (nm), R, [T], [Rback] — percentage or 0-1 scale accepted."
        )
        self.btn_load.clicked.connect(self.load_target_file)
        lay.addWidget(self.btn_load)

        self.lbl_file = QLabel("No file loaded")
        self.lbl_file.setStyleSheet(CertusTheme.get_hint_text_style())
        lay.addWidget(self.lbl_file)

        self.workflow_status = QLabel("Ready to load a spectrum")
        self.workflow_status.setStyleSheet(CertusTheme.get_hint_text_style())
        lay.addWidget(self.workflow_status)
        lay.addWidget(self._create_divider())

        lay.addWidget(QLabel("Wavelength filter"))

        fl = QGridLayout()
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setHorizontalSpacing(8)
        fl.setVerticalSpacing(6)

        fl.addWidget(QLabel("λ min"), 0, 0)
        self.widgets["lmin_filter"] = QLineEdit()
        self.widgets["lmin_filter"].setToolTip(
            "Minimum wavelength (nm) used for fitting. Rows below this value are excluded."
        )
        fl.addWidget(self.widgets["lmin_filter"], 0, 1)

        fl.addWidget(QLabel("λ max"), 1, 0)
        self.widgets["lmax_filter"] = QLineEdit()
        self.widgets["lmax_filter"].setToolTip(
            "Maximum wavelength (nm) used for fitting. Rows above this value are excluded."
        )
        fl.addWidget(self.widgets["lmax_filter"], 1, 1)

        lay.addLayout(fl)
        return c

    def _create_output_group(self) -> Any:

        c = CertusCard("Output")
        lay = QGridLayout()
        lay.setContentsMargins(8, 12, 8, 8)
        lay.setHorizontalSpacing(8)
        lay.setVerticalSpacing(6)
        c.body.addLayout(lay)

        self.widgets["excel_filename"] = QLineEdit(DEFAULT_EXCEL_FILENAME)
        self.widgets["excel_filename"].setToolTip("Name of the Excel output file. Written to the reports/ directory.")

        lay.addWidget(QLabel("File"), 0, 0)
        lay.addWidget(self.widgets["excel_filename"], 0, 1)
        return c

    def _add_parameter_rows(self, layout, fields) -> None:
        """Add the fields with the same dimensions, labels and tooltips in both windows."""
        for key, default, label, tooltip in fields:
            edit = QLineEdit(str(default))
            edit.setFixedHeight(24)
            self.widgets[key] = edit
            layout.addLayout(self._create_labeled_input(label, edit, tooltip))

    def _create_physical_params_group(self, dielectric_fields=()) -> CertusCard:
        card, layout = self._create_group_box("Physical Parameters")
        layout.setSpacing(4)
        self._add_parameter_rows(layout, (
            ("eM_min", DEFAULT_EM_MIN, "eM min:", "Minimum expected thickness of the metal layer (nm)."),
            ("eM_max", DEFAULT_EM_MAX, "eM max:", "Maximum expected thickness of the metal layer (nm)."),
            *dielectric_fields,
        ))
        return card

    def _create_material_params_group(self) -> CertusCard:
        card, layout = self._create_group_box("Material Parameters")
        layout.setSpacing(4)
        self._add_material_specific_rows(layout)
        layout.addSpacing(10)
        self._add_parameter_rows(layout, (
            ("num_knots", DEFAULT_NUM_KNOTS, "Knots:", "Number of control points for B-Spline."),
            ("nk_min", DEFAULT_NK_MIN, "n,k min:", "Lower bound for n and k."),
            ("nk_max", DEFAULT_NK_MAX, "n,k max:", "Upper bound for n and k."),
            ("min_knot_dist", DEFAULT_MIN_KNOT_DISTANCE, "Knot Dist:",
             "Minimum spectral distance between knots (nm)."),
        ))
        return card

    def _add_material_specific_rows(self, layout) -> None:
        """Subclasses add the substrate selector or the dielectric underlayer fields."""

    def load_target_file(self, filepath=None) -> bool:
        """robust loading logic (Shared). Returns True once the file is loaded, False when none was chosen or it failed."""

        if filepath is None or isinstance(filepath, bool):
            filepath, df = open_data_file_and_read(
                self,
                "Open Reflectance File",
                DATA_FILES_FILTER_EXTENDED,
            )

            if filepath is None:
                return False

        else:
            df = read_data_file_robust(filepath)

        if not filepath:
            return False

        try:
            # Basic validation
            if len(df.columns) < 2:
                raise ValueError("Files needs >= 2 cols")

            # Store raw data (subclass processes it)
            self._last_target_file = filepath
            self.lbl_file.setText(Path(filepath).name)
            if hasattr(self, "workflow_status"):
                self.workflow_status.setText("Spectrum loaded — configure parameters and run")

            # Common processing: wavelengths

            data = df.to_numpy()

            data = data[data[:, 0].argsort()]  # Sort lambda

            self.target_data = data  # Store raw

            self.logger.info(f"Loaded spectrum {Path(filepath).name} — {len(data)} points")

            if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                n_rows = int(data.shape[0]) if isinstance(data, np.ndarray) else 0

                finite_wls = data[:, 0][np.isfinite(data[:, 0])] if n_rows > 0 else np.array([])
                lmin = float(np.min(finite_wls)) if finite_wls.size > 0 else float("nan")
                lmax = float(np.max(finite_wls)) if finite_wls.size > 0 else float("nan")

                _sub_w = self.widgets.get("substrate")
                substrate_txt = (_sub_w.currentText() if _sub_w is not None else "(unknown)").upper()

                _ncols = int(data.shape[1]) if isinstance(data, np.ndarray) and data.ndim == 2 else 0
                faces_txt = f"{_ncols - 1} column(s)" if _ncols > 1 else "(unknown)"

                summary = build_summary_plain_text(
                    "CERTUS METAL - Load Summary",
                    [
                        f"File: {Path(filepath).resolve(strict=False)}",
                        "",
                        "General",
                        f"SUBSTRATE: {substrate_txt}",
                        f"FACES: {faces_txt}",
                        (f"Rows: {n_rows}", n_rows <= 0),
                        "",
                        "Data",
                        (
                            f"Columns: {int(data.shape[1]) if isinstance(data, np.ndarray) and data.ndim == 2 else 0}",
                            False,
                        ),
                        (
                            f"Wavelength range: [{lmin:.1f}, {lmax:.1f}] nm",
                            not (np.isfinite(lmin) and np.isfinite(lmax) and lmax > lmin),
                        ),
                    ],
                )

                show_load_summary_dialog(self, "METAL Load Summary", summary)

            # Subclass hook

            if hasattr(self, "on_file_loaded"):
                self.on_file_loaded(data)
            return True

        except NUMERICAL_FAULT_EXCEPTIONS as e:
            QMessageBox.warning(self, "Load Error", self.describe_error(e))
            return False

    def update_stats_display(self) -> None:

        self.stats_label.setText(
            f"{format_count_kmg(self.stat_counters['MS'])} evals  |  {format_count_kmg(self.stat_counters['MCS'])} iterations  |  {format_count_kmg(self.stat_counters['SP'])} points"
        )

    def on_stats_update(self, ctype, inc) -> None:

        if ctype in self.stat_counters:
            self.stat_counters[ctype] += inc

            self.update_stats_display()

    def on_optimization_error(self, error_message) -> None:
        """Handles optimization error"""
        self._uninstall_all_skeletons()
        self.progress_widget.stop("Error")
        QMessageBox.critical(self, "Optimization Error", error_message)
        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)

    def _on_beam_error(self, error_message) -> None:
        """Handles beam analysis error"""
        self._uninstall_all_skeletons()
        self.progress_widget.stop("Error: Beam")
        QMessageBox.critical(self, "Beam Analysis Error", error_message)
        self.btn_run.setEnabled(True)
        self.btn_beam.setEnabled(True)
        self.btn_stop.setEnabled(False)

    _COMPUTATION_THREADS = ("optimization_thread", "beam_thread")  # type: ignore[assignment]  # base CertusAppRunStateMixin infers tuple[()] for empty default

    def closeEvent(self, event) -> None:
        """Clean up all worker threads on close."""
        if not self.confirm_close_during_run(event):  # D41: ask before the workers below are stopped
            return
        for attr in ("worker", "beam_worker"):
            w = getattr(self, attr, None)
            if w and hasattr(w, "stop"):
                w.stop()
        for attr in ("optimization_thread", "beam_thread"):
            t = getattr(self, attr, None)
            if t is not None:
                try:
                    if t.isRunning():
                        t.quit()

                        if not t.wait(2000):
                            logging.critical(
                                f"{attr} did not stop within 2s in closeEvent - skipping terminate() to avoid unsafe thread kill."
                            )

                except RuntimeError:
                    logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

        super().closeEvent(event)

    # --- Config hooks (unified contract) ---
    #
    # ``_collect_config`` / ``_apply_config`` are the names used by
    # :class:`CertusBaseApp` (``certus_ui.py``). METAL historically used
    # ``_get_config_dict`` / ``_apply_config_dict``; both names are
    # supported so existing subclasses (METAL_SINGLE / METAL_BILAYER) that
    # override the legacy names keep working while new code can rely on the
    # unified contract.

    def _get_config_dict(self) -> dict:
        """Legacy alias for :meth:`_collect_config` (kept for METAL subclasses)."""

        return {}

    def _apply_config_dict(self, config) -> None:
        """Legacy alias for :meth:`_apply_config` (kept for METAL subclasses)."""

        pass

    def _collect_config(self) -> Any:
        """Unified config collector. Defaults to :meth:`_get_config_dict` so

        subclasses overriding the legacy hook keep working transparently."""

        config = self._get_config_dict()

        if getattr(self, "target_data", None) is not None:
            config["target_file"] = getattr(self, "_last_target_file", "")
            config["target_schema"] = "lambda_R_T_Rback"

        if hasattr(self, "final_results") and self.final_results is not None:
            result = self.final_results["result"]

            config["optimization_result"] = {
                "mse": float(result.fun),
                "params": result.x.tolist(),
                "nfev": int(result.nfev) if hasattr(result, "nfev") else 0,
            }

        return config

    def _apply_config(self, config) -> None:
        """Unified config applier. Defaults to :meth:`_apply_config_dict` so

        subclasses overriding the legacy hook keep working transparently."""

        if "physical_params" not in config:
            raise ValueError("Invalid configuration file format.")

        if "excel_filename" in self.widgets:
            self.widgets["excel_filename"].setText(config.get("excel_filename", DEFAULT_EXCEL_FILENAME))

        self._apply_config_dict(config)

        filt = config.get("filters", {})
        for key, default in (("lmin_filter", 400), ("lmax_filter", 1000)):
            if key in self.widgets:
                self.widgets[key].setText(str(filt.get(key, default)))
        self.update_lambda_filters()
        target_file = config.get("target_file", "")
        if target_file and Path(target_file).exists():
            self.load_target_file(target_file)
            # Loading resets the window to the target's full range: the saved one wins (audit 2026-11-15, M-L6e).
            for key in ("lmin_filter", "lmax_filter"):
                if key in filt and key in self.widgets:
                    self.widgets[key].setText(str(filt[key]))
        elif target_file:
            self.logger.warning(f"Target file from config not found: {target_file}")

    def _post_save_config(self, filename: str) -> None:

        self.notify_info("Save Successful", f"Configuration saved to\n{filename}")

    def _post_load_config(self, filename: str, config: dict) -> None:

        if getattr(self, "_auto_batch_mode", False):
            # An unattended batch has nobody to click a modal dialog: it would wait forever.
            self.logger.info("Configuration loaded from %s", filename)
            return

        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            p = config.get("physical_params", {}) if isinstance(config, dict) else {}

            _sub_w = self.widgets.get("substrate")
            substrate_txt = (_sub_w.currentText() if _sub_w is not None else "(unknown)").upper()

            target_file = config.get("target_file", "")

            summary = build_summary_plain_text(
                "CERTUS METAL - Config Summary",
                [
                    f"File: {Path(filename).resolve(strict=False)}",
                    "",
                    "General",
                    f"SUBSTRATE: {substrate_txt}",
                    f"Target file from config: {target_file or '(none)'}",
                    (
                        f"Target file exists: {'yes' if (target_file and Path(target_file).exists()) else 'no'}",
                        bool(target_file) and not Path(target_file).exists(),
                    ),
                    "",
                    "Compatibility checks",
                    f"Physical params keys: {len(p)}",
                    (
                        f"Optimization params present: {'yes' if 'optimization_params' in config else 'no'}",
                        "optimization_params" not in config,
                    ),
                    (f"Filter params present: {'yes' if 'filters' in config else 'no'}", "filters" not in config),
                ],
            )

            show_load_summary_dialog(self, "METAL Config Summary", summary)

        self.notify_info("Load Successful", f"Configuration loaded from\n{filename}")

    # Abstract methods

    def start_optimization(self) -> None:

        raise NotImplementedError

    def copy_logs_to_clipboard(self) -> None:
        """Copy logs to clipboard (delegates to certus_ui.copy_app_logs_to_clipboard)."""
        from certus.ui.certus_ui import copy_app_logs_to_clipboard
        if copy_app_logs_to_clipboard(self) and hasattr(self, "status_label"):
            self.status_label.setText("Logs copied to clipboard!")

    # --- Standard report adoption (P6, opt-in) -----------------------------
    #
    # ``export_via_builder`` lets METAL subclasses produce an Excel + HTML
    # report through the unified :func:`certus_data.build_standard_report`
    # instead of hand-rolling their own Excel writer + HTML generator. The
    # existing ``export_results`` implementations are preserved; new code or
    # migrations can call this helper directly.

    def export_via_builder(
        self,
        sections: list[ReportSection],
        *,
        excel_path: str | None = None,
        html_path: str | None = None,
        html_title: str | None = None,
    ) -> dict[str, bool]:
        """Build a standard report (Excel + HTML) from ``sections``."""

        title = html_title or f"{getattr(self, 'APP_TITLE', 'CERTUS')} — Report"
        try:
            self.set_validation_status("OK")
        except (RuntimeError, AttributeError, TypeError, ValueError):
            logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        run_manifest = None
        try:
            seed_val = None
            for _seed_candidate in (
                getattr(self, "run_seed", None),
                getattr(self, "random_seed", None),
                getattr(self, "ensemble_seed", None),
                getattr(self, "_loaded_config", {}).get("seed")
                if isinstance(getattr(self, "_loaded_config", None), dict)
                else None,
                getattr(self, "_loaded_config", {}).get("random_seed")
                if isinstance(getattr(self, "_loaded_config", None), dict)
                else None,
                getattr(self, "_loaded_config", {}).get("ensemble_seed")
                if isinstance(getattr(self, "_loaded_config", None), dict)
                else None,
            ):
                if _seed_candidate is None:
                    continue
                try:
                    seed_val = int(_seed_candidate)
                    break
                except (TypeError, ValueError):
                    continue

            status_txt = str(getattr(self, "validation_status", "OK") or "OK")
            try:
                status_val = ValidationStatus(status_txt)
            except ValueError:
                status_val = ValidationStatus.OK
            svc = IndexFitService(runner=lambda _cfg: getattr(self, "_last_result", {}) or {})
            req = IndexFitRequest(
                config={
                    "module": str(getattr(self, "MODULE_ID", "CERTUS_METAL")),
                    "app_title": str(getattr(self, "APP_TITLE", "CERTUS METAL")),
                },
                source_paths=[
                    p
                    for p in (
                        str(getattr(self, "filename", "") or "").strip(),
                        str(getattr(self, "_last_config_file", "") or "").strip(),
                    )
                    if p
                ],
                seed=seed_val,
                app_id=str(getattr(self, "MODULE_ID", "CERTUS_METAL")),
                app_version=str(getattr(self, "MODULE_VERSION", "unknown")),
                warnings=list(getattr(self, "validation_warnings", []) or []),
                status=status_val,
            )
            run_manifest = svc.fit(req).manifest
        except NUMERICAL_FAULT_EXCEPTIONS as exc:
            logger = getattr(self, "logger", None)
            if logger is not None:
                logger.warning("METAL manifest generation failed: %s", exc)
            run_manifest = None
        result = build_standard_report(
            sections,
            excel_path=excel_path,
            html_path=html_path,
            html_title=title,
            run_manifest=run_manifest,
            require_complete_manifest=True,
        )
        logger = getattr(self, "logger", None)
        if logger is not None:
            for kind, ok in result.items():
                target = excel_path if kind == "excel" else html_path
                if ok:
                    logger.info(f"Standard report {kind} written: {target}")
                else:
                    logger.warning(f"Standard report {kind} failed: {target}")
        return result

    # --- Shared by METAL_SINGLE and METAL_BILAYER ----------------------------------
    #
    # Each application provides what these methods call: _compile_numba_kernels (its
    # warm-up calls), _resolve_config_target_file, maybe_quit_after_auto_batch,
    # and _do_export_results, the writer of its own report.

    #: Opening words of the error logged when the report export fails.
    EXPORT_FAILURE_LOG = "Error exporting"

    def _warmup_numba(self) -> None:
        """JIT precompilation via background thread"""
        self._start_numba_warmup_thread()
