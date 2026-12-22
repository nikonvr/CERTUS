"""Tools of the substrate index fit: columns of the table, ranking of the models, run manifest, spline knots."""

__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

import logging
import re
from typing import Any

import numpy as np
import pandas as pd

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, __version__
from certus.core.certus_metrology import ValidationStatus
from certus.core.certus_substrate_helpers import filter_bare_substrate_columns, norm_header
from certus.utils.certus_logging import get_structured_logger
from certus.utils.certus_services import SubstrateIndexRequest, SubstrateIndexService

# The journal of the importing program, tagged: only certus_substrate_ui.main sets it up.
logger = get_structured_logger(logging.getLogger("CERTUS"), run_id=None, app_id="CERTUS_SUBSTRATE_INDEX")


def _substrate_index_norm_header(raw: Any) -> str:

    return norm_header(raw)


def _filter_dataframe_bare_substrate_columns(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str], list[str]]:
    return filter_bare_substrate_columns(df)


def _classify_substrate_index_columns(columns: Any) -> dict[str, list]:
    """Classifies measurement columns by n(lambda) calculation type."""

    groups: dict[str, list[Any]] = {
        "t_2f": [],
        "r_2f": [],
        "r45s_1f": [],
        "r45p_1f": [],
        "r45s_2f": [],
        "r45p_2f": [],
    }

    for col in columns:
        s = _substrate_index_norm_header(col)

        if not s:
            continue

        has_45s = "45s" in s or "45 s" in s

        has_45p = "45p" in s or "45 p" in s

        has_rnu = "rnu" in s

        has_tnu = "tnu" in s

        is_sapphire = bool(re.search(r"\b(sapphire|saphir|al2o3)\b", s))

        starts_r = bool(re.match(r"^\s*r\b", s))

        starts_t = bool(re.match(r"^\s*t\b", s))

        is_2f = bool(re.search(r"\b2\s*f\b|\b2\s*faces?\b|\b2faces?\b", s) or "2f" in s)

        if has_rnu and has_45s:
            groups["r45s_2f" if is_2f else "r45s_1f"].append(col)

            continue

        if has_rnu and has_45p:
            groups["r45p_2f" if is_2f else "r45p_1f"].append(col)

            continue

        # Other "45" columns are out of scope for this module.

        if "45" in s:
            continue

        if has_tnu and is_2f:
            groups["t_2f"].append(col)

            continue

        if has_rnu and is_2f:
            groups["r_2f"].append(col)

            continue

        # Fallback lab export: "R ... sapphire ..." / "T ... sapphire ..."

        # (bare substrate columns without explicit nu/rnu/tnu tag).

        if is_sapphire and not (has_45s or has_45p):
            if starts_t:
                groups["t_2f"].append(col)

                continue

            if starts_r:
                groups["r_2f"].append(col)

    return groups


SUBSTRATE_INDEX_MODELS: tuple[tuple[str, str], ...] = (
    ("polynomial", "Polynomial"),
    ("sellmeier3poles", "Sellmeier 3-poles"),
    ("spline_adaptive", "Spline n (B-spline LSQ)"),
)


SUBSTRATE_INDEX_RMSE_BAD_RATIO = 1.10


MODEL_SELECT_MONO_WEIGHT = 0.04


MODEL_SELECT_PRIOR_WEIGHT = 0.35


def _rmse_is_best_fit(v: float, best_v: float) -> bool:

    return bool(np.isfinite(v) and np.isfinite(best_v) and abs(v - best_v) <= 1.0e-9 * max(1.0, abs(best_v)))


def _rmse_is_bad_vs_best(v: float, best_v: float) -> bool:

    if not np.isfinite(v):
        return True

    if not np.isfinite(best_v):
        return False

    if _rmse_is_best_fit(v, best_v):
        return False

    return bool(v > float(best_v) * SUBSTRATE_INDEX_RMSE_BAD_RATIO)


def _substrate_index_models_ordered_by_rmse(rms_by_label: dict[str, float]) -> list[tuple[str, str]]:
    """For a substrate column: order of laws by increasing RMSE (non-finite last; ties -> SUBSTRATE_INDEX_MODELS order)."""

    items = list(SUBSTRATE_INDEX_MODELS)

    def sort_key(idx: int) -> tuple:

        _mk, mlabel = items[idx]

        v = float(rms_by_label.get(mlabel, float("nan")))

        if np.isfinite(v):
            return (0, v, idx)

        return (1, 0.0, idx)

    return [items[i] for i in sorted(range(len(items)), key=sort_key)]


_N_SUBSTRATE_MODELS = len(SUBSTRATE_INDEX_MODELS)


