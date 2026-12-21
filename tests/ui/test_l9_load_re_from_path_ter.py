"""Deepening characterization test for load_reverse_engineering_from_path (L9 Phase B ter)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from PyQt6.QtWidgets import QMessageBox

from CERTUS_RE import CertusREApp

REF_PATH = Path(__file__).with_name("l9_load_re_from_path_ter_reference.json")
ROOT = Path(__file__).resolve().parents[2]
INVALID_SINGLE_SHEET = ROOT / "example" / "IR" / "H400-RTNBrel-sapphire.xlsx"


def _write_three_sheet_workbook(path: Path, *, ambiguous_header: bool) -> Path:
    wb = openpyxl.Workbook()
    ws_des = wb.active
    assert ws_des is not None
    ws_des.title = "design"
    ws_des.append(["lambda_ref", 600.0])
    ws_des.append(["substrate", "SiO2"])
    ws_des.append(["layer", "QWOT"])
    ws_des.append([1, 1.0])
    ws_des.append([2, 1.0])

    ws_idx = wb.create_sheet("index")
    ws_idx.append(["lambda", "nH", "kH", "nL", "kL"])
    for wl in (500.0, 600.0, 700.0):
        ws_idx.append([wl, 2.1, 0.0, 1.46, 0.0])

    ws_meas = wb.create_sheet("measurement")
    header = "1500" if ambiguous_header else "T 0 deg s noBK"
    ws_meas.append(["lambda", header])
    for wl, val in ((500.0, 0.80), (600.0, 0.85), (700.0, 0.90)):
        ws_meas.append([wl, val])

    wb.save(path)
    return path


def _capture_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str) -> dict[str, Any]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CERTUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("certus.ui.certus_re_excel_mixin.show_toast", lambda *_a, **_kw: None)
    monkeypatch.setattr("certus.ui.certus_re_excel_mixin.QTimer.singleShot", lambda *_a, **_kw: None)

    modal_warnings: list[list[str]] = []

    def _spy_warning(_parent: Any, title: str, text: str) -> int:
        modal_warnings.append([str(title), str(text)])
        return 0

    monkeypatch.setattr(QMessageBox, "warning", _spy_warning)

    win = CertusREApp()
    try:
        monkeypatch.setattr(win, "_re_show_load_summary_dialog", lambda *_a, **_kw: None)
        monkeypatch.setattr(win, "_schedule_eval", lambda flag=False: None)
        monkeypatch.setattr(win, "_load_re_substrate", lambda *_a, **_kw: win._re_tabular_H)

        if case == "failed_load_resets_use_exact_ep":
            monkeypatch.setenv("CERTUS_RE_HEADLESS", "1")
            valid_wb = _write_three_sheet_workbook(tmp_path / "valid.xlsx", ambiguous_header=False)
            ok1 = bool(win.load_reverse_engineering_from_path(str(valid_wb)))
            exact_after_valid = bool(win._use_exact_ep)
            ok2 = bool(win.load_reverse_engineering_from_path(str(INVALID_SINGLE_SHEET)))
            exact_after_failed = bool(win._use_exact_ep)
            return {
                "ok1": ok1,
                "exact_after_valid": exact_after_valid,
                "ok2": ok2,
                "exact_after_failed": exact_after_failed,
                "modal_warning_count": len(modal_warnings),
            }

        warn_wb = _write_three_sheet_workbook(tmp_path / "warn.xlsx", ambiguous_header=True)
        if case == "header_warning_interactive_shows_modal":
            monkeypatch.delenv("CERTUS_RE_HEADLESS", raising=False)
        else:
            monkeypatch.setenv("CERTUS_RE_HEADLESS", "1")
        ok = bool(win.load_reverse_engineering_from_path(str(warn_wb)))
        return {
            "ok": ok,
            "modal_warnings": modal_warnings,
        }
    finally:
        win.close()


CASES = [
    "failed_load_resets_use_exact_ep",
    "header_warning_headless_suppresses_modal",
    "header_warning_interactive_shows_modal",
]


@pytest.mark.parametrize("case", CASES)
def test_load_re_from_path_ter_matches_reference(
    qapp: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: str,
) -> None:
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = _capture_case(monkeypatch, tmp_path / case, case)
    assert actual == expected[case]
