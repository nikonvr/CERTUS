"""Deepening characterization test for CertusStratStateMixin.collect_params (L9 Phase A bis)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from certus.ui.certus_strat_ui import CertusSTRATApp

REF_PATH = Path(__file__).with_name("l9_strat_collect_params_bis_reference.json")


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


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    win = CertusSTRATApp()
    budget_calls: list[Any] = []
    monkeypatch.setattr(win, "_say_mode_budgets", lambda mode, budgets: budget_calls.append([mode, _ser(budgets)]))
    try:
        if case == "invalid_execution_mode_and_budgets_spy":
            cb = win.widgets["execution_mode"]
            cb.addItem("unknown_mode")
            cb.setCurrentIndex(cb.count() - 1)
        elif case == "sapphire_substrate_and_empty_material_files":
            win.widgets["h_type_custom"].setChecked(False)
            win.widgets["l_type_custom"].setChecked(False)
            cb_h = win.widgets["h_material_file"]
            cb_h.addItem("")
            cb_h.setCurrentIndex(cb_h.count() - 1)
            cb_l = win.widgets["l_material_file"]
            cb_l.addItem("")
            cb_l.setCurrentIndex(cb_l.count() - 1)
            cb_s = win.widgets["substrate_choice"]
            cb_s.addItem("Sapphire")
            cb_s.setCurrentIndex(cb_s.count() - 1)
        elif case == "stack_table_none_item_and_missing_optional_widgets":
            tbl = win.widgets["stack_table"]
            if tbl.rowCount() >= 1:
                tbl.setItem(0, 2, None)
            for key in ("non_monotonic_mode", "sym_scoring_mode", "execution_mode"):
                win.widgets.pop(key, None)
            win._loaded_config = {}
        else:
            tbl = win.widgets["stack_table"]
            assert tbl.rowCount() >= 1
            tbl.item(0, 2).setText("bad_mult")
            with pytest.raises(ValueError, match="is not a valid multiplier") as exc_info:
                win.collect_params()
            return {"error": str(exc_info.value)}

        params = win.collect_params()
        out: dict[str, Any] = {}
        for k, v in sorted(params.items()):
            if k == "logger":
                out[k] = {"__type__": type(v).__name__, "name": getattr(v, "name", "")}
            elif k == "materials_db":
                out[k] = {"__type__": type(v).__name__, "present": v is not None}
            else:
                out[k] = _ser(v)
        return {
            "params": out,
            "budget_calls": budget_calls,
            "rejected_entries": _ser(getattr(win, "_rejected_entries", {})),
        }
    finally:
        win.close()


CASES = [
    "invalid_execution_mode_and_budgets_spy",
    "invalid_stack_multiplier_raises_value_error",
    "sapphire_substrate_and_empty_material_files",
    "stack_table_none_item_and_missing_optional_widgets",
]


@pytest.mark.parametrize("case", CASES)
def test_strat_collect_params_bis_matches_reference(
    qapp: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path, case)
    assert actual == expected[case]
