"""Measured spectra of the index spline: columns, units, substrate names."""

from __future__ import annotations

__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

import numpy as np
import pandas as pd

from certus.core.certus_core import SUBSTRATE_LIST


def _to_fraction_T(y: np.ndarray) -> np.ndarray:

    arr = np.asarray(y, float)

    if float(np.nanmedian(arr)) > 2.5:
        return arr / 100.0

    return arr


def ensure_lam_nm_array(lam: np.ndarray) -> np.ndarray:
    """If max(lambda) < 100, interpret as um and convert to nm (consistent with nm optics)."""

    v = np.asarray(lam, dtype=np.float64).ravel()

    if v.size and float(np.nanmax(v)) < 100.0:
        return (v * 1000.0).astype(np.float64, copy=False)

    return v


def prepare_exp_TR_for_fit(
    lam_nm: np.ndarray,
    n_sub: np.ndarray,
    t_exp: np.ndarray | None,
    r_exp: np.ndarray | None,
    *,
    t_is_ratio: bool,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Applies ``_to_fraction_T`` (% -> fraction if needed). Does not divide by T_sub.

    In ratio mode (``t_is_ratio`` in config), the file already contains the same

    ratio as the model (T_film/bare T_sub, R_film/bare T_sub with backside). A second

    division by T_sub would be an error. ``lam_nm`` / ``n_sub`` remain for calling compatibility.

    """

    _ = lam_nm, n_sub, t_is_ratio

    t_o = (
        None
        if t_exp is None
        else _to_fraction_T(np.asarray(t_exp, dtype=np.float64).ravel()).astype(np.float64, copy=False)
    )

    r_o = (
        None
        if r_exp is None
        else _to_fraction_T(np.asarray(r_exp, dtype=np.float64).ravel()).astype(np.float64, copy=False)
    )

    return t_o, r_o


_LAMBDA_NAMES = (
    "lambda",
    "Lambda",
    "wavelength",
    "Wavelength",
    "Wavelength, nm",
    "wl",
    "WL",
    "nm",
)


def _find_lambda_column(df: pd.DataFrame) -> str | None:

    for name in _LAMBDA_NAMES:
        if name in df.columns:
            return name

    for c in df.columns:
        cl = str(c).strip().lower()

        if "wavelength" in cl or cl.endswith(", nm") or cl == "lambda (nm)":
            return c

    return None


def _find_transmission_column(df: pd.DataFrame, lam_col: str) -> str | None:

    for name in ("T", "t", "Trans", "Transmission", "T_rel", "Tr", "fab1", "FAB1"):
        if name in df.columns and str(name) != lam_col:
            return name

    for c in df.columns:
        if str(c) == lam_col:
            continue

        cl = str(c).lower()

        if "reflect" in cl:
            continue

        if "trans" in cl or cl.startswith("t") or "rel" in cl or cl == "fab1":
            return str(c)

    candidates = [c for c in df.columns if c != lam_col and pd.api.types.is_numeric_dtype(df[c])]

    if len(candidates) == 1:
        return str(candidates[0])

    return None


def normalize_spectrum_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Renames to lambda / T / R for the rest of the pipeline."""

    if df is None or df.empty:
        return df

    out = df.copy()

    lam_c = _find_lambda_column(out)

    if not lam_c:
        numeric_cols = [c for c in out.columns if pd.api.types.is_numeric_dtype(out[c])]
        if numeric_cols:
            lam_c = str(numeric_cols[0])
        elif len(out.columns) >= 1:
            lam_c = str(out.columns[0])
        else:
            raise ValueError("Wavelength column not found (expected e.g. 'lambda', 'Wavelength, nm').")

    if lam_c != "lambda":
        out.rename(columns={lam_c: "lambda"}, inplace=True)

    t_c = _find_transmission_column(out, "lambda")

    if t_c and t_c != "lambda":
        out.rename(columns={t_c: "T"}, inplace=True)

    for rname in ("R", "r", "Reflect", "Reflection"):
        if rname in out.columns and rname != "T":
            out.rename(columns={rname: "R"}, inplace=True)

            break

    if "lambda" not in out.columns:
        raise ValueError("Invalid wavelength or spectrum column after normalization.")

    return out


def substrate_id_from_name(name: str) -> int:

    from certus.core.certus_core import substrate_sellmeier_id

    sid = substrate_sellmeier_id(name)

    if sid is None:
        raise KeyError(name)

    return int(sid)


def allowed_substrate_names() -> list[str]:

    from certus.core.certus_core import substrate_sellmeier_id

    return [n for n in SUBSTRATE_LIST if substrate_sellmeier_id(n) is not None]
