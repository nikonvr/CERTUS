from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

import numpy as np

from certus.core.certus_core import CFG
from certus.ui.certus_config_table import ConfigField, apply_table, collect_table
from certus.ui.certus_qt_widgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFont,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)
from certus.ui.certus_ui import (
    CertusCard,
    CertusTheme,
    remove_skeleton_loader,
    show_toast,
)
from certus.utils.certus_re_config import RE_GUI_DEFAULT_RE_QWOT_ALPHA, RE_INSTRUMENT_PRESETS, RE_SPEED_PRESETS
from certus.utils.certus_re_helpers import (
    RE_GUI_DEFAULT_BEAM_APERTURE_DEG,
    RE_SPLINE_N_KNOTS,
    re_qwot_penalty_weight_from_preset,
)
from certus_physics import ObliqueTarget, calc_spectrum_front_wrapper, calc_spectrum_full_exact_wrapper

if TYPE_CHECKING:
    class _REHost(Protocol):
        APP_TITLE: str
        accumulated_evals: int
        back_check: Any
        cfg: dict[str, Any]
        eval_btn: Any
        front_table: Any
        l0_spin: Any
        l_refine_check: Any
        launch_re_btn: Any
        load_re_btn: Any
        logger: Any
        nk_plot: Any
        oblique_mode: bool
        profile_plot: Any
        re_speed_fast_radio: Any
        re_speed_slow_radio: Any
        spectrum_plot: Any
        stop_btn: Any
        sub_refine_check: Any
        target_table: Any
        _re_meas_lambda_max_nm: float | None
        _re_meas_lambda_min_nm: float | None
        _re_nfev_cumulative: int
        _re_readout_backside_lbl: Any
        _re_sub_cauchy_a1: Any
        _re_sub_cauchy_a2: Any
        _re_tabular_H: Any
        _re_tabular_L: Any
        _re_tabular_Sub: Any
        _re_targets: list[Any]

        def blockSignals(self, b: bool) -> bool: ...
        def _add_front_row(self, *args: Any, **kwargs: Any) -> Any: ...
        def _build_re_aperture_choice(self, *args: Any, **kwargs: Any) -> Any: ...
        def _calculate_wls_max_with_margin(self, *args: Any, **kwargs: Any) -> Any: ...
        def _calculate_wls_min_with_margin(self, *args: Any, **kwargs: Any) -> Any: ...
        def _clear_re_excel_readout_ui(self, *args: Any, **kwargs: Any) -> Any: ...
        def _compute_re_rmse(self, *args: Any, **kwargs: Any) -> Any: ...
        def _create_combo(self, *args: Any, **kwargs: Any) -> Any: ...
        def _create_spin(self, *args: Any, **kwargs: Any) -> Any: ...
        def _ep_nm_to_qwot(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_front_stack(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_materials(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_oblique_tgts(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_optim_wls(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_plot_targets(self, *args: Any, **kwargs: Any) -> Any: ...
        def _is_valid_rmse_value(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_resolve_substrate_material(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_display_re_results_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_l0_changed_refresh_front_table(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_l0_changed_update_substrate_info(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_re_fit_window_changed(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_schedule_eval_instant_signal(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_schedule_eval_signal(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_target_group_toggled(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_update_spectrum_y_scale_signal(self, *args: Any, **kwargs: Any) -> Any: ...
        def _plot_nk(self, *args: Any, **kwargs: Any) -> Any: ...
        def _plot_profile(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_build_target_theory_rows(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_clear_re_nk_preview(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_default_target_lmin_lmax_nm(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_envelope_scale_from_gui(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_fallback_plot_wavelengths_nm(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_filter_targets_by_fit_window(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_format_rmse_value(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_gui_qwot_penalty_weight(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_init_plot_factors(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_p4_display_beam_kwargs(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_speed_preset(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_spline_lam2_nm_from_result(self, *args: Any, **kwargs: Any) -> Any: ...
        def _re_substrate_re_after_final(self, *args: Any, **kwargs: Any) -> Any: ...
        def _reconstruct_lambda_list(self, *args: Any, **kwargs: Any) -> Any: ...
        def _remove_re_skeletons(self, *args: Any, **kwargs: Any) -> Any: ...
        def _safe_get_combo_text(self, *args: Any, **kwargs: Any) -> Any: ...
        def _schedule_eval(self, *args: Any, **kwargs: Any) -> Any: ...
        def _set_busy(self, *args: Any, **kwargs: Any) -> Any: ...
        def _show_re_results_window(self, *args: Any, **kwargs: Any) -> Any: ...
        def _show_substrate_info_window(self, *args: Any, **kwargs: Any) -> Any: ...
        def _stack_info_l0_nm(self, *args: Any, **kwargs: Any) -> Any: ...
        def _store_best_eval_snapshot(self, *args: Any, **kwargs: Any) -> Any: ...
        def _sync_display_re_results_btn_state(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_layer_count(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_qwot_from_ep(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_status_bar_stats(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_substrate_info(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_target_table_headers(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_thickness_display(self, *args: Any, **kwargs: Any) -> Any: ...
        def add_target(self, *args: Any, **kwargs: Any) -> Any: ...
        def add_validation_warning(self, *args: Any, **kwargs: Any) -> Any: ...
        def detach_front_table(self, *args: Any, **kwargs: Any) -> Any: ...
        def export_excel(self, *args: Any, **kwargs: Any) -> Any: ...
        def launch_re(self, *args: Any, **kwargs: Any) -> Any: ...
        def load_reverse_engineering(self, *args: Any, **kwargs: Any) -> Any: ...
        def load_reverse_engineering_from_path(self, *args: Any, **kwargs: Any) -> Any: ...
        def log(self, *args: Any, **kwargs: Any) -> Any: ...
        def mark_config_saved(self, *args: Any, **kwargs: Any) -> Any: ...
        def open_help(self, *args: Any, **kwargs: Any) -> Any: ...
        def set_validation_status(self, *args: Any, **kwargs: Any) -> Any: ...
        def stop_optim(self, *args: Any, **kwargs: Any) -> Any: ...
else:
    _REHost = object

calc_spectrum_front = calc_spectrum_front_wrapper
calc_spectrum_full_exact = calc_spectrum_full_exact_wrapper


# The settings an RE configuration saves and loads back: l0 at the top level, the others in its "re_gui" block. The
# workbook is a measured file, loaded by `load_config` before them.
RE_CONFIG_TABLE = (ConfigField("l0", "l0_spin", "float"),)

RE_GUI_TABLE = (
    ConfigField("re_speed_mode", "re_speed_medium_radio", "choice", "medium", choices=(
        ("slow", "re_speed_slow_radio"), ("medium", "re_speed_medium_radio"), ("fast", "re_speed_fast_radio"))),
    ConfigField("re_phase2b_substrate_cauchy", "sub_refine_check", "bool"),
    ConfigField("re_refine_h", "h_refine_check", "bool"),
    ConfigField("re_refine_l", "l_refine_check", "bool"),
    ConfigField("re_enable_qwot_penalty", "re_qwot_penalty_chk", "bool"),
    ConfigField("re_fit_lambda_min_nm", "re_fit_lambda_min_spin", "float"),
    ConfigField("re_fit_lambda_max_nm", "re_fit_lambda_max_spin", "float"),
    ConfigField("re_beam_aperture", "re_aperture_combo", "data"),
    # Substrate thickness, mm: a file without it is a file at 1 mm, the thickness every kernel assumed before the field.
    ConfigField("substrate_thickness_mm", "sub_thickness_mm_spin", "float", 1.0, missing=1.0),
)

# The editable widgets the two tables do not carry, with the reason.
RE_CONFIG_OUTSIDE_TABLE = {
    "back_check": "set by the headers of the measurement sheet of the workbook, read-only once it is loaded",
    "auto_scale_y_check": "display of the spectrum axis, not a setting of the fit",
}


class CertusREStateMixin(_REHost):
    _COMPUTATION_THREADS = ("_re_worker", "eval_worker")
    """CertusREStateMixin for CERTUS_RE."""

    def _collect_config(self) -> dict[str, Any]:
        """Save only RE settings that ``load_config`` can restore."""
        config = {**collect_table(self, RE_CONFIG_TABLE), "re_gui": collect_table(self, RE_GUI_TABLE)}
        if getattr(self, "_re_loaded", False) and getattr(self, "_re_workbook_path", None):
            config["workbook_path"] = self._re_workbook_path
        return config

    def reset_to_defaults(self):
        """Reset the application (tables, results, RE state, workers stopped)."""

        from certus.utils.certus_reset_framework import reset_app_to_defaults

        return reset_app_to_defaults(self)

    def _load_defaults(self):
        """Loads default values"""

        self._re_mode_active = False

        self._re_nfev_cumulative = 0

        self._workflow_best_rmse = float("inf")

        self._clear_re_session_data()

        # Block signals to avoid massive re-evaluations during reset

        self.blockSignals(True)

        try:
            # Reset Global Parameters

            if hasattr(self, "l0_spin"):
                self.l0_spin.setValue(getattr(CFG, "DEFAULT_L0", 500.0))

            # Reset Checkboxes

            if hasattr(self, "back_check"):
                self.back_check.setChecked(False)

            if hasattr(self, "auto_scale_y_check"):
                self.auto_scale_y_check.setChecked(True)

            if hasattr(self, "sub_thickness_mm_spin"):
                self.sub_thickness_mm_spin.setValue(1.0)

            self.cfg["re_beam_aperture_deg"] = float(RE_GUI_DEFAULT_BEAM_APERTURE_DEG)

            self.cfg.pop("re_beam_aperture_imposed_deg", None)

            if hasattr(self, "re_aperture_combo"):
                self.re_aperture_combo.setCurrentIndex(0)

            self.log("Default configuration loaded (CERTUS-RE).", "INFO")

            self._clear_re_excel_readout_ui()

        finally:
            self.blockSignals(False)

            # Force one final evaluation to show the default design

            self._schedule_eval(instant=True)

    def _normalize_re_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Normalize legacy RE JSON payloads before applying them to the UI."""
        if not isinstance(cfg, dict):
            return {}
        out = dict(cfg)
        aliases = {
            # Substrate and film concepts are distinct in RE: keep substrate keys explicit.
            "substratee_choice": "substrate_choice",
            "lambda_ref_nm": "l0",
            "lambda0": "l0",
            "stack": "stack_string",
            "qwot": "stack_string",
        }
        for src, dst in aliases.items():
            if src in out and dst not in out:
                out[dst] = out[src]
        if "re_gui" in out and isinstance(out["re_gui"], dict):
            self._re_apply_gui_prefs_from_dict(out["re_gui"])
        for key in (
            "l0", "wl_step", "scan_wl_min", "scan_wl_max", "scan_wl_step",
            "dynamics_threshold", "min_transmission_floor", "min_spectral_resolution",
            "robustness_seed", "iter_divider_start", "iter_divider_end",
            "step0_sigma", "thickness_tolerance_nm", "consensus_num_seeds",
        ):
            if key in out and isinstance(out[key], str):
                try:
                    out[key] = float(str(out[key]).replace(",", "."))
                except (ValueError, TypeError):
                    pass
        if isinstance(out.get("stack_string"), list):
            out["stack_string"] = ",".join(str(x) for x in out["stack_string"])
        return out

    def load_config(self, path: str) -> bool:
        """Load a CERTUS RE JSON configuration or Excel RE workbook path."""
        if not path:
            return False
        p = Path(path)
        if p.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
            return self.load_reverse_engineering_from_path(str(p))
        if not p.is_file():
            self.log(f"RE: config file not found: {path!r}", "ERROR")
            return False
        try:
            import json
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            cfg = self._normalize_re_config(raw if isinstance(raw, dict) else {})
            workbook_path = cfg.get("workbook_path") or cfg.get("re_workbook_path")
            if workbook_path:
                if not Path(str(workbook_path)).is_file() or not self.load_reverse_engineering_from_path(str(workbook_path)):
                    self.log(f"RE: workbook could not be loaded: {workbook_path!r}", "ERROR")
                    return False
                # The workbook's lambda_ref makes the design (QWOT, drift reference); the configuration's l0 replaced it
                # silently, and RE started from another design. The workbook wins, with a warning (audit 2026-11-15,
                # L6-m4, owner's decision of 2026-11-16).
                wb_l0 = float(self.l0_spin.value())
                if "l0" in cfg and abs(float(cfg["l0"]) - wb_l0) > 1e-9:
                    self.log(f"RE: the configuration's l0 ({float(cfg['l0']):g} nm) differs from the workbook's ({wb_l0:g} nm): the workbook's is kept.", "WARNING")
                cfg = {k: v for k, v in cfg.items() if k != "l0"}
            self._apply_re_config(cfg)
            self.log("RE JSON loaded and normalized.", "INFO")
            self.mark_config_saved()
            return True
        except Exception as e:
            self.log(f"RE JSON load error: {e}", "ERROR")
            return False

    def _clear_re_session_data(self) -> None:
        """Reset all RE session specific data (after file reset or JSON load)."""

        self._re_loaded = False

        self._re_workbook_path = None

        self._re_targets: list[Any] = []

        self._re_meas_lambda_min_nm = None

        self._re_meas_lambda_max_nm = None

        self._re_tabular_H = None

        self._re_tabular_L = None

        self._re_tabular_Sub = None

        self._re_spline_dH = None

        self._re_spline_dL = None

        self._re_spline_lam2_nm = None

        self._re_sub_cauchy_a0 = None

        self._re_sub_cauchy_a1 = None

        self._re_sub_cauchy_a2 = None

        self._re_opt_a_pct = 0.0

        self._re_opt_b_pct = 0.0

        self._re_opt_f_pct = 0.0

        self._re_clear_re_nk_preview()

        self._clear_re_excel_readout_ui()

        self._re_last_results_snapshot = None

        self._re_rmse_qwot_alpha_ref = None

        self._re_last_live_alpha_qwot = None

        self._re_loading_workbook = False

        self._use_exact_ep = False

        self._re_loaded_exact_ep = None

        self.ep_current = None
        self._best_eval_result = None
        self._best_eval_rmse = float("inf")
        self._workflow_best_rmse = float("inf")
        self._stack_info_best_ep = None
        self._stack_info_best_rmse = None
        if hasattr(self, "mse_data"):
            self.mse_data: dict[str, list[Any]] = {"iterations": [], "errors": []}

        self._sync_display_re_results_btn_state()

    def _clear_re_excel_readout_ui(self) -> None:
        """Placeholders + unlock lambda₀ and back face (outside RE session)."""

        if not hasattr(self, "_re_readout_lambda_lbl"):
            return

        self._re_readout_lambda_lbl.setText(
            f'<span style="color:{CertusTheme.TEXT_SUB};">'
            "<b>Reference lambda₀</b> :  (load an RE file; value read from the <b>design</b> sheet)"
            "</span>"
        )

        self._re_readout_backside_lbl.setText(
            f'<span style="color:{CertusTheme.TEXT_SUB};">'
            "<b>Substrate back face</b> :  (load an RE file; "
            "inferred from measurement column <b>headers</b>)"
            "</span>"
        )

        self._re_backside_summary_html = ""

        if hasattr(self, "re_fit_lambda_min_spin") and hasattr(self, "re_fit_lambda_max_spin"):
            _dlo, _dhi = self._re_default_target_lmin_lmax_nm()

            self.re_fit_lambda_min_spin.blockSignals(True)

            self.re_fit_lambda_max_spin.blockSignals(True)

            try:
                self.re_fit_lambda_min_spin.setValue(float(_dlo))

                self.re_fit_lambda_max_spin.setValue(float(_dhi))

            finally:
                self.re_fit_lambda_min_spin.blockSignals(False)

                self.re_fit_lambda_max_spin.blockSignals(False)

        if hasattr(self, "l0_spin"):
            self.l0_spin.setReadOnly(False)

            self.l0_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)

        if hasattr(self, "back_check"):
            self.back_check.setEnabled(True)

    def _get_substrate_info_display(self) -> tuple[str, str]:
        """Provides substrate-specific info for RE."""

        substrate_type = ""

        substrate_index = "Load an RE file"

        if getattr(self, "_re_loaded", False):
            substrate_type = "Tabulaire (Excel RE)"

            sub = getattr(self, "_re_tabular_Sub", None)

            if sub is not None:
                l0 = float(self._stack_info_l0_nm())

                nk = sub.get_nk(np.array([l0], dtype=np.float64))

                substrate_index = f"n@lambda₀={float(nk[0].real):.3f}"

            else:
                substrate_index = "substrate (indices.xlsx)"

        return substrate_type, substrate_index

    def _update_busy_ui(self, busy_now: bool):
        """Updates RE-specific button states."""

        re_ok = getattr(self, "_re_loaded", False)

        self.eval_btn.setEnabled(not busy_now and re_ok)

        self.load_re_btn.setEnabled(not busy_now)

        self.launch_re_btn.setEnabled(not busy_now and re_ok)

        self.stop_btn.setEnabled(busy_now)

    def _update_zoom_label(self, factor: float) -> None:
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText(f"Zoom {round(factor * 100)}%")

    def _apply_ui_zoom(self, factor: float) -> None:
        factor = max(0.85, min(1.30, float(factor)))
        self._zoom_factor = factor
        base_pt = getattr(CertusTheme, "FONT_SIZE_BASE", 10)
        app: Any = QApplication.instance()
        if app is not None:
            app.setFont(QFont("Segoe UI", max(9, round(base_pt * factor))))
        self._update_zoom_label(factor)
        try:
            show_toast(cast("Any", self), f"Zoom {round(factor * 100)}%", "info", duration_ms=1200)
        except (RuntimeError, AttributeError, TypeError, ValueError):
            pass

    def _re_speed_mode(self) -> str:
        """slow | medium | fast  default medium if speed UI is not built yet."""

        if not getattr(self, "re_speed_medium_radio", None):
            return "medium"

        if self.re_speed_slow_radio.isChecked():
            return "slow"

        if self.re_speed_fast_radio.isChecked():
            return "fast"

        return "medium"

    def _re_speed_preset(self) -> dict[str, Any]:

        return dict(RE_SPEED_PRESETS.get(self._re_speed_mode(), RE_SPEED_PRESETS["medium"]))

    def _re_gui_qwot_penalty_weight(self) -> float:
        """QWOT (phase 2b reference) for RMSE display / logs  follows speed preset."""

        if not bool(self.cfg.get("re_enable_qwot_penalty", True)):
            return 0.0

        return re_qwot_penalty_weight_from_preset(
            speed_preset=self._re_speed_preset(),
            default=float(RE_GUI_DEFAULT_RE_QWOT_ALPHA),
        )

    def _re_envelope_scale_from_gui(self) -> float:
        """DeltaRe envelope factor (phase 2): read from speed preset."""

        try:
            return float(self._re_speed_preset()["re_envelope_scale"])

        except (KeyError, TypeError, ValueError):
            return 1.0

    def _sync_display_re_results_btn_state(self) -> None:

        btn = getattr(self, "display_re_results_btn", None)

        if btn is None:
            return

        snap = getattr(self, "_re_last_results_snapshot", None)

        btn.setEnabled(bool(snap and snap.get("results")))

    def _re_current_sub_cauchy_theta(self, dH_st, dL_st) -> tuple[float, float, float] | None:

        if dH_st is not None and dL_st is not None and len(np.asarray(dH_st).ravel()) == int(RE_SPLINE_N_KNOTS):
            a0, a1, a2 = (
                getattr(self, "_re_sub_cauchy_a0", None),
                getattr(self, "_re_sub_cauchy_a1", None),
                getattr(self, "_re_sub_cauchy_a2", None),
            )

            if None not in (a0, a1, a2):
                return (float(cast("Any", a0)), float(cast("Any", a1)), float(cast("Any", a2)))

        return None

    def _show_substrate_info_window(self):
        """Display stack information in a separate window"""

        if getattr(self, "substrate_info_window", None) and self.substrate_info_window.isVisible():
            self.substrate_info_window.raise_()

            self.substrate_info_window.activateWindow()

            self._update_substrate_info()

            return

        if getattr(self, "substrate_info_window", None) and not self.substrate_info_window.isVisible():
            self.substrate_info_window.show()

            self.substrate_info_window.raise_()

            self.substrate_info_window.activateWindow()

            self._update_substrate_info()

            return

        self.substrate_info_window = QDialog(self)

        self.substrate_info_window.setWindowTitle(" Stack information")

        self.substrate_info_window.setMinimumSize(600, 400)

        layout = QVBoxLayout(self.substrate_info_window)

        info_layout = QGridLayout()

        info_layout.addWidget(QLabel("Substrate:"), 0, 0)

        info_layout.addWidget(QLabel("Index:"), 1, 0)

        self.substrate_type_label = QLabel("N/A")

        self.substrate_index_label = QLabel("N/A")

        info_layout.addWidget(self.substrate_type_label, 0, 1)

        info_layout.addWidget(self.substrate_index_label, 1, 1)

        layout.addLayout(info_layout)

        structure_card = CertusCard("Stack structure (QWOT)")

        structure_layout = structure_card.body

        self.structure_text = QTextEdit()

        self.structure_text.setReadOnly(True)

        self.structure_text.setMaximumHeight(200)

        structure_layout.addWidget(self.structure_text)

        layout.addWidget(structure_card)

        btn_layout = QHBoxLayout()

        close_btn = QPushButton("Close")

        close_btn.clicked.connect(self.substrate_info_window.close)

        btn_layout.addWidget(close_btn)

        btn_layout.addStretch()

        layout.addLayout(btn_layout)

        self.substrate_info_window.setLayout(layout)

        self.substrate_info_window.show()

        self.substrate_info_window.raise_()

        self.substrate_info_window.activateWindow()

        self._update_substrate_info()

    def _build_re_aperture_choice(self, lay) -> None:
        """The beam aperture of phase 4: fitted (four plateaus in lambda, the default) or imposed by an instrument preset
        (``RE_INSTRUMENT_PRESETS``, port of certus_re); the choice reaches the worker as ``re_beam_aperture_imposed_deg``."""
        row = QHBoxLayout()
        row.addWidget(QLabel("Aperture:"))
        self.re_aperture_combo = QComboBox()
        self.re_aperture_combo.addItem("fitted (4 plateaus)", "fitted")
        for key, preset in RE_INSTRUMENT_PRESETS.items():
            self.re_aperture_combo.addItem(f"{preset['short']}, {preset['aperture_deg']:.1f} deg imposed", key)
        lines = [
            "Beam aperture of the cone average, applied from 10 deg of incidence.",
            "Fitted: phase 4 fits four plateaus of the total aperture over lambda, within 1.0-2.5 deg.",
            "Imposed: the total aperture of the instrument (twice the half-angle) is used as given and no parameter "
            "is spent on it, so the fit cannot hide a model error in the instrument.",
        ]
        lines += [f"{p['short']}: {p['comment']}" for p in RE_INSTRUMENT_PRESETS.values()]
        self.re_aperture_combo.setToolTip("\n".join(lines))
        self.re_aperture_combo.currentIndexChanged.connect(self._on_re_aperture_choice)
        row.addWidget(self.re_aperture_combo, 1)
        lay.addLayout(row)

    def _on_re_aperture_choice(self, _index: int = -1) -> None:
        preset = RE_INSTRUMENT_PRESETS.get(self.re_aperture_combo.currentData())
        if preset is None:
            self.cfg.pop("re_beam_aperture_imposed_deg", None)
        else:
            self.cfg["re_beam_aperture_imposed_deg"] = float(cast("Any", preset["aperture_deg"]))

    def _re_apply_gui_prefs_from_dict(self, d: dict[str, Any]) -> None:
        """Restore RE speed preset and toggle prefs from a JSON ``re_gui`` block."""
        if not d:
            return
        try:
            apply_table(self, RE_GUI_TABLE, d)
        except (KeyError, ValueError, TypeError) as e:
            logging.warning("RE GUI prefs restore skipped: %s", e)

    def _apply_re_config(self, cfg: dict[str, Any]) -> None:
        """Load the settings of a normalized RE configuration (the workbook apart): l0, then its ``re_gui`` block."""
        apply_table(self, RE_CONFIG_TABLE, cfg)
        if isinstance(cfg.get("re_gui"), dict):
            self._re_apply_gui_prefs_from_dict(cfg["re_gui"])

    def closeEvent(self, event):
        """

        Handles application closure with proper cleanup of all workers.

        Ensures all QThread workers are properly stopped to avoid

        "QThread: Destroyed while thread is still running" warnings.

        """

        if not self.confirm_close_during_run(event):  # D41: ask before the workers below are stopped
            return
        # Ensure all workers are stopped to avoid "QThread: Destroyed while thread is still running"
        workers = [
            getattr(self, "_re_worker", None),
            getattr(self, "eval_worker", None),
            getattr(self, "warmup_worker", None),
        ]

        for worker in workers:
            if worker and worker.isRunning():
                try:
                    # Attempt cooperative stop

                    if hasattr(worker, "request_stop"):
                        worker.request_stop()

                    elif hasattr(worker, "requestInterruption"):
                        worker.requestInterruption()

                    # Wait for graceful shutdown (2000ms timeout)

                    if not worker.wait(2000):
                        logging.critical(
                            f"Worker {type(worker).__name__} did not stop within 2s in closeEvent - "
                            "skipping terminate() to avoid unsafe thread kill."
                        )

                except (RuntimeError, AttributeError) as e:
                    # Non-critical: worker may already be destroyed

                    if hasattr(self, "logger") and self.logger:
                        self.logger.debug(f"Error stopping worker {type(worker).__name__}: {e}")

        # Call parent cleanup (stops base class workers)

        super().closeEvent(event)

    def _re_current_fit_lambda_bounds_nm(self) -> tuple[float, float]:
        """Current GUI lambda bounds used to keep/discard RE measurement points."""

        lo = float(self.re_fit_lambda_min_spin.value() if hasattr(self, "re_fit_lambda_min_spin") else 200.0)

        hi = float(self.re_fit_lambda_max_spin.value() if hasattr(self, "re_fit_lambda_max_spin") else 20000.0)

        if hi < lo:
            lo, hi = hi, lo

        return lo, hi

    def _re_filter_targets_by_fit_window(self, tgts: list[ObliqueTarget]) -> list[ObliqueTarget]:
        """Keep only targets whose center wavelength is inside GUI lambda bounds."""

        if not tgts:
            return []

        lo, hi = self._re_current_fit_lambda_bounds_nm()

        out: list[ObliqueTarget] = []

        for t in tgts:
            wl_c = 0.5 * (float(t.lmin) + float(t.lmax))

            if lo <= wl_c <= hi:
                out.append(t)

        return out

    def _re_default_target_lmin_lmax_nm(self) -> tuple[float, float]:
        """Default lambda min/max for spectral targets, centered on lambda0 (no hard-coded fixed lambda pairs)."""

        l0 = float(self._stack_info_l0_nm())

        return (max(200.0, l0 - 100.0), min(20000.0, l0 + 200.0))

    def _re_fallback_plot_wavelengths_nm(self, n: int = 200) -> np.ndarray:
        """Lambda grid for RE plots when no target is active; span derived from lambda0."""

        lr = float(self._stack_info_l0_nm())

        lo = max(200.0, lr - 100.0)

        hi = min(20000.0, max(lr + 200.0, lr * 5.0))

        return np.linspace(lo, hi, int(n), dtype=np.float64)

    def _remove_re_skeletons(self):
        if hasattr(self, "spectrum_plot") and self.spectrum_plot is not None:
            remove_skeleton_loader(self.spectrum_plot)
        if hasattr(self, "profile_plot") and self.profile_plot is not None:
            remove_skeleton_loader(self.profile_plot)
        if hasattr(self, "nk_plot") and self.nk_plot is not None:
            remove_skeleton_loader(self.nk_plot)

    def _trigger_post_undo_action(self):
        """RE specific post-undo action."""

        self._schedule_eval(True)
