"""Characterization test for _MeshOptimizationMixin._build_opt_config (L9 Phase A)."""

from __future__ import annotations

import dataclasses
import json
import math
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from PyQt6.QtWidgets import QMessageBox

from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_build_opt_config_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _ser(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return _fmt_f(v)
    if isinstance(v, Enum):
        return v.name
    if isinstance(v, np.ndarray):
        return [_fmt_f(x) for x in v.ravel()]
    if isinstance(v, tuple):
        return ["__tuple__", *[_ser(x) for x in v]]
    if isinstance(v, list):
        return [_ser(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _ser(val) for k, val in sorted(v.items())}
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return {
            "__dataclass__": type(v).__name__,
            **{f.name: _ser(getattr(v, f.name)) for f in dataclasses.fields(v)},
        }
    if hasattr(v, "__dict__"):
        return {
            "__type__": type(v).__name__,
            **{str(k): _ser(val) for k, val in sorted(vars(v).items())},
        }
    return repr(v)


def _set_combo_data(combo: Any, data_value: str) -> None:
    idx = combo.findData(data_value)
    assert idx >= 0
    combo.setCurrentIndex(idx)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    warnings: list[list[str]] = []
    criticals: list[list[str]] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, msg: (warnings.append([t, msg]), 0)[1])
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, t, msg: (criticals.append([t, msg]), 0)[1])
    win = CertusIndexSplineApp()
    try:
        if case == "no_df":
            win.df = None
        elif case == "T_only_fast_defaults":
            lam = np.linspace(400.0, 1700.0, 27, dtype=np.float64)
            win.df = pd.DataFrame({"lambda": lam, "T": np.linspace(0.75, 0.90, 27)})
            win.chk_t.setChecked(True)
            win.chk_r.setChecked(False)
            win.chk_trel.setChecked(False)
            _set_combo_data(win.cb_profilee, "fast")
        elif case == "TR_ratio_max_ir_corridor_active":
            lam = np.linspace(400.0, 5000.0, 30, dtype=np.float64)
            win.df = pd.DataFrame({"lambda": lam, "T": np.linspace(0.7, 0.9, 30), "R": np.linspace(0.05, 0.25, 30)})
            win.chk_t.setChecked(True)
            win.chk_r.setChecked(True)
            win.chk_trel.setChecked(True)
            win.w_t.setValue(1.5)
            win.w_r.setValue(0.7)
            _set_combo_data(win.cb_profilee, "max")
            for name, val in [
                ("sp_corr_seed", 42),
                ("sp_corr_sigma", 0.002),
                ("sp_corr_prof_maxfun", 500),
            ]:
                if hasattr(win, name):
                    getattr(win, name).setValue(val)
            for name in [
                "chk_corr_sigma_hetero",
                "chk_corr_reg_sens",
                "chk_corr_boot",
                "chk_corr_boot_refit",
                "chk_auto_clean_neighbor_pull_local_refine",
            ]:
                if hasattr(win, name):
                    getattr(win, name).setChecked(True)
        elif case == "R_only_boot_seed_fallback_rmse_window":
            lam = np.linspace(400.0, 1700.0, 27, dtype=np.float64)
            win.df = pd.DataFrame({"lambda": lam, "T": np.linspace(0.75, 0.90, 27), "R": np.linspace(0.05, 0.2, 27)})
            win.chk_t.setChecked(False)
            win.chk_r.setChecked(True)
            if hasattr(win, "sp_corr_seed"):
                win.sp_corr_seed.setValue(0)
            if hasattr(win, "sp_corr_boot_seed"):
                win.sp_corr_boot_seed.setValue(77)
            win._rmse_fit_lambda_enabled = True
            win._rmse_fit_lambda_lo = 600.0
            win._rmse_fit_lambda_hi = 1400.0
        elif case == "neither_T_nor_R":
            lam = np.linspace(400.0, 1700.0, 27, dtype=np.float64)
            win.df = pd.DataFrame({"lambda": lam, "T": np.linspace(0.75, 0.90, 27)})
            win.chk_t.setChecked(False)
            win.chk_r.setChecked(False)
        else:
            lam = np.linspace(400.0, 1700.0, 27, dtype=np.float64)
            win.df = pd.DataFrame({"lambda": lam, "T": np.linspace(0.75, 0.90, 27)})
            win.chk_t.setChecked(True)
            win.chk_r.setChecked(False)
            win._rmse_fit_lambda_enabled = True
            win._rmse_fit_lambda_lo = 999.0
            win._rmse_fit_lambda_hi = 1001.0

        cfg = win._build_opt_config(notify=True)
        cfg_dict = None
        if cfg is not None:
            cfg_dict = {f.name: _ser(getattr(cfg, f.name)) for f in dataclasses.fields(cfg)}
        return {"cfg": cfg_dict, "warnings": warnings, "criticals": criticals}
    finally:
        win.close()


CASES = [
    "R_only_boot_seed_fallback_rmse_window",
    "TR_ratio_max_ir_corridor_active",
    "T_only_fast_defaults",
    "neither_T_nor_R",
    "no_df",
    "rmse_window_too_narrow",
]


@pytest.mark.parametrize("case", CASES)
def test_build_opt_config_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
