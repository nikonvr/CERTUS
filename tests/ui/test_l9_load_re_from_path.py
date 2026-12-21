"""Characterization test for load_reverse_engineering_from_path (L9 Phase A)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QCheckBox, QMessageBox

import certus.ui.certus_re_excel_mixin as re_mixin
from CERTUS_RE import CertusREApp

REF_PATH = Path(__file__).with_name("l9_load_re_from_path_reference.json")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _norm_text(text: str) -> str:
    out = text.replace(str(REPO_ROOT), "<REPO>").replace(REPO_ROOT.as_posix(), "<REPO>")
    return re.sub(r"\d+\.\d+s\b", "<TIME>", out)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(re_mixin, "show_toast", lambda *_a, **_kw: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m: (events.append(["warn", t, _norm_text(m)]), 0)[1])
    events: list[Any] = []

    if case == "reverse_sample_interactive":
        monkeypatch.delenv("CERTUS_RE_HEADLESS", raising=False)
        rel_path = "example/example_RE/reverse_sample.xlsx"
    else:
        monkeypatch.setenv("CERTUS_RE_HEADLESS", "1")
        paths = {
            "ar_6layers_h800": "example/example_RE/AR_filter_6layers_H800.xlsx",
            "ar_6layers_mwir": "example/example_RE/AR_filter_6layers_MWIR.xlsx",
            "bscnes_17layers_h800": "example/example_RE/BSCNES_filter_17layers_H800.xlsx",
            "ir_single_sheet_rejected": "example/IR/H400-RTNBrel-sapphire.xlsx",
            "missing_file_rejected": "example/example_RE/nonexistent_l9_file.xlsx",
        }
        rel_path = paths[case]

    win = CertusREApp()
    try:
        if case == "reverse_sample_interactive":
            monkeypatch.setattr(win, "_re_show_load_summary_dialog", lambda txt: events.append(["summary", _norm_text(txt)]))
            monkeypatch.setattr(win, "_schedule_eval", lambda flag=False: events.append(["schedule_eval", bool(flag)]))
            monkeypatch.setattr(re_mixin.QTimer, "singleShot", lambda ms, _fn: events.append(["timer", int(ms)]))

        ok = win.load_reverse_engineering_from_path(str(REPO_ROOT / rel_path))
        front_rows = []
        for r in range(win.front_table.rowCount()):
            w_mat = win.front_table.cellWidget(r, 1)
            w_lock = win.front_table.cellWidget(r, 2)
            w_qw = win.front_table.cellWidget(r, 3)
            chk_lock = w_lock.findChild(QCheckBox) if w_lock is not None else None
            front_rows.append([
                w_mat.currentText() if w_mat is not None else "",
                chk_lock.isChecked() if chk_lock is not None else None,
                _fmt_f(w_qw.value()) if w_qw is not None else "",
            ])

        target_rows = []
        for r in range(win.target_table.rowCount()):
            cw = win.target_table.cellWidget(r, 0)
            chk = cw.findChild(QCheckBox) if cw is not None else None
            row_vals = [chk.isChecked() if chk is not None else None]
            for c in range(1, 7):
                w = win.target_table.cellWidget(r, c)
                if w is None:
                    row_vals.append(None)
                elif hasattr(w, "value"):
                    row_vals.append(_fmt_f(w.value()))
                else:
                    row_vals.append(w.currentText())
            w_tip = win.target_table.cellWidget(r, 1)
            row_vals.append(w_tip.toolTip() if w_tip is not None else "")
            target_rows.append(row_vals)

        groups = getattr(win, "_re_target_col_groups", [])
        group_summary = []
        for g in groups:
            if g:
                group_summary.append([
                    len(g),
                    [g[0].target_type, g[0].pol, _fmt_f(g[0].angle), _fmt_f(g[0].lmin), _fmt_f(g[0].tmin), g[0].include_backside],
                    [g[-1].target_type, g[-1].pol, _fmt_f(g[-1].angle), _fmt_f(g[-1].lmax), _fmt_f(g[-1].tmax), g[-1].include_backside],
                ])
            else:
                group_summary.append([0])

        toggle_states: list[bool] = []
        if case == "reverse_sample_interactive" and win.target_table.rowCount() > 0:
            cw0 = win.target_table.cellWidget(0, 0)
            chk0 = cw0.findChild(QCheckBox) if cw0 is not None else None
            if chk0 is not None:
                toggle_states.append(bool(groups[0][0].on))
                chk0.setChecked(False)
                toggle_states.append(bool(groups[0][0].on))
                chk0.setChecked(True)
                toggle_states.append(bool(groups[0][0].on))

        ep_cur = getattr(win, "ep_current", None)
        tab_h = getattr(win, "_re_tabular_H", None)
        tab_l = getattr(win, "_re_tabular_L", None)
        tab_s = getattr(win, "_re_tabular_Sub", None)
        lmin = getattr(win, "_re_meas_lambda_min_nm", None)
        lmax = getattr(win, "_re_meas_lambda_max_nm", None)
        return {
            "ok": bool(ok),
            "re_loaded": bool(getattr(win, "_re_loaded", False)),
            "oblique_mode": bool(getattr(win, "oblique_mode", False)),
            "use_exact_ep": bool(getattr(win, "_use_exact_ep", False)),
            "l0": _fmt_f(win.l0_spin.value()),
            "back_checked": bool(win.back_check.isChecked()),
            "fit_min": _fmt_f(win.re_fit_lambda_min_spin.value()) if hasattr(win, "re_fit_lambda_min_spin") else None,
            "fit_max": _fmt_f(win.re_fit_lambda_max_spin.value()) if hasattr(win, "re_fit_lambda_max_spin") else None,
            "launch_enabled": bool(win.launch_re_btn.isEnabled()),
            "eval_enabled": bool(win.eval_btn.isEnabled()),
            "meas_range": [_fmt_f(lmin) if lmin is not None else None, _fmt_f(lmax) if lmax is not None else None],
            "front_rows": front_rows,
            "target_rows": target_rows,
            "n_targets": len(getattr(win, "_re_targets", [])),
            "groups": group_summary,
            "n4_H": _fmt_f(tab_h.n4) if tab_h is not None and hasattr(tab_h, "n4") else None,
            "n4_L": _fmt_f(tab_l.n4) if tab_l is not None and hasattr(tab_l, "n4") else None,
            "n4_Sub": _fmt_f(tab_s.n4) if tab_s is not None and hasattr(tab_s, "n4") else None,
            "ep_current": [_fmt_f(x) for x in np.asarray(ep_cur, dtype=np.float64).ravel()] if ep_cur is not None else None,
            "toggle_states": toggle_states,
            "events": events,
        }
    finally:
        win.close()


CASES = [
    "ar_6layers_h800",
    "ar_6layers_mwir",
    "bscnes_17layers_h800",
    "ir_single_sheet_rejected",
    "missing_file_rejected",
    "reverse_sample_interactive",
]


@pytest.mark.parametrize("case", CASES)
def test_load_re_from_path_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
