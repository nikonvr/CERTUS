from __future__ import annotations

import functools
import logging
import os
import time
import traceback
from pathlib import Path
from typing import Any, cast

import numpy as np

from certus.core.certus_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
    __version__,
    certus_timestamp_display,
    certus_timestamp_file,
    get_resource_path,
)
from certus.core.version import APP_SUITE_VERSION
from certus.ui.certus_qt_widgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QColor,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    Qt,
    QTableWidgetItem,
    QTextEdit,
    QTimer,
    QVBoxLayout,
    QWidget,
)
from certus.ui.certus_re_excel_load_helpers import (
    handle_re_header_warnings,
    init_re_fit_window,
    populate_re_targets_and_table,
    read_re_workbook_sheets,
)
from certus.ui.certus_re_excel_parse_mixin import CertusREExcelParseMixin
from certus.ui.certus_re_snapshot import retained_report_for, write_front_stack
from certus.ui.certus_ui import (
    ExcelTableWidget,
    get_certus_last_dir,
    safe_ui_action,
    set_certus_last_dir,
    set_certus_window_icon,
    show_toast,
)
from certus.utils.certus_atomic_io import atomic_save_workbook
from certus.utils.certus_data import OPENPYXL_AVAILABLE
from certus.utils.certus_re_helpers import (
    _RE_CANONICAL_SHEETS,
    RE_SPLINE_NODE2_DEFAULT_NM,
    ParsedREColumn,
    TabularMaterial,
    _re_cell_str,
    _re_find_measurement_wavelength_column,
    _re_header_is_wavelength_label,
    _re_header_looks_like_spectrum_title,
    _re_index_column_map,
    _re_index_split_header_and_data,
    _re_measurement_values_are_percent,
    _re_parse_design_metadata_row,
    _re_parse_design_qwot_rows,
    _re_resolve_re_workbook_sheets,
    parse_re_column_header,
    re_interp_delta_knots_clamped,
    re_knots_wavelengths,
)
from certus.utils.certus_re_target_windows import re_target_windows
from certus_physics import ObliqueTarget, calc_spectrum_front_wrapper, calc_spectrum_full_exact_wrapper

calc_spectrum_front = calc_spectrum_front_wrapper
calc_spectrum_full_exact = calc_spectrum_full_exact_wrapper


