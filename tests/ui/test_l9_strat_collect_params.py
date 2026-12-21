"""Characterization test for CertusStratStateMixin.collect_params (L9 Phase A)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from certus.ui.certus_strat_ui import CertusSTRATApp

REF_PATH = Path(__file__).with_name("l9_strat_collect_params_reference.json")
REPO_ROOT = Path(__file__).resolve().parents[2]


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
    if isinstance(v, tuple):
        return ["__tuple__", *[_ser(x) for x in v]]
    if isinstance(v, list):
        return [_ser(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _ser(val) for k, val in sorted(v.items())}
    return repr(v)


def _set_widget(win: CertusSTRATApp, key: str, value: Any) -> None:
    w = win.widgets.get(key)
    assert w is not None, f"Missing widget: {key}"
    if hasattr(w, "setChecked") and isinstance(value, bool):
        w.setChecked(value)
    elif hasattr(w, "setCurrentText"):
        idx = w.findText(str(value))
        assert idx >= 0, f"Missing option {value!r} in {key}"
        w.setCurrentIndex(idx)
    elif hasattr(w, "setValue") and isinstance(value, (int, float)):
        w.setValue(value)
    elif hasattr(w, "setText"):
        w.setText(str(value))
    else:
        raise AssertionError(f"Unsupported widget {type(w).__name__} for {key}")


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    win = CertusSTRATApp()
    try:
        if case == "json_strat_example":
            assert win.load_configuration(str(REPO_ROOT / "example/example_strat/JSON-strat-example.json"))
        elif case == "custom_materials_and_stack":
            _set_widget(win, "h_type_custom", True)
            _set_widget(win, "nH_r", "2.15")
            _set_widget(win, "l_type_custom", True)
            _set_widget(win, "nL_r", "1.38")
            _set_widget(win, "substrate_choice", "Custom")
            _set_widget(win, "nSub_custom", "1.62")
            _set_widget(win, "l0", "1064.0")
            _set_widget(win, "wl_range_start", "900.0")
            _set_widget(win, "wl_range_end", "1300.0")
            _set_widget(win, "wl_step", "0.5")
            tbl = win.widgets["stack_table"]
            if tbl.rowCount() >= 2 and tbl.item(0, 2) is not None and tbl.item(1, 2) is not None:
                tbl.item(0, 2).setText("1.25")
                tbl.item(1, 2).setText("0.75")
        elif case == "deep_mode_and_non_monotonic_reject":
            _set_widget(win, "execution_mode", "deep")
            _set_widget(win, "non_monotonic_mode", "reject")
            _set_widget(win, "robustness_noise_factors", "0.25, 1.0, 3.0")
            _set_widget(win, "trigger_tolerance", "0.08")
            _set_widget(win, "dynamics_threshold", "0.04")
            _set_widget(win, "min_transmission_floor", "0.15")
        elif case == "fast_mode_invalid_noise_and_error_sources":
            _set_widget(win, "execution_mode", "fast")
            _set_widget(win, "robustness_noise_factors", "bad_input")
            for k, val in [
                ("allow_rate", "0"),
                ("slit_bias_enabled", "0"),
                ("search_resolution", "0"),
                ("index_corridor", "0.01"),
                ("photometric_curvature_amp", "0.005"),
                ("monochromator_resolution_nm", "5.0"),
            ]:
                if k in win.widgets:
                    _set_widget(win, k, val)
        elif case == "advanced_loaded_config_levers":
            win._loaded_config = {
                "export_excel": False,
                "poem_anchor_noise": True,
                "poem_anchor_noise_phase_a": False,
                "tp_hysteresis_factor": 1.66,
                "tp_hysteresis_floor": 0.0005,
                "phase_a_level_margin_factor": 1.5,
                "affine_scale_amp": 0.02,
                "affine_offset_amp": 0.01,
                "poem_enabled": False,
                "strat_local_search": False,
                "strat_local_search_rounds": 3,
                "strat_local_search_check_seeds": 4,
                "crash_gate_confidence": 0.95,
                "screen_seed_list": "42,77",
                "injected_strategies": "plans.json",
                "enable_wl_diversity": True,
                "wl_diversity_top_k": 5,
                "enable_wl_coverage": True,
                "wl_coverage_top_k": 15,
                "rate_tail_sweep": [1, 2],
                "rate_layer_sets": [[2, 3]],
                "rate_by_swing": False,
                "rate_tail_keep_optical": 2,
                "rate_rescue": False,
                "rate_rescue_few": 4,
                "elite_rate_moves": False,
                "elite_rate_max_candidates": 60,
                "require_turning_point": 1,
                "optical_prefix_sweep": [3, 5],
                "elite_min_improvement": 0.001,
                "elite_wl_neighbor_span": 2,
                "elite_max_candidates": 80,
                "elite_stop_on_no_gain": False,
                "elite_max_full_evals": 20,
                "targets": [{"on": True, "lmin": 500.0, "lmax": 600.0, "tmin": 0.9, "tmax": 1.0, "w": 1.0}],
                "robustness_seed": 77,
                "phase_a_seed": 99,
                "consensus_seed_list": "42,77,101",
            }

        params = win.collect_params()
        out: dict[str, Any] = {}
        for k, v in sorted(params.items()):
            if k == "logger":
                out[k] = {"__type__": type(v).__name__, "name": getattr(v, "name", "")}
            elif k == "materials_db":
                out[k] = {"__type__": type(v).__name__, "present": v is not None}
            else:
                out[k] = _ser(v)
        return {"params": out, "rejected_entries": _ser(getattr(win, "_rejected_entries", {}))}
    finally:
        win.close()


CASES = [
    "advanced_loaded_config_levers",
    "custom_materials_and_stack",
    "deep_mode_and_non_monotonic_reject",
    "default",
    "fast_mode_invalid_noise_and_error_sources",
    "json_strat_example",
]


@pytest.mark.parametrize("case", CASES)
def test_strat_collect_params_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
