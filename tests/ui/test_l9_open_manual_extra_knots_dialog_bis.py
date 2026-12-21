"""Deepening characterization test for _open_manual_extra_knots_dialog (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import certus.ui.certus_index_spline_manualmesh_mixin as mm
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp
from certus.ui.certus_manual_sigma_knot_dialog import ManualSigmaKnotDialog

REF_PATH = Path(__file__).with_name("l9_open_manual_extra_knots_dialog_bis_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _fmt_arr(arr: Any) -> list[str]:
    return [_fmt_f(x) for x in np.asarray(arr, dtype=np.float64).ravel()]


def _spy_dialog(mp: pytest.MonkeyPatch, cls: type[ManualSigmaKnotDialog], name: str, calls: list[Any]) -> None:
    orig = getattr(cls, name)

    def _wrap(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append([name, [_fmt_f(a) if isinstance(a, float) else str(a)[:40] for a in args]])
        return orig(self, *args, **kwargs)

    mp.setattr(cls, name, _wrap)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    events: list[Any] = []
    monkeypatch.setattr(mm, "notify", lambda _p, t, msg: events.append(["notify", t, msg]))
    win = CertusIndexSplineApp()
    dlg_local: Any = None
    try:
        lam = np.array([800.0, 1200.0, 1600.0, 2000.0], dtype=np.float64)
        sk = np.array([1.0 / 2000.0, 1.0 / 1200.0, 1.0 / 800.0], dtype=np.float64)
        monkeypatch.setattr(win, "_start_manual_sigma_insert_worker", lambda _s, ks, d: events.append(["insert", len(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_start_manual_autoshift_worker", lambda _s, ks: events.append(["autoshift", len(ks)]))
        monkeypatch.setattr(win, "_start_manual_sigma_repartition_worker", lambda _s, ks, d, mode: events.append(["repart", mode, len(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_start_manual_auto_clean_worker", lambda _s, ks, d, tol, force_clean=False: events.append(["clean", len(ks), _fmt_f(d), _fmt_f(tol), bool(force_clean)]))
        monkeypatch.setattr(win, "_start_manual_auto_add_one_worker", lambda _s, ks, d: events.append(["add_one", len(ks), _fmt_f(d)]))
        monkeypatch.setattr(win, "_refresh_manual_dialog_preview", lambda _d, _r: events.append(["refresh_preview"]))
        monkeypatch.setattr(win, "_plot_result", lambda _r, plot_source="": events.append(["plot_result", plot_source]))
        monkeypatch.setattr(win, "_on_stop", lambda: events.append(["stop"]))

        for mname in ("set_runtime_metrics", "set_runtime_progress", "clear_runtime_log", "append_runtime_log", "adopt_sigma_knots", "adopt_delta_ns", "update_best_config"):
            _spy_dialog(monkeypatch, ManualSigmaKnotDialog, mname, events)

        if case == "measurement_curves_R_ratio_and_no_offset_recall":
            win.df = pd.DataFrame({"lambda": lam, "R": [0.1, 0.2, 0.3, 0.4]})
            result: dict[str, Any] = {"lam_nm": lam, "t_theo": None, "r_theo": np.array([0.11, 0.19, 0.31, 0.39]), "r_is_ratio": True, "sigma_knots": sk, "d_nm": 160.0, "rmse": 0.002}
            monkeypatch.setattr(win, "_apply_manual_substrate_offset_preview", lambda _s, _d: False)
        elif case == "no_df_and_empty_model":
            win.df = None
            result = {"lam_nm": [], "t_theo": None, "r_theo": None, "sigma_knots": sk, "d_nm": 140.0, "rmse": 0.003}
            monkeypatch.setattr(win, "_apply_manual_substrate_offset_preview", lambda _s, _d: True)
        else:
            win.df = pd.DataFrame({"lambda": lam, "T": [0.8, 0.78, 0.75, 0.72]})
            result = {"lam_nm": lam, "t_theo": np.array([0.81, 0.77, 0.76, 0.71]), "t_is_ratio": False, "sigma_knots": sk, "d_nm": 210.0, "rmse": 0.00125, "substrate_n_offset": 0.002}
            monkeypatch.setattr(win, "_apply_manual_substrate_offset_preview", lambda _s, _d: True)

        win._worker_role = "idle"
        monkeypatch.setattr(win, "_manual_postprocess_seed_result", lambda: dict(result))
        win._open_manual_extra_knots_dialog(result)
        dlg = win._manual_knots_dialog
        dlg_local = dlg
        assert dlg is not None
        snap: dict[str, Any] = {
            "y_label": dlg.plot.getPlotItem().getAxis("left").labelText,
            "lam_meas": _fmt_arr(dlg._lam_measurement_preview_nm),
            "y_meas": _fmt_arr(dlg._y_measurement_preview),
            "lam_model": _fmt_arr(dlg._lam_model_preview_nm),
            "y_model": _fmt_arr(dlg._y_model_preview),
        }
        if case == "auto_clean_tolerance_branches_and_edge_guards":
            dlg.auto_clean_requested.emit(0.00025)
            has_sp = hasattr(win, "sp_auto_clean_tol")
            orig_sp = getattr(win, "sp_auto_clean_tol", None)
            if has_sp and orig_sp is not None:
                orig_val = orig_sp.value()
                orig_sp.setValue(0.00012)
                dlg.auto_clean_requested.emit(float("nan"))
                orig_sp.setValue(orig_val)
                delattr(win, "sp_auto_clean_tol")
                dlg.auto_clean_requested.emit(float("nan"))
                win.sp_auto_clean_tol = orig_sp
            else:
                dlg.auto_clean_requested.emit(float("nan"))
            dlg.local_apply_requested.emit([], 0.0)
            dlg.recall_best_for_k_requested.emit(99)
            dlg.btn_remove_last.click()
            dlg.btn_remove_last.click()
            dlg.auto_repartition_log_requested.emit()
            sentinel = object()
            win._manual_knots_dialog = sentinel
            dlg.finished.emit(0)
            snap["sentinel_preserved"] = win._manual_knots_dialog is sentinel
            win._manual_knots_dialog = None
        else:
            dlg.delta_preview_requested.emit(0.01)
            dlg.auto_clean_requested.emit(0.0001)
            dlg.recall_best_requested.emit()
            dlg.recall_best_for_k_requested.emit(3)
            snap["last_result_d"] = _fmt_f(float(win._last_result.get("d_nm", float("nan"))))
            snap["last_worker_result_d"] = _fmt_f(float(win._last_worker_result.get("d_nm", float("nan"))))
        snap["events"] = events
        return snap
    finally:
        if dlg_local is not None:
            dlg_local._preview_popup.close()
            dlg_local._preview_popup.deleteLater()
            dlg_local.close()
            dlg_local.deleteLater()
        win.close()


CASES = [
    "auto_clean_tolerance_branches_and_edge_guards",
    "measurement_curves_R_ratio_and_no_offset_recall",
    "no_df_and_empty_model",
]


@pytest.mark.parametrize("case", CASES)
def test_open_manual_extra_knots_dialog_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
