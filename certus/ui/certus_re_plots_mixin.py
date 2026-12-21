"""Result plots of the RE window: targets, indices, layer thickness shifts, and the results dialog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pyqtgraph as pg

from certus.core.certus_design_worker_utils import design_substrate_thickness_nm
from certus.ui.certus_qt_widgets import QColor, QDialog, Qt, QVBoxLayout
from certus.ui.certus_re_ui import CertusREResultsDialog
from certus.ui.certus_ui import (
    CertusScientificPlot,
    CertusTheme,
    attach_excel_clipboard_context_menu,
    set_certus_window_icon,
    wrap_scientific_plot_with_toolbar,
)
from certus.utils.certus_re_helpers import (
    RE_SPLINE_NODE2_DEFAULT_NM,
    _re_calc_spectrum_for_config,
    _re_p4_kwargs_from_opt_result,
    re_apply_re_index_model,
    re_delta_qwot_per_layer,
    re_interp_delta_knots_clamped,
    re_knots_wavelengths,
)
from certus.utils.certus_re_math import re_substrate_cauchy_n_re_from_theta

if TYPE_CHECKING:
    from certus.ui.certus_re_state_mixin import _REHost
else:
    _REHost = object


class CertusREPlotsMixin(_REHost):
    """Result plots for `CertusRELayoutMixin`."""

    def _show_re_target_plot_overlay(self, best_r: dict, parent=None):
        """Continuous theory curves overlaid on RE experimental points (same idea as CERTUS_DESIGN)."""

        dlg = QDialog(parent or cast("Any", self))
        dlg.setWindowTitle(f"RE targets vs theory overlay ({best_r.get('label', 'best')})")
        set_certus_window_icon(dlg)
        dlg.resize(1000, 600)

        lay = QVBoxLayout(dlg)

        lay.setContentsMargins(10, 10, 10, 10)

        pw = CertusScientificPlot(title="Experimental targets vs theory")

        pw.addLegend(pos=(10, 10))

        pw.setLabel("bottom", "Wavelength", units="nm")

        pw.setLabel("left", "Reflectance / Transmittance")

        pw.showGrid(x=True, y=True, alpha=0.3)

        lay.addWidget(wrap_scientific_plot_with_toolbar(dlg, pw))

        attach_excel_clipboard_context_menu(pw)

        ep = np.asarray(best_r["ep"], dtype=np.float64).flatten()

        a_b = float(best_r.get("a", 0.0))

        b_b = float(best_r.get("b", 0.0))

        f_b = float(best_r.get("f", 0.0))

        sdh = best_r.get("re_dH_knots")

        sdl = best_r.get("re_dL_knots")

        lam2 = best_r.get("re_spline_lam_node2_nm")

        tgts_all = getattr(self, "_re_targets", [])

        tgts_active = self._re_filter_targets_by_fit_window([t for t in tgts_all if t.on and t.valid()])

        if not tgts_active:
            pw.setTitle("No valid target to display.")

            dlg.exec()

            return

        config_groups: dict[Any, Any] = {}

        min_w, max_w = 1e6, -1e6

        for t in tgts_active:
            wl_c = float((t.lmin + t.lmax) / 2.0)

            min_w = min(min_w, wl_c)

            max_w = max(max_w, wl_c)

            key = (float(t.angle), str(t.pol), bool(t.include_backside), str(t.target_type))

            if key not in config_groups:
                config_groups[key] = []

            config_groups[key].append((wl_c, float((t.tmin + t.tmax) / 2.0)))

        mar = (max_w - min_w) * 0.05

        if mar == 0:
            mar = 100.0

        wls_dense = np.linspace(max(200.0, min_w - mar), max_w + mar, 1000, dtype=np.float64)

        stack = self._get_front_stack()

        mats = self._get_materials()

        l0 = float(self.l0_spin.value())

        mats_nk = {k: m.get_nk(wls_dense) for k, m in mats.items()}

        n_layers_nominal = np.array([mats_nk[layer.mat] for layer in stack], dtype=np.complex128)

        n_sub = np.ascontiguousarray(mats_nk["Substrate"])

        is_H = np.array([layer.mat == "H" for layer in stack], dtype=bool)

        is_L = np.array([layer.mat == "L" for layer in stack], dtype=bool)

        _sbd = best_r.get("re_sub_cauchy_a0")

        _sub_den = (
            (
                float(_sbd),
                float(best_r["re_sub_cauchy_a1"]),
                float(best_r["re_sub_cauchy_a2"]),
            )
            if _sbd is not None and sdh is not None
            else None
        )

        n_layers_corr, n_sub_corr = re_apply_re_index_model(
            n_layers_nominal,
            n_sub,
            is_H=is_H,
            is_L=is_L,
            wls_nm=wls_dense,
            lambda_ref_nm=l0,
            a_pct=a_b,
            b_pct=b_b,
            f_pct=f_b,
            spline_dH=np.asarray(sdh, dtype=np.float64) if sdh is not None else None,
            spline_dL=np.asarray(sdl, dtype=np.float64) if sdl is not None else None,
            spline_lam_node2_nm=lam2,
            re_envelope_scale=self._re_envelope_scale_from_gui(),
            sub_cauchy_theta=_sub_den,
        )

        n_layers_T = np.ascontiguousarray(n_layers_corr.T)

        _p4_ov = _re_p4_kwargs_from_opt_result(best_r, self.cfg)

        colors = [
            CertusTheme.PRIMARY,
            CertusTheme.SECONDARY,
            CertusTheme.ERROR,
            CertusTheme.WARNING,
            CertusTheme.SUCCESS,
            CertusTheme.ACCENT,
        ]

        color_idx = 0

        for (ang, pol, inc_back, ttype), pts in config_groups.items():
            pts.sort(key=lambda x: x[0])

            wx = np.array([p[0] for p in pts])

            wy = np.array([p[1] for p in pts])

            lbl = f"{ttype} {ang} {pol}" + (" (Back)" if inc_back else "")

            col = colors[color_idx % len(colors)]

            color_idx += 1

            R_c, T_c = _re_calc_spectrum_for_config(
                wls_dense, n_layers_T, ep, n_sub_corr, float(ang), str(pol), bool(inc_back), **_p4_ov,
                substrate_thickness_nm=design_substrate_thickness_nm(self),
            )

            theo = R_c if ttype == "R" else T_c

            pw.plot(
                wls_dense,
                theo,
                pen=pg.mkPen(col, width=2),
                name=f"Theory: {lbl}",
            )

            pw.plot(
                wx,
                wy,
                pen=None,
                symbol="o",
                symbolSize=6,
                symbolBrush=pg.mkBrush(QColor(col).darker(110)),
                symbolPen=None,
                name=f"Targets: {lbl}",
            )

        dlg.exec()

    def _show_re_indices_plot_overlay(self, best_r: dict, parent=None):
        """H, L and substrate indices: nominal vs final model (splines / drift %; substrate = Cauchy 3p if phase 2b)."""

        dlg = QDialog(parent or cast("Any", self))
        dlg.setWindowTitle(f"RE vs nominal indices overlay ({best_r.get('label', 'best')})")
        set_certus_window_icon(dlg)
        dlg.resize(1000, 600)

        lay = QVBoxLayout(dlg)

        lay.setContentsMargins(10, 10, 10, 10)

        pw = CertusScientificPlot(
            title="Re(n) indices  H/L: nominal vs splines or drift %; "
            "Substrate: nominal vs Cauchy 3p (a0,a1,a2); orange dotted = same model (ref.)"
        )

        pw.addLegend(pos=(10, 10))

        pw.setLabel("bottom", "Wavelength", units="nm")

        pw.setLabel("left", "Refractive index n")

        pw.showGrid(x=True, y=True, alpha=0.3)

        lay.addWidget(wrap_scientific_plot_with_toolbar(dlg, pw))

        attach_excel_clipboard_context_menu(pw)

        tgts_all = getattr(self, "_re_targets", [])

        tgts = self._re_filter_targets_by_fit_window(
            [t for t in tgts_all if getattr(t, "on", True) and (not hasattr(t, "valid") or t.valid())]
        )

        if tgts:
            wls = np.array(sorted({float((t.lmin + t.lmax) / 2.0) for t in tgts}), dtype=np.float64)

        else:
            wls = self._re_fallback_plot_wavelengths_nm(200)

        a_pct = float(best_r.get("a", 0.0))

        b_pct = float(best_r.get("b", 0.0))

        f_pct = float(best_r.get("f", 0.0))

        spline_dH = best_r.get("re_dH_knots")

        spline_dL = best_r.get("re_dL_knots")

        _rkw = best_r.get("re_knots_nm")

        _lam_d = (
            float(np.asarray(_rkw, dtype=float)[1])
            if _rkw is not None and len(_rkw) > 1
            else float(best_r.get("re_spline_lam_node2_nm", RE_SPLINE_NODE2_DEFAULT_NM))
        )

        mats, drift_factor, use_sp = self._re_init_plot_factors(wls, spline_dH, spline_dL)

        series = []

        _env = self._re_envelope_scale_from_gui()

        if use_sp:
            _knot_wl = re_knots_wavelengths(_lam_d)

            dHv = re_interp_delta_knots_clamped(
                _knot_wl,
                np.asarray(spline_dH, dtype=np.float64),
                wls,
                envelope_scale=_env,
            )

            dLv = re_interp_delta_knots_clamped(
                _knot_wl,
                np.asarray(spline_dL, dtype=np.float64),
                wls,
                envelope_scale=_env,
            )

            if mats.get("H") is not None:
                re0 = np.real(np.asarray(mats["H"].get_nk(wls), dtype=np.complex128))

                series.append(("H", re0, re0 + dHv))

            if mats.get("L") is not None:
                re0 = np.real(np.asarray(mats["L"].get_nk(wls), dtype=np.complex128))

                series.append(("L", re0, re0 + dLv))

            if mats.get("Substrate") is not None:
                re0_sub = np.real(np.asarray(mats["Substrate"].get_nk(wls), dtype=np.complex128))

                re1_sub = self._re_substrate_re_after_final(wls, re0_sub, re0_sub)

                series.append(("Substrate", re0_sub, re1_sub))

        else:
            channels: list[tuple[str, str, float]] = []

            if mats.get("H") is not None:
                channels.append(("H", "H", a_pct))

            if mats.get("L") is not None:
                channels.append(("L", "L", b_pct))

            for disp, mkey, pct in channels:
                re0 = np.real(np.asarray(mats[mkey].get_nk(wls), dtype=np.complex128))

                re1 = re0 * (1.0 + (pct / 100.0) * drift_factor)

                series.append((disp, re0, re1))

            if mats.get("Substrate") is not None:
                re0_sub = np.real(np.asarray(mats["Substrate"].get_nk(wls), dtype=np.complex128))

                re1_fb = re0_sub * (1.0 + (f_pct / 100.0) * drift_factor)

                re1_sub = self._re_substrate_re_after_final(wls, re0_sub, re1_fb)

                series.append(("Substrate", re0_sub, re1_sub))

        colors = {
            "H": CertusTheme.PRIMARY,
            "L": CertusTheme.SECONDARY,
            "Substrate": CertusTheme.WARNING,
        }

        for name, re0, re1 in series:
            col = colors.get(name, CertusTheme.PRIMARY)

            if not np.allclose(re0, re1, atol=1e-6):
                pw.plot(
                    wls,
                    re0,
                    pen=pg.mkPen(col, width=2, style=Qt.PenStyle.DashLine),
                    name=f"{name} (nominal)",
                )

                pw.plot(
                    wls,
                    re1,
                    pen=pg.mkPen(col, width=2),
                    name=f"{name} (RE  corrected)",
                )

            else:
                pw.plot(
                    wls,
                    re0,
                    pen=pg.mkPen(col, width=2, style=Qt.PenStyle.SolidLine),
                    name=f"{name} (unchanged)",
                )

        _ca0 = best_r.get("re_sub_cauchy_a0")

        _ca1 = best_r.get("re_sub_cauchy_a1")

        _ca2 = best_r.get("re_sub_cauchy_a2")

        if _ca0 is None or _ca1 is None or _ca2 is None:
            _ca0 = getattr(self, "_re_sub_cauchy_a0", None)

            _ca1 = getattr(self, "_re_sub_cauchy_a1", None)

            _ca2 = getattr(self, "_re_sub_cauchy_a2", None)

        if (
            _ca0 is not None
            and _ca1 is not None
            and _ca2 is not None
            and all(np.isfinite(float(x)) for x in (_ca0, _ca1, _ca2))
            and mats.get("Substrate") is not None
        ):
            try:
                wmn = float(np.min(wls))

                wmx = float(np.max(wls))

                w_den = np.linspace(wmn, wmx, max(200, len(wls) * 5))

                lr = float(self.l0_spin.value())

                th = np.array([float(_ca0), float(_ca1), float(_ca2)], dtype=np.float64)

                n_cau = re_substrate_cauchy_n_re_from_theta(w_den, lr, th)

                pw.plot(
                    w_den,
                    n_cau,
                    pen=pg.mkPen("#fb923c", width=2, style=Qt.PenStyle.DotLine),
                    name="Substrate  Cauchy 3p (ref. lambda₀)",
                )

            except (
                ValueError,
                TypeError,
                RuntimeError,
                AttributeError,
                KeyError,
                IndexError,
                FileNotFoundError,
            ) as _e_cau:
                logging.debug("RE indices plot Cauchy 3p: %s", _e_cau)

        dlg.exec()

    def _show_re_delta_qwot_plot(self, best_r: dict, initial_stack: list, original_eps: np.ndarray, parent=None):
        """DeltaQWOT Histogram = (4/lambda₀)(n_finep_fin  n_initep_init), n_fin includes DeltaRe splines of the run."""

        dlg = QDialog(parent or cast("Any", self))
        dlg.setWindowTitle(f"Delta QWOT histogram ({best_r.get('label', 'best')})")
        set_certus_window_icon(dlg)
        dlg.resize(800, 500)

        lay = QVBoxLayout(dlg)

        pw = CertusScientificPlot(
            title="Delta QWOT / layer (4/lambda₀)(n_fin*ep_fin - n_tab*ep_init)  n_fin with DeltaRe splines"
        )

        pw.setLabel("bottom", "Layer index (from Air)")

        pw.setLabel("left", "Delta QWOT")

        pw.showGrid(x=False, y=True, alpha=0.3)

        lay.addWidget(wrap_scientific_plot_with_toolbar(dlg, pw))

        x_vals = []

        y_vals = []

        colors = []

        brushes = []

        _l0p = float(self.l0_spin.value())

        _mats_p = self._get_materials()

        _lref_p = np.array([_l0p], dtype=np.float64)

        _esc_p = float(self._re_envelope_scale_from_gui())

        _ep0_p = np.asarray(original_eps, dtype=np.float64).ravel()

        _n_lay_p = len(initial_stack)

        _nref_p = np.array(
            [
                float(
                    np.real(
                        np.asarray(
                            _mats_p[initial_stack[i].mat].get_nk(_lref_p),
                            dtype=np.complex128,
                        )[0]
                    )
                )
                for i in range(_n_lay_p)
            ],
            dtype=np.float64,
        )

        _is_h_p = np.array([initial_stack[i].mat == "H" for i in range(_n_lay_p)], dtype=bool)

        _is_l_p = np.array([initial_stack[i].mat == "L" for i in range(_n_lay_p)], dtype=bool)

        _ep_fin_p = np.asarray(best_r["ep"], dtype=np.float64).ravel()

        _dq_hist = re_delta_qwot_per_layer(
            _ep_fin_p,
            _ep0_p,
            _nref_p,
            _is_h_p,
            _is_l_p,
            _l0p,
            _esc_p,
            _lref_p,
            spline_dH=best_r.get("re_dH_knots"),
            spline_dL=best_r.get("re_dL_knots"),
            spline_lam2_nm=self._re_spline_lam2_nm_from_result(best_r),
        )

        for i in range(_n_lay_p):
            delta_q = float(_dq_hist[i]) if i < _dq_hist.size else 0.0

            x_vals.append(i + 1)

            y_vals.append(delta_q)

            if abs(delta_q) < 0.02:
                col = QColor("#22c55e")

            elif abs(delta_q) < 0.08:
                col = QColor("#f59e0b")

            else:
                col = QColor("#ef4444")

            colors.append(pg.mkPen(col))

            brushes.append(pg.mkBrush(col))

        bg = pg.BarGraphItem(x=x_vals, height=y_vals, width=0.6, brushes=brushes, pens=colors)

        pw.addItem(bg)

        hline = pg.InfiniteLine(angle=0, pen=pg.mkPen(QColor("#ffffff"), width=2, style=Qt.PenStyle.DashLine))

        pw.addItem(hline)

        attach_excel_clipboard_context_menu(pw)

        dlg.exec()

    def _show_re_results_window(
        self,
        results: list,
        ep0: np.ndarray,
        *,
        re_rmse_initial: float | None = None,
        re_rmse_phase1: float | None = None,
        re_rmse_final: float | None = None,
        initial_stack: list | None = None,
        announce_in_log: bool = True,
    ):
        dlg = CertusREResultsDialog(
            self,
            results,
            ep0,
            re_rmse_initial=re_rmse_initial,
            re_rmse_phase1=re_rmse_phase1,
            re_rmse_final=re_rmse_final,
            initial_stack=initial_stack,
            announce_in_log=announce_in_log,
        )
        dlg.exec()
