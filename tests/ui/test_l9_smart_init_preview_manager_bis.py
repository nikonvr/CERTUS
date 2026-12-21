"""Deepening characterization test for SmartInitPreviewManager.__init__ (L9 Phase A bis)."""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QMessageBox, QPushButton

from certus.spline.certus_index_spline_core import SPLINE_PWL_K_NODES, DataType, SplineOptConfig
from certus.spline.spline_smart_init import _build_smart_preview_grids
from certus.ui.certus_index_spline_common import _QS_SMART_INIT_DEEP, _QS_SMART_INIT_TWO_PHASE
from certus.ui.certus_index_spline_smart_init import SmartInitPreviewManager
from certus.ui.certus_index_spline_state_ui import SmartInitPayload
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_smart_init_preview_manager_bis_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _fmt_arr(arr: np.ndarray) -> list[str]:
    return [_fmt_f(x) for x in np.asarray(arr, dtype=np.float64).ravel()]


class _CustomSettings:
    def __init__(self, values: dict[str, Any]) -> None:
        self._values = values

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:
        val = self._values.get(key, default)
        return val if type is None else type(val)


def _make_cfg(lam: np.ndarray, t_exp: np.ndarray, *, rmse_fit: tuple[float, float] | None, n_seg: int) -> SplineOptConfig:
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
        t_is_ratio=False,
        n_mono_band_nm=(400.0, 1000.0),
        rmse_fit_lambda_nm=rmse_fit,
    )


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a: 0)
    calls: list[Any] = []
    if case == "preset_nb2o5_logs_and_custom_qsettings":
        settings = _CustomSettings({_QS_SMART_INIT_DEEP: False, _QS_SMART_INIT_TWO_PHASE: True})
    else:
        settings = _CustomSettings({})
    monkeypatch.setattr("certus.ui.certus_index_spline_smart_init.certus_settings", lambda *_a: settings)

    if case == "all_button_clicks_and_slider_signals":
        monkeypatch.setattr(SmartInitPreviewManager, "run_nkd_local_opt", lambda _s, idx: calls.append(["nkd", idx]))
        monkeypatch.setattr(SmartInitPreviewManager, "apply_preset", lambda _s, name: calls.append(["preset", name]))
        monkeypatch.setattr(SmartInitPreviewManager, "save_config", lambda _s: calls.append(["save_cfg"]))
        monkeypatch.setattr(SmartInitPreviewManager, "open_curve_editor", lambda _s: calls.append(["curve_editor"]))
        monkeypatch.setattr(SmartInitPreviewManager, "run_auto_opt", lambda _s, is_ln_k=False: calls.append(["auto_opt", bool(is_ln_k)]))
        monkeypatch.setattr(SmartInitPreviewManager, "auto_find_best_preset", lambda _s: calls.append(["auto_preset"]))
        monkeypatch.setattr(SmartInitPreviewManager, "run_nkd_sweep_all", lambda _s: calls.append(["nkd_sweep"]))
        monkeypatch.setattr(SmartInitPreviewManager, "run_fast_local_search", lambda _s: calls.append(["fast_local"]))
        monkeypatch.setattr(SmartInitPreviewManager, "recall_best", lambda _s: calls.append(["recall_best"]))
        monkeypatch.setattr(SmartInitPreviewManager, "on_keep", lambda _s: calls.append(["on_keep"]))
        monkeypatch.setattr(SmartInitPreviewManager, "replot_x_axis", lambda _s, *_a: calls.append(["replot_x"]))

    smart_logger = logging.getLogger("CERTUS_INDEX_SPLINE.smart_init")
    log_handler = _ListHandler()
    smart_logger.addHandler(log_handler)
    old_level = smart_logger.level
    smart_logger.setLevel(logging.INFO)
    win = CertusIndexSplineApp()
    mgr: SmartInitPreviewManager | None = None
    try:
        lam = np.linspace(400.0, 1800.0, 15, dtype=np.float64)
        sig_f = np.sort(1.0 / lam)
        t_base = np.linspace(0.75, 0.90, 15, dtype=np.float64)
        if case == "all_button_clicks_and_slider_signals":
            monkeypatch.setattr(win, "_load_smart_init_index_config", lambda *_a: calls.append(["load_cfg"]))
            cfg = _make_cfg(lam, t_base, rmse_fit=None, n_seg=4)
            grids = _build_smart_preview_grids(cfg) or {}
            sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
            payload = SmartInitPayload(
                cfg=cfg, sigma_knots=sk, preview_grids=grids,
                n_nodes_physical=np.linspace(1.9, 2.2, 5), L_nodes=np.full(5, -7.0),
                d_best_nm=float("nan"), t_exp=t_base, t_theo=t_base * 0.98, t_is_ratio=False, lam_nm=lam,
            )
        elif case == "preset_nb2o5_logs_and_custom_qsettings":
            cfg = _make_cfg(lam, t_base, rmse_fit=None, n_seg=SPLINE_PWL_K_NODES - 1)
            grids = _build_smart_preview_grids(cfg) or {}
            sk = np.linspace(sig_f[0], sig_f[-1], SPLINE_PWL_K_NODES, dtype=np.float64)
            payload = SmartInitPayload(
                cfg=cfg, sigma_knots=sk, preview_grids=grids,
                n_nodes_physical=np.full(SPLINE_PWL_K_NODES, 2.1), L_nodes=np.full(SPLINE_PWL_K_NODES, -7.0),
                d_best_nm=200.0, t_exp=t_base, t_theo=t_base, t_is_ratio=False, lam_nm=lam,
            )
        else:
            cfg = _make_cfg(lam, t_base, rmse_fit=(500.0, 1200.0), n_seg=4)
            grids = _build_smart_preview_grids(cfg) or {}
            grids["sig_f"] = np.array([sig_f[0]])
            sk = np.linspace(sig_f[0], sig_f[-1], 5, dtype=np.float64)
            payload = SmartInitPayload(
                cfg=cfg, sigma_knots=sk, preview_grids=grids,
                n_nodes_physical=np.full(5, 2.0), L_nodes=np.full(5, -7.0),
                d_best_nm=180.0, t_exp=t_base, t_theo=t_base, t_is_ratio=False, lam_nm=lam,
            )

        mgr = SmartInitPreviewManager(win, payload)
        snap: dict[str, Any] = {
            "preset": mgr.open_preset_name,
            "preview_d_nm": _fmt_f(mgr.preview_d_nm),
            "rel_step": _fmt_f(mgr.rel_step),
            "L_bounds": [_fmt_f(mgr.L_lo_g), _fmt_f(mgr.L_hi_g)],
            "sp_opt_row_range": [mgr.sp_opt_row.minimum(), mgr.sp_opt_row.maximum()],
            "parent_sk": _fmt_arr(win.smart_preview_sk_arr),
            "parent_n": _fmt_arr(win.smart_preview_n_phys),
            "parent_L": _fmt_arr(win.smart_preview_L_nodes),
            "parent_snap": _fmt_arr(win._si_mesh_sk_snap),
            "chk_deep": mgr.chk_si_deep.isChecked(),
            "chk_two_phase": mgr.chk_si_two_phase.isChecked(),
            "btn_recall_enabled": mgr.btn_recall.isEnabled(),
            "on_keep_called": list(mgr._on_keep_called),
            "logs": list(log_handler.messages),
        }
        if case == "all_button_clicks_and_slider_signals":
            mgr.btn_recall.setEnabled(True)
            for b in mgr.dlg.findChildren(QPushButton):
                b.click()
            mgr.sliders_n[0].setValue(mgr.sliders_n[0].value() + 10)
            mgr.sliders_L[0].setValue(mgr.sliders_L[0].value() + 100)
            mgr.sl_d.setValue(mgr.sl_d.value() + 50)
            mgr.cb_x_main.setCurrentIndex(2)
            snap["calls"] = calls
            snap["after"] = {
                "n0": mgr.lbls_n[0].text(),
                "k0": mgr.lbls_k[0].text(),
                "d": mgr.lbl_d.text(),
                "aux_visible": mgr.aux_dlg.isVisible(),
                "dlg_result": int(mgr.dlg.result()),
            }
        return snap
    finally:
        smart_logger.removeHandler(log_handler)
        smart_logger.setLevel(old_level)
        if mgr is not None:
            mgr.aux_dlg.close()
            mgr.aux_dlg.deleteLater()
            mgr.dlg.close()
            mgr.dlg.deleteLater()
        win.close()


CASES = [
    "all_button_clicks_and_slider_signals",
    "preset_nb2o5_logs_and_custom_qsettings",
    "short_sig_f_skips_window_interp",
]


@pytest.mark.parametrize("case", CASES)
def test_smart_init_preview_manager_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