def _rms_triplet(rms_by_label: dict[str, float]) -> list[float]:

    return [float(rms_by_label.get(ml, float("nan"))) for _, ml in SUBSTRATE_INDEX_MODELS]


def _best_finite_rmse_from_triplet(mv: list[float]) -> float:

    finite = [v for v in mv if np.isfinite(v)]

    return min(finite) if finite else float("nan")


def _bad_model_labels(rms_by_label: dict[str, float]) -> set[str]:

    mv = _rms_triplet(rms_by_label)

    best = _best_finite_rmse_from_triplet(mv)

    return {SUBSTRATE_INDEX_MODELS[j][1] for j in range(_N_SUBSTRATE_MODELS) if _rmse_is_bad_vs_best(mv[j], best)}


def _rank_models_by_selection_score(
    score_m: dict[str, float],
    rms_m: dict[str, float],
    by_model: dict[str, np.ndarray],
    fit_mask: np.ndarray,
) -> tuple[str, float, float, list[tuple[str, float]]]:
    """Return best label and ranked scores using score, RMSE, and complexity tie-breakers."""

    fit_mask = np.asarray(fit_mask, dtype=bool)
    candidates: list[tuple[str, float, float, int]] = []

    for _mk, mlabel in SUBSTRATE_INDEX_MODELS:
        sc = float(score_m.get(mlabel, float("inf")))
        rm = float(rms_m.get(mlabel, float("inf")))
        arr = by_model.get(mlabel)
        if arr is None:
            complexity = 999
        else:
            complexity = int(np.count_nonzero(np.isfinite(np.asarray(arr, dtype=np.float64)[fit_mask])))
        candidates.append((mlabel, sc, rm, complexity))

    ranked = sorted(
        candidates,
        key=lambda t: (
            not np.isfinite(t[1]),
            t[1],
            not np.isfinite(t[2]),
            t[2],
            t[3],
            t[0],
        ),
    )

    ranked_scores = [(lab, float(sc)) for lab, sc, _rm, _cx in ranked]
    best_lab, best_score, best_rmse, _cx = ranked[0]
    return best_lab, float(best_score), float(best_rmse), ranked_scores


def _fit_summary_line(
    col_name: str,
    best_lab: str,
    best_score: float,
    best_rmse: float,
    best_value_at_idx: float,
) -> str:
    """Compact human-readable summary for logs and debug trace."""

    return (
        f"Fit column done: {col_name!s} | best={best_lab} | score={float(best_score):.6g} | "
        f"rmse_fit={float(best_rmse) if np.isfinite(best_rmse) else float('nan'):.6g} | "
        f"n@4500={float(best_value_at_idx):.6f}"
    )


def _build_substrate_manifest(
    service: SubstrateIndexService,
    *,
    wl_min_fit: float,
    wl_max_fit: float,
    sellmeier_log_l1l2: bool,
    warnings_list: list[str],
    status_val: ValidationStatus,
    source_path: str,
    rmse_row: dict[str, dict[str, float]],
) -> dict | None:
    """Best-effort manifest creation for downstream export."""

    try:
        req = SubstrateIndexRequest(
            config={
                "wl_min_fit": float(wl_min_fit),
                "wl_max_fit": float(wl_max_fit),
                "sellmeier_log_l1l2": bool(sellmeier_log_l1l2),
            },
            source_paths=[p for p in (str(source_path or "").strip(),) if p],
            seed=12345,
            app_id="CERTUS_SUBSTRATE_INDEX",
            app_version=__version__,
            warnings=list(warnings_list),
            status=status_val,
        )
        return service.fit(req).manifest.to_dict()
    except NUMERICAL_FAULT_EXCEPTIONS as exc:
        logger.warning("SUBSTRATE manifest generation failed: %s", exc)
        return None


def _substrate_manifest_service(rmse_row: dict[str, dict[str, float]], wl_min_fit: float, wl_max_fit: float) -> SubstrateIndexService:
    """Create the thin service wrapper used for manifest generation."""

    return SubstrateIndexService(
        runner=lambda _cfg: {
            "rmse_row": rmse_row,
            "fit_window_nm": [float(wl_min_fit), float(wl_max_fit)],
        }
    )


def _synthesize_validation_status(n_fit_meta: dict[str, dict[str, dict]]) -> tuple[str, list[str]]:
    """Build a lightweight validation summary from fit metadata."""

    warn_list: list[str] = []
    for _by_model in n_fit_meta.values():
        for _model_name, _meta in _by_model.items():
            _src = str((_meta or {}).get("source") or "")
            if _src.startswith("skipped-"):
                warn_list.append(f"{_model_name}: fit skipped ({_src})")

    return ("WARNING_UNCERTAINTY_NOT_COMPUTED" if warn_list else "OK"), warn_list


