"""Deepening characterization test for load_reverse_engineering_from_path (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import openpyxl
import pytest
from PyQt6.QtWidgets import QMessageBox

import certus.ui.certus_re_excel_mixin as re_mixin
from CERTUS_RE import CertusREApp

REF_PATH = Path(__file__).with_name("l9_load_re_from_path_bis_reference.json")
REPO_ROOT = Path(__file__).resolve().parents[2]
AR_H800 = REPO_ROOT / "example/example_RE/AR_filter_6layers_H800.xlsx"
AR_MWIR = REPO_ROOT / "example/example_RE/AR_filter_6layers_MWIR.xlsx"


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _norm(text: str, extra: Path | None = None) -> str:
    out = text.replace(str(REPO_ROOT), "<REPO>").replace(REPO_ROOT.as_posix(), "<REPO>")
    if extra is not None:
        out = out.replace(str(extra), "<TMP>").replace(extra.as_posix(), "<TMP>")
    return re.sub(r"\d+\.\d+s\b", "<TIME>", out)


def _wrap_spy(mp: pytest.MonkeyPatch, obj: Any, name: str, calls: list[str]) -> None:
    orig = getattr(obj, name)

    def _spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(name)
        return orig(*args, **kwargs)

    mp.setattr(obj, name, _spy)


def _all_targets(win: CertusREApp) -> list[list[Any]]:
    return [
        [t.target_type, t.pol, _fmt_f(t.angle), _fmt_f(t.lmin), _fmt_f(t.lmax), _fmt_f(t.tmin), _fmt_f(t.tmax), bool(t.include_backside)]
        for t in getattr(win, "_re_targets", [])
    ]


def _make_workbook_copy(tmp_path: Path, case: str) -> Path:
    dst = tmp_path / f"{case}.xlsx"
    wb = openpyxl.load_workbook(AR_H800)
    if case == "automap_unknown_sheet_names":
        for ws, new_name in zip(wb.worksheets, ["SheetA", "SheetB", "SheetC"], strict=True):
            ws.title = new_name
    elif case == "automap_swapped_sheet_names_retry":
        wb["design"].title = "__tmp_d__"
        wb["index"].title = "design"
        wb["__tmp_d__"].title = "index"
    elif case == "header_warnings_nan_and_no_backside_interactive":
        ws_m = wb["measurement"]
        ws_m.cell(1, 2).value = "R"
        ws_m.cell(3, 2).value = None
    wb.save(dst)
    wb.close()
    return dst


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(re_mixin, "show_toast", lambda *_a, **_kw: None)
    events: list[Any] = []
    calls: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m: (events.append(["warn", t, _norm(m, tmp_path)]), 0)[1])
    if case == "header_warnings_nan_and_no_backside_interactive":
        monkeypatch.delenv("CERTUS_RE_HEADLESS", raising=False)
    else:
        monkeypatch.setenv("CERTUS_RE_HEADLESS", "1")
    if case == "openpyxl_unavailable":
        monkeypatch.setattr(re_mixin, "OPENPYXL_AVAILABLE", False)

    win = CertusREApp()
    try:
        for fn in (
            "_update_status_bar_stats",
            "_re_clear_re_nk_preview",
            "_update_layer_count",
            "_update_target_table_headers",
            "_apply_re_excel_readout_from_file",
            "_show_initial_re_rmse",
            "_rebuild_target_scatter",
            "mark_config_saved",
            "set_validation_status",
            "add_validation_warning",
        ):
            if hasattr(win, fn):
                _wrap_spy(monkeypatch, win, fn, calls)

        if case == "reload_same_window_resets_all_state_and_full_curves":
            assert win.load_reverse_engineering_from_path(str(AR_H800))
            calls.clear()
            win._re_last_substrate_source_path = "stale.xlsx"
            win._re_last_substrate_sheet = "stale"
            win._re_p4_display_beam_active = True
            win._re_p4_display_ap_knots_deg = [1.0]
            win._re_p4_display_ap_knots_nm = [500.0]
            win._re_opt_a_pct = 1.5
            win._re_opt_b_pct = 2.5
            win._re_opt_f_pct = 3.5
            win._re_spline_dH = [0.1]
            win._re_spline_dL = [0.2]
            win._re_spline_lam2_nm = 1500.0
            win._re_sub_cauchy_a0 = 1.0
            win._re_sub_cauchy_a1 = 2.0
            win._re_sub_cauchy_a2 = 3.0
            win.accumulated_evals = 99
            win._re_nfev_cumulative = 88
            win._workflow_best_rmse = 0.1
            win._best_eval_result = {"x": 1}
            win._best_eval_rmse = 0.2
            win._re_loaded_exact_ep = np.array([1.0])
            ok = win.load_reverse_engineering_from_path(str(AR_MWIR))
        elif case == "use_exact_ep_with_noop_thickness_display":
            monkeypatch.setattr(win, "_update_thickness_display", lambda: calls.append("noop_thick"))
            win._use_exact_ep = False
            ok = win.load_reverse_engineering_from_path(str(AR_H800))
        elif case == "openpyxl_unavailable":
            ok = win.load_reverse_engineering_from_path(str(AR_H800))
        elif case == "failed_load_clears_stale_substrate_source":
            win._re_last_substrate_source_path = "stale.xlsx"
            win._re_last_substrate_sheet = "stale"
            ok = win.load_reverse_engineering_from_path(str(REPO_ROOT / "example/IR/H400-RTNBrel-sapphire.xlsx"))
        else:
            if case == "header_warnings_nan_and_no_backside_interactive":
                monkeypatch.setattr(win, "_re_show_load_summary_dialog", lambda txt: events.append(["summary", _norm(txt, tmp_path)]))
                monkeypatch.setattr(win, "_schedule_eval", lambda flag=False: events.append(["schedule_eval", bool(flag)]))
                monkeypatch.setattr(re_mixin.QTimer, "singleShot", lambda ms, _fn: events.append(["timer", int(ms)]))
            wb_path = _make_workbook_copy(tmp_path, case)
            ok = win.load_reverse_engineering_from_path(str(wb_path))

        snap: dict[str, Any] = {
            "ok": bool(ok),
            "re_loaded": bool(getattr(win, "_re_loaded", False)),
            "use_exact_ep": bool(getattr(win, "_use_exact_ep", False)),
            "loading_workbook": bool(getattr(win, "_re_loading_workbook", False)),
            "last_sub_src": getattr(win, "_re_last_substrate_source_path", None),
            "last_sub_sheet": getattr(win, "_re_last_substrate_sheet", None),
            "p4_active": bool(getattr(win, "_re_p4_display_beam_active", False)),
            "p4_deg": getattr(win, "_re_p4_display_ap_knots_deg", None),
            "p4_nm": getattr(win, "_re_p4_display_ap_knots_nm", None),
            "opt_pct": [getattr(win, "_re_opt_a_pct", None), getattr(win, "_re_opt_b_pct", None), getattr(win, "_re_opt_f_pct", None)],
            "spline": [getattr(win, "_re_spline_dH", None), getattr(win, "_re_spline_dL", None), getattr(win, "_re_spline_lam2_nm", None)],
            "cauchy": [getattr(win, "_re_sub_cauchy_a0", None), getattr(win, "_re_sub_cauchy_a1", None), getattr(win, "_re_sub_cauchy_a2", None)],
            "counters": [getattr(win, "accumulated_evals", None), getattr(win, "_re_nfev_cumulative", None), _fmt_f(float(getattr(win, "_workflow_best_rmse", float("nan")))), getattr(win, "_best_eval_result", None), _fmt_f(float(getattr(win, "_best_eval_rmse", float("nan"))))],
            "signals_blocked": [
                win.signalsBlocked(),
                win.front_table.signalsBlocked(),
                win.target_table.signalsBlocked(),
                win.re_fit_lambda_min_spin.signalsBlocked() if hasattr(win, "re_fit_lambda_min_spin") else None,
                win.re_fit_lambda_max_spin.signalsBlocked() if hasattr(win, "re_fit_lambda_max_spin") else None,
            ],
            "back_checked": bool(win.back_check.isChecked()),
            "front_count": win.front_table.rowCount(),
            "target_rows": win.target_table.rowCount(),
            "n_targets": len(getattr(win, "_re_targets", [])),
            "targets": _all_targets(win),
            "calls": calls,
            "events": events,
        }
        return snap
    finally:
        win.close()


CASES = [
    "automap_swapped_sheet_names_retry",
    "automap_unknown_sheet_names",
    "failed_load_clears_stale_substrate_source",
    "header_warnings_nan_and_no_backside_interactive",
    "openpyxl_unavailable",
    "reload_same_window_resets_all_state_and_full_curves",
    "use_exact_ep_with_noop_thickness_display",
]


@pytest.mark.parametrize("case", CASES)
def test_load_re_from_path_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
