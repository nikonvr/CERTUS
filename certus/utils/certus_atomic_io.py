"""Write a file so that it is either the old one or the complete new one, never half of one.

An export that dies in the middle (a full disk, an exception in the writer, the process killed) used to leave a truncated
file at the very path the user had chosen, over the copy that was there. `atomic_open` writes to a sibling temporary file
and moves it over the target only when the `with` block has ended without an error: `os.replace` is atomic on one
volume, on Windows as on POSIX, and the temporary file lives next to the target for that reason.

Nothing here imports the rest of CERTUS, so that any layer can use it.
"""

from __future__ import annotations

import contextlib
import logging
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

_WRITE_MODES = ("w", "wb")


@contextlib.contextmanager
def atomic_open(
    path: str | os.PathLike[str],
    mode: str = "w",
    *,
    encoding: str | None = "utf-8",
    newline: str | None = None,
) -> Iterator[IO[Any]]:
    """`open(path, mode)` for writing ("w" or "wb"), with the guarantee above.

    On an error inside the block, or when the file cannot be moved over the target, the target is left as it was and the
    temporary file is removed; the error goes on its way. `encoding` and `newline` are those of `open` (ignored in binary).
    """
    if mode not in _WRITE_MODES:
        raise ValueError(f"atomic_open writes whole files: mode must be one of {_WRITE_MODES}, not {mode!r}")
    target = Path(path)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    binary = "b" in mode
    try:
        with open(temporary, mode, encoding=None if binary else encoding, newline=None if binary else newline) as handle:
            yield handle
            handle.flush()
            with contextlib.suppress(OSError):  # a file system without fsync is not a reason to lose the export
                os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def _clean_and_truncate_df_for_excel(df: pd.DataFrame) -> pd.DataFrame:
    """Truncate cell contents to Excel's limit of 32767 characters to avoid UserWarning."""
    import pandas as pd

    needs_cleaning = False
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            continue
        for val in df[col]:
            if val is None or pd.isna(val):
                continue
            if isinstance(val, str):
                if len(val) > 32750:
                    needs_cleaning = True
                    break
            else:
                try:
                    if len(str(val)) > 32750:
                        needs_cleaning = True
                        break
                except Exception:
                    logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        if needs_cleaning:
            break

    if not needs_cleaning:
        return df

    df = df.copy()
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            continue

        def truncate_val(val):
            if val is None or pd.isna(val):
                return val
            if isinstance(val, str):
                if len(val) > 32750:
                    return val[:32750] + "..."
            else:
                s = str(val)
                if len(s) > 32750:
                    return s[:32750] + "..."
            return val

        df[col] = df[col].apply(truncate_val)
    return df


def excel_writer(target: Any, engine: str = "openpyxl", **kwargs: Any) -> pd.ExcelWriter:
    """`pd.ExcelWriter`, whose sheets then hold no cell beyond Excel's limit: every Excel export of CERTUS opens here.

    The first call makes `DataFrame.to_excel` truncate such cells. That used to be done when `certus_data` was imported,
    which loaded pandas at every start (2026-12-22).
    """
    import pandas as pd

    original = pd.DataFrame.to_excel
    if not getattr(original, "certus_truncates", False):

        def to_excel_truncated(self: pd.DataFrame, *args: Any, **kw: Any) -> None:
            return original(_clean_and_truncate_df_for_excel(self), *args, **kw)

        to_excel_truncated.certus_truncates = True  # type: ignore[attr-defined]
        pd.DataFrame.to_excel = to_excel_truncated
    return pd.ExcelWriter(target, engine=engine, **kwargs)


@contextlib.contextmanager
def atomic_excel_writer(path: str | os.PathLike[str], engine: str = "openpyxl", **kwargs: Any) -> Iterator[Any]:
    """`pd.ExcelWriter(path)` written through `atomic_open`: an Excel export is either the old file or the complete new
    one. The Excel exports wrote straight to the target, unlike the HTML ones (audit 2026-11-15, L4-m6, L5-m4)."""
    with atomic_open(path, "wb") as handle, excel_writer(handle, engine=engine, **kwargs) as writer:
        yield writer


def atomic_save_workbook(workbook: Any, path: str | os.PathLike[str]) -> None:
    """`workbook.save(path)` for an openpyxl workbook, through `atomic_open`."""
    with atomic_open(path, "wb") as handle:
        workbook.save(handle)
