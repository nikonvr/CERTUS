"""Excel refuses a cell beyond 32767 characters. The truncation is installed by the writer every export opens."""

from __future__ import annotations

import ast
import io
import subprocess
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from certus.utils.certus_atomic_io import atomic_excel_writer, excel_writer

LONG = "x" * 40000
CERTUS = Path(__file__).resolve().parents[2] / "certus"


@pytest.mark.parametrize("open_writer", [excel_writer, atomic_excel_writer], ids=["excel_writer", "atomic_excel_writer"])
def test_a_cell_too_long_is_truncated(tmp_path, open_writer):
    path = tmp_path / "export.xlsx"
    with open_writer(path) as writer:
        pd.DataFrame({"a": [1.5], "note": [LONG]}).to_excel(writer, index=False)

    sheet = openpyxl.load_workbook(path).active
    assert sheet["B2"].value == LONG[:32750] + "..."
    assert sheet["A2"].value == 1.5


def test_the_truncation_is_installed_once():
    excel_writer(io.BytesIO())
    first = pd.DataFrame.to_excel
    excel_writer(io.BytesIO())

    assert pd.DataFrame.to_excel is first


def test_no_export_opens_the_writer_of_pandas_itself():
    direct = [
        f"{path}:{node.lineno}"
        for path in sorted(CERTUS.rglob("*.py"))
        if path.name != "certus_atomic_io.py"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "ExcelWriter"
    ]

    assert direct == []


def test_the_module_of_the_data_no_longer_touches_pandas_at_import():
    code = "import pandas as pd; before = pd.DataFrame.to_excel; import certus.utils.certus_data; print(pd.DataFrame.to_excel is before)"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True)

    assert run.stdout.split()[-1] == "True"
