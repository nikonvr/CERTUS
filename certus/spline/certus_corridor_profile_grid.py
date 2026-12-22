"""Profile grid of the corridors: suspects at the smallest residual, coverage of the manual grid, packaging and emergency record."""

from __future__ import annotations

import logging
import time

import numpy as np

from certus.core.certus_core import Any
from certus.spline.certus_index_spline_config import SplineOptConfig
from certus.spline.certus_index_spline_core import x_slice_n_to_physical_nodes
from certus.spline.spline_objective import SplinePWLObjective
from certus_physics import clip_to_bounds

log = logging.getLogger('CERTUS')


_LOG_PREFIX = "INDEX_SPLINE [CORRIDOR ORCHESTRATOR]"


def _build_emergency_fit_record(
    d_nm: float,
    x_seed_in: np.ndarray,
    k: int,
    bounds_nodes: np.ndarray,
    x_nodes0: np.ndarray,
    lam_full: np.ndarray,
    sk: np.ndarray,
    cfg: SplineOptConfig,
    base_eff: dict,
    r_list: list[float],
    rmse_abs_ref: float,
) -> dict[str, Any] | None:
    """Last-resort record so each requested base-grid d has one sample."""
    try:
        from certus.spline.spline_objective import (
            SplinePWLObjective,
            nk_from_x_pwlnk,
            spectral_mse_rmse_masked_from_nk,
            x_slice_n_to_physical_nodes,
        )
        from certus.spline.spline_profile_corridors import clip_to_bounds

        x_seed = clip_to_bounds(
            np.asarray(x_seed_in, dtype=np.float64).ravel().copy(),
            bounds_nodes[:, 0],
            bounds_nodes[:, 1],
        )
        if x_seed.size != 2 * int(k):
            x_seed = clip_to_bounds(
                np.asarray(x_nodes0, dtype=np.float64).ravel().copy(),
                bounds_nodes[:, 0],
                bounds_nodes[:, 1],
            )
        if x_seed.size != 2 * int(k):
            return None

        x_full_seed = np.concatenate((np.asarray([float(d_nm)], dtype=np.float64), x_seed))
        n_lam_seed = np.asarray([], dtype=np.float64)
        k_lam_seed = np.asarray([], dtype=np.float64)
        mse_seed = float("nan")
        rmse_seed_f = float("nan")

        try:
            n_tmp, k_tmp = nk_from_x_pwlnk(
                x_full_seed,
                lam_full,
                sk,
                cfg.k_clip_lo,
                cfg.k_clip_hi,
                sig_pre=None,
                n_mono_band_nm=cfg.n_mono_band_nm,
                profile_interp=str(cfg.nk_profile_interp or "smooth"),
            )
            n_lam_seed = np.asarray(n_tmp, dtype=np.float64).ravel()
            k_lam_seed = np.asarray(k_tmp, dtype=np.float64).ravel()
            if n_lam_seed.size == lam_full.size and k_lam_seed.size == lam_full.size:
                mse_seed, rmse_seed = spectral_mse_rmse_masked_from_nk(
                    cfg,
                    {},
                    lam_full,
                    n_lam_seed,
                    k_lam_seed,
                    float(d_nm),
                )
                rmse_seed_f = float(rmse_seed)
        except TypeError, ValueError, RuntimeError:
            log.debug("%s Initial seed evaluation failed for manual grid (non-critical)", _LOG_PREFIX, exc_info=True)

        if n_lam_seed.size != lam_full.size or k_lam_seed.size != lam_full.size:
            n_base = np.asarray(base_eff.get("n_lam", []), dtype=np.float64).ravel()
            k_base = np.asarray(base_eff.get("k_lam", []), dtype=np.float64).ravel()
            if n_base.size == lam_full.size and k_base.size == lam_full.size:
                n_lam_seed = n_base.copy()
                k_lam_seed = k_base.copy()
            else:
                return None

        if not np.isfinite(rmse_seed_f):
            try:
                obj_seed = SplinePWLObjective(cfg, sk)
                m_obj_seed = float(obj_seed(x_full_seed))
            except TypeError, ValueError, RuntimeError:
                m_obj_seed = float("nan")
            if np.isfinite(m_obj_seed) and m_obj_seed < 1e29:
                rmse_seed_f = float(np.sqrt(max(m_obj_seed, 0.0)))
                mse_seed = float(m_obj_seed)

        if not np.isfinite(rmse_seed_f):
            r_hist = np.asarray(r_list, dtype=np.float64)
            if np.any(np.isfinite(r_hist)):
                r_ref = float(np.nanmax(r_hist))
            elif np.isfinite(rmse_abs_ref):
                r_ref = float(rmse_abs_ref)
            else:
                r_ref = 1e-3
            rmse_seed_f = float(max(1e-6, 5.0 * abs(r_ref)))
            mse_seed = float(rmse_seed_f * rmse_seed_f)

        if not np.isfinite(float(mse_seed)):
            mse_seed = float(rmse_seed_f * rmse_seed_f)

        n_slice_seed = x_seed[:k]
        n_nodes_phys_seed = (
            np.asarray(n_slice_seed, dtype=np.float64).copy()
            if cfg.n_mono_band_nm is None
            else x_slice_n_to_physical_nodes(n_slice_seed, sk, cfg.n_mono_band_nm)
        )
        L_nodes_seed = np.asarray(x_seed[k:], dtype=np.float64).copy()
        return {
            "success": False,
            "message": "fallback_emergency_point_recovery",
            "nit": 0,
            "nfev": 0,
            "d_nm": float(d_nm),
            "rmse": float(rmse_seed_f),
            "mse": float(mse_seed),
            "x_nodes_best": x_seed.copy(),
            "n_nodes_physical": n_nodes_phys_seed,
            "L_nodes": L_nodes_seed,
            "n_lam": np.asarray(n_lam_seed, dtype=np.float64).ravel().copy(),
            "k_lam": np.asarray(k_lam_seed, dtype=np.float64).ravel().copy(),
            "fallback_from_seed": False,
            "fallback_from_objective": False,
            "fallback_from_emergency": True,
        }
    except TypeError, ValueError, RuntimeError:
        return None


