"""Read plain tables of numbers from a workbook without pandas nor openpyxl.

The material tables are read at every start, of a window and of a worker process. pandas with openpyxl cost those starts
one to two seconds (2026-12-22) for sheets of three columns. An .xlsx file is a zip of XML: this reader takes a sheet of
full rows of numbers under an optional row of texts, and gives up on everything else, which stays with pandas.

Nothing here imports the rest of CERTUS, so that any layer can use it.
"""

from __future__ import annotations

import os
import zipfile
from xml.etree import ElementTree

import numpy as np

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

PlainSheet = tuple[list[str] | None, np.ndarray]


class _NotPlain(Exception):
    """The sheet holds something else than a table of numbers under an optional row of texts."""


def _texts(row: list, shared: list[str]) -> list[str] | None:
    """The texts of a header row, or None for a row of numbers."""
    kinds = {cell.get("t", "n") for cell in row}
    if kinds == {"n"}:
        return None
    if kinds == {"inlineStr"}:
        return ["".join(t.text or "" for t in cell.iter(f"{_NS}t")) for cell in row]
    if kinds == {"s"}:
        return [shared[int(cell.findtext(f"{_NS}v", ""))] for cell in row]
    raise _NotPlain


def _table(xml: bytes, shared: list[str], columns: str) -> PlainSheet:
    rows = [list(row) for row in ElementTree.fromstring(xml).iter(f"{_NS}row")]
    if not rows:
        raise _NotPlain
    for i, row in enumerate(rows, start=1):
        if [cell.get("r") for cell in row] != [f"{c}{i}" for c in columns]:
            raise _NotPlain  # a hole, another column, a skipped row
    header = _texts(rows[0], shared)
    body = rows if header is None else rows[1:]
    if len(body) < 2 or any(cell.get("t", "n") != "n" for row in body for cell in row):
        raise _NotPlain
    data = np.array([[float(cell.findtext(f"{_NS}v", "")) for cell in row] for row in body], dtype=np.float64)
    if not np.all(np.isfinite(data)):
        raise _NotPlain
    return header, data


def read_plain_sheets(path: str | os.PathLike[str], only: str | None = None, columns: str = "ABC") -> dict[str, PlainSheet] | None:
    """`{sheet: (header or None, rows x columns)}` in the order of the workbook, or None as soon as one sheet is not plain.

    `only` reads that sheet alone (None when it is missing). The numbers are the ones openpyxl gives, to the bit.
    """
    try:
        with zipfile.ZipFile(path) as book:
            members = set(book.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in members:
                items = ElementTree.fromstring(book.read("xl/sharedStrings.xml")).iter(f"{_NS}si")
                shared = ["".join(t.text or "" for t in item.iter(f"{_NS}t")) for item in items]
            targets = {r.get("Id"): r.get("Target", "") for r in ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))}
            out: dict[str, PlainSheet] = {}
            for sheet in ElementTree.fromstring(book.read("xl/workbook.xml")).iter(f"{_NS}sheet"):
                name = sheet.get("name", "")
                if only is not None and name != only:
                    continue
                target = targets[sheet.get(_REL_ID)]
                out[name] = _table(book.read(target.lstrip("/") if target.startswith("/") else f"xl/{target}"), shared, columns)
    except (_NotPlain, OSError, zipfile.BadZipFile, KeyError, IndexError, ValueError, ElementTree.ParseError):
        return None
    return out or None
