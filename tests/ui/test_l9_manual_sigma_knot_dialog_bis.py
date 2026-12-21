"""Deepening characterization test for ManualSigmaKnotDialog.__init__ (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from certus.ui.certus_manual_sigma_knot_dialog import ManualSigmaKnotDialog
from certus.ui.certus_ui import CertusScientificPlot

REF_PATH = Path(__file__).with_name("l9_manual_sigma_knot_dialog_bis_reference.json")


def _fmt_f(val: float) -> str:
    f = float(val)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    plot_calls: list[Any] = []
    click_calls: list[bool] = []
    emitted: list[Any] = []
    orig_plot = CertusScientificPlot.plot

    def _spy_plot(self: Any, *args: Any, **kwargs: Any) -> Any:
        x_arg = args[0] if args else []
        y_arg = args[1] if len(args) > 1 else []
        plot_calls.append([len(x_arg), len(y_arg), kwargs.get("name")])
        return orig_plot(self, *args, **kwargs)

    monkeypatch.setattr(CertusScientificPlot, "plot", _spy_plot)
    if case == "with_curves_scene_click_and_all_remaining_buttons":
        monkeypatch.setattr(ManualSigmaKnotDialog, "_on_plot_clicked", lambda _s, _ev: click_calls.append(True))

    if case == "empty_knots_and_no_curves_state":
        dlg = ManualSigmaKnotDialog(
            sigma_knots=np.array([], dtype=np.float64),
            lam_model_nm=None,
            y_model=None,
            lam_measurement_nm=None,
            y_measurement=None,
            y_label="T",
            initial_delta_ns=0.0,
            keep_open_on_local_apply=False,
        )
    else:
        lam = np.asarray([800.0, 1200.0, 1600.0, 2000.0], dtype=np.float64)
        dlg = ManualSigmaKnotDialog(
            sigma_knots=np.asarray([1.0 / 2200.0, 1.0 / 1400.0, 1.0 / 800.0], dtype=np.float64),
            lam_model_nm=lam,
            y_model=np.asarray([0.8, 0.78, 0.74, 0.7], dtype=np.float64),
            lam_measurement_nm=lam,
            y_measurement=np.asarray([0.81, 0.79, 0.73, 0.69], dtype=np.float64),
            y_label="T",
            initial_delta_ns=0.0,
            keep_open_on_local_apply=True,
        )
    try:
        dlg.auto_clean_requested.connect(lambda t: emitted.append(["auto_clean", _fmt_f(t)]))
        dlg.stop_requested.connect(lambda: emitted.append(["stop"]))
        dlg.local_apply_requested.connect(lambda ks, d: emitted.append(["local_apply", len(ks), _fmt_f(d)]))
        snap: dict[str, Any] = {
            "syncing_preview": dlg._syncing_preview,
            "selected_row_is_none": dlg._selected_row is None,
            "lam_bounds": [_fmt_f(dlg._lam_min_nm), _fmt_f(dlg._lam_max_nm)],
            "runtime_d": _fmt_f(dlg._runtime_d_nm),
            "runtime_rmse": _fmt_f(dlg._runtime_rmse),
            "session_best_rmse": _fmt_f(dlg._session_best_rmse),
            "best_per_k": dlg._best_per_k,
            "runtime_busy": dlg._runtime_busy,
            "preview_axis": dlg._preview_axis,
            "main_collapsible": dlg.main_splitter.childrenCollapsible(),
            "rows_collapsible": dlg.rows_splitter.childrenCollapsible(),
            "rows_handle_width": dlg.rows_splitter.handleWidth(),
            "recall_menu_attached": dlg.btn_recall_best.menu() is dlg._recall_menu,
            "recall_popup_mode": int(dlg.btn_recall_best.popupMode().value),
            "stop_enabled": dlg.btn_stop_runtime.isEnabled(),
            "remove_sel_enabled": dlg.btn_remove_selected.isEnabled(),
            "has_meas_curve": dlg._measurement_curve is not None,
            "has_model_curve": dlg._model_curve is not None,
            "has_proposed_markers": dlg._proposed_markers is not None,
            "plot_calls": plot_calls,
            "row_count": len(dlg._row_widgets),
        }
        if case == "with_curves_scene_click_and_all_remaining_buttons":
            scene = dlg.plot.plotItem.scene()
            if scene is not None:
                scene.sigMouseClicked.emit(None)
            dlg.btn_auto_clean.click()
            dlg.btn_stop_runtime.setEnabled(True)
            dlg.btn_stop_runtime.click()
            dlg.btn_preview_popup.click()
            dlg._set_selected_row(dlg._row_widgets[0])
            dlg.btn_remove_selected.click()
            rows_after_remove_sel = len(dlg._row_widgets)
            dlg.btn_go.click()
            dlg.btn_skip.click()
            dlg._preview_popup.finished.emit(0)
            snap["scene_click_calls"] = click_calls
            snap["emitted"] = emitted
            snap["rows_after_remove_sel"] = rows_after_remove_sel
            snap["feedback"] = dlg.lbl_feedback.text()
            snap["preview_log"] = dlg.lbl_preview_log.text()
            snap["dlg_result"] = int(dlg.result())
        return snap
    finally:
        dlg._preview_popup.close()
        dlg._preview_popup.deleteLater()
        dlg.close()
        dlg.deleteLater()


CASES = [
    "empty_knots_and_no_curves_state",
    "with_curves_scene_click_and_all_remaining_buttons",
]


@pytest.mark.parametrize("case", CASES)
def test_manual_sigma_knot_dialog_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