class CertusREExcelMixin(CertusREExcelParseMixin):
    """CertusREExcelMixin for CERTUS_RE."""

    def _re_resolve_substrate_material(
        self, substrate_name: str, l0_ref: float, *, re_workbook_dir: str | None = None
    ) -> tuple[TabularMaterial | None, str, str, str]:
        """Resolve the RE substrate material and return (material, source, raw_name, normalized_name)."""

        raw_name = str(substrate_name or "").strip()
        sub_lower = raw_name.lower()
        sub_map = {
            "sapphire (al2o3)": "al2o3",
            "sapphire": "al2o3",
            "silicon (if)": "si",
            "silicon": "si",
            "si-wafer": "si",
            "si-substrate": "si",
            "d263t eco": "d263t",
            "silice": "sio2",
            "silica": "sio2",
            "fused silica": "sio2",
        }
        sub_norm = sub_map.get(sub_lower, sub_lower)
        # --- Priority 1: built-in analytical model (Sellmeier SiO2, Si) ---
        builtin = self._re_builtin_substrate_tabular(sub_norm, l0_ref)
        if builtin is None:
            builtin = self._re_builtin_substrate_tabular(sub_lower, l0_ref)
        if builtin is not None:
            return builtin, f"builtin/analytical/{sub_norm}", raw_name, sub_norm

        if not OPENPYXL_AVAILABLE:
            raise ImportError("The 'openpyxl' library is required to load external substrate indices from Excel.")

        import openpyxl as _opxl

        last_err: str | None = None

        for idx_path in self._re_indices_xlsx_candidate_paths(re_workbook_dir):
            if not Path(idx_path).is_file():
                continue

            try:
                wb = _opxl.load_workbook(idx_path, data_only=True)

            except NUMERICAL_FAULT_EXCEPTIONS as e:
                last_err = str(e)

                self.log(f"RE: could not open {idx_path}: {e}", "WARNING")

                continue

            matched = None

            # 1. Word-based exact match first to prevent false positives (e.g. 'si' matching 'sio2' sheets)
            for sh in wb.sheetnames:
                sh_lower = sh.lower()
                words = sh_lower.replace("-", " ").split()
                if sub_norm in words or sub_lower in words:
                    matched = sh
                    break

            # 2. Fallback to original fuzzy match logic if no word-based exact match found
            if matched is None:
                for sh in wb.sheetnames:
                    sh_lower = sh.lower()

                    if (
                        sub_norm in sh_lower
                        or sh_lower.startswith(sub_norm)
                        or sh_lower.replace("-", " ").split()[0] in sub_norm
                        or (len(sub_norm) >= 3 and len(sh_lower) >= 3 and sub_norm[:3] == sh_lower[:3])
                        or sub_lower in sh_lower
                        or sh_lower.startswith(sub_lower)
                        or sh_lower.replace("-", " ").split()[0] in sub_lower
                        or (len(sub_lower) >= 3 and len(sh_lower) >= 3 and sub_lower[:3] == sh_lower[:3])
                    ):
                        matched = sh

                        break

            if matched is None:
                self.log(
                    f"RE: substrate '{raw_name}' (normalized '{sub_norm}') not found in {idx_path!r} "
                    f"(sheets: {', '.join(wb.sheetnames[:8])}{'…' if len(wb.sheetnames) > 8 else ''}).",
                    "WARNING",
                )

                continue

            try:
                ws = wb[matched]

                rows = list(ws.iter_rows(values_only=True))

                data = [r for r in rows if r and isinstance(r[0], (int, float))]

                if not data:
                    self.log(f"RE: sheet {matched!r} in {idx_path!r} has no numeric rows.", "WARNING")

                    continue

                wls = np.array([float(r[0]) for r in data])

                n = np.array([float(r[1]) for r in data])

                k = np.array([float(r[2]) if len(r) > 2 and r[2] is not None else 0.0 for r in data])

                mat = TabularMaterial(wls, n, k, l0_ref=l0_ref)

                return mat, f"indices.xlsx/{matched}", raw_name, sub_norm

            except NUMERICAL_FAULT_EXCEPTIONS as e:
                last_err = str(e)

                self.log(f"RE: error reading substrate sheet in {idx_path}: {e}", "WARNING")

        fb = self._re_builtin_substrate_tabular(raw_name, l0_ref)
        if fb is not None:
            return fb, f"builtin/fallback/{raw_name}", raw_name, raw_name.lower()

        if last_err is not None:
            self.log(
                f"RE: no substrate match for '{raw_name}' (normalized '{sub_norm}'): {last_err}",
                "WARNING",
            )

        return None, "unresolved", raw_name, sub_norm

    @safe_ui_action
    def load_reverse_engineering(self):
        """Load a reverse-engineering .xlsx file and configure the GUI.

        Parses three sheets (measurement / design / index), populates the

        front-table, material spinboxes and target-table, enables oblique mode,

        then activates the Run RE button.

        **Measurement**: any number of spectral columns; wavelength column is detected

        by header keywords (lambda, nm, ...) or by a monotonic numeric column. Values

        in **percent** (typical R/T > 1) are auto-scaled to fractions.

        Column titles are interpreted by :func:`parse_re_column_header` (R/T, angle,

        pol, noBK / back). If interpretation is ambiguous, a warning is logged

        and a dialog may summarize assumptions for the user.

        **Index / design** sheets tolerate column reordering (see module helpers

        ``_re_index_*`` / ``_re_parse_design_*``).

        Sheet names may use common aliases (*indices* -> *index*, etc.).  Design QWOT

        may appear as **multiple numeric columns per row** (e.g. H/L pairs), as in

        ``reverse_sample0.xlsx``.

        """

        if not OPENPYXL_AVAILABLE:
            self.log("openpyxl not installed.  Run:  pip install openpyxl", "ERROR")

            return

        f, _ = QFileDialog.getOpenFileName(self, "Load RE File", get_certus_last_dir(), "Excel (*.xlsx)")

        if not f:
            return

        self.load_reverse_engineering_from_path(f)

    def load_reverse_engineering_from_path(self, path: str) -> bool:
        """Load RE workbook from *path* (no dialog). Returns True on success."""

        if not OPENPYXL_AVAILABLE:
            self.log("openpyxl not installed.  Run:  pip install openpyxl", "ERROR")

            return False

        if not path or not Path(path).is_file():
            self.log(f"RE: file not found: {path!r}", "ERROR")

            return False

        set_certus_last_dir(path)

        try:
            self._re_loading_workbook = True
            self._re_loaded_exact_ep = None
            self._use_exact_ep = False
            _t_re = time.perf_counter()

            import openpyxl

            wb = openpyxl.load_workbook(path, data_only=True)

            self.log(f"RE: workbook opened in {time.perf_counter() - _t_re:.2f}s", "INFO")

            self_any: Any = self
            self_any._re_last_substrate_source_path = None
            self_any._re_last_substrate_sheet = None

            _parsed = read_re_workbook_sheets(self, wb)
            if _parsed is None:
                return False
            (
                sheet_map,
                lambda_ref,
                substrate_name,
                qwot_list,
                wls_idx,
                n1_arr,
                _k1,
                n2_arr,
                _k2,
                wls_meas,
                spectra_columns,
                re_header_warnings,
            ) = _parsed

            assert lambda_ref is not None
            assert qwot_list is not None
            assert wls_idx is not None
            assert wls_meas is not None
            assert spectra_columns is not None
            assert (
                re_header_warnings is not None
            )

            handle_re_header_warnings(self, re_header_warnings)

            col_desc = ", ".join(
                f"{s.raw_header}->{s.target_type} ={s.angle_deg} pol={s.pol} "
                f"back={'on' if s.include_backside else 'off'}"
                for s, _ in spectra_columns
            )

            self.log(
                f"RE: {len(qwot_list)} layers, lambda_ref={lambda_ref} nm, "
                f"substrate='{substrate_name}', columns: {col_desc}",
                "INFO",
            )

            _wls_valid = np.asarray(wls_meas, dtype=np.float64)

            _wls_valid = _wls_valid[np.isfinite(_wls_valid)]

            if _wls_valid.size > 0:
                self._re_meas_lambda_min_nm = float(np.min(_wls_valid))

                self._re_meas_lambda_max_nm = float(np.max(_wls_valid))

            else:
                self_any._re_meas_lambda_min_nm = None
                self_any._re_meas_lambda_max_nm = None

            # Build TabularMaterial objects (linear interpolation, no Cauchy)

            self._re_tabular_H = TabularMaterial(cast("Any", wls_idx), cast("Any", n1_arr), _k1, l0_ref=lambda_ref)

            self._re_tabular_L = TabularMaterial(cast("Any", wls_idx), cast("Any", n2_arr), _k2, l0_ref=lambda_ref)

            n_H_ref = self._re_tabular_H.n4

            n_L_ref = self._re_tabular_L.n4

            self.log(
                f"RE: tabular indices  H: n@{lambda_ref:.0f}nm={n_H_ref:.4f} | L: n@{lambda_ref:.0f}nm={n_L_ref:.4f}",
                "INFO",
            )

            #  Populate GUI (bulk, signals blocked)

            self._re_p4_display_beam_active = False

            self._re_p4_display_ap_knots_deg = None

            self._re_p4_display_ap_knots_nm = None

            self.blockSignals(True)

            try:
                self.l0_spin.setValue(lambda_ref)

                self._re_tabular_Sub = self._load_re_substrate(
                    cast("Any", substrate_name),
                    lambda_ref,
                    re_workbook_dir=str(Path(path).resolve().parent),
                )

                # Front table  alternating H / L

                self.front_table.blockSignals(True)

                self.front_table.setRowCount(0)

                for i, qwot in enumerate(qwot_list):
                    mat = "H" if i % 2 == 0 else "L"

                    self._add_front_row(mat, qwot, True)

                self.front_table.blockSignals(False)

                self._update_layer_count()

                # Enable global backside UI if any channel uses a finite-plate model

                need_back = any(spec.include_backside for spec, _ in spectra_columns)

                self.back_check.setChecked(need_back)

                if need_back:
                    self.log("RE: backside calculation enabled (at least one column).", "INFO")

                else:
                    self.log(
                        "RE: all columns are front-only / noBK  backside calculation off.",
                        "INFO",
                    )

            finally:
                self.blockSignals(False)

            # Oblique mode  angle / pol / R|T per point (table = display per channel)

            self.oblique_mode = True

            self._update_target_table_headers()

            populate_re_targets_and_table(self, wls_meas, spectra_columns)

            self._re_loaded = True

            self._re_workbook_path = str(Path(path).resolve())

            init_re_fit_window(self)

            self._apply_re_excel_readout_from_file(lambda_ref, spectra_columns)

            self._re_opt_a_pct = 0.0

            self._re_opt_b_pct = 0.0

            self._re_opt_f_pct = 0.0

            self._re_spline_dH = None

            self._re_spline_dL = None

            self._re_spline_lam2_nm = None

            self._re_sub_cauchy_a0 = None

            self._re_sub_cauchy_a1 = None

            self._re_sub_cauchy_a2 = None

            self._re_clear_re_nk_preview()

            self._update_qwot_from_ep(ep_current if (ep_current := getattr(self, "ep_current", None)) is not None else np.asarray([], dtype=np.float64))

            self._update_thickness_display()

            self_any.ep_current = np.asarray(ep_current if ep_current is not None else self_any.ep_current, dtype=np.float64).copy() if ep_current is not None else self_any.ep_current

            self._use_exact_ep = True

            self._show_initial_re_rmse()

            if hasattr(self, "_rebuild_target_scatter"):
                self._rebuild_target_scatter(np.asarray(wls_meas, dtype=np.float64), oblique_mode=True)

            self.launch_re_btn.setEnabled(True)

            self.eval_btn.setEnabled(True)

            self.accumulated_evals = 0

            self._re_nfev_cumulative = 0

            self._workflow_best_rmse = float("inf")

            self._best_eval_result = None

            self._best_eval_rmse = float("inf")

            self._update_status_bar_stats()

            if os.environ.get("CERTUS_RE_HEADLESS") != "1":
                try:
                    summary_txt = self._re_build_load_summary_text(
                        file_path=path,
                        workbook_sheetnames=list(wb.sheetnames),
                        sheet_map=dict(sheet_map),
                        lambda_ref=float(lambda_ref),
                        substrate_name=str(substrate_name),
                        qwot_list=list(qwot_list),
                        wls_idx=np.asarray(wls_idx, dtype=np.float64),
                        wls_meas=np.asarray(wls_meas, dtype=np.float64),
                        spectra_columns=list(spectra_columns),
                        header_warnings=list(re_header_warnings),
                        need_back=bool(need_back),
                    )

                    self._re_show_load_summary_dialog(summary_txt)

                except (
                    ValueError,
                    TypeError,
                    RuntimeError,
                    AttributeError,
                    KeyError,
                    IndexError,
                    FileNotFoundError,
                ) as e:
                    self.log(f"RE: could not open summary dialog: {e}", "WARNING")

                self._schedule_eval(True)

                # Deferred: compute initial RMSE after run_eval finishes painting

                # (run_eval is queued via QTimer(0ms) and would overwrite the title)

                QTimer.singleShot(200, self._show_initial_re_rmse)

            self.log(
                f"RE: load finished in {time.perf_counter() - _t_re:.2f}s  click  Run RE  to run optimization.",
                "SUCCESS",
            )

            show_toast(cast("Any", self), f"Loaded: {Path(path).name}", "success")
            self.mark_config_saved()
            return True

        except NUMERICAL_FAULT_EXCEPTIONS :
            self.log(f"RE load error:\n{traceback.format_exc()}", "ERROR")

            return False

        finally:
            self._re_loading_workbook = False

    def _apply_re_excel_readout_from_file(
        self,
        lambda_ref_nm: float,
        spectra_columns: list,
    ) -> None:
        """Update  Excel output  labels and lock synchronized fields."""

        if not hasattr(self, "_re_readout_lambda_lbl"):
            return

        lr = float(lambda_ref_nm)

        self._re_readout_lambda_lbl.setText(
            f"<b>Reference lambda₀ (Excel design sheet output)</b> : <b>{lr:.1f} nm</b>"
        )

        specs = [s for s, _ in spectra_columns]

        n = len(specs)

        n_with = sum(1 for s in specs if s.include_backside)

        if n == 0:
            html = "<b>Substrate back face (Excel header output)</b> : no measurement columns."

        elif n_with == 0:
            html = (
                f"<b>Substrate back face (inconsistent plate  Excel output)</b> : "
                f"<b>no</b> for all <b>{n}</b> column(s) (all without back face per headers)."
            )

        elif n_with == n:
            html = (
                f"<b>Substrate back face (inconsistent plate  Excel output)</b> : "
                f"<b>yes</b> for all <b>{n}</b> column(s) (all with back face per headers)."
            )

        else:
            parts = [
                "<b>Substrate back face (Excel output)</b> : <b>mixed</b>  "
                f"{n_with} column(s) <b>with</b> back face, {n - n_with} <b>without</b> :"
            ]

            parts.extend(
                f" <i>{s.raw_header}</i> : "
                f"{'<b>with</b> back face' if s.include_backside else '<b>without</b> back face'}"
                for s in specs
            )

            html = "<br>".join(parts)

        self._re_backside_summary_html = html

        self._re_readout_backside_lbl.setText(html)

        if hasattr(self, "l0_spin"):
            self.l0_spin.setReadOnly(True)

            self.l0_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

            self.l0_spin.setToolTip("Value fixed by the RE file <b>design</b> sheet — read-only.")

        if hasattr(self, "back_check"):
            self.back_check.setEnabled(False)

            self.back_check.setToolTip("State fixed by column headers on the RE <b>measurement</b> sheet — read-only.")

    def _show_initial_re_rmse(self):
        init_rmse = self._compute_re_rmse(0.0, 0.0, 0.0)
        if init_rmse is not None:
            self._update_re_spectrum_title(init_rmse, suffix="(initial)")
            self.log(f"RE initial RMSE: {init_rmse:.6f}", "INFO")
            # Enforce an initial curve plot
            if hasattr(self, "run_eval"):
                self.run_eval()

    def _show_re_drifted_indices_window(
        self,
        a_pct: float = 0.0,
        b_pct: float = 0.0,
        f_pct: float = 0.0,
        *,
        spline_dH: np.ndarray | None = None,
        spline_dL: np.ndarray | None = None,
        spline_lam_node2_nm: float | None = None,
        re_envelope_scale: float = 1.0,
        cauchy_a0: float | None = None,
        cauchy_a1: float | None = None,
        cauchy_a2: float | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Table of lambda vs Re before/after correction (DeltaRe splines or legacy drift %)."""

        host = parent if parent is not None else self

        w_parent = host if isinstance(host, QWidget) else self

        tgts = self._re_filter_targets_by_fit_window(
            [t for t in getattr(self, "_re_targets", []) if getattr(t, "on", True)]
        )

        if tgts:
            wls = np.array(
                sorted({(t.lmin + t.lmax) / 2.0 for t in tgts}),
                dtype=np.float64,
            )

        else:
            wls = self._re_fallback_plot_wavelengths_nm(200)

        mats, drift_factor, use_sp = self._re_init_plot_factors(wls, spline_dH, spline_dL)

        lambda_ref = float(self.l0_spin.value())

        series: list[tuple[str, list[str], list[np.ndarray]]] = []

        if use_sp:
            _lam2 = float(spline_lam_node2_nm) if spline_lam_node2_nm is not None else float(RE_SPLINE_NODE2_DEFAULT_NM)

            _knot_wl = re_knots_wavelengths(_lam2)

            dHv = re_interp_delta_knots_clamped(
                _knot_wl,
                np.asarray(spline_dH, dtype=np.float64),
                wls,
                envelope_scale=re_envelope_scale,
            )

            dLv = re_interp_delta_knots_clamped(
                _knot_wl,
                np.asarray(spline_dL, dtype=np.float64),
                wls,
                envelope_scale=re_envelope_scale,
            )

            if mats.get("H") is not None:
                nk = np.asarray(mats["H"].get_nk(wls), dtype=np.complex128)

                re0 = np.real(nk)

                series.append(("H", ["before", "after"], [re0, re0 + dHv]))

            if mats.get("L") is not None:
                nk = np.asarray(mats["L"].get_nk(wls), dtype=np.complex128)

                re0 = np.real(nk)

                series.append(("L", ["before", "after"], [re0, re0 + dLv]))

            if mats.get("Substrate") is not None:
                nk = np.asarray(mats["Substrate"].get_nk(wls), dtype=np.complex128)

                re0 = np.real(nk)

                if cauchy_a0 is not None and cauchy_a1 is not None and cauchy_a2 is not None:
                    x_sq = (lambda_ref / wls) ** 2

                    x_qu = (lambda_ref / wls) ** 4

                    A_mat = np.column_stack([np.ones_like(wls), x_sq, x_qu])

                    c_init, _, _, _ = np.linalg.lstsq(A_mat, re0, rcond=None)

                    re_cauchy_init = c_init[0] + c_init[1] * x_sq + c_init[2] * x_qu

                    re1 = float(cauchy_a0) + float(cauchy_a1) * x_sq + float(cauchy_a2) * x_qu

                    series.append(
                        ("Substrate", ["Loaded", "Cauchy Fit", "Cauchy Optimize"], [re0, re_cauchy_init, re1])
                    )

                else:
                    series.append(("Substrate", ["Loaded"], [re0]))

        else:
            channels: list[tuple[str, str, float]] = []

            if mats.get("H") is not None:
                channels.append(("H", "H", float(a_pct)))

            if mats.get("L") is not None:
                channels.append(("L", "L", float(b_pct)))

            if mats.get("Substrate") is not None:
                channels.append(("Substrate", "Substrate", float(f_pct)))

            for disp, key, pct in channels:
                nk = np.asarray(mats[key].get_nk(wls), dtype=np.complex128)

                re0 = np.real(nk)

                if key == "Substrate" and pct == 0.0:
                    series.append((disp, ["Loade"], [re0]))

                else:
                    re1 = re0 * (1.0 + (pct / 100.0) * drift_factor)

                    series.append((disp, ["before", "after"], [re0, re1]))

        if not series:
            self.log("No H / L / Substrate material to display indices.", "WARNING")

            return

        dlg = QDialog(cast("Any", w_parent))

        if use_sp:
            dlg.setWindowTitle(f"Indices Re(n)  DeltaRe(H,L) splines | lambda₀={lambda_ref:.0f} nm")

        else:
            dlg.setWindowTitle(
                f"Indices Re(n)  before / after drift % | lambda₀={lambda_ref:.0f} nm | "
                f"H={a_pct:+.3f}% L={b_pct:+.3f}% sub={f_pct:+.3f}%"
            )

        set_certus_window_icon(dlg)

        dlg.resize(920, min(650, 120 + 22 * len(wls)))

        lay = QVBoxLayout(dlg)

        lay.setContentsMargins(10, 10, 10, 10)

        if use_sp:
            lay.addWidget(
                QLabel(
                    "<b>Tabulated Re(n)</b> vs <b>Re + DeltaRe(λ)</b> (linear interpolation on knots, "
                    "clamp |DeltaRe|(λ) envelope). Substrate: dynamic Cauchy. <b>Im(n)</b> unchanged."
                )
            )

        else:
            lay.addWidget(
                QLabel(
                    "<b>Real part of indices</b> — after = Re × (1 + <i>p</i>% × <i>t</i><sup>3</sup>), "
                    "<i>t</i> = max(0, (λ - λ₀)/(5200 - λ₀)). <b>Im(n)</b> unchanged."
                )
            )

        headers: list[str] = ["lambda_nm"]

        headers.extend(f"Re({disp}) {sh}" for disp, subheads, _arrs in series for sh in subheads)

        nrows = len(wls)

        ncols = len(headers)

        tbl = ExcelTableWidget()

        tbl.setRowCount(nrows)

        tbl.setColumnCount(ncols)

        tbl.setHorizontalHeaderLabels(headers)

        cast("Any", tbl.horizontalHeader()).setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        tbl.setAlternatingRowColors(True)

        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        for i, wl in enumerate(wls):
            tbl.setItem(i, 0, QTableWidgetItem(f"{float(wl):.4f}"))

            c = 1

            for _disp, _subheads, arrs in series:
                for col_idx, arr in enumerate(arrs):
                    it_a = QTableWidgetItem(f"{float(arr[i]):.6f}")

                    if col_idx > 0:
                        it_a.setForeground(QColor("#60a5fa"))

                    it_a.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                    tbl.setItem(i, c, it_a)

                    c += 1

        lay.addWidget(tbl)

        btn_row = QHBoxLayout()

        copy_b = QPushButton(" Copy (TSV)")

        def _copy_tbl():

            lines = ["\t".join(headers)]

            for r in range(tbl.rowCount()):
                row = [tbl.item(r, cc).text() if tbl.item(r, cc) else "" for cc in range(tbl.columnCount())]

                lines.append("\t".join(row))

            QApplication.clipboard().setText("\n".join(lines))

            copy_b.setText(" Copied")

            QTimer.singleShot(1500, lambda: copy_b.setText(" Copy (TSV)"))

        copy_b.clicked.connect(_copy_tbl)

        close_b = QPushButton("Close")

        close_b.clicked.connect(dlg.close)

        btn_row.addWidget(copy_b)

        btn_row.addStretch()

        btn_row.addWidget(close_b)

        lay.addLayout(btn_row)

        dlg.show()

    def export_excel(self):
        """Excel snapshot: materials, stack, targets (oblique layout when RE / oblique), last spectrum."""

        if not OPENPYXL_AVAILABLE:
            self.log("openpyxl not installed. Run:  pip install openpyxl", "ERROR")

            return

        f, _ = QFileDialog.getSaveFileName(self, "CERTUS-RE  Export snapshot", get_certus_last_dir(), "Excel (*.xlsx)")

        if not f:
            return

        set_certus_last_dir(f)
        try:
            if not getattr(self, "validation_status", None):
                self.set_validation_status("OK")
        except NUMERICAL_FAULT_EXCEPTIONS as exc:
            self.logger.warning("RE export preflight validation status skipped: %s", exc)

        try:
            import openpyxl
            wb = openpyxl.Workbook()

            ws = wb.active

            ws.title = "Configuration"

            ws.append(["CERTUS-RE", APP_SUITE_VERSION])

            ws.append([f"Generated:  {certus_timestamp_display()}"])

            ws.append([])

            ws.append(["MATERIALS"])

            _l0x = float(self.l0_spin.value())

            ws.append(["Name", f"Re(n)@lambda₀ ({_l0x:.1f} nm)"])

            for k, m in self._get_materials().items():
                ws.append([k, m.n4])

            ws.append([])

            ws.append(["FRONT STACK", f"L0 = {self.l0_spin.value()} nm"])

            ep = self.ep_current if self.ep_current is not None else []

            _retained = retained_report_for(getattr(self, "_re_retained_report", None), ep)

            write_front_stack(ws, self._get_front_stack(), ep, _retained)

            ws.append([])

            ws.append(["SPECTRAL TARGETS"])

            _ob_tgts = bool(self.oblique_mode) or bool(getattr(self, "_re_loaded", False))

            if _ob_tgts:
                ws.append(
                    [
                        "Active",
                        "Angle (deg)",
                        "Pol",
                        "Type",
                        "lambdamin (nm)",
                        "lambdamax (nm)",
                        "Target (R/T)",
                        "Weight",
                        "Backside",
                    ]
                )

                for t in self._get_oblique_tgts():
                    tv = 0.5 * (float(t.tmin) + float(t.tmax))

                    ws.append(
                        [
                            "Yes" if t.on else "No",
                            float(t.angle),
                            str(t.pol),
                            str(t.target_type),
                            t.lmin,
                            t.lmax,
                            tv,
                            t.w,
                            "Yes" if getattr(t, "include_backside", False) else "No",
                        ]
                    )

            else:
                ws.append(["Active", "lambdamin (nm)", "lambdamax (nm)", "Tmin", "Tmax", "Weight"])

                for t in self._get_tgts():
                    ws.append(["Yes" if t.on else "No", t.lmin, t.lmax, t.tmin, t.tmax, t.w])

            if self.last_result:
                lr = self.last_result

                spec_vis = lr.get("spectra_vis") or {}

                if lr.get("oblique_mode") and isinstance(spec_vis, dict) and len(spec_vis) > 0:
                    ws2 = wb.create_sheet("Spectrum")

                    wls = np.asarray(lr["vis"]["l"], dtype=float)

                    keys_sorted = sorted(spec_vis.keys(), key=lambda k: (float(k[0]), str(k[1])))

                    hdr: list[Any] = ["Wavelength (nm)"]

                    for ang, pol in keys_sorted:
                        hdr.append(f"R_{float(ang):g}deg_{pol}")

                        hdr.append(f"T_{float(ang):g}deg_{pol}")

                    ws2.append(hdr)

                    for i in range(int(wls.size)):
                        row: list[Any] = [float(wls[i])]

                        for ang, pol in keys_sorted:
                            ch = spec_vis[(ang, pol)]

                            row.append(float(ch["R"][i]))

                            row.append(float(ch["T"][i]))

                        ws2.append(row)

                else:
                    ws2 = wb.create_sheet("Spectrum")

                    ws2.append(["Wavelength (nm)", "Transmission"])

                    r = lr["vis"]

                    for i in range(len(r["l"])):
                        ws2.append([r["l"][i], r["Ts"][i]])

            manifest: dict[str, Any] | None = None
            try:
                from certus.core.certus_metrology import ValidationStatus
                from certus.utils.certus_services import REFitRequest, REFitService
                status_txt = str(getattr(self, "validation_status", "OK") or "OK")
                try:
                    status_val = ValidationStatus(status_txt)
                except ValueError:
                    status_val = ValidationStatus.OK
                warnings_for_manifest = list(getattr(self, "validation_warnings", []) or [])
                svc = REFitService(runner=lambda _cfg: self.last_result or {})
                seed_val = None
                seed_sources = [
                    getattr(self, "run_seed", None),
                    getattr(self, "random_seed", None),
                    getattr(self, "_loaded_config", {}).get("seed")
                    if isinstance(getattr(self, "_loaded_config", None), dict)
                    else None,
                    getattr(self, "_loaded_config", {}).get("random_seed")
                    if isinstance(getattr(self, "_loaded_config", None), dict)
                    else None,
                    getattr(self, "_loaded_config", {}).get("robustness_seed")
                    if isinstance(getattr(self, "_loaded_config", None), dict)
                    else None,
                    getattr(self, "_loaded_config", {}).get("phase_a_seed")
                    if isinstance(getattr(self, "_loaded_config", None), dict)
                    else None,
                ]
                for _seed_candidate in seed_sources:
                    if _seed_candidate is None:
                        continue
                    try:
                        seed_val = int(_seed_candidate)
                        break
                    except (TypeError, ValueError):
                        continue
                req = REFitRequest(
                    config={
                        "module": "CERTUS_RE",
                        "oblique_mode": bool(getattr(self, "oblique_mode", False)),
                        "re_loaded": bool(getattr(self, "_re_loaded", False)),
                    },
                    source_paths=[
                        p
                        for p in (
                            str(getattr(self, "_last_loaded_re_file", "") or "").strip(),
                            str(getattr(self, "_re_last_substrate_source_path", "") or "").strip(),
                        )
                        if p and p != "<builtin>"
                    ],
                    seed=seed_val,
                    app_id="CERTUS_RE",
                    app_version=__version__,
                    warnings=warnings_for_manifest,
                    status=status_val,
                )
                manifest = svc.fit(req).manifest.to_dict()
                ws_m = wb.create_sheet("Manifest")
                ws_m.append(["Key", "Value"])
                for k, v in manifest.items():
                    ws_m.append([str(k), str(v)])
            except (ValueError, TypeError, RuntimeError, AttributeError, KeyError, ImportError, OSError) as exc:
                self.logger.warning("RE manifest sheet export skipped: %s", exc)

            manifest_dict = manifest if isinstance(manifest, dict) else {}
            from certus.utils.certus_data import get_missing_manifest_fields
            missing_manifest_fields = get_missing_manifest_fields(manifest_dict)
            if missing_manifest_fields:
                self.log(
                    "Export blocked: incomplete manifest (missing: " + ", ".join(missing_manifest_fields) + ")",
                    "ERROR",
                )
                return

            atomic_save_workbook(wb, f)

            self.log(f"Exported to:  {f}", "SUCCESS")

        except NUMERICAL_FAULT_EXCEPTIONS as e:
            self.log(f"Export error: {e!s}", "ERROR")

    def export_re_targets_vs_theory(
        self,
        ep: np.ndarray | None = None,
        a_pct: float | None = None,
        b_pct: float | None = None,
        f_pct: float | None = None,
        *,
        spline_dH: list | np.ndarray | None = None,
        spline_dL: list | np.ndarray | None = None,
        run_label: str = "best",
    ) -> None:
        """Excel export: targets vs theory (phase-2 Delta Re splines if spline_dH/L given)."""

        if not getattr(self, "_re_loaded", False):
            self.log("No RE file loaded.", "WARNING")

            return

        if ep is None:
            ep_cur = getattr(self, "ep_current", None)
            if ep_cur is None:
                self.log("No thicknesses to export.", "WARNING")

                return

            ep_use = np.asarray(ep_cur, dtype=np.float64).flatten()

        else:
            ep_use = np.asarray(ep, dtype=np.float64).flatten()

        a = float(self._re_opt_a_pct if a_pct is None else a_pct)

        b = float(self._re_opt_b_pct if b_pct is None else b_pct)

        f = float(self._re_opt_f_pct if f_pct is None else f_pct)

        stack_front = self._get_front_stack()

        qwot_sum_l0 = 0.0

        for i, layer in enumerate(stack_front):
            if i < len(ep_use):
                qwot_sum_l0 += float(self._ep_nm_to_qwot(float(ep_use[i]), layer.mat))

        sdh = np.asarray(spline_dH, dtype=np.float64).ravel() if spline_dH is not None else None

        sdl = np.asarray(spline_dL, dtype=np.float64).ravel() if spline_dL is not None else None

        lam2_ex = getattr(self, "_re_spline_lam2_nm", None)

        _esc = self._re_envelope_scale_from_gui()

        rows = self._re_build_target_theory_rows(
            ep_use,
            a,
            b,
            f,
            spline_dH=sdh,
            spline_dL=sdl,
            spline_lam_node2_nm=lam2_ex,
            re_envelope_scale=_esc,
        )

        if not rows:
            self.log("No rows to export (RE targets?).", "WARNING")

            return

        manifest_dict: dict[str, Any] = {}
        try:
            from certus.core.certus_metrology import ValidationStatus
            from certus.utils.certus_data import get_missing_manifest_fields
            from certus.utils.certus_services import REFitRequest, REFitService

            status_txt = str(getattr(self, "validation_status", "OK") or "OK")
            try:
                status_val = ValidationStatus(status_txt)
            except ValueError:
                status_val = ValidationStatus.OK
            seed_val = None
            for _seed_candidate in (
                getattr(self, "run_seed", None),
                getattr(self, "random_seed", None),
                getattr(self, "_loaded_config", {}).get("seed")
                if isinstance(getattr(self, "_loaded_config", None), dict)
                else None,
                getattr(self, "_loaded_config", {}).get("random_seed")
                if isinstance(getattr(self, "_loaded_config", None), dict)
                else None,
                getattr(self, "_loaded_config", {}).get("robustness_seed")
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
            svc = REFitService(runner=lambda _cfg: {"rows_count": len(rows), "run_label": str(run_label)})
            req = REFitRequest(
                config={
                    "module": "CERTUS_RE",
                    "export_kind": "targets_vs_theory",
                    "rows_count": len(rows),
                },
                source_paths=[
                    p
                    for p in (
                        str(getattr(self, "_last_loaded_re_file", "") or "").strip(),
                        str(getattr(self, "_re_last_substrate_source_path", "") or "").strip(),
                    )
                    if p and p != "<builtin>"
                ],
                seed=seed_val,
                app_id="CERTUS_RE",
                app_version=__version__,
                warnings=list(getattr(self, "validation_warnings", []) or []),
                status=status_val,
            )
            manifest_dict = svc.fit(req).manifest.to_dict()
            missing_manifest_fields = get_missing_manifest_fields(manifest_dict)
            if missing_manifest_fields:
                self.log(
                    "Export blocked: incomplete manifest (missing: " + ", ".join(missing_manifest_fields) + ")",
                    "ERROR",
                )
                return
        except NUMERICAL_FAULT_EXCEPTIONS as exc:
            self.log(f"Manifest generation failed: {exc}", "WARNING")
            return

        if not OPENPYXL_AVAILABLE:
            self.log("openpyxl required for Excel export.", "WARNING")

            return

        default_name = f"RE_targets_vs_theory_{run_label}_{certus_timestamp_file()}.xlsx"

        path, _ = QFileDialog.getSaveFileName(
            cast("Any", self),
            "Export RE  targets vs theoretical spectrum",
            str(Path(get_certus_last_dir() or ".") / default_name),
            "Excel (*.xlsx)",
        )

        if not path:
            return

        set_certus_last_dir(path)

        try:
            import openpyxl
            wb = openpyxl.Workbook()

            ws = wb.active

            ws.title = "Targets_vs_theory"

            hdr = [
                "lambda_nm",
                "theta_deg",
                "Pol",
                "R_or_T",
                "Backside",
                "Weight",
                "Target",
                "Theory",
                "Delta_theory_minus_target",
                "Sum_QWOT_at_lambda0",
                "drift_Re_H_%",
                "drift_Re_L_%",
                "drift_Re_sub_%",
            ]

            ws.append(hdr)

            for r in rows:
                ws.append(
                    [
                        round(r["lambda_nm"], 6),
                        r["angle_deg"],
                        r["pol"],
                        r["target_type"],
                        "yes" if r["include_backside"] else "no",
                        r["weight"],
                        r["target"],
                        r["theory"],
                        r["delta"],
                        round(qwot_sum_l0, 6),
                        a,
                        b,
                        f,
                    ]
                )

            meta = wb.create_sheet("Meta")

            meta.append(["CERTUS-RE export"])

            meta.append(["Generated", certus_timestamp_display()])

            meta.append(["lambda0_nm (drift reference)", float(self.l0_spin.value())])

            meta.append(["Sum_QWOT_at_lambda0 (final thicknesses, mat. n@lambda0)", qwot_sum_l0])

            _rmse_ex = self._compute_re_rmse(0.0, 0.0, 0.0)

            meta.append(["RMSE_1_over_sqrt_lambda", _rmse_ex if _rmse_ex is not None else ""])

            meta.append(["Thicknesses_nm", " ".join(f"{x:.4f}" for x in ep_use)])

            meta.append(["RE_envelope_scale", _esc])

            if sdh is not None and sdl is not None and lam2_ex is not None:
                meta.append(["RE_spline_lam_node2_nm", float(lam2_ex)])

            ws_m = wb.create_sheet("Manifest")
            ws_m.append(["Key", "Value"])
            for k, v in manifest_dict.items():
                ws_m.append([str(k), str(v)])

            atomic_save_workbook(wb, path)

            self.log(f"RE targets vs theory export: {Path(path).name}", "SUCCESS")

        except NUMERICAL_FAULT_EXCEPTIONS as ex:
            self.log(f"RE export error: {ex}", "ERROR")

            logging.exception("export_re_targets_vs_theory")
