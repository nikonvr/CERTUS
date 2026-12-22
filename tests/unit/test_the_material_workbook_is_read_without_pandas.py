"""The material workbook read at every start of STRAT and FIELD gives, without pandas, the tables pandas gave."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

import certus.utils.certus_strat_db as strat_db
from certus.utils.certus_plain_xlsx import read_plain_sheets

DATABASE = Path(__file__).resolve().parents[2] / "example" / "database_index" / "indices.xlsx"


def _materials(monkeypatch, path, *, plain: bool):
    with monkeypatch.context() as patched:
        if plain:
            patched.setattr(pd, "read_excel", lambda *_a, **_k: pytest.fail("pandas was called"))
        else:
            patched.setattr(strat_db, "_read_plain_materials", lambda _path: None)
        base = strat_db.RobustMaterialDatabase(str(path))
    return {name: base.materials[name] for name in list(base.materials)}


def _same(a, b) -> bool:
    return list(a) == list(b) and all(np.array_equal(a[m][c], b[m][c]) and a[m][c].dtype == b[m][c].dtype for m in a for c in ("wl", "n", "k"))


def _write(path, sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def test_the_versioned_database_is_the_same_to_the_bit(monkeypatch):
    plain, former = _materials(monkeypatch, DATABASE, plain=True), _materials(monkeypatch, DATABASE, plain=False)

    assert len(plain) == 17
    assert _same(plain, former)


def test_headers_written_by_excel_and_rows_out_of_order(monkeypatch, tmp_path):
    path = _write(tmp_path / "m.xlsx", {
        "header": [["Lambda (nm)", "n", "k"], [900, 1.45, 0], [400, 1.47, 1e-5], [600, 1.46, 0]],
        "bare": [[700.5, 2.2, 0.1], [500.25, 2.3, 0.2], [600, 2.25, 0.3]],
    })
    plain, former = _materials(monkeypatch, path, plain=True), _materials(monkeypatch, path, plain=False)

    assert _same(plain, former)
    assert plain["bare"]["wl"].tolist() == [500.25, 600.0, 700.5]


@pytest.mark.parametrize(
    "rows",
    [
        [["wl", "n", "k"], [0.4, 1.47, 0.0], [0.9, 1.45, 0.0]],  # micrometres: converted with a warning
        [["wl", "k", "n"], [400, 0.0, 1.47], [900, 0.0, 1.45]],  # another order
        [["wl", "n"], [400, 1.47], [900, 1.45]],  # two columns
        [["wl", "n", "k"], [400, 1.47, None], [900, 1.45, 0.0]],  # a hole
        [["wl", "n", "k"], [400, 1.47, "x"], [900, 1.45, 0.0]],  # a text among the numbers
        [["wl", "n", "k"], [400, 1.47, 0.0], [400, 1.48, 0.0], [900, 1.45, 0.0]],  # a wavelength twice
    ],
    ids=["micrometres", "other order", "two columns", "hole", "text", "twice"],
)
def test_any_other_workbook_is_left_to_pandas(monkeypatch, tmp_path, caplog, rows):
    path = _write(tmp_path / "m.xlsx", {"odd": rows})

    assert strat_db._read_plain_materials(path) is None
    with caplog.at_level(logging.WARNING):
        former = _materials(monkeypatch, path, plain=False)
    assert former["odd"]["wl"][0] == 400.0


def test_a_missing_sheet_and_a_file_that_is_not_a_workbook(tmp_path):
    path = _write(tmp_path / "m.xlsx", {"a": [[400, 1.0, 0.0], [500, 1.1, 0.0]]})
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a zip")

    assert list(read_plain_sheets(path, only="a")) == ["a"]
    assert read_plain_sheets(path, only="b") is None
    assert read_plain_sheets(broken) is None
    assert read_plain_sheets(tmp_path / "absent.xlsx") is None
