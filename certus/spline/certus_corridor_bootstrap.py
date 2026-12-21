import logging

import numpy as np

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, Any
from certus.spline.certus_corridor_config import (
    _LOG_PREFIX,
    ProfileCorridorConfig,
    SplineOptConfig,
)
from certus.spline.certus_corridor_utils import quick_pwlnk_refit_result_dict

log = logging.getLogger('CERTUS')

def _bootstrap_single_replicate(
    cfg_b: SplineOptConfig,
    base_result: dict,
    *,
    pconf: ProfileCorridorConfig,
    qref: int,
    lam: np.ndarray,
    log_run_1based: int | None = None,
) -> dict[str, Any]:
    """Run profiling + quick refit for one draw (cfg_b); structured return for aggregation."""

    lam = np.asarray(lam, dtype=np.float64).ravel()

    out: dict[str, Any] = {"status": "exception", "nvalid": 0}

    try:
        base_for: dict[str, Any] = base_result

        if int(qref) > 0:
            br = quick_pwlnk_refit_result_dict(cfg_b, base_result, maxfun=int(qref))

            if br is not None:
                base_for = br

        from certus.spline.spline_profile_corridors import compute_profiled_corridors_by_d
        extra = compute_profiled_corridors_by_d(cfg_b, base_for, pconf=pconf, log_coaching=False)

    except NUMERICAL_FAULT_EXCEPTIONS:
        if log_run_1based is not None:
            log.exception("%s [BOOT] failed run=%d", _LOG_PREFIX, int(log_run_1based))

        else:
            log.exception("%s [BOOT] internal run failed", _LOG_PREFIX)

        return out

    d_int = extra.get("profile_d_interval_nm", None)

    out["nvalid"] = int(np.asarray(extra.get("profile_d_values_nm", [])).size)

    if not (isinstance(d_int, (tuple, list)) and len(d_int) == 2):
        out["status"] = "bad_interval"

        return out

    try:
        dlo = float(d_int[0])

        dhi = float(d_int[1])

    except TypeError, ValueError:
        out["status"] = "bad_interval"

        return out

    n_lo = np.asarray(extra.get("corridor_n_lo", []), dtype=np.float64).ravel()

    n_hi = np.asarray(extra.get("corridor_n_hi", []), dtype=np.float64).ravel()

    k_lo = np.asarray(extra.get("corridor_k_lo", []), dtype=np.float64).ravel()

    k_hi = np.asarray(extra.get("corridor_k_hi", []), dtype=np.float64).ravel()

    if not (n_lo.size == lam.size == n_hi.size == k_lo.size == k_hi.size):
        out["status"] = "shape"

        return out

    out["status"] = "ok"

    out["dlo"] = dlo

    out["dhi"] = dhi

    out["n_lo"] = n_lo

    out["n_hi"] = n_hi

    out["k_lo"] = k_lo

    out["k_hi"] = k_hi

    return out
def _bootstrap_pool_entry(payload: tuple[Any, ...]) -> tuple[int, dict[str, Any]]:
    """ProcessPoolExecutor entry point (picklable, module level)."""

    b, cfg_b, base_result, pconf, qref, lam = payload

    r = _bootstrap_single_replicate(
        cfg_b,
        base_result,
        pconf=pconf,
        qref=int(qref),
        lam=lam,
        log_run_1based=int(b) + 1,
    )

    return int(b), r
def _resample_residuals_block(e: np.ndarray, block_len: int, rng: np.random.Generator) -> np.ndarray:
    """Moving-block bootstrap resample of residuals (wrap-around)."""

    ee = np.asarray(e, dtype=np.float64).ravel()
    n = int(ee.size)
    if n == 0:
        return ee.copy()
    L = int(max(1, min(block_len, n)))
    if L == 1:
        idx = rng.integers(0, n, size=n, endpoint=False)
        return ee[idx]
    n_blocks = int(np.ceil(n / L))
    starts = rng.integers(0, n, size=n_blocks, endpoint=False)
    out = np.empty(n_blocks * L, dtype=np.float64)
    pos = 0
    for s in starts:
        j = (s + np.arange(L)) % n
        out[pos : pos + L] = ee[j]
        pos += L
    return out[:n]