def _profile_p0_suspects(
    d_list: list[float],
    r_list: list[float],
    x_nodes_best_list: list[np.ndarray],
    n_list: list[np.ndarray],
    k_list: list[np.ndarray],
    nfev_list: list[float],
    k: int,
    lam_full: np.ndarray,
    stop_check: Any | None,
    fit_point_fn: Any,
    touch_best_fn: Any,
) -> None:
    """Re-fit suspect corridor points using the global optimum seed to escape local minima."""
    if not (d_list and r_list and (len(x_nodes_best_list) == len(d_list))):
        return

    _p0_order = np.argsort(np.asarray(d_list, dtype=np.float64))
    _p0_r = np.asarray([r_list[j] for j in _p0_order], dtype=np.float64)
    _p0_n = int(_p0_r.size)
    finite_mask_p0 = np.isfinite(_p0_r)
    if not np.any(finite_mask_p0):
        return

    rmse_min_p0 = float(np.min(_p0_r[finite_mask_p0]))
    i_best_p0_sorted = int(np.argmin(np.where(finite_mask_p0, _p0_r, np.inf)))
    i_best_p0_orig = int(_p0_order[i_best_p0_sorted])
    x_seed_gb = np.asarray(x_nodes_best_list[i_best_p0_orig], dtype=np.float64).ravel().copy()

    if not (np.isfinite(rmse_min_p0) and int(x_seed_gb.size) == 2 * int(k)):
        return

    p0_margin = float(max(5e-5, 0.01 * rmse_min_p0))
    p0_global_thr = float(max(5e-4, 0.15 * rmse_min_p0))

    _fin = np.isfinite(_p0_r)
    _left_fin = np.empty(_p0_n, dtype=bool)
    _left_fin[0] = False
    _left_fin[1:] = _fin[:-1]
    _right_fin = np.empty(_p0_n, dtype=bool)
    _right_fin[-1] = False
    _right_fin[:-1] = _fin[1:]
    _has_both = _left_fin & _right_fin
    _has_one = (_left_fin | _right_fin) & ~_has_both

    _left_r = np.empty(_p0_n, dtype=np.float64)
    _left_r[0] = np.inf
    _left_r[1:] = _p0_r[:-1]
    _right_r = np.empty(_p0_n, dtype=np.float64)
    _right_r[-1] = np.inf
    _right_r[:-1] = _p0_r[1:]
    _ref_neigh = np.maximum(_left_r, _right_r)

    _interior_suspect = _fin & _has_both & (_p0_r > _ref_neigh + p0_margin)
    _edge_suspect = _fin & _has_one & (_p0_r > rmse_min_p0 + p0_global_thr)
    suspect_sorted = list(np.where(_interior_suspect | _edge_suspect)[0])
    suspect = [int(_p0_order[si]) for si in suspect_sorted]

    log.info(
        "%s P0 re-pass | rmse_min=%.8f | neighbour_margin=%.2e | global_edge_thr=%.2e | suspect=%d/%d pts",
        _LOG_PREFIX,
        rmse_min_p0,
        p0_margin,
        p0_global_thr,
        len(suspect),
        len(d_list),
    )
    n_p0_improved = 0
    for ii in suspect:
        if stop_check is not None and bool(stop_check()):
            break
        fit_rp = fit_point_fn(float(d_list[ii]), x_seed_gb.copy())
        if fit_rp is None:
            continue
        rmse_rp = float(fit_rp.get("rmse", float("nan")))
        if np.isfinite(rmse_rp) and rmse_rp < float(r_list[ii]) - 1e-12:
            log.info(
                "%s P0 re-pass improved | d=%.6f nm | rmse %.8f -> %.8f (gain=%.2e)",
                _LOG_PREFIX,
                float(d_list[ii]),
                float(r_list[ii]),
                rmse_rp,
                float(r_list[ii]) - rmse_rp,
            )
            r_list[ii] = rmse_rp
            n_rp = np.asarray(fit_rp.get("n_lam", []), dtype=np.float64).ravel()
            k_rp = np.asarray(fit_rp.get("k_lam", []), dtype=np.float64).ravel()
            if int(n_rp.size) == int(lam_full.size):
                n_list[ii] = n_rp
            if int(k_rp.size) == int(lam_full.size):
                k_list[ii] = k_rp
            nfev_list[ii] += float(fit_rp.get("nfev", 0))
            x_nodes_best_list[ii] = np.asarray(fit_rp.get("x_nodes_best", x_seed_gb), dtype=np.float64).ravel().copy()
            n_p0_improved += 1
            touch_best_fn(float(d_list[ii]), float(rmse_rp), tag="P0_repass")

    log.info(
        "%s P0 re-pass done | improved=%d/%d suspect pts",
        _LOG_PREFIX,
        n_p0_improved,
        len(suspect),
    )


