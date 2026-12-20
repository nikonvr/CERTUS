"""Unit tests for TOMS diagnostics in Excel Layer_Extrema and StrategiesTableWindow popup (Lot P1-4a)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_excel_layer_extrema_includes_toms_columns(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    assert openpyxl is not None

    from certus.ui.certus_strat_ui_export import CertusStratExportMixin

    class _DummyExporter(CertusStratExportMixin):
        def __init__(self) -> None:
            self.logger = logging.getLogger("TestExport")
            self.opti_results = {"execution_time": 1.25}

        def collect_params(self) -> dict:
            return {
                "nH_id": "H800-Nb2O5",
                "nL_id": "H800-SiO2",
                "nSub_id": "B270i",
                "scan_wl_min": 430,
                "scan_wl_max": 800,
                "l0": 550.0,
            }

        def _export_summary_facts(self, params, strats, rmse_val) -> dict:
            return {
                "high": "H800-Nb2O5",
                "low": "H800-SiO2",
                "substrate": "B270i",
                "layers": 2,
                "seel": rmse_val,
                "score": strats[0]["robustness_score"],
            }

    best_strat = {
        "strategy_id": 7,
        "blocks": [{"start": 0, "end": 2, "wavelength": 550.0, "num_layers": 2}],
        "extrema_distances": [
            {"prev_start": 50.0, "next_start": 30.0, "prev_end": 40.0, "next_end": 20.0},
            {"prev_start": 25.0, "next_start": 20.0, "prev_end": 30.0, "next_end": 4.2},
        ],
        "theoretical_layer_profile": [
            {
                "Tinit": 0.91,
                "Tfinal": 0.65,
                "Textrema": [{"type": "min", "d_nm": 45.0, "T": 0.58}],
                "stop_side": "after",
                "margin_next_pct_swing": 35.0,
                "swing_in_pct": 45.0,
                "swing_out_pct": 30.0,
                "pre_tp_warning": False,
                "toms_strategy_ok": True,
                "toms_strategy_reasons": [],
            },
            {
                "Tinit": 0.65,
                "Tfinal": 0.89,
                "Textrema": [],
                "stop_side": "before",
                "margin_next_pct_swing": 1.5,
                "swing_in_pct": 12.0,
                "swing_out_pct": 98.5,
                "pre_tp_warning": True,
                "toms_strategy_ok": False,
                "toms_strategy_reasons": ["SwingOutMax_OneTP (98.5% > 80%)"],
            },
        ],
        "absolute_fallback_layers": [1],
    }
    strats = [
        {
            "strategy": best_strat,
            "robustness_score": 0.15,
            "crash_rate": 0.0,
            "num_unique_wavelengths": 1,
            "min_resolution": 2.0,
            "limiting_layer": 2,
            "results_per_noise": [{"noise_level": 1.0, "rmse_mean": 0.1, "rmse_p95": 0.15}],
        }
    ]
    excel_path = tmp_path / "export_toms.xlsx"
    ok = _DummyExporter()._write_export_excel(strats, 0.15, str(excel_path), str(tmp_path), {}, "export_toms")
    assert ok is True
    df = pd.read_excel(excel_path, sheet_name="Layer_Extrema")
    expected_cols = {
        "Stop Side",
        "Margin Next Swing (%)",
        "Swing In (%)",
        "Swing Out (%)",
        "Pre-TP Warning",
        "TOMS Strategy OK",
        "TOMS Reasons",
        "Absolute Fallback",
    }
    assert expected_cols.issubset(set(df.columns))
    assert list(df["Stop Side"]) == ["after", "before"]
    assert list(df["Pre-TP Warning"]) == [False, True]
    assert list(df["TOMS Strategy OK"]) == [True, False]
    assert list(df["Absolute Fallback"]) == [True, False]
    assert "SwingOutMax_OneTP" in str(df.loc[1, "TOMS Reasons"])


def test_table_popup_displays_toms_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    from PyQt6.QtWidgets import QApplication, QDialog, QTextEdit

    from certus.ui.certus_strat_table_ui import StrategiesTableWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None

    captured: list[str] = []
    orig_show = QDialog.show

    def _capture_show(dlg_self):
        captured.extend(te.toPlainText() for te in dlg_self.findChildren(QTextEdit))
        dlg_self.close()

    monkeypatch.setattr(QDialog, "show", _capture_show)

    strat = {
        "strategy_id": "s_toms",
        "n_blocks": 1,
        "origin": "SMART",
        "symmetry_score_pct": 80.0,
        "rate_layers": [],
        "blocks": [{"start": 0, "end": 2, "wavelength": 543.0, "num_layers": 2}],
        "extrema_distances": [
            {"prev_start": 50.0, "next_start": 30.0, "prev_end": 40.0, "next_end": 3.0},
            {"prev_start": 25.0, "next_start": 20.0, "prev_end": 30.0, "next_end": 40.0},
        ],
        "theoretical_layer_profile": [
            {
                "Tinit": 0.9,
                "Tfinal": 0.6,
                "nearest_end_type": "min",
                "nearest_end_dist_nm": 3.0,
                "tfinal_class": "before_min",
                "Textrema": [],
                "stop_side": "before",
                "margin_next_pct_swing": 2.1,
                "swing_in_pct": 10.0,
                "swing_out_pct": 97.9,
                "pre_tp_warning": True,
                "toms_strategy_ok": False,
                "toms_strategy_reasons": ["SwingOutMax_OneTP"],
            },
            {"extrema_count": 2, "Tinit": 0.6, "Tfinal": 0.9, "Textrema": []},
        ],
        "absolute_fallback_layers": [1],
        "oms5100_switches": {"total_switches": 1, "filter_switches": 1, "grating_switches": 0, "detector_switches": 0},
    }
    res_obj = {
        "strategy": strat,
        "robustness_score": 0.1,
        "num_unique_wavelengths": 1,
        "min_resolution": 1.0,
        "limiting_layer": 1,
        "crash_rate": 0.0,
        "monochromator_resolution_nm": 2.0,
        "critical_layer": {"layer": 0, "margin_in_A": 5.0, "cause": "level_unreachable"},
        "ablation": [{"source": "noise", "contribution": 0.1}],
        "results_per_noise": [
            {"noise_level": lvl, "rmse_mean": 0.1, "rmse_p95": 0.12, "thicknesses_all": [[25.0, 50.0]], "rmse_all": [0.1]}
            for lvl in (0.5, 1.0, 2.0)
        ],
    }
    fake_parent = SimpleNamespace(collect_params=lambda: {}, materials_db=None)
    win = StrategiesTableWindow(fake_parent, [res_obj], [25.0, 50.0])
    try:
        win.on_cell_clicked(0, 0)
    finally:
        monkeypatch.setattr(QDialog, "show", orig_show)
        win.close()

    assert len(captured) == 1
    text = captured[0]
    assert "ABSOLUTE fallback layers (no POEM): [1]" in text
    assert "OMS5100 switches: total=1" in text
    assert "TOMS: ok=False, stop_side=before" in text
    assert "TOMS reasons: SwingOutMax_OneTP" in text
