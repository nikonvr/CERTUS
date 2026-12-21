"""Deepening characterization test for CertusREResultsDialog.__init__ (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QWidget

from certus.ui.certus_re_ui import CertusREResultsDialog

REF_PATH = Path(__file__).with_name("l9_re_results_dialog_bis_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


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


class _AppMethods:
    def _setup(self) -> None:
        self.l0_spin = _Spin(500.0)
        self._re_initial_stack = [_Layer("L"), _Layer("H")]
        self.logs: list[list[str]] = []

    def _get_materials(self) -> dict[str, _Material]:
        return {"H": _Material(2.0), "L": _Material(1.5)}

    def _re_envelope_scale_from_gui(self) -> float:
        return 1.0

    def _re_spline_lam2_nm_from_result(self, _r: dict[str, Any]) -> float:
        return 2000.0

    def log(self, msg: str, level: str = "INFO") -> None:
        self.logs.append([level, msg])


class _WidgetApp(_AppMethods, QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._setup()


class _PlainApp(_AppMethods):
    def __init__(self) -> None:
        self._setup()


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    lifecycle: list[str] = []
    monkeypatch.setattr(CertusREResultsDialog, "show", lambda _s: lifecycle.append("show"))
    monkeypatch.setattr(CertusREResultsDialog, "raise_", lambda _s: lifecycle.append("raise_"))
    monkeypatch.setattr(CertusREResultsDialog, "activateWindow", lambda _s: lifecycle.append("activateWindow"))
    monkeypatch.setattr(CertusREResultsDialog, "exec", lambda _s: (lifecycle.append("exec"), 0)[1])

    app: Any = _WidgetApp() if case == "headers_widget_parent_explicit_stack_mixed_ranking_nan_rmse" else _PlainApp()
    dlg: CertusREResultsDialog | None = None
    try:
        if case == "headers_widget_parent_explicit_stack_mixed_ranking_nan_rmse":
            r0 = {
                "label": "Run A",
                "rmse": 0.005,
                "nfev": 30,
                "ep": np.array([63.0, 87.5]),
                "re_dH_knots": [0.0, 0.0, 0.0, 0.0, 0.0],
                "re_dL_knots": [0.0, 0.0, 0.0, 0.0, 0.0],
                "re_knots_nm": [400.0, 1000.0, 1400.0, 1800.0, 2200.0],
                "re_ranking_score": 0.015,
                "re_rmse_qwot_raw": 0.02,
                "re_ranking_alpha_ref": 0.5,
            }
            r1 = {
                "label": "Run B",
                "rmse": 0.012,
                "nfev": 40,
                "ep": np.array([65.0, 90.0]),
                "re_dH_knots": [0.001, 0.002, 0.003, 0.004, 0.005],
                "re_dL_knots": [-0.001, -0.002, -0.003, -0.004, -0.005],
                "re_knots_nm": [400.0, 1000.0, 1400.0, 1800.0, 2200.0],
                "re_ranking_score": None,
            }
            dlg = CertusREResultsDialog(
                app,
                [r0, r1],
                ep0=np.array([62.5, 83.333333]),
                re_rmse_initial=float("nan"),
                re_rmse_phase1=0.02,
                re_rmse_final=0.005,
                initial_stack=[_Layer("H"), _Layer("L")],
                announce_in_log=True,
            )
        else:
            r_only = {"label": "Run 1", "rmse": 0.008, "nfev": 10, "ep": np.array([80.0, 60.0])}
            dlg = CertusREResultsDialog(app, [r_only], ep0=np.array([80.0, 60.0]), initial_stack=None, announce_in_log=False)

        hdr = dlg.tbl.horizontalHeader()
        hdr_labels = [
            dlg.tbl.horizontalHeaderItem(c).text() if dlg.tbl.horizontalHeaderItem(c) is not None else None
            for c in range(dlg.tbl.columnCount())
        ]
        table_texts = [
            [dlg.tbl.item(r, c).text() if dlg.tbl.item(r, c) is not None else None for c in range(dlg.tbl.columnCount())]
            for r in range(dlg.tbl.rowCount())
        ]
        return {
            "parent_is_app": dlg.parent() is app,
            "parent_is_none": dlg.parent() is None,
            "hdr_labels": hdr_labels,
            "hdr_resize_mode_0": hdr.sectionResizeMode(0).value if hdr is not None else None,
            "alternating": dlg.tbl.alternatingRowColors(),
            "edit_triggers": int(dlg.tbl.editTriggers().value),
            "selection_behavior": int(dlg.tbl.selectionBehavior().value),
            "size": [dlg.width(), dlg.height()],
            "icon_is_null": dlg.windowIcon().isNull(),
            "initial_stack_mats": [layer.mat for layer in dlg.initial_stack],
            "ep0": [_fmt_f(x) for x in np.asarray(dlg.ep0, dtype=np.float64).ravel()],
            "table_texts": table_texts,
            "lifecycle": lifecycle,
            "logs": app.logs,
        }
    finally:
        if dlg is not None:
            dlg.deleteLater()
        if isinstance(app, QWidget):
            app.close()
            app.deleteLater()


CASES = [
    "headers_widget_parent_explicit_stack_mixed_ranking_nan_rmse",
    "non_widget_parent_and_fallback_stack",
]


@pytest.mark.parametrize("case", CASES)
def test_re_results_dialog_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