def _finalize_substrate_run(
    *,
    wl_min_fit: float,
    wl_max_fit: float,
    rmse_row: dict[str, dict[str, float]],
    source_path: str,
    status_val: ValidationStatus,
    warnings_list: list[str],
    sellmeier_log_l1l2: bool,
) -> dict | None:
    """Create manifest in one place with explicit run settings."""

    svc = _substrate_manifest_service(rmse_row, wl_min_fit, wl_max_fit)
    return _build_substrate_manifest(
        svc,
        wl_min_fit=float(wl_min_fit),
        wl_max_fit=float(wl_max_fit),
        sellmeier_log_l1l2=bool(sellmeier_log_l1l2),
        warnings_list=list(warnings_list),
        status_val=status_val,
        source_path=source_path,
        rmse_row=rmse_row,
    )


def _align_xy_lengths(x: np.ndarray, y: np.ndarray, *, label: str = "") -> tuple[np.ndarray, np.ndarray]:
    x = np.asarray(x, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64)
    if y.ndim == 1:
        y = y.reshape(1, -1)
    if y.ndim != 2:
        raise ValueError(f"{label}: expected 1D/2D spectral data, got shape={y.shape}")
    n = min(int(x.size), int(y.shape[-1]))
    if n < 5:
        raise ValueError(f"{label}: not enough aligned points (x={x.size}, y={y.shape[-1]})")
    if x.size != n or y.shape[-1] != n:
        logger.warning(
            "Aligning lengths for %s: x=%d y=%d -> %d",
            label or "spectrum",
            int(x.size),
            int(y.shape[-1]),
            n,
        )
    return x[:n], y[..., :n]


def _linear_extrap_exterior(
    out: np.ndarray,
    x: np.ndarray,
    lo: float,
    hi: float,
    y_lo: float,
    slope_lo: float,
    y_hi: float,
    slope_hi: float,
) -> None:
    """Completes `out` outside [lo,hi] by tangents at the edges (x already filtered internally by the caller)."""

    m_l = x < lo

    m_r = x > hi

    if np.any(m_l):
        xl = x[m_l]

        out[m_l] = y_lo + slope_lo * (xl - lo)

    if np.any(m_r):
        xr = x[m_r]

        out[m_r] = y_hi + slope_hi * (xr - hi)


def _index_spline_ensure_strictly_increasing(knot_lam_um: np.ndarray, min_gap: float = 1e-9) -> np.ndarray:

    out = np.asarray(knot_lam_um, dtype=np.float64).copy()

    for i in range(1, len(out)):
        if out[i] <= out[i - 1]:
            out[i] = out[i - 1] + min_gap

    return out


def _index_spline_merge_closest_knot_pair(knot_lam_um: np.ndarray, n_knot: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Reduces a knot by merging the closest consecutive pair in lambda (like IR / Phase 2.3)."""

    n = len(knot_lam_um)

    if n <= 2:
        return knot_lam_um.copy(), n_knot.copy()

    gaps = np.diff(knot_lam_um)

    i_merge = int(np.argmin(gaps))

    lam_new = np.concatenate(
        [
            knot_lam_um[:i_merge],
            [(knot_lam_um[i_merge] + knot_lam_um[i_merge + 1]) * 0.5],
            knot_lam_um[i_merge + 2 :],
        ]
    )

    n_new = np.concatenate(
        [
            n_knot[:i_merge],
            [(n_knot[i_merge] + n_knot[i_merge + 1]) * 0.5],
            n_knot[i_merge + 2 :],
        ]
    )

    return lam_new, n_new


def _index_pack_bspline_lsq(spl: Any, lo_um: float, hi_um: float) -> np.ndarray:
    """Serializes least squares B-spline: [4, k, lambdamin_nm, lambdamax_nm, nt, t_nm..., nc, c...]."""

    t_um = np.asarray(spl.t, dtype=np.float64).ravel()

    c = np.asarray(spl.c, dtype=np.float64).ravel()

    k = int(spl.k)

    t_nm = t_um * 1000.0

    head = np.asarray(
        [
            4.0,
            float(k),
            float(min(lo_um, hi_um) * 1000.0),
            float(max(lo_um, hi_um) * 1000.0),
            float(t_nm.size),
        ],
        dtype=np.float64,
    )

    nc_hdr = np.asarray([float(c.size)], dtype=np.float64)

    return np.concatenate([head, t_nm, nc_hdr, c], dtype=np.float64)
