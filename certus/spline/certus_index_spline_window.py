"""RMSE window of the index spline: what the result shows outside it, and the warm start of a changed configuration."""

from __future__ import annotations

from typing import Any

import numpy as np

from certus.spline.certus_index_spline_config import SplineOptConfig
from certus.spline.certus_index_spline_monotone import physical_nodes_to_x_slice_n, x_slice_n_to_physical_nodes


def reconcile_spline_x_warm_for_config(
    x: np.ndarray,
    sigma_knots: np.ndarray,
    *,
    n_mono_target: tuple[float, float] | None,
    x_encoding_in: str,
    n_mono_band_for_xi_decode: tuple[float, float] | None = None,
) -> np.ndarray:
    """Adapts a loaded ``x`` vector (JSON export, other run) to current mono config."""

    x = np.asarray(x, dtype=np.float64).ravel().copy()

    sk = np.asarray(sigma_knots, dtype=np.float64).ravel()

    K = int(sk.size)

    if x.size != 1 + 2 * K:
        return x

    n_part = x[1 : 1 + K]

    if n_mono_target is not None and x_encoding_in == "n_physical":
        x[1 : 1 + K] = physical_nodes_to_x_slice_n(n_part, sk, n_mono_target)

    elif n_mono_target is None and x_encoding_in == "xi_n_mono":
        band = n_mono_band_for_xi_decode

        if band is not None:
            x[1 : 1 + K] = x_slice_n_to_physical_nodes(n_part, sk, band)

    return x


def _rmse_fit_lambda_inside_mask(
    lam_nm: np.ndarray,
    rmse_fit_lambda_nm: tuple[float, float] | None,
) -> np.ndarray:
    """Boolean mask True on lambda in the RMSE window (all True if no window)."""

    lam = np.asarray(lam_nm, dtype=np.float64).ravel()

    if rmse_fit_lambda_nm is None:
        return np.ones(lam.size, dtype=bool)

    lo = float(min(rmse_fit_lambda_nm[0], rmse_fit_lambda_nm[1]))

    hi = float(max(rmse_fit_lambda_nm[0], rmse_fit_lambda_nm[1]))

    return (lam >= lo) & (lam <= hi) & np.isfinite(lam)


def nan_nk_outside_rmse_lambda_window(
    lam_nm: np.ndarray,
    n_lam: np.ndarray,
    k_lam: np.ndarray,
    rmse_fit_lambda_nm: tuple[float, float] | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Copies n, k with NaN outside the ``rmse_fit_lambda_nm`` band (display / export)."""

    n_out = np.asarray(n_lam, dtype=np.float64).copy()

    k_out = np.asarray(k_lam, dtype=np.float64).copy()

    if rmse_fit_lambda_nm is None:
        return n_out, k_out

    lam = np.asarray(lam_nm, dtype=np.float64).ravel()

    if lam.size != n_out.size or lam.size != k_out.size:
        return n_out, k_out

    ins = _rmse_fit_lambda_inside_mask(lam, rmse_fit_lambda_nm)

    n_out[~ins] = np.nan

    k_out[~ins] = np.nan

    return n_out, k_out


def apply_rmse_fit_window_nk_nan_to_result(
    out: dict[str, Any],
    rmse_fit_lambda_nm: tuple[float, float] | None,
) -> dict[str, Any]:
    """

    Sets n_lam, k_lam (and displayed derived fields) to NaN outside the RMSE window.

    ``t_theo`` / ``r_theo`` remain on the full spectral grid.

    """

    if rmse_fit_lambda_nm is None:
        return out

    lam = np.asarray(out.get("lam_nm"), dtype=np.float64).ravel()

    if not lam.size or "n_lam" not in out or "k_lam" not in out:
        return out

    n_new, k_new = nan_nk_outside_rmse_lambda_window(lam, out["n_lam"], out["k_lam"], rmse_fit_lambda_nm)

    out["n_lam"] = n_new

    out["k_lam"] = k_new

    if "ln_k_lam" in out:
        lk = np.asarray(out["ln_k_lam"], dtype=np.float64).ravel().copy()

        if lk.size == lam.size:
            ins = _rmse_fit_lambda_inside_mask(lam, rmse_fit_lambda_nm)

            lk[~ins] = np.nan

            out["ln_k_lam"] = lk

    # Corridors (profiling on d): mask in the same way as n_lam/k_lam.

    for key in (
        "corridor_n_lo",
        "corridor_n_hi",
        "corridor_k_lo",
        "corridor_k_hi",
        "corridor_reference_n_lam",
        "corridor_reference_k_lam",
        "boot_corridor_n_lo",
        "boot_corridor_n_hi",
        "boot_corridor_k_lo",
        "boot_corridor_k_hi",
        "boot_corridor_L_lo",
        "boot_corridor_L_hi",
    ):
        arr = out.get(key)

        if arr is None:
            continue

        a = np.asarray(arr, dtype=np.float64).ravel().copy()

        if a.size != lam.size:
            continue

        ins = _rmse_fit_lambda_inside_mask(lam, rmse_fit_lambda_nm)

        a[~ins] = np.nan

        out[key] = a

    return out


def snapshot_result_with_rmse_fit_meta(
    cfg: SplineOptConfig,
    d: dict[str, Any],
) -> dict[str, Any]:
    """Copies result + ``rmse_fit_lambda_nm`` key (title / SMART) then masks n,k outside the band."""

    o = dict(d)

    o["rmse_fit_lambda_nm"] = cfg.rmse_fit_lambda_nm

    return apply_rmse_fit_window_nk_nan_to_result(o, cfg.rmse_fit_lambda_nm)