def _profile_manual_grid_coverage_audit(
    d_arr: np.ndarray,
    d_list: list[float],
    point_kind_list: list[int],
    x_seed_center: np.ndarray,
    x_nodes0: np.ndarray,
    bounds_nodes: np.ndarray,
    lam_full: np.ndarray,
    sk: np.ndarray,
    cfg: SplineOptConfig,
    base_eff: dict,
    r_list: list[float],
    rmse_abs_ref: float,
    k: int,
    build_emergency_fn: Any,
    append_fit_fn: Any,
    emit_live_fn: Any,
) -> bool:
    """Enforce strict coverage of the requested base grid: one sample per d target.
    This runs after branch explorations / rescue passes and only fills missing
    requested points, never replacing valid ones.
    """
    _d_req_arr = np.asarray(d_arr, dtype=np.float64).ravel()
    _d_done_arr = np.asarray(d_list, dtype=np.float64)
    if _d_done_arr.size > 0 and _d_req_arr.size > 0:
        _covered = np.any(np.abs(_d_req_arr[:, None] - _d_done_arr[None, :]) <= 1e-9, axis=1)
        missing_base_targets = [float(v) for v in _d_req_arr[~_covered]]
    else:
        missing_base_targets = [float(v) for v in _d_req_arr]

    if missing_base_targets:
        log.warning(
            "%s manual RMSE(d) grid coverage | missing requested base points=%d -> emergency recovery",
            _LOG_PREFIX,
            len(missing_base_targets),
        )
        x_seed_emergency = np.asarray(x_seed_center, dtype=np.float64).ravel().copy()
        if x_seed_emergency.size != 2 * int(k):
            x_seed_emergency = np.asarray(x_nodes0, dtype=np.float64).ravel().copy()
        for d_miss in missing_base_targets:
            fit_e = build_emergency_fn(
                float(d_miss),
                x_seed_emergency,
                k,
                bounds_nodes,
                x_nodes0,
                lam_full,
                sk,
                cfg,
                base_eff,
                r_list,
                rmse_abs_ref,
            )
            if fit_e is None:
                log.warning(
                    "%s manual RMSE(d) grid coverage | emergency recovery failed at d=%.6f nm",
                    _LOG_PREFIX,
                    float(d_miss),
                )
                continue
            append_fit_fn(
                float(d_miss),
                fit_e,
                point_kind=0,
                point_status_code=3,
            )
            x_seed_emergency = (
                np.asarray(
                    fit_e.get("x_nodes_best", x_seed_emergency),
                    dtype=np.float64,
                )
                .ravel()
                .copy()
            )
            emit_live_fn(float(d_miss), 1.0)

    # Paranoid coverage audit
    requested_base_points = int(np.asarray(d_arr, dtype=np.float64).size)
    returned_base_points = int(np.sum(np.asarray(point_kind_list, dtype=np.int32) == 0))
    missing_after_emergency = int(max(0, requested_base_points - returned_base_points))
    coverage_complete = bool(missing_after_emergency == 0)

    if coverage_complete:
        log.info(
            "%s manual RMSE(d) grid coverage audit | requested_base=%d | returned_base=%d | missing_after_emergency=%d | status=OK",
            _LOG_PREFIX,
            int(requested_base_points),
            int(returned_base_points),
            int(missing_after_emergency),
        )
    else:
        log.warning(
            "%s manual RMSE(d) grid coverage audit | requested_base=%d | returned_base=%d | missing_after_emergency=%d | status=INCOMPLETE (CRITICAL)",
            _LOG_PREFIX,
            int(requested_base_points),
            int(returned_base_points),
            int(missing_after_emergency),
        )
    return coverage_complete


