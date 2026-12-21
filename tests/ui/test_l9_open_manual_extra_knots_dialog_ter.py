"""Deepening characterization test for _open_manual_extra_knots_dialog (L9 Phase B ter)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from certus.ui.certus_index_spline_ui import CertusIndexSplineApp
from certus.ui.certus_manual_sigma_knot_dialog import ManualSigmaKnotDialog

REF_PATH = Path(__file__).with_name("l9_open_manual_extra_knots_dialog_ter_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("certus.ui.certus_index_spline_manualmesh_mixin.notify", lambda *_a: None)

    metrics_calls: list[list[str]] = []
    orig_set_metrics = ManualSigmaKnotDialog.set_runtime_metrics

    def _spy_metrics(self: ManualSigmaKnotDialog, d_nm: float, rmse: float) -> None:
        metrics_calls.append([_fmt_f(d_nm), _fmt_f(rmse)])
        orig_set_metrics(self, d_nm, rmse)

    monkeypatch.setattr(ManualSigmaKnotDialog, "set_runtime_metrics", _spy_metrics)

    win = CertusIndexSplineApp()
    dlg: ManualSigmaKnotDialog | None = None
    try:
        lam = np.linspace(450.0, 900.0, 10, dtype=np.float64)
        t_theo = np.linspace(0.75, 0.90, 10, dtype=np.float64)
        win.df = pd.DataFrame({"lambda": lam, "T": t_theo * 100.0})
        sk = np.linspace(1.0 / 900.0, 1.0 / 450.0, 4, dtype=np.float64)
        seed = {
            "lam_nm": lam,
            "t_theo": t_theo,
            "sigma_knots": sk,
            "d_nm": 240.5,
            "rmse": 0.0125,
            "t_is_ratio": False,
        }
        win._last_result = dict(seed)
        win._worker_role = "idle"
        auto_add_calls: list[Any] = []
        plot_calls: list[Any] = []
        monkeypatch.setattr(
            win,
            "_start_manual_auto_add_one_worker",
            lambda _s, lams, dns: auto_add_calls.append([len(lams), _fmt_f(dns)]),
        )
        monkeypatch.setattr(win, "_plot_result", lambda _r, plot_source="": plot_calls.append(str(plot_source)))
        monkeypatch.setattr(win, "_refresh_manual_dialog_preview", lambda *_a: None)

        win._open_manual_extra_knots_dialog(seed)
        dlg = win._manual_knots_dialog
        assert dlg is not None
        open_metrics_count = len(metrics_calls)

        if case == "auto_add_one_sets_runtime_metrics":
            dlg.auto_add_one_requested.emit()
            return {
                "open_metrics_count": open_metrics_count,
                "after_metrics_calls": metrics_calls[open_metrics_count:],
                "auto_add_calls": auto_add_calls,
            }

        best_res = {
            "lam_nm": lam,
            "t_theo": t_theo * 0.99,
            "sigma_knots": sk,
            "d_nm": 312.25,
            "rmse": 0.0042,
            "substrate_n_offset": 0.001,
        }
        dlg.update_best_config(best_res, sk)
        win._last_result = {"sentinel": True, "d_nm": 999.0, "rmse": 9.9}
        dlg.recall_best_requested.emit()
        last = win._last_result
        return {
            "after_metrics_calls": metrics_calls[open_metrics_count:],
            "last_result_keys": sorted(last.keys()),
            "last_result_d_nm": _fmt_f(float(last["d_nm"])),
            "last_result_rmse": _fmt_f(float(last["rmse"])),
            "last_result_has_sentinel": "sentinel" in last,
            "plot_calls": plot_calls,
        }
    finally:
        if dlg is not None:
            dlg.close()
        win.close()


CASES = ["auto_add_one_sets_runtime_metrics", "recall_best_updates_last_result"]


@pytest.mark.parametrize("case", CASES)
def test_open_manual_extra_knots_dialog_ter_matches_reference(
    qapp: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: str,
) -> None:
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path / case, case)
    assert actual == expected[case]
