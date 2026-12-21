"""Characterization test for _finish_corridor_rmse_d_grid_worker_done (L9 Phase A)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import certus.ui.certus_index_spline_corridor_worker as cw
from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_finish_corridor_grid_worker_done_reference.json")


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
    if isinstance(v, np.ndarray):
        return [_fmt_f(x) for x in v.ravel()]
    if isinstance(v, tuple):
        return ["__tuple__", *[_ser(x) for x in v]]
    if isinstance(v, list):
        return [_ser(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _ser(val) for k, val in sorted(v.items())}
    return repr(v)


class _LogRec:
    def __init__(self) -> None:
        self.lines: list[list[str]] = []

    def info(self, fmt: str, *args: Any) -> None:
        self.lines.append(["INFO", fmt % args if args else fmt])

    def warning(self, fmt: str, *args: Any) -> None:
        self.lines.append(["WARNING", fmt % args if args else fmt])

    def error(self, fmt: str, *args: Any) -> None:
        self.lines.append(["ERROR", fmt % args if args else fmt])

    def debug(self, fmt: str, *args: Any, **_kw: Any) -> None:
        self.lines.append(["DEBUG", fmt % args if args else fmt])


def _base_result() -> dict[str, Any]:
    return {
        "profile_d_values_nm": np.array([90.0, 95.0, 100.0, 105.0, 110.0]),
        "profile_d_rmse_values": np.array([0.05, 0.03, 0.02, 0.035, 0.06]),
        "profile_d_full_results": [{"d_nm": float(d), "rmse": 0.03} for d in [90.0, 95.0, 100.0, 105.0, 110.0]],
        "profile_d_manual_grid_total_points": 5,
        "profile_d_manual_grid_base_done_points": 5,
        "profile_d_manual_grid_extra_done_points": 0,
        "profile_d_manual_grid_breakpoint_count": 1,
        "profile_d_manual_grid_extra_points": 0,
        "profile_d_manual_grid_global_opt_runs": 2,
        "profile_d_manual_grid_global_opt_improved": 0,
        "profile_d_manual_grid_best_global_rmse": float("nan"),
        "profile_d_manual_grid_elapsed_ms": 123.4,
        "profile_d_manual_grid_coverage_complete": True,
        "profile_d_manual_grid_curve_beats_nominal": False,
        "profile_d_manual_grid_curve_vs_nominal_delta_rmse": -0.005,
    }


def _make_input(case: str) -> tuple[np.ndarray, object]:
    if case == "non_dict_canceled":
        return np.array([]), None
    if case == "gap_healing":
        res = _base_result()
        res["profile_d_values_nm"] = np.array([90.0, 95.0, 105.0, 110.0])
        res["profile_d_rmse_values"] = np.array([0.04, 0.02, 0.025, 0.05])
        res["profile_d_full_results"] = [{"d_nm": float(d), "rmse": 0.02} for d in [90.0, 95.0, 105.0, 110.0]]
        return np.array([90.0, 95.0, 100.0, 105.0, 110.0]), res
    if case == "merge_no_promotion":
        return np.array([]), _base_result()
    if case == "promote_curve_over_global":
        res = _base_result()
        res["profile_d_manual_grid_global_opt_improved"] = 1
        res["profile_d_manual_grid_best_global_rmse"] = 0.015
        res["profile_d_manual_grid_best_global_result"] = {"d_nm": 102.0, "rmse": 0.015, "x": np.array([1.0, 2.0])}
        res["profile_d_manual_grid_curve_beats_nominal"] = True
        res["profile_d_manual_grid_curve_minimum_result"] = {"d_nm": 100.0, "rmse": 0.010, "x": np.array([3.0, 4.0])}
        return np.array([]), res
    if case == "promote_global_over_curve":
        res = _base_result()
        res["profile_d_manual_grid_global_opt_improved"] = 1
        res["profile_d_manual_grid_best_global_rmse"] = 0.008
        res["profile_d_manual_grid_best_global_result"] = {"d_nm": 103.0, "rmse": 0.008, "x_seg_spline_sigma": np.array([5.0, 6.0])}
        res["profile_d_manual_grid_curve_beats_nominal"] = True
        res["profile_d_manual_grid_curve_minimum_result"] = {"d_nm": 100.0, "rmse": 0.012, "x": np.array([3.0, 4.0])}
        return np.array([]), res
    res = _base_result()
    res["profile_d_manual_grid_coverage_complete"] = False
    res["profile_d_manual_grid_curve_beats_nominal"] = True
    res["profile_d_manual_grid_curve_minimum_result"] = {"d_nm": 100.0, "rmse": 0.010}
    return np.array([]), res


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    events: list[Any] = []
    rec = _LogRec()
    win = CertusIndexSplineApp()
    try:
        win.logger = rec
        win._worker_role = "corridor_grid"
        win.btn_run.setEnabled(False)
        win.btn_stop.setEnabled(True)
        win._last_result = {"d_nm": 99.0, "rmse": 0.025}
        req_grid, result = _make_input(case)
        win._corridor_rmse_requested_grid = req_grid

        monkeypatch.setattr(cw.QTimer, "singleShot", lambda _ms, fn: (events.append(["timer_ms", _ms]), fn()))
        monkeypatch.setattr(win, "_launch_corridor_rmse_gap_heal", lambda t: events.append(["heal", _ser(t)]))
        monkeypatch.setattr(win, "_set_corridor_grid_busy", lambda b: events.append(["busy", bool(b)]))
        monkeypatch.setattr(win, "_plot_corridor_rmse_tab", lambda u: events.append(["plot", sorted(str(k) for k in u)]))
        monkeypatch.setattr(win, "_set_corridor_grid_progress_ui", lambda **kw: events.append(["progress", _ser(kw)]))
        monkeypatch.setattr(win, "_set_corridor_grid_completed_badge", lambda: events.append(["badge"]))
        monkeypatch.setattr(win, "_merge_rmse_grid_promotion_into_nominal", lambda seed, adoption_log_tag="": events.append(["merge", _ser(seed), adoption_log_tag]))
        monkeypatch.setattr(win, "_schedule_corridor_auto_refine", lambda seed, rerun_corridor=False, origin="": (events.append(["auto_refine", _ser(seed), bool(rerun_corridor), origin]), True)[1])

        win._finish_corridor_rmse_d_grid_worker_done(result)
        return {
            "worker_role": win._worker_role,
            "btn_run_enabled": win.btn_run.isEnabled(),
            "btn_stop_enabled": win.btn_stop.isEnabled(),
            "status": win.lbl_status.text(),
            "manual_active": bool(getattr(win, "_corridor_rmse_manual_active", False)),
            "last_result": _ser(win._last_result),
            "events": events,
            "logs": rec.lines,
        }
    finally:
        win.close()


CASES = [
    "gap_healing",
    "merge_no_promotion",
    "non_dict_canceled",
    "promote_curve_over_global",
    "promote_global_over_curve",
    "reject_incomplete_coverage",
]


@pytest.mark.parametrize("case", CASES)
def test_finish_corridor_rmse_d_grid_worker_done_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
