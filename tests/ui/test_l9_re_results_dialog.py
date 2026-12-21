"""Characterization test for CertusREResultsDialog.__init__ (L9 Phase A)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication, QPushButton, QTableWidget, QWidget

from certus.ui.certus_re_ui import CertusREResultsDialog

REF_PATH = Path(__file__).with_name("l9_re_results_dialog_reference.json")


class _Layer:
    def __init__(self, mat: str) -> None:
        self.mat = mat


class _Material:
    def __init__(self, n_val: float) -> None:
        self._n = n_val

    def get_nk(self, wl: np.ndarray) -> np.ndarray:
        return np.full(np.asarray(wl).shape, self._n + 0j, dtype=np.complex128)


class _Spin:
    def __init__(self, val: float) -> None:
        self._val = val

    def value(self) -> float:
        return self._val


class _FakeREApp:
    def __init__(self) -> None:
        self.l0_spin = _Spin(500.0)
        self._re_initial_stack = [_Layer("H"), _Layer("L"), _Layer("H")]
        self.logs: list[tuple[str, str]] = []
        self.calls: list[str] = []

    def _get_materials(self) -> dict[str, _Material]:
        return {"H": _Material(2.0), "L": _Material(1.5)}

    def _re_envelope_scale_from_gui(self) -> float:
        return 1.0

    def _re_spline_lam2_nm_from_result(self, _r: dict[str, Any]) -> float:
        return 2000.0

    def log(self, msg: str, level: str = "INFO") -> None:
        self.logs.append([level, msg])

    def export_re_targets_vs_theory(self, *_a: Any, **kw: Any) -> None:
        self.calls.append(f"export:{kw.get('run_label')}")

    def _show_re_drifted_indices_window(self, *_a: Any, **_kw: Any) -> None:
        self.calls.append("open_idx")

    def _show_re_target_plot_overlay(self, *_a: Any, **_kw: Any) -> None:
        self.calls.append("overlay")

    def _show_re_indices_plot_overlay(self, *_a: Any, **_kw: Any) -> None:
        self.calls.append("indices_plot")

    def _show_re_delta_qwot_plot(self, *_a: Any, **_kw: Any) -> None:
        self.calls.append("delta_qwot")

    def _show_re_p4_beam_aperture_plot(self, *_a: Any, **_kw: Any) -> None:
        self.calls.append("beam_ap")


def _widget_tree(w: QWidget) -> dict[str, Any]:
    node: dict[str, Any] = {
        "cls": type(w).__name__,
        "name": w.objectName(),
        "enabled": w.isEnabled(),
        "hidden": w.isHidden(),
        "tooltip": w.toolTip(),
    }
    if hasattr(w, "text") and callable(w.text):
        node["text"] = w.text()
    children = [c for c in w.children() if isinstance(c, QWidget)]
    if children:
        node["children"] = [_widget_tree(c) for c in children]
    return node


def _table_matrix(tbl: QTableWidget) -> list[list[dict[str, Any]]]:
    rows = []
    for r in range(tbl.rowCount()):
        row = []
        for c in range(tbl.columnCount()):
            item = tbl.item(r, c)
            if item is None:
                row.append({"text": None})
            else:
                fg = item.foreground()
                row.append(
                    {
                        "text": item.text(),
                        "fg": fg.color().name() if fg.style().value != 0 else "",
                        "tooltip": item.toolTip(),
                        "align": int(item.textAlignment()),
                    }
                )
        rows.append(row)
    return rows


def _capture_dialog(monkeypatch: pytest.MonkeyPatch, case: str) -> dict[str, Any]:
    app = _FakeREApp()
    monkeypatch.setattr(CertusREResultsDialog, "exec", lambda _self: 0)
    monkeypatch.setattr(CertusREResultsDialog, "show", lambda _self: None)
    monkeypatch.setattr("certus.ui.certus_re_ui.QTimer.singleShot", lambda *_a: None)
    if case == "two_runs_full":
        run_worse = {
            "label": "Run B",
            "rmse": 0.012,
            "nfev": 42,
            "ep": np.array([65.0, 90.0, 75.0]),
            "re_dH_knots": [0.001, 0.002, 0.003, 0.004, 0.005],
            "re_dL_knots": [-0.001, -0.002, -0.003, -0.004, -0.005],
            "re_knots_nm": [400.0, 1000.0, 1400.0, 1800.0, 2200.0],
            "re_ranking_score": 0.025,
            "re_rmse_qwot_raw": 0.04,
            "re_ranking_alpha_ref": 0.5,
        }
        run_best = {
            "label": "Run A",
            "rmse": 0.005,
            "nfev": 30,
            "ep": np.array([63.0, 87.5, 70.0]),
            "re_dH_knots": [0.0, 0.0, 0.0, 0.0, 0.0],
            "re_dL_knots": [0.0, 0.0, 0.0, 0.0, 0.0],
            "re_knots_nm": [400.0, 1000.0, 1400.0, 1800.0, 2200.0],
            "re_ranking_score": 0.011,
            "re_rmse_qwot_raw": 0.02,
            "re_ranking_alpha_ref": 0.5,
            "thickness_uncertainty": {"sigma_nm": [0.4321, float("nan"), 1.25]},
        }
        dlg = CertusREResultsDialog(
            app,
            [run_worse, run_best],
            ep0=np.array([62.5, 83.333333, 62.5]),
            re_rmse_initial=0.05,
            re_rmse_phase1=0.02,
            re_rmse_final=0.005,
            announce_in_log=True,
        )
    else:
        run_only = {"label": "Single", "rmse": 0.009, "nfev": 11, "ep": np.array([100.0, 150.0, 120.0])}
        dlg = CertusREResultsDialog(app, [run_only], ep0=np.array([]), announce_in_log=False)

    try:
        closed: list[bool] = []
        orig_close = dlg.close
        monkeypatch.setattr(dlg, "close", lambda: (closed.append(True), orig_close())[1])
        snapshot = {
            "title": dlg.windowTitle(),
            "modality": int(dlg.windowModality().value),
            "min_size": [dlg.minimumWidth(), dlg.minimumHeight()],
            "n_cols": dlg.n_cols,
            "headers": dlg.headers,
            "table": _table_matrix(dlg.tbl),
            "logs": app.logs,
            "tree": _widget_tree(dlg),
        }
        buttons = dlg.findChildren(QPushButton)
        for btn in buttons:
            btn.click()
        clip_text = QApplication.clipboard().text()
        snapshot["button_calls"] = app.calls
        snapshot["closed"] = closed
        snapshot["copy_btn_after_click"] = dlg.copy_btn.text()
        snapshot["clipboard_lines"] = clip_text.splitlines()
        return snapshot
    finally:
        dlg.deleteLater()


@pytest.mark.parametrize("case", ["one_run_minimal_empty_ep0", "two_runs_full"])
def test_re_results_dialog_matches_reference(qapp: Any, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_dialog(monkeypatch, case)
    assert actual == expected[case]
