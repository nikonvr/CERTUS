"""Deepening characterization test for _MeshOptimizationMixin._build_opt_config (L9 Phase A bis)."""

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

import certus.ui.certus_index_spline_mixins_ui as ui_mixins
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_build_opt_config_bis_reference.json")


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
        return {"__dataclass__": type(v).__name__, **{f.name: _ser(getattr(v, f.name)) for f in dataclasses.fields(v)}}
    if hasattr(v, "__dict__"):
        return {"__type__": type(v).__name__, **{str(k): _ser(val) for k, val in sorted(vars(v).items())}}
    return repr(v)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    warnings: list[list[str]] = []
    criticals: list[list[str]] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, msg: (warnings.append([t, msg]), 0)[1])
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, t, msg: (criticals.append([t, msg]), 0)[1])
    win = CertusIndexSplineApp()
    try:
        lam = np.linspace(400.0, 1700.0, 27, dtype=np.float64)
        df_t = pd.DataFrame({"lambda": lam, "T": np.linspace(0.75, 0.90, 27)})
        if case == "substrate_error_notify_true" or case == "substrate_error_notify_false":
            win.df = df_t

            def _raise_sub(_sid: Any, _lam: Any) -> Any:
                raise ValueError("invalid substrate range")

            monkeypatch.setattr(ui_mixins, "_get_substrate_n_array_spline", _raise_sub)
            cfg = win._build_opt_config(notify=case == "substrate_error_notify_true")
            return {"cfg": _ser(cfg), "warnings": warnings, "criticals": criticals}
        if case == "silent_error_paths_notify_false":
            results = []
            win.df = None
            results.append(win._build_opt_config(notify=False) is None)
            win.df = df_t
            win.chk_t.setChecked(False)
            win.chk_r.setChecked(False)
            results.append(win._build_opt_config(notify=False) is None)
            win.chk_t.setChecked(True)
            win._rmse_fit_lambda_enabled = True
            win._rmse_fit_lambda_lo = 999.0
            win._rmse_fit_lambda_hi = 1001.0
            results.append(win._build_opt_config(notify=False) is None)
            return {"all_none": results, "warnings": warnings, "criticals": criticals}

        win.df = df_t
        win.chk_t.setChecked(True)
        win.chk_r.setChecked(False)
        win._auto_clean_ui_tolerance = 0.0004
        for name, val in [
            ("sp_corr_sigma", 0.0),
            ("sp_corr_prof_maxfun", 0),
            ("sp_auto_clean_pull_r1", 0.05),
            ("sp_auto_clean_pull_r2", 0.15),
            ("sp_auto_clean_pull_r3", 0.25),
        ]:
            if hasattr(win, name):
                getattr(win, name).setValue(val)
        if hasattr(win, "chk_corr_scientific_nominal"):
            win.chk_corr_scientific_nominal.setChecked(False)
        cfg = win._build_opt_config(notify=True)
        cfg_dict = {f.name: _ser(getattr(cfg, f.name)) for f in dataclasses.fields(cfg)} if cfg is not None else None
        return {"cfg": cfg_dict, "warnings": warnings, "criticals": criticals}
    finally:
        win.close()


CASES = [
    "optional_zero_and_false_flags",
    "silent_error_paths_notify_false",
    "substrate_error_notify_false",
    "substrate_error_notify_true",
]


@pytest.mark.parametrize("case", CASES)
def test_build_opt_config_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
