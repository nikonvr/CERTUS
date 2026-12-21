"""Launch, stop, export and auto-batch steps of the two METAL windows, with the controls that drive them."""

import logging
import os
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import numpy as np
from PyQt6.QtCore import QObject, Qt, QThread, QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QStyle,
    QVBoxLayout,
)

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, get_resource_path
from certus.metal.certus_metal_defaults import (
    DEFAULT_MAXITER,
    DEFAULT_MUTATION_MAX,
    DEFAULT_MUTATION_MIN,
    DEFAULT_POPSIZE,
    DEFAULT_RECOMBINATION,
    DEFAULT_TOL,
    DEFAULT_UPDATING,
    DEFAULT_WORKERS,
)
from certus.ui.certus_ui import (
    CertusActionBar,
    CertusCard,
    CertusStatusPill,
    CertusTheme,
    CertusThemeToggle,
    EnhancedProgressWidget,
    confirm_stop_with_timeout,
    get_export_config,
    show_toast,
    stop_worker_and_thread,
)
from certus.utils.certus_ux import OBJ

if TYPE_CHECKING:
    from certus.ui.certus_ui import CertusBaseApp

    class _MetalBaseHost(CertusBaseApp):
        """What `MetalBaseApp` lends to these steps."""

        mse_data: dict[str, list[Any]]
else:
    _MetalBaseHost = object