def _package_profile_grid_result(
    *,
    d_list: list[float],
    r_list: list[float],
    n_list: list[np.ndarray],
    k_list: list[np.ndarray],
    nit_list: list[float],
    nfev_list: list[float],
    point_kind_list: list[int],
    point_status_code_list: list[int],
    x_nodes_best_list: list[np.ndarray],
    t0: float,
    d_arr: np.ndarray,
    d0: float,
    i_center: int,
    nom_pack_present: bool,
    n_branch_trigger: int,
    n_branch_extra_points: int,
    n_global_opt_runs: int,
    n_global_opt_improved: int,
    branch_events: list[dict],
    global_opt_events: list[dict],
    best_global_rmse: float,
    best_global_result: dict | None,
    rmse_nominal_baseline_for_grid: float,
    rmse_abs_ref: float,
    sk: np.ndarray,
    cfg: SplineOptConfig,
    base_eff: dict,
    k: int,
    coverage_complete: bool,
) -> dict[str, Any]:
    """Package accumulated RMSE(d) profile data into the final result dict."""

    if not d_list:
        return {"profile_d_status": "manual_grid_empty", "profile_d_manual_grid_note": "all refits failed"}

    order = np.argsort(np.asarray(d_list, dtype=np.float64))

    d_out = np.asarray([d_list[i] for i in order], dtype=np.float64)

    r_out = np.asarray([r_list[i] for i in order], dtype=np.float64)

    n_stack = np.vstack([n_list[i] for i in order])

    k_stack = np.vstack([k_list[i] for i in order])

    nit_out = np.asarray([nit_list[i] for i in order], dtype=np.float64)

    nfev_out = np.asarray([nfev_list[i] for i in order], dtype=np.float64)

    point_kind_out = np.asarray([point_kind_list[i] for i in order], dtype=np.int32)
    point_status_out = np.asarray([point_status_code_list[i] for i in order], dtype=np.int32)

    chi_out = np.full(d_out.shape, float("nan"), dtype=np.float64)

    dt_ms = (time.perf_counter() - t0) * 1000.0

    log.info(
        "%s manual RMSE(d) grid | n_ok=%d | d in [%.4f, %.4f] nm | breakpoints=%d | extra_points=%d | global_opt_runs=%d | global_opt_improved=%d | elapsed=%.1f ms",
        _LOG_PREFIX,
        int(d_out.size),
        float(np.min(d_out)),
        float(np.max(d_out)),
        int(n_branch_trigger),
        int(n_branch_extra_points),
        int(n_global_opt_runs),
        int(n_global_opt_improved),
        float(dt_ms),
    )
    n_nan_d_out = int(np.sum(~np.isfinite(d_out)))
    n_nan_r_out = int(np.sum(~np.isfinite(r_out)))
    n_fb_seed = int(np.sum(point_status_out == 1))
    n_fb_obj = int(np.sum(point_status_out == 2))
    n_fb_emg = int(np.sum(point_status_out == 3))
    requested_base_points = int(d_arr.size)
    returned_base_points = int(np.sum(point_kind_out == 0))
    missing_after_emergency = int(max(0, requested_base_points - returned_base_points))
    coverage_complete = bool(missing_after_emergency == 0)
    log.info(
        "%s manual RMSE(d) grid diagnostics | nan(d/rmse)=%d/%d | fallback(seed/objective/emergency)=%d/%d/%d | coverage requested/returned/missing=%d/%d/%d",
        _LOG_PREFIX,
        int(n_nan_d_out),
        int(n_nan_r_out),
        int(n_fb_seed),
        int(n_fb_obj),
        int(n_fb_emg),
        int(requested_base_points),
        int(returned_base_points),
        int(missing_after_emergency),
    )
    fg_curve = np.isfinite(d_out) & np.isfinite(r_out) & (point_status_out != 3)  # status 3 = emergency record (seed or invented RMSE): kept in the output, never decides the curve (M-L3c)
    if np.any(fg_curve):
        dc = d_out[fg_curve]
        rc = r_out[fg_curve]
        jm = int(np.argmin(rc))
        jM = int(np.argmax(rc))
        log.info(
            "%s manual RMSE(d) grid curve summary | rmse_min=%.8f @ d=%.6f nm | rmse_max=%.8f @ d=%.6f nm",
            _LOG_PREFIX,
            float(rc[jm]),
            float(dc[jm]),
            float(rc[jM]),
            float(dc[jM]),
        )

    curve_minimum_result: dict[str, Any] | None = None
    curve_beats_nominal = False
    curve_vs_nominal_delta_rmse = float("nan")
    fg_min = fg_curve
    if np.any(fg_min):
        j_curve = int(np.argmin(np.where(fg_min, r_out, np.inf)))
        r_cb = float(r_out[j_curve])
        d_cb = float(d_out[j_curve])
        nom_b = float(rmse_nominal_baseline_for_grid)
        delta_nom = float(nom_b - r_cb)
        rel_gate = max(1e-12, 1e-7 * max(abs(nom_b), abs(r_cb), 1e-30))
        if np.isfinite(nom_b) and np.isfinite(r_cb) and (r_cb + rel_gate < nom_b) and (abs(d_cb - float(d0)) > 1e-3):
            orig_i = int(order[j_curve])
            x_nodes_cb = np.asarray(x_nodes_best_list[orig_i], dtype=np.float64).ravel().copy()
            if int(x_nodes_cb.size) == 2 * int(k):
                n_slice_cb = x_nodes_cb[: int(k)]
                L_slice_cb = x_nodes_cb[int(k) :]
                if cfg.n_mono_band_nm is None:
                    n_phys_cb = np.asarray(n_slice_cb, dtype=np.float64).copy()
                else:
                    n_phys_cb = x_slice_n_to_physical_nodes(
                        np.asarray(n_slice_cb, dtype=np.float64),
                        sk,
                        cfg.n_mono_band_nm,
                    )
                x_full_cb = np.concatenate((np.asarray([d_cb], dtype=np.float64), x_nodes_cb))
                curve_minimum_result = dict(base_eff)
                curve_minimum_result.update(
                    {
                        "d_nm": float(d_cb),
                        "x": x_full_cb.copy(),
                        "x_seg_spline_sigma": x_full_cb.copy(),
                        "sigma_knots": np.asarray(sk, dtype=np.float64).ravel().copy(),
                        "sigma_knots_L": np.asarray(sk, dtype=np.float64).ravel().copy(),
                        "n_nodes_physical": np.asarray(n_phys_cb, dtype=np.float64).ravel().copy(),
                        "L_nodes": np.asarray(L_slice_cb, dtype=np.float64).ravel().copy(),
                        "n_lam": np.asarray(n_stack[j_curve], dtype=np.float64).ravel().copy(),
                        "k_lam": np.asarray(k_stack[j_curve], dtype=np.float64).ravel().copy(),
                        "rmse": float(r_cb),
                        "mse": float(r_cb * r_cb),
                        "x_encoding": "corridor_refit_fixed_d",
                        "profile_d_manual_grid_curve_minimum": True,
                    }
                )
                curve_beats_nominal = True
                curve_vs_nominal_delta_rmse = float(delta_nom)
                log.info(
                    "%s manual RMSE(d) grid | curve min beats nominal (refit@fixed d) | d_nom=%.6f rmse_nom=%.8f "
                    "-> d_curve=%.6f rmse_curve=%.8f | Delta_rmse=%.3e",
                    _LOG_PREFIX,
                    float(d0),
                    float(nom_b),
                    float(d_cb),
                    float(r_cb),
                    float(delta_nom),
                )

    curve_min_rmse_syn = float("nan")
    curve_min_d_syn = float("nan")
    if np.any(fg_min):
        j_syn = int(np.argmin(np.where(fg_min, r_out, np.inf)))
        curve_min_rmse_syn = float(r_out[j_syn])
        curve_min_d_syn = float(d_out[j_syn])
    if (
        int(n_global_opt_improved) > 0
        and np.isfinite(best_global_rmse)
        and np.isfinite(curve_min_rmse_syn)
        and float(curve_min_rmse_syn) + 1e-15 < float(best_global_rmse)
    ):
        d_glob_syn = float("nan")
        if isinstance(best_global_result, dict):
            dg0 = best_global_result.get("d_nm")
            if isinstance(dg0, (int, float)) and np.isfinite(float(dg0)):
                d_glob_syn = float(dg0)
        log.info(
            "%s manual RMSE(d) grid | Synthesis: discrete curve minimum RMSE=%.8f @ d=%.6f nm < RMSE adoption "
            "global_opt=%.8f @ d=%.6f nm \u2014 the GUI flow can merge the global minimum; a deep polish "
            "from the curve minimum remains possible.",
            _LOG_PREFIX,
            float(curve_min_rmse_syn),
            float(curve_min_d_syn),
            float(best_global_rmse),
            float(d_glob_syn),
        )

    return {
        "profile_d_values_nm": d_out,
        "profile_d_rmse_values": r_out,
        "profile_d_manual_grid_point_kind": point_kind_out,
        "profile_d_manual_grid_point_status_code": point_status_out,
        "profile_d_chi2_values": chi_out,
        "profile_d_n_curves": n_stack,
        "profile_d_k_curves": k_stack,
        "profile_d_fit_nit_values": nit_out,
        "profile_d_fit_nfev_values": nfev_out,
        "profile_d_status": "manual_grid",
        "profile_d_manual_grid_elapsed_ms": float(dt_ms),
        "profile_d_manual_grid_d0_seed_nm": float(d_arr[i_center]),
        "profile_d_manual_grid_nominal_pack_d_nm": float(d0),
        "profile_d_manual_grid_nominal_pack": bool(nom_pack_present),
        "profile_d_manual_grid_total_points": int(d_arr.size),
        "profile_d_manual_grid_done_points": int(d_out.size),
        "profile_d_manual_grid_base_done_points": int(np.sum(point_kind_out == 0)),
        "profile_d_manual_grid_extra_done_points": int(np.sum(point_kind_out == 1)),
        "profile_d_manual_grid_fallback_seed_points": int(np.sum(point_status_out == 1)),
        "profile_d_manual_grid_fallback_objective_points": int(np.sum(point_status_out == 2)),
        "profile_d_manual_grid_fallback_emergency_points": int(np.sum(point_status_out == 3)),
        "profile_d_manual_grid_requested_base_points": int(requested_base_points),
        "profile_d_manual_grid_returned_base_points": int(returned_base_points),
        "profile_d_manual_grid_missing_after_emergency": int(missing_after_emergency),
        "profile_d_manual_grid_coverage_complete": bool(coverage_complete),
        "profile_d_manual_grid_breakpoint_count": int(n_branch_trigger),
        "profile_d_manual_grid_extra_points": int(n_branch_extra_points),
        "profile_d_manual_grid_breakpoint_events": branch_events,
        "profile_d_manual_grid_global_opt_runs": int(n_global_opt_runs),
        "profile_d_manual_grid_global_opt_improved": int(n_global_opt_improved),
        "profile_d_manual_grid_global_opt_events": global_opt_events,
        "profile_d_manual_grid_best_global_rmse": float(best_global_rmse)
        if np.isfinite(best_global_rmse)
        else float("nan"),
        "profile_d_manual_grid_best_global_result": dict(best_global_result)
        if isinstance(best_global_result, dict)
        else None,
        "profile_d_manual_grid_curve_beats_nominal": bool(curve_beats_nominal),
        "profile_d_manual_grid_curve_vs_nominal_delta_rmse": float(curve_vs_nominal_delta_rmse),
        "profile_d_manual_grid_curve_minimum_result": (
            dict(curve_minimum_result) if isinstance(curve_minimum_result, dict) else None
        ),
    }
