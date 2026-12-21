"""Guard test ensuring no certus/ui files remain excluded from mypy checks."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"


def test_mypy_ui_exclude_is_empty() -> None:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    exclude = data.get("tool", {}).get("mypy", {}).get("exclude", [])
    ui_entries = [entry for entry in exclude if "ui" in str(entry).lower()]
    assert ui_entries == [], f"Unexpected UI exclusions remain in [tool.mypy].exclude: {ui_entries}"
    assert exclude == [], f"Expected [tool.mypy].exclude to be empty, found: {exclude}"
