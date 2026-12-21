"""Characterization test for _open_manual_extra_knots_dialog (L9 Phase A)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from PyQt6.QtWidgets import QWidget

import certus.ui.certus_index_spline_manualmesh_mixin as mm
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_open_manual_extra_knots_dialog_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _fmt_val(v: Any) -> Any:
    if isinstance(v, float):
        return _fmt_f(v)
    if isinstance(v, np.ndarray):
        return [_fmt_f(x) for x in v.ravel()]
    if isinstance(v, (list, tuple)):
        return [_fmt_val(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _fmt_val(val) for k, val in sorted(v.items())}
    return v


def _widget_summary(w: QWidget) -> dict[str, Any]:
    node: dict[str, Any] = {
        "cls": type(w).__name__,
        "name": w.objectName(),
        "enabled": w.isEnabled(),
        "tooltip": w.toolTip(),
    }
    if hasattr(w, "text") and callable(w.text):
        node["text"] = w.text()
    children = [c for c in w.children() if isinstance(c, QWidget)]
    if children:
        node["children"] = [_widget_summary(c) for c in children]
    return node


def _capture_case(monkeypatch: pytest.MonkeyPatch, case: str) -> dict[str, Any]:
    events: list[Any] = []
    monkeypatch.setattr(mm, "notify", lambda _p, t, msg: events.append(["notify", t, msg]))
    win = CertusIndexSplineApp()
    dlg_local: Any = None
    try:
        lam = np.array([800.0, 1200.0, 1600.0, 2000.0], dtype=np.float64)
        sk = np.array([1.0 / 2000.0, 1.0 / 1200.0, 1.0 / 800.0], dtype=np.float64)
        if case == "open_R_fallback_busy_refusals":
            win.df = pd.DataFrame({"lambda": lam, "R": [0.1, 0.2, 0.3, 0.4]})
            result: dict[str, Any] = {
                "lam_nm": lam,
                "t_theo": None,
                "r_theo": np.array([0.11, 0.19, 0.31, 0.39]),
                "r_is_ratio": False,
                "sigma_knots": sk,
                "d_nm": 150.0,
                "rmse": 0.0025,
                "substrate_n_offset": 0.001,
            }
            win._worker_role = "optimizing"
        else:
            win.df = pd.DataFrame({"lambda": lam, "T": [0.8, 0.78, 0.75, 0.72]})
            result = {
                "lam_nm": lam,
                "t_theo": np.array([0.81, 0.77, 0.76, 0.71]),
                "t_is_ratio": True,
                "sigma_knots": sk,
                "d_nm": 210.0,
                "rmse": 0.00125,
                "substrate_n_offset": 0.002,
            }
            win._worker_role = "idle"

        monkeypatch.setattr(win, "_start_manual_sigma_insert_worker", lambda _s, ks, d: events.append(["insert", _fmt_val(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_start_manual_autoshift_worker", lambda _s, ks: events.append(["autoshift", _fmt_val(ks)]))
        monkeypatch.setattr(win, "_start_manual_sigma_repartition_worker", lambda _s, ks, d, mode: events.append(["repart", mode, _fmt_val(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_start_manual_auto_clean_worker", lambda _s, ks, d, tol, force_clean=False: events.append(["clean", _fmt_val(ks), _fmt_f(d), _fmt_f(tol), bool(force_clean)]))
        monkeypatch.setattr(win, "_start_manual_auto_add_one_worker", lambda _s, ks, d: events.append(["add_one", _fmt_val(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_apply_manual_substrate_offset_preview", lambda _s, d: (events.append(["offset_preview", _fmt_f(d)]), True)[1])
        monkeypatch.setattr(win, "_refresh_manual_dialog_preview", lambda _d, _r: events.append(["refresh_preview"]))
        monkeypatch.setattr(win, "_plot_result", lambda _r, plot_source="": events.append(["plot_result", plot_source]))
        monkeypatch.setattr(win, "_on_stop", lambda: events.append(["stop"]))
        seed = None if case == "no_seed_refusals" else dict(result)
        monkeypatch.setattr(win, "_manual_postprocess_seed_result", lambda: seed)

        win._open_manual_extra_knots_dialog(result)
        dlg = win._manual_knots_dialog
        dlg_local = dlg
        assert dlg is not None
        snap: dict[str, Any] = {
            "title": dlg.windowTitle(),
            "y_label": dlg.plot.getPlotItem().getAxis("left").labelText,
            "metrics": dlg.lbl_runtime_metrics.text(),
            "log_init": dlg.txt_runtime_log.toPlainText(),
            "tree": _widget_summary(dlg),
        }
        dlg.local_apply_requested.emit([800.0, 1200.0, 2000.0], 0.001)
        events.append(["log_after_local", dlg.txt_runtime_log.toPlainText()])
        dlg.auto_shift_requested.emit()
        dlg.auto_repartition_log_requested.emit()
        dlg.auto_repartition_sigma_requested.emit()
        dlg.auto_clean_requested.emit(float("nan"))
        dlg.force_clean_requested.emit()
        dlg.auto_add_one_requested.emit()
        dlg.delta_preview_requested.emit(0.003)
        dlg.recall_best_requested.emit()
        dlg.recall_best_for_k_requested.emit(3)
        dlg.stop_requested.emit()
        events.append(["log_final", dlg.txt_runtime_log.toPlainText()])
        dlg.finished.emit(0)
        snap["dialog_after_finish"] = win._manual_knots_dialog is None
        snap["events"] = events
        return snap
    finally:
        if dlg_local is not None:
            dlg_local._preview_popup.close()
            dlg_local._preview_popup.deleteLater()
            dlg_local.close()
            dlg_local.deleteLater()
        win.close()


CASES = ["no_seed_refusals", "open_R_fallback_busy_refusals", "open_T_ratio_idle_all_callbacks"]


@pytest.mark.parametrize("case", CASES)
def test_open_manual_extra_knots_dialog_matches_reference(qapp: Any, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, case)
    assert actual == expected[case]