def _bootstrap_noisy_data(
    cfg: SplineOptConfig,
    *,
    mode: str,
    t0: np.ndarray | None,
    r0: np.ndarray | None,
    hetero_param: bool,
    sigma_T_full: np.ndarray | None,
    sigma_R_full: np.ndarray | None,
    sig_t: float,
    sig_r: float,
    t_th0: np.ndarray | None,
    r_th0: np.ndarray | None,
    eT0: np.ndarray | None,
    eR0: np.ndarray | None,
    blk: int,
    rng: np.random.Generator,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """One synthetic (T, R) dataset: Gaussian noise (parametric) or resampled residuals (residual)."""
    from certus.spline.spline_objective import _spline_objective_lam_mask

    t_b = None

    r_b = None

    if mode == "parametric":
        mobj = _spline_objective_lam_mask(cfg)

        if t0 is not None:
            t_b = t0.copy()

            if hetero_param:
                idx_t = mobj & np.isfinite(t_b)

                if np.any(idx_t):
                    stv = (
                        sigma_T_full[idx_t]
                        if sigma_T_full is not None
                        else np.full(int(np.count_nonzero(idx_t)), float(sig_t), dtype=np.float64)
                    )

                    t_b[idx_t] = t_b[idx_t] + rng.normal(0.0, stv, size=int(np.count_nonzero(idx_t)))

            else:
                m = np.isfinite(t_b)

                if np.any(m):
                    t_b[m] = t_b[m] + rng.normal(0.0, float(sig_t), size=int(np.count_nonzero(m)))

        if r0 is not None:
            r_b = r0.copy()

            if hetero_param:
                idx_r = mobj & np.isfinite(r_b)

                if np.any(idx_r):
                    srv = (
                        sigma_R_full[idx_r]
                        if sigma_R_full is not None
                        else np.full(int(np.count_nonzero(idx_r)), float(sig_r), dtype=np.float64)
                    )

                    r_b[idx_r] = r_b[idx_r] + rng.normal(0.0, srv, size=int(np.count_nonzero(idx_r)))

            else:
                m = np.isfinite(r_b)

                if np.any(m):
                    r_b[m] = r_b[m] + rng.normal(0.0, float(sig_r), size=int(np.count_nonzero(m)))

    else:
        if t0 is not None and t_th0 is not None and eT0 is not None:
            t_b = t0.copy()

            m = np.isfinite(t_b) & np.isfinite(t_th0)

            e_star = _resample_residuals_block(eT0, blk, rng)

            t_b[m] = t_th0[m] + e_star[: int(np.count_nonzero(m))]

        if r0 is not None and r_th0 is not None and eR0 is not None:
            r_b = r0.copy()

            m = np.isfinite(r_b) & np.isfinite(r_th0)

            e_star = _resample_residuals_block(eR0, blk, rng)

            r_b[m] = r_th0[m] + e_star[: int(np.count_nonzero(m))]

    return t_b, r_b


def _bootstrap_run_replicates(
    replicates: list[tuple[int, SplineOptConfig]],
    *,
    base_result: dict,
    pconf: ProfileCorridorConfig,
    qref: int,
    lam: np.ndarray,
    nw: int,
    B: int,
    run_replicate: Any,
) -> tuple[dict[int, dict[str, Any]], int]:
    """Run the replicates in a process pool when asked, else (or on failure) in sequence.

    Returns (results by replicate index, effective number of workers).
    """
    boot_workers_effective = 1

    batch_out: dict[int, dict[str, Any]] = {}

    use_parallel = nw > 1 and B > 1

    if use_parallel:
        try:
            from concurrent.futures import ProcessPoolExecutor, as_completed

            n_proc = int(min(nw, B))

            with ProcessPoolExecutor(max_workers=n_proc) as ex:
                futs = {
                    ex.submit(
                        _bootstrap_pool_entry,
                        (b, cfg_b, base_result, pconf, qref, lam),
                    ): int(b)
                    for b, cfg_b in replicates
                }

                for fut in as_completed(futs):
                    bi, r = fut.result()

                    batch_out[int(bi)] = r

            boot_workers_effective = n_proc

        except NUMERICAL_FAULT_EXCEPTIONS:
            log.exception("%s [BOOT] parallel failed - sequential fallback.", _LOG_PREFIX)

            use_parallel = False

            batch_out.clear()

    if not use_parallel or len(batch_out) != B:
        if use_parallel and len(batch_out) != B:
            log.warning("%s [BOOT] incomplete parallel results - sequential fallback.", _LOG_PREFIX)

        batch_out = {}

        for b, cfg_b in replicates:
            batch_out[int(b)] = run_replicate(
                cfg_b,
                base_result,
                pconf=pconf,
                qref=qref,
                lam=lam,
                log_run_1based=int(b) + 1,
            )

        boot_workers_effective = 1

    return batch_out, boot_workers_effective


def _bootstrap_collect(
    batch_out: dict[int, dict[str, Any]],
    B: int,
    *,
    d_lo_list: list[float],
    d_hi_list: list[float],
    n_lo_list: list[np.ndarray],
    n_hi_list: list[np.ndarray],
    k_lo_list: list[np.ndarray],
    k_hi_list: list[np.ndarray],
    run_b: list[int],
    run_ok: list[int],
    run_dlo: list[float],
    run_dhi: list[float],
    run_nvalid: list[int],
) -> int:
    """Append each replicate's bounds and envelopes to the lists, in replicate order; returns the valid count."""
    n_ok = 0

    for b in range(B):
        r = batch_out[int(b)]

        st = str(r.get("status", "exception"))

        run_b.append(int(b))

        if st == "ok":
            d_lo_list.append(float(r["dlo"]))

            d_hi_list.append(float(r["dhi"]))

            n_lo_list.append(np.asarray(r["n_lo"], dtype=np.float64).ravel())

            n_hi_list.append(np.asarray(r["n_hi"], dtype=np.float64).ravel())

            k_lo_list.append(np.asarray(r["k_lo"], dtype=np.float64).ravel())

            k_hi_list.append(np.asarray(r["k_hi"], dtype=np.float64).ravel())

            n_ok += 1

            run_ok.append(1)

            run_dlo.append(float(r["dlo"]))

            run_dhi.append(float(r["dhi"]))

            run_nvalid.append(int(r.get("nvalid", 0)))

        else:
            run_ok.append(0)

            run_dlo.append(float("nan"))

            run_dhi.append(float("nan"))

            run_nvalid.append(int(r.get("nvalid", 0)))

        if (b + 1) % max(1, B // 10) == 0:
            log.info("%s [BOOT] progress %d/%d | ok=%d", _LOG_PREFIX, int(b + 1), int(B), int(n_ok))

    return n_ok

def _bootstrap_bands_result(
    *,
    d_lo_list: list[float],
    d_hi_list: list[float],
    n_lo_list: list[np.ndarray],
    n_hi_list: list[np.ndarray],
    k_lo_list: list[np.ndarray],
    k_hi_list: list[np.ndarray],
    q_lo: float,
    q_hi: float,
    B: int,
    n_ok: int,
    seed: int,
    p: float,
    sig_t: float,
    sig_r: float,
    mode: str,
    blk: int,
    run_b: list[int],
    run_ok: list[int],
    run_dlo: list[float],
    run_dhi: list[float],
    run_nvalid: list[int],
    qref: int,
    hetero_param: bool,
    boot_workers_effective: int,
) -> dict[str, Any]:
    """Percentile bands of the valid replicates and the result dict of the bootstrap."""
    d_lo_a = np.asarray(d_lo_list, dtype=np.float64)

    d_hi_a = np.asarray(d_hi_list, dtype=np.float64)

    n_lo_a = np.stack(n_lo_list, axis=0)

    n_hi_a = np.stack(n_hi_list, axis=0)

    k_lo_a = np.stack(k_lo_list, axis=0)

    k_hi_a = np.stack(k_hi_list, axis=0)

    # Percentile bands: aggregate envelopes (lo/hi) from each run.

    # For k, compute quantiles in ln(k) space (better numerical stability), then map back to k.

    boot_n_lo = np.nanquantile(n_lo_a, q_lo, axis=0)

    boot_n_hi = np.nanquantile(n_hi_a, q_hi, axis=0)

    L_lo_a = np.log(np.maximum(k_lo_a, 1e-300))

    L_hi_a = np.log(np.maximum(k_hi_a, 1e-300))

    boot_L_lo = np.nanquantile(L_lo_a, q_lo, axis=0)

    boot_L_hi = np.nanquantile(L_hi_a, q_hi, axis=0)

    boot_k_lo = np.exp(boot_L_lo)

    boot_k_hi = np.exp(boot_L_hi)

    out = {
        "boot_enabled": True,
        "boot_n": int(B),
        "boot_n_ok": int(n_ok),
        "boot_seed": int(seed),
        "boot_percentile": float(p),
        "boot_q_lo": float(q_lo),
        "boot_q_hi": float(q_hi),
        "boot_sigma_t": float(sig_t),
        "boot_sigma_r": float(sig_r),
        "boot_mode": str(mode),
        "boot_block_len": int(blk),
        "boot_runs_b": np.asarray(run_b, dtype=np.int64),
        "boot_runs_ok": np.asarray(run_ok, dtype=np.int64),
        "boot_runs_d_lo_nm": np.asarray(run_dlo, dtype=np.float64),
        "boot_runs_d_hi_nm": np.asarray(run_dhi, dtype=np.float64),
        "boot_runs_n_valid": np.asarray(run_nvalid, dtype=np.int64),
        "boot_d_lo_samples_nm": d_lo_a,
        "boot_d_hi_samples_nm": d_hi_a,
        "boot_d_lo_q_nm": float(np.nanquantile(d_lo_a, q_lo)),
        "boot_d_hi_q_nm": float(np.nanquantile(d_hi_a, q_hi)),
        "boot_corridor_n_lo": np.asarray(boot_n_lo, dtype=np.float64),
        "boot_corridor_n_hi": np.asarray(boot_n_hi, dtype=np.float64),
        "boot_corridor_k_lo": np.asarray(boot_k_lo, dtype=np.float64),
        "boot_corridor_k_hi": np.asarray(boot_k_hi, dtype=np.float64),
        "boot_corridor_L_lo": np.asarray(boot_L_lo, dtype=np.float64),
        "boot_corridor_L_hi": np.asarray(boot_L_hi, dtype=np.float64),
        "boot_quick_refit_maxfun": int(qref),
        "boot_sigma_hetero_parametric": bool(hetero_param),
        "boot_n_workers_effective": int(boot_workers_effective),
    }

    return out