class MetalBaseWorkflowMixin(_MetalBaseHost):
    """Launch, stop, export and auto-batch steps for `MetalBaseApp`."""

    def _create_action_buttons(self, layout) -> None:
        """Start/Stop/Details"""

        container = QVBoxLayout()

        r1 = QHBoxLayout()

        self.btn_run = QPushButton("▶  Run")
        self.btn_run.setObjectName(OBJ.PRIMARY_BUTTON)
        self.btn_run.setCursor(Qt.CursorShape.PointingHandCursor)

        self.btn_run.setFixedHeight(40)

        self.btn_run.setToolTip("Run the optimization pipeline to extract the metal optical constants.")

        self.btn_run.clicked.connect(self.start_optimization)  # Subclass must implement start_optimization

        r1.addWidget(self.btn_run)

        self.btn_stop = QPushButton("■  Stop")
        self.btn_stop.setObjectName(OBJ.DANGER_BUTTON)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)

        self.btn_stop.setFixedHeight(40)

        self.btn_stop.setEnabled(False)

        self.btn_stop.setToolTip("Stop the running optimization and keep the best result found so far.")

        self.btn_stop.clicked.connect(self.stop_optimization)

        r1.addWidget(self.btn_stop)

        container.addLayout(r1)

        # Beam Analysis Button (Subclasses enable it)

        try:
            self.btn_beam = QPushButton("Beam Scan")

            beam_icon = cast("Any", self.style()).standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)

            self.btn_beam.setIcon(beam_icon)

        except (ImportError, AttributeError):
            self.btn_beam = QPushButton("Beam Analysis")

        self.btn_beam.setFixedHeight(34)

        self.btn_beam.setEnabled(False)  # Disabled until optimization finishes

        self.btn_beam.setToolTip(
            "Run a beam scan: vary thickness (eM) around the optimum to map the\n"
            "RMSE valley and assess solution uniqueness."
        )

        self.btn_beam.setStyleSheet(
            f"background: {CertusTheme.BACKGROUND}; color: {CertusTheme.TEXT_MAIN}; border: 1px solid {CertusTheme.BORDER}; border-radius: 4px;"
        )

        # Connect to hypothetical handler (subclass must implement or crash/noop)

        def _start_beam_analysis_if_available(*_args) -> None:
            getattr(self, "start_beam_analysis", lambda: None)()

        self.btn_beam.clicked.connect(_start_beam_analysis_if_available)

        action_bar = CertusActionBar()

        action_bar.add_widget(self.btn_beam)

        self.btn_details = QPushButton("Logs")
        self.btn_details.setFixedHeight(34)

        self.btn_details.setCheckable(True)

        self.btn_details.setToolTip("Show or hide the live log panel below the plots.")

        self.btn_details.clicked.connect(self.on_toggle_details)

        action_bar.add_widget(self.btn_details)

        from certus.utils.certus_reset_framework import create_reset_button

        self.clear_btn = create_reset_button(self)

        action_bar.add_widget(self.clear_btn)

        action_bar.add_stretch()

        container.addWidget(action_bar)

        layout.addLayout(container)

    def _create_live_params_group(self) -> CertusCard:
        """

        Creates standardized Live Parameters display group (updated during optimization).

        Returns:

            CertusCard with QLabel widgets stored in self.widgets

        """

        c, lay = self._create_group_box("Live Parameters")

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Thickness"))
        row1.addStretch()
        self.widgets["live_eM"] = QLabel("--")
        self.widgets["live_eM"].setStyleSheet(f"font-weight: bold; color: {CertusTheme.PRIMARY};")
        row1.addWidget(self.widgets["live_eM"])
        row1.addWidget(QLabel("nm"))
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("RMSE"))
        row2.addStretch()
        self.widgets["live_MSE"] = QLabel("--")
        self.widgets["live_MSE"].setStyleSheet(f"font-weight: bold; color: {CertusTheme.SUCCESS};")
        row2.addWidget(self.widgets["live_MSE"])
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Iterations"))
        row3.addStretch()
        self.widgets["live_iter"] = QLabel("--")
        row3.addWidget(self.widgets["live_iter"])
        lay.addLayout(row3)

        return c

    def _create_status_bar(self) -> None:

        self.status_bar = QStatusBar()

        self.setStatusBar(self.status_bar)

        self.status_bar.setStyleSheet(CertusTheme.get_status_bar_stylesheet())

        self.status_label = CertusStatusPill("Ready", "ready")
        self.status_label.setToolTip("Current application state and optimization progress.")

        self.status_bar.addWidget(self.status_label, 1)

        self.stat_counters = {"MS": 0, "MCS": 0, "SP": 0}

        self.stats_label = QLabel("0 evals  |  0 iterations  |  0 points")

        self.stats_label.setToolTip(
            "Objective function evaluations  |  Monte Carlo / iterations  |  Spectral points processed"
        )

        self.status_bar.addPermanentWidget(self.stats_label)

        self.progress_widget = EnhancedProgressWidget()
        self.progress_widget.setToolTip("Optimization progress and live convergence feedback.")

        self.status_bar.addPermanentWidget(self.progress_widget)

        self.btn_theme = CertusThemeToggle(self)
        self.btn_theme.setToolTip("Toggle between light and dark themes.")

        self.status_bar.addPermanentWidget(self.btn_theme)

    def _metal_start_optimization(
        self,
        worker_class: type[QObject],
        build_bounds_fn: Callable[[dict, np.ndarray], np.ndarray],
        build_params_fn: Callable[[dict], None] | None = None,
        before_run_fn: Callable[[dict], bool] | None = None,
    ) -> None:
        """Shared logic for starting metal optimization."""
        if getattr(self, "optimization_thread", None) is not None:
            try:
                if cast("Any", self).optimization_thread.isRunning():
                    if getattr(self, "worker", None):
                        cast("Any", self).worker.stop()
                    cast("Any", self).optimization_thread.quit()
                    if not cast("Any", self).optimization_thread.wait(2000):
                        logging.critical(
                            "Optimization thread did not stop within 2s - skipping terminate() to avoid unsafe thread kill."
                        )
            except RuntimeError:
                pass
            self.optimization_thread = None
            self.worker = None

        if self.target_data is None:
            from certus.utils.errors import show_error
            show_error(self, "optim_no_data")
            return
        try:
            has_points = len(self.target_data) > 0
        except TypeError:
            has_points = True
        if not has_points:
            from certus.utils.errors import show_error
            show_error(self, "optim_no_data")
            return

        try:
            p = {k: v.text() for k, v in self.widgets.items() if isinstance(v, QLineEdit)}
            params: Any = {k: float(v) for k, v in p.items() if k not in ["excel_filename"]}
            
            params.update(
                {
                    "excel_filename": self.widgets["excel_filename"].text(),
                    "popsize": DEFAULT_POPSIZE,
                    "maxiter": DEFAULT_MAXITER,
                    "tol": DEFAULT_TOL,
                    "mutation_min": DEFAULT_MUTATION_MIN,
                    "mutation_max": DEFAULT_MUTATION_MAX,
                    "recombination": DEFAULT_RECOMBINATION,
                    "updating": DEFAULT_UPDATING,
                    "workers": DEFAULT_WORKERS,
                }
            )

            if build_params_fn:
                build_params_fn(params)

            mask = (self.target_data["lambda"] >= params["lmin_filter"]) & (
                self.target_data["lambda"] <= params["lmax_filter"]
            )
            target_lambda_filtered = self.target_data["lambda"][mask]
            
            params["target_lambda"] = target_lambda_filtered
            params["target_r"] = self.target_data["R"][mask]
            
            if "T" in self.target_data:
                params["target_t"] = self.target_data["T"][mask]
            if "Rback" in self.target_data:
                params["target_rb"] = self.target_data["Rback"][mask]

            if before_run_fn and not before_run_fn(params):
                return

            bounds = build_bounds_fn(params, target_lambda_filtered)
            params["bounds"] = bounds

        except (ValueError, KeyError) as e:
            QMessageBox.critical(self, "Parameter Error", f"Invalid value: {self.describe_error(e)}")
            return

        self.mse_data = {"iterations": [], "errors": []}
        self.mse_curve.setData([], [])
        if hasattr(self, "diel_curve"):
            self.diel_curve.setData([], [])

        for label in [
            "live_eM", "live_MSE", "live_eM_label", "live_eL_label",
            "live_n_infini_label", "live_A_diel_label", "live_mse_label"
        ]:
            if label in self.widgets:
                self.widgets[label].setText("...")

        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)

        self._last_worker_params = params.copy()
        self.optimization_thread = QThread()
        self.worker = worker_class(params)
        self.worker.moveToThread(self.optimization_thread)

        self.optimization_thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.on_optimization_finished)
        self.worker.progress.connect(self.update_plots)
        self.worker.progress.connect(self._on_optim_progress)
        self.worker.error.connect(self.on_optimization_error)
        self.worker.stats_update.connect(self.on_stats_update)

        self.worker.finished.connect(self.optimization_thread.quit)
        self.worker.error.connect(self.optimization_thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.optimization_thread.finished.connect(self.optimization_thread.deleteLater)

        self._optim_max_iter = params.get("maxiter", DEFAULT_MAXITER)
        self.progress_widget.start()
        self.optimization_thread.start()

        self.stat_counters = {"MS": 0, "MCS": 0, "SP": 0}
        self.update_stats_display()

    def stop_optimization(self) -> None:
        """Confirm-then-stop for optimization and beam analysis workers.

        Shared implementation used by both METAL_SINGLE and METAL_BILAYER.
        Subclasses can override ``_extra_stop_cleanup`` for app-specific
        post-stop logic.
        """

        self._uninstall_all_skeletons()

        if not confirm_stop_with_timeout(self):
            return

        if hasattr(self, "progress_widget"):
            self.progress_widget.stop("Cancelled")

        logger = getattr(self, "logger", None)

        stop_worker_and_thread(
            getattr(self, "worker", None),
            getattr(self, "optimization_thread", None),
            timeout_ms=3000,
            logger=logger,
            label="Optimization thread",
        )
        stop_worker_and_thread(
            getattr(self, "beam_worker", None),
            getattr(self, "beam_thread", None),
            timeout_ms=3000,
            logger=logger,
            label="Beam analysis thread",
        )

        if hasattr(self, "btn_run"):
            self.btn_run.setEnabled(True)
        if hasattr(self, "btn_beam"):
            self.btn_beam.setEnabled(True)
        if hasattr(self, "btn_stop"):
            self.btn_stop.setEnabled(False)

        extra = getattr(self, "_extra_stop_cleanup", None)
        if callable(extra):
            extra()

    @staticmethod
    def widget_to_b64(widget) -> str:
        """Capture a QWidget as a base64-encoded PNG string for HTML reports.

        Returns an empty string if the widget is None or does not support
        ``grab()`` (e.g. during headless / offscreen testing).
        """
        if widget is None:
            return ""
        try:
            import base64

            from PyQt6.QtCore import QBuffer, QIODevice

            img = widget.grab().toImage()
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            return base64.b64encode(buf.data()).decode()
        except (RuntimeError, AttributeError, TypeError, ValueError, OSError):  # QBuffer / grab may fail headless
            return ""

    def export_results(self) -> None:
        """Exports results to Excel + HTML (Single/Beam)"""

        if hasattr(self, "beam_stats") and self.beam_stats is not None:
            self._export_beam_results()
            return

        if not hasattr(self, "final_results"):
            show_toast(self, "Please run optimization first.", "warning")
            return

        # Prepare data
        reports_dir = get_resource_path("reports")
        os.makedirs(reports_dir, exist_ok=True)

        # Self-export check logic handled by caller usually or here
        if not get_export_config():
            return

        try:
            self._do_export_results(reports_dir)
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            self.logger.error(f"{self.EXPORT_FAILURE_LOG}: {e}")
            traceback.print_exc()

    def _do_export_results(self, reports_dir: str) -> None:
        """Write the Excel + HTML report of the finished optimization (per application)."""

        raise NotImplementedError

    def _enable_auto_batch_mode(self, config_path: str) -> None:
        self._auto_batch_mode = True
        self._auto_batch_config = config_path
        self._auto_batch_started = False
        self._auto_batch_quit = False

        def _kickoff():
            if self._auto_batch_started:
                return
            self._auto_batch_started = True
            self.logger.info("AUTO_BATCH starting optimization from config: %s", config_path)
            self._last_run_config_path = config_path
            self.load_config(config_path)
            target_path = self._resolve_config_target_file(config_path)
            if target_path:
                self.load_target_file(target_path)
            if not getattr(self, "target_data", None):
                self.logger.error("AUTO_BATCH aborted: no valid target data loaded")
                self.maybe_quit_after_auto_batch()
                return
            QTimer.singleShot(1500, self.start_optimization)

        QTimer.singleShot(1000, _kickoff)

    def _write_auto_batch_result(self, results, iteration_count: int) -> None:
        out_dir = Path(self._last_run_config_path).parent if getattr(self, "_last_run_config_path", None) else Path.cwd()
        out_path = out_dir / "auto_batch_result.json"
        result_obj = results.get("result", None)
        x = getattr(result_obj, "x", None)
        params = []
        if x is not None:
            try:
                params = [float(v) for v in np.asarray(x).ravel().tolist()]
            except Exception:
                params = []

        live_last = getattr(self, "_auto_batch_last_progress", {}) or {}
        live_best_rmse = getattr(self, "_auto_batch_best_rmse", None)
        live_best_mse = getattr(self, "_auto_batch_best_mse", None)

        final_mse = float(getattr(result_obj, "fun", results.get("mse", np.nan)))
        final_rmse = float(np.sqrt(final_mse)) if np.isfinite(final_mse) and final_mse >= 0 else None

        best_rmse = None
        if live_best_rmse is not None:
            try:
                best_rmse = float(live_best_rmse)
            except Exception:
                best_rmse = None
        if best_rmse is None and live_last.get("best_rmse") is not None:
            try:
                best_rmse = float(cast("Any", live_last.get("best_rmse")))
            except Exception:
                best_rmse = None
        if best_rmse is None:
            best_rmse = final_rmse

        best_mse = None
        if live_best_mse is not None:
            try:
                best_mse = float(live_best_mse)
            except Exception:
                best_mse = None
        if best_mse is None and live_last.get("best_cost") is not None:
            try:
                best_mse = float(cast("Any", live_last.get("best_cost")))
            except Exception:
                best_mse = None
        if best_mse is None:
            best_mse = final_mse

        if not params and live_last.get("params") is not None:
            try:
                params = [float(v) for v in np.asarray(live_last.get("params")).ravel().tolist()]
            except Exception:
                params = []

        payload = {
            "timestamp": __import__("datetime").datetime.now().isoformat(),
            "best_rmse": best_rmse,
            "best_mse": best_mse,
            "final_rmse": final_rmse,
            "final_mse": final_mse,
            "live_current_rmse": live_last.get("current_rmse", None),
            "live_best_rmse": live_last.get("best_rmse", None),
            "iterations": int(iteration_count),
            "nit": int(results.get("nit", iteration_count)),
            "success": bool(results.get("success", False)),
            "message": str(results.get("message", "")),
            "params": params,
            "config": str(getattr(self, "_last_run_config_path", "")),
        }
        import json
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.logger.info("AUTO_BATCH wrote result file=%s best_rmse=%s", out_path, best_rmse)
        try:
            if getattr(self, "logger", None) and getattr(self.logger, "handlers", None):
                for handler in self.logger.handlers:
                    try:
                        handler.flush()
                    except Exception:
                        logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        except Exception:
            logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
