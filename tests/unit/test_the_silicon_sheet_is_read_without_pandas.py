"""Silicon is read at every start, of a window and of a worker process: its sheet must not cost pandas and openpyxl.

Measured on 2026-12-22: 0.59 s for the module, 0.48 s of it for openpyxl, on top of about 1 s for pandas.
"""

from __future__ import annotations

import numpy as np
import openpyxl
import pandas as pd
import pytest

import certus_physics.materials_data as md


def _write(path, header, rows, sheet="Si-substrate"):
    book = openpyxl.Workbook()
    book.active.title = sheet
    for row in [header, *rows]:
        book.active.append(row)
    book.save(path)
    return str(path)


def test_the_direct_reading_gives_the_bits_of_pandas():
    path = md._versioned_si_database_path()
    direct = md._read_plain_si_sheet(path)
    frame = pd.read_excel(path, sheet_name="Si-substrate", engine="openpyxl")

    assert direct is not None
    for got, column in zip(direct, ["WL_nm", "n", "k"], strict=True):
        assert got.dtype == np.float64
        assert np.array_equal(got, frame[column].to_numpy(dtype=np.float64))


def test_the_versioned_database_does_not_go_through_pandas(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("pandas.read_excel called for the versioned silicon sheet")

    monkeypatch.setattr(pd, "read_excel", refuse)

    assert len(md._load_si_from_xlsx(md._versioned_si_database_path())[0]) > 500


@pytest.mark.parametrize(
    ("header", "rows"),
    [
        (["wl", "n", "k"], [[500.0, 4.3, 0.07], [400.0, 5.6, 0.39]]),  # not sorted
        (["wl", "n", "k"], [[400.0, 5.6, 0.39], [450.0, None, 0.1], [500.0, 4.3, 0.07]]),  # a hole
        (["k", "wl", "n"], [[0.39, 400.0, 5.6], [0.07, 500.0, 4.3]]),  # another order
        (["wl", "n"], [[400.0, 5.6], [500.0, 4.3]]),  # no k
    ],
    ids=["not sorted", "hole", "other order", "no k"],
)
def test_any_other_sheet_is_left_to_pandas(tmp_path, header, rows):
    path = _write(tmp_path / "si.xlsx", header, rows)

    assert md._read_plain_si_sheet(path) is None
    wl, n, k = md._load_si_from_xlsx(path)
    assert wl.tolist() == [400.0, 500.0]
    assert n.tolist() == [5.6, 4.3]
    assert k.tolist() == ([0.39, 0.07] if "k" in header else [0.0, 0.0])


def test_a_file_that_is_not_a_workbook_is_left_to_pandas(tmp_path):
    path = tmp_path / "si.xlsx"
    path.write_bytes(b"not a zip")

    assert md._read_plain_si_sheet(str(path)) is None


def test_a_workbook_without_the_sheet_is_left_to_pandas(tmp_path):
    path = _write(tmp_path / "si.xlsx", ["wl", "n", "k"], [[400.0, 5.6, 0.39], [500.0, 4.3, 0.07]], sheet="other")

    assert md._read_plain_si_sheet(path) is None
