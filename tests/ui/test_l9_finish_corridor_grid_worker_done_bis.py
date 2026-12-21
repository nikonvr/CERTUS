"""Deepening characterization test for _finish_corridor_rmse_d_grid_worker_done (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from certus.ui.certus_index_spline_ui import CertusIndexSplineApp

REF_PATH = Path(__file__).with_name("l9_finish_corridor_grid_worker_done_bis_reference.json")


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
        "profile_d_values_nm": np.array([90.0, 95.0, 100.0]),
        "profile_d_rmse_values": np.array([0.05, 0.03, 0.02]),
        "profile_d_full_results": [{"d_nm": float(d), "rmse": 0.03} for d in [90.0, 95.0, 100.0]],
        "profile_d_manual_grid_total_points": 3,
        "profile_d_manual_grid_base_done_points": 3,
        "profile_d_manual_grid_extra_done_points": 0,
        "profile_d_manual_grid_breakpoint_count": 0,
        "profile_d_manual_grid_extra_points": 0,
        "profile_d_manual_grid_global_opt_runs": 1,
        "profile_d_manual_grid_global_opt_improved": 0,
        "profile_d_manual_grid_best_global_rmse": float("nan"),
        "profile_d_manual_grid_elapsed_ms": 50.0,
        "profile_d_manual_grid_coverage_complete": True,
        "profile_d_manual_grid_curve_beats_nominal": False,
        "profile_d_manual_grid_curve_vs_nominal_delta_rmse": float("nan"),
    }


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    events: list[Any] = []
    rec = _LogRec()
    win = CertusIndexSplineApp()
    try:
        win.logger = rec
        win._worker_role = "corridor_grid"
        win._corridor_rmse_requested_grid = np.array([])
        win._corridor_rmse_manual_active = True
        win._corridor_rmse_manual_lo = 80.0
        win._corridor_rmse_manual_hi = 120.0
        win._corridor_rmse_grid_live_t0 = 10.0
        win._corridor_rmse_live_last_plot_ts = 20.0
        win._last_result = {"d_nm": 99.0, "rmse": 0.025}
        win._last_worker_result = {"stale": True}
        res = _base_result()
        res["ignored_key"] = 123
        auto_refine_ok = True

        def _fake_merge(seed: dict[str, Any], adoption_log_tag: str = "") -> None:
            events.append(["merge", _ser(seed), adoption_log_tag])
            if case == "promote_curve_only_and_last_result_none_after_merge":
                win._last_result = None

        def _fake_plot(u: dict[str, Any]) -> None:
            events.append(["plot", sorted(str(k) for k in u)])
            if case == "auto_refine_returns_false_and_nan_elapsed_and_plot_error":
                raise ValueError("plot err")

        if case == "promote_global_only_and_state_resets":
            res["profile_d_manual_grid_global_opt_improved"] = 1
            res["profile_d_manual_grid_best_global_rmse"] = 0.011
            res["profile_d_manual_grid_best_global_result"] = {"d_nm": 98.0, "rmse": 0.011, "x": np.array([1.0])}
        elif case == "promote_curve_only_and_last_result_none_after_merge":
            res["profile_d_manual_grid_curve_beats_nominal"] = True
            res["profile_d_manual_grid_curve_minimum_result"] = {"d_nm": 100.0, "rmse": 0.012}
        elif case == "auto_refine_returns_false_and_nan_elapsed_and_plot_error":
            res["profile_d_manual_grid_elapsed_ms"] = float("nan")
            res["profile_d_manual_grid_curve_beats_nominal"] = True
            res["profile_d_manual_grid_curve_minimum_result"] = {"d_nm": 100.0, "rmse": 0.012}
            auto_refine_ok = False
        else:
            res["profile_d_manual_grid_global_opt_improved"] = 2
            res["profile_d_manual_grid_best_global_result"] = None

        monkeypatch.setattr(win, "_set_corridor_grid_busy", lambda b: events.append(["busy", bool(b)]))
        monkeypatch.setattr(win, "_plot_corridor_rmse_tab", _fake_plot)
        monkeypatch.setattr(win, "_set_corridor_grid_progress_ui", lambda **kw: events.append(["progress", _ser(kw)]))
        monkeypatch.setattr(win, "_set_corridor_grid_completed_badge", lambda: events.append(["badge"]))
        monkeypatch.setattr(win, "_merge_rmse_grid_promotion_into_nominal", _fake_merge)
        monkeypatch.setattr(
            win,
            "_schedule_corridor_auto_refine",
            lambda seed, rerun_corridor=False, origin="": (events.append(["auto_refine", _ser(seed), bool(rerun_corridor), origin]), auto_refine_ok)[1],
        )

        win._finish_corridor_rmse_d_grid_worker_done(res)
        return {
            "manual_active": win._corridor_rmse_manual_active,
            "manual_lo": _fmt_f(win._corridor_rmse_manual_lo),
            "manual_hi": _fmt_f(win._corridor_rmse_manual_hi),
            "live_t0": _fmt_f(win._corridor_rmse_grid_live_t0),
            "live_plot_ts": _fmt_f(win._corridor_rmse_live_last_plot_ts),
            "status": win.lbl_status.text(),
            "last_result": _ser(win._last_result),
            "last_worker_result": _ser(win._last_worker_result),
            "events": events,
            "logs": rec.lines,
        }
    finally:
        win.close()


CASES = [
    "auto_refine_returns_false_and_nan_elapsed_and_plot_error",
    "invalid_global_opt_result_warning",
    "promote_curve_only_and_last_result_none_after_merge",
    "promote_global_only_and_state_resets",
]


@pytest.mark.parametrize("case", CASES)
def test_finish_corridor_rmse_d_grid_worker_done_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
