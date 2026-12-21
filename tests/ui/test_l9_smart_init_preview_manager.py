"""Characterization test for SmartInitPreviewManager.__init__ (L9 Phase A)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QCheckBox, QComboBox, QMessageBox, QPushButton, QSlider, QSpinBox, QWidget

from certus.spline.certus_index_spline_core import SPLINE_PWL_K_NODES, DataType, SplineOptConfig
from certus.spline.spline_smart_init import _build_smart_preview_grids
from certus.ui.certus_index_spline_smart_init import SmartInitPreviewManager
from certus.ui.certus_index_spline_state_ui import SmartInitPayload
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_smart_init_preview_manager_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _fmt_arr(arr: np.ndarray) -> list[str]:
    return [_fmt_f(x) for x in np.asarray(arr, dtype=np.float64).ravel()]


def _widget_tree(w: QWidget) -> dict[str, Any]:
    node: dict[str, Any] = {
        "cls": type(w).__name__,
        "name": w.objectName(),
        "enabled": w.isEnabled(),
        "hidden": w.isHidden(),
        "tooltip": w.toolTip(),
    }
    if hasattr(w, "text") and callable(w.text):
        node["text"] = w.text()
    if isinstance(w, QSlider):
        node["slider"] = {"val": w.value(), "min": w.minimum(), "max": w.maximum()}
    if isinstance(w, QSpinBox):
        node["spin"] = {"val": w.value(), "min": w.minimum(), "max": w.maximum()}
    if isinstance(w, QComboBox):
        node["combo"] = {"current": w.currentText(), "items": [w.itemText(i) for i in range(w.count())]}
    if isinstance(w, QCheckBox):
        node["checked"] = w.isChecked()
    children = [c for c in w.children() if isinstance(c, QWidget)]
    if children:
        node["children"] = [_widget_tree(c) for c in children]
    return node


def _make_cfg(
    lam: np.ndarray,
    t_exp: np.ndarray,
    *,
    t_is_ratio: bool,
    n_mono_band_nm: tuple[float, float] | None,
    rmse_fit_lambda_nm: tuple[float, float] | None,
    n_seg: int,
) -> SplineOptConfig:
    return SplineOptConfig(
        lam_nm=lam,
        t_exp=t_exp,
        r_exp=np.zeros(lam.size, dtype=np.float64),
        n_sub=np.full(lam.size, 1.52, dtype=np.float64),
        data_type=DataType.TRANSMISSION,
        n_seg=n_seg,
        d_lo=100.0,
        d_hi=500.0,
        weight_t=1.0,
        weight_r=0.0,
        substrate_name="Fused Silica",
        t_is_ratio=t_is_ratio,
        n_mono_band_nm=n_mono_band_nm,
        rmse_fit_lambda_nm=rmse_fit_lambda_nm,
    )


def _make_payload(case: str) -> SmartInitPayload:
    lam = np.linspace(400.0, 1800.0, 15, dtype=np.float64)
    sig_f = np.sort(1.0 / lam)
    grids = {"L_lo": -12.0, "L_hi": -1.0, "sig_f": sig_f}
    t_base = np.linspace(0.75, 0.90, 15, dtype=np.float64)
    if case == "custom_k5_mono_relax":
        sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
        cfg = _make_cfg(lam, t_base, t_is_ratio=False, n_mono_band_nm=(400.0, 1000.0), rmse_fit_lambda_nm=None, n_seg=4)
        grids = _build_smart_preview_grids(cfg) or grids
        return SmartInitPayload(
            cfg=cfg, sigma_knots=sk, preview_grids=grids,
            n_nodes_physical=np.linspace(1.9, 2.2, 5), L_nodes=np.full(5, -7.0),
            d_best_nm=180.0, t_exp=t_base, t_theo=t_base * 0.98, t_is_ratio=False, lam_nm=lam,
        )
    if case == "pwl_nb2o5_ratio":
        sk = np.linspace(sig_f[0], sig_f[-1], SPLINE_PWL_K_NODES, dtype=np.float64)
        cfg = _make_cfg(lam, t_base, t_is_ratio=True, n_mono_band_nm=None, rmse_fit_lambda_nm=None, n_seg=11)
        grids = _build_smart_preview_grids(cfg) or grids
        return SmartInitPayload(
            cfg=cfg, sigma_knots=sk, preview_grids=grids,
            n_nodes_physical=np.full(SPLINE_PWL_K_NODES, 2.1), L_nodes=np.full(SPLINE_PWL_K_NODES, -7.0),
            d_best_nm=200.0, t_exp=t_base, t_theo=t_base, t_is_ratio=True, lam_nm=lam,
        )
    if case == "pwl_sio2_with_rmse_window":
        t_high = t_base.copy()
        t_high[0:3] = 1.05
        sk = np.linspace(sig_f[0], sig_f[-1], SPLINE_PWL_K_NODES, dtype=np.float64)
        cfg = _make_cfg(lam, t_high, t_is_ratio=False, n_mono_band_nm=None, rmse_fit_lambda_nm=(500.0, 1200.0), n_seg=11)
        grids = _build_smart_preview_grids(cfg) or grids
        return SmartInitPayload(
            cfg=cfg, sigma_knots=sk, preview_grids=grids,
            n_nodes_physical=np.full(SPLINE_PWL_K_NODES, 1.5), L_nodes=np.full(SPLINE_PWL_K_NODES, -8.0),
            d_best_nm=220.0, t_exp=t_high, t_theo=t_base, t_is_ratio=False, lam_nm=lam,
        )
    if case == "err_incomplete":
        sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
        return SmartInitPayload(
            cfg=None, sigma_knots=sk, preview_grids=grids,
            n_nodes_physical=np.full(5, 2.0), L_nodes=np.full(5, -7.0),
            d_best_nm=180.0, t_exp=t_base, t_theo=t_base, t_is_ratio=False, lam_nm=lam,
        )
    sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
    cfg = _make_cfg(lam, t_base, t_is_ratio=False, n_mono_band_nm=None, rmse_fit_lambda_nm=None, n_seg=4)
    return SmartInitPayload(
        cfg=cfg, sigma_knots=sk, preview_grids=grids,
        n_nodes_physical=np.full(4, 2.0), L_nodes=np.full(5, -7.0),
        d_best_nm=180.0, t_exp=t_base, t_theo=t_base, t_is_ratio=False, lam_nm=lam,
    )


class _EmptySettings:
    def value(self, _key: str, default: Any = None, type: Any = None) -> Any:
        return default if type is None else type(default)


def _capture_case(monkeypatch: pytest.MonkeyPatch, case: str) -> dict[str, Any]:
    warnings: list[list[str]] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m: (warnings.append([t, m]), 0)[1])
    monkeypatch.setattr("certus.ui.certus_index_spline_smart_init.certus_settings", lambda *_a: _EmptySettings())
    win = CertusIndexSplineApp()
    mgr: SmartInitPreviewManager | None = None
    try:
        payload = _make_payload(case)
        if case == "err_incomplete" or case == "err_inconsistent_lengths":
            msg = "Incomplete preview data" if case == "err_incomplete" else "n / L sizes are inconsistent"
            with pytest.raises(ValueError, match=msg) as exc_info:
                SmartInitPreviewManager(win, payload)
            return {"error": str(exc_info.value), "warnings": warnings}
        mgr = SmartInitPreviewManager(win, payload)
        snap: dict[str, Any] = {
            "title": mgr.dlg.windowTitle(),
            "preset": mgr.open_preset_name,
            "preview_d_nm": _fmt_f(mgr.preview_d_nm),
            "k_n": mgr.k_n,
            "sk": _fmt_arr(mgr.sk),
            "n_phys": _fmt_arr(mgr.n_phys),
            "L_nodes": _fmt_arr(mgr.L_nodes),
            "best_rmse": _fmt_f(mgr.state.best_rmse),
            "current_rmse": _fmt_f(mgr.state.current_rmse),
            "warnings": warnings,
            "tree": _widget_tree(mgr.dlg),
        }
        if case == "custom_k5_mono_relax":
            plus_btn = next(b for b in mgr.dlg.findChildren(QPushButton) if b.text() == "+")
            plus_btn.click()
            mgr.sl_d.setValue(mgr.sl_d.value() + 100)
            mgr.cb_x_main.setCurrentIndex(1)
            cancel_btn = next(b for b in mgr.dlg.findChildren(QPushButton) if b.text() == "Cancel")
            cancel_btn.click()
            snap["interactions"] = {
                "sl_n0_after_plus": mgr.sliders_n[0].value(),
                "lbl_n0_after_plus": mgr.lbls_n[0].text(),
                "lbl_d_after_step": mgr.lbl_d.text(),
                "preview_d_after_step": _fmt_f(mgr.preview_d_nm),
                "x_combo_index": mgr.cb_x_main.currentIndex(),
                "dlg_result_after_cancel": int(mgr.dlg.result()),
            }
        return snap
    finally:
        if mgr is not None:
            mgr.aux_dlg.close()
            mgr.aux_dlg.deleteLater()
            mgr.dlg.close()
            mgr.dlg.deleteLater()
        win.close()


CASES = [
    "custom_k5_mono_relax",
    "err_incomplete",
    "err_inconsistent_lengths",
    "pwl_nb2o5_ratio",
    "pwl_sio2_with_rmse_window",
]


@pytest.mark.parametrize("case", CASES)
def test_smart_init_preview_manager_matches_reference(qapp: Any, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, case)
    assert actual == expected[case]
