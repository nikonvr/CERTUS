"""Deepening characterization test for SmartInitPreviewManager.__init__ (L9 Phase B ter)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QMessageBox

from certus.spline.certus_index_spline_core import DataType, SplineOptConfig
from certus.spline.spline_smart_init import _build_smart_preview_grids
from certus.ui.certus_index_spline_smart_init import SmartInitPreviewManager
from certus.ui.certus_index_spline_state_ui import SmartInitPayload
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_smart_init_preview_manager_ter_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


class _EmptySettings:
    def value(self, _key: str, default: Any = None, type: Any = None) -> Any:
        return default if type is None else type(default)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a: 0)
    monkeypatch.setattr("certus.ui.certus_index_spline_smart_init.certus_settings", lambda *_a: _EmptySettings())

    recalc_calls: list[bool] = []
    orig_recalc = SmartInitPreviewManager.recalculate

    def _spy_recalc(self: SmartInitPreviewManager, is_initial: bool = False) -> None:
        recalc_calls.append(bool(is_initial))
        orig_recalc(self, is_initial=is_initial)

    monkeypatch.setattr(SmartInitPreviewManager, "recalculate", _spy_recalc)

    win = CertusIndexSplineApp()
    y_labels: list[str] = []
    orig_build_plot = win._build_smart_init_main_plot

    def _spy_build_plot(y_lab: str) -> Any:
        y_labels.append(str(y_lab))
        return orig_build_plot(y_lab)

    monkeypatch.setattr(win, "_build_smart_init_main_plot", _spy_build_plot)

    mgr: SmartInitPreviewManager | None = None
    try:
        lam = np.linspace(400.0, 1800.0, 15, dtype=np.float64)
        sig_f = np.sort(1.0 / lam)
        t_base = np.linspace(0.75, 0.90, 15, dtype=np.float64)
        t_is_ratio = case == "ratio_true_and_k_slider"
        cfg = SplineOptConfig(
            lam_nm=lam,
            t_exp=t_base,
            r_exp=np.zeros(lam.size, dtype=np.float64),
            n_sub=np.full(lam.size, 1.52, dtype=np.float64),
            data_type=DataType.TRANSMISSION,
            n_seg=4,
            d_lo=100.0,
            d_hi=500.0,
            weight_t=1.0,
            weight_r=0.0,
            substrate_name="Fused Silica",
            t_is_ratio=t_is_ratio,
            n_mono_band_nm=(400.0, 1000.0),
            rmse_fit_lambda_nm=None,
        )
        grids = _build_smart_preview_grids(cfg) or {}
        sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
        payload = SmartInitPayload(
            cfg=cfg,
            sigma_knots=sk,
            preview_grids=grids,
            n_nodes_physical=np.linspace(1.9, 2.2, 5),
            L_nodes=np.full(5, -7.0),
            d_best_nm=250.0,
            t_exp=t_base,
            t_theo=t_base * 0.98,
            t_is_ratio=t_is_ratio,
            lam_nm=lam,
        )
        mgr = SmartInitPreviewManager(win, payload)
        init_recalc_count = len(recalc_calls)
        if case == "ratio_true_and_k_slider":
            sl0 = mgr.sliders_L[0]
            sl0.setValue(int(sl0.value()) + 150)
            after_L0 = _fmt_f(float(mgr.L_nodes[0]))
            after_state_L0 = _fmt_f(float(mgr.state.L_nodes[0]))
            after_lbl_k0 = str(mgr.lbls_k[0].text())
        else:
            after_L0 = _fmt_f(float(mgr.L_nodes[0]))
            after_state_L0 = _fmt_f(float(mgr.state.L_nodes[0]))
            after_lbl_k0 = str(mgr.lbls_k[0].text())
        return {
            "y_labels": y_labels,
            "init_recalc_calls": recalc_calls[:init_recalc_count],
            "total_recalc_count": len(recalc_calls),
            "after_L0": after_L0,
            "after_state_L0": after_state_L0,
            "after_lbl_k0": after_lbl_k0,
        }
    finally:
        if mgr is not None:
            mgr.dlg.close()
            mgr.aux_dlg.close()
        win.close()


CASES = ["ratio_true_and_k_slider", "ratio_false_default_label"]


@pytest.mark.parametrize("case", CASES)
def test_smart_init_preview_manager_ter_matches_reference(
    qapp: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: str,
) -> None:
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path / case, case)
    assert actual == expected[case]
