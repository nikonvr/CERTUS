"""Characterization test for ManualSigmaKnotDialog.__init__ (L9 Phase A)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PyQt6.QtWidgets import QDoubleSpinBox, QPlainTextEdit, QWidget

from certus.ui.certus_manual_sigma_knot_dialog import ManualSigmaKnotDialog

REF_PATH = Path(__file__).with_name("l9_manual_sigma_knot_dialog_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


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
    if isinstance(w, QDoubleSpinBox):
        node["spin"] = {
            "val": _fmt_f(w.value()),
            "min": _fmt_f(w.minimum()),
            "max": _fmt_f(w.maximum()),
            "step": _fmt_f(w.singleStep()),
            "decimals": w.decimals(),
        }
    if isinstance(w, QPlainTextEdit):
        node["placeholder"] = w.placeholderText()
        node["readonly"] = w.isReadOnly()
    children = [c for c in w.children() if isinstance(c, QWidget)]
    if children:
        node["children"] = [_widget_tree(c) for c in children]
    return node


def _curve_summary(curve: Any) -> dict[str, Any] | None:
    if curve is None:
        return None
    x_data, y_data = curve.getData()
    x_arr = np.asarray([] if x_data is None else x_data, dtype=np.float64)
    y_arr = np.asarray([] if y_data is None else y_data, dtype=np.float64)
    return {
        "n": int(x_arr.size),
        "x_end": [_fmt_f(x_arr[0]), _fmt_f(x_arr[-1])] if x_arr.size else [],
        "y_end": [_fmt_f(y_arr[0]), _fmt_f(y_arr[-1])] if y_arr.size else [],
    }


def _make_dialog(case: str) -> ManualSigmaKnotDialog:
    if case == "modal_with_data":
        lam = np.asarray([800.0, 1200.0, 1600.0, 2000.0], dtype=np.float64)
        return ManualSigmaKnotDialog(
            sigma_knots=np.asarray([1.0 / 2200.0, 1.0 / 1400.0, 1.0 / 800.0], dtype=np.float64),
            lam_model_nm=lam,
            y_model=np.asarray([0.8, 0.78, 0.74, 0.7], dtype=np.float64),
            lam_measurement_nm=lam,
            y_measurement=np.asarray([0.81, 0.79, 0.73, 0.69], dtype=np.float64),
            y_label="T",
            initial_delta_ns=0.0,
            keep_open_on_local_apply=False,
        )
    return ManualSigmaKnotDialog(
        sigma_knots=np.asarray([1.0 / 2000.0, 1.0 / 900.0], dtype=np.float64),
        lam_model_nm=None,
        y_model=None,
        lam_measurement_nm=None,
        y_measurement=None,
        y_label="R/Rsub",
        initial_delta_ns=0.0025,
        keep_open_on_local_apply=True,
    )


def _capture_dialog(case: str) -> dict[str, Any]:
    dlg = _make_dialog(case)
    try:
        emitted: list[Any] = []
        dlg.local_apply_requested.connect(lambda ks, d: emitted.append(["local_apply", [_fmt_f(k) for k in ks], _fmt_f(d)]))
        dlg.delta_preview_requested.connect(lambda d: emitted.append(["delta_preview", _fmt_f(d)]))
        dlg.auto_shift_requested.connect(lambda: emitted.append(["auto_shift"]))
        dlg.auto_repartition_log_requested.connect(lambda: emitted.append(["repart_log"]))
        dlg.auto_repartition_sigma_requested.connect(lambda: emitted.append(["repart_sigma"]))
        dlg.auto_clean_requested.connect(lambda t: emitted.append(["auto_clean", _fmt_f(t)]))
        dlg.force_clean_requested.connect(lambda: emitted.append(["force_clean"]))
        dlg.auto_add_one_requested.connect(lambda: emitted.append(["auto_add_one"]))
        dlg.recall_best_requested.connect(lambda: emitted.append(["recall_best"]))
        dlg.stop_requested.connect(lambda: emitted.append(["stop"]))

        snapshot: dict[str, Any] = {
            "title": dlg.windowTitle(),
            "is_modal": dlg.isModal(),
            "lam_bounds": [_fmt_f(dlg._lam_min_nm), _fmt_f(dlg._lam_max_nm)],
            "knots_nm": [_fmt_f(k) for k in dlg.selected_lambda_knots()],
            "delta_ns": _fmt_f(dlg.substrate_delta_ns()),
            "model_curve": _curve_summary(dlg._model_curve),
            "meas_curve": _curve_summary(dlg._measurement_curve),
            "tree": _widget_tree(dlg),
        }
        dlg.btn_add.click()
        after_add = len(dlg._row_widgets)
        dlg.btn_remove_last.click()
        after_remove = len(dlg._row_widgets)
        dlg.spin_delta_ns.setValue(0.001)
        dlg.btn_autoshift.click()
        dlg.btn_auto_add_one.click()
        dlg.btn_auto_repartition_log.click()
        dlg.btn_auto_repartition_sigma.click()
        dlg.btn_force_clean.click()
        dlg.btn_apply_delta.click()
        dlg.btn_go.click()
        snapshot["interactions"] = {
            "after_add": after_add,
            "after_remove": after_remove,
            "emitted": emitted,
        }
        return snapshot
    finally:
        dlg._preview_popup.close()
        dlg._preview_popup.deleteLater()
        dlg.close()
        dlg.deleteLater()


@pytest.mark.parametrize("case", ["keep_open_no_curves_offset", "modal_with_data"])
def test_manual_sigma_knot_dialog_matches_reference(qapp: Any, case: str) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_dialog(case)
    assert actual == expected[case]
