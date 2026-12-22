#!/usr/bin/env python3

# -*- coding: utf-8 -*-

"""Spline workers: local L-BFGS-B (SOL2), SOL3/SOL3b stages, chunked polish."""

from __future__ import annotations

import logging
import time
from threading import Event

from scipy.optimize import minimize

from certus.core.certus_core import N_MAX_LIMIT, N_MIN_LIMIT
from certus.spline.certus_index_spline_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
    DataType,
    SmartInitPreviewCancelled,
    SplineOptConfig,
    _log_spline_pipeline_json,
    _reflectance_absolute_backside_from_nk,
    enforce_k_floor_on_nodes,
    make_bounds_and_x0,
    min_relative_lambda_spacing_ratio,
    nan_nk_outside_rmse_lambda_window,
    rmse_at_spline_stage_x0_init,
    snapshot_result_with_rmse_fit_meta,
    sol3_phase1_maxfun_effective,
)
from certus.spline.spline_free_knot_context import (  # moved there, still readable from here
    FreeKnotStageContext,
    _build_live_dict,
    _build_spline_view_payload,
    _build_theoretical_outputs,
    _free_knot_emit_phase_start,
    _free_knot_phase_budgets,
    _free_knot_phase_options,
    _free_knot_warm_state,
    _lbfgsb_phase_with_progress,
    _pack_spline_stage_result,
    _sk_max_abs_delta,
    _snap_nk_mesh_sol3_split,
    _snap_nk_mesh_sol3b,
)
from certus.spline.spline_objective import (
    SplinePWLObjective,
    _spline_objective_lam_mask,
    build_spline_objective_masked_grid,
    decompose_spline_pwl_objective,
    nk_from_x_pwlnk,
    physical_nodes_to_x_slice_n,
    sigma_knots_decode,
    sigma_knots_encode,
    spline_objective_mse_on_masked_grid,
    spline_pwl_analytic_grad_supported,
    spline_spectral_mse_from_xy_nk,
    x_slice_n_to_physical_nodes,
)
from certus.spline.spline_polish_mixed import minimize_polish
from certus.utils.certus_index_utils import (
    _ratio_theoretical_from_nk,
    _reflectance_ratio_theoretical_from_nk,
    _transmittance_absolute_from_nk,
)
from certus_physics import (
    clip_to_bounds,
)


def _polish_lbfgsb_chunked(
    obj: SplinePWLObjective,
    x_start: np.ndarray,
    bounds: np.ndarray,
    maxfun_total: int,
    stop_event: Event,
    *,
    progress_cb: Callable[[int, str], None] | None = None,
    live_cb: Callable[[dict], None] | None = None,
    sigma_knots: np.ndarray | None = None,
    progress_lo: int = 85,
    progress_hi: int = 100,
) -> tuple[np.ndarray, float, int]:
    """L-BFGS-B (unbroken) to preserve the Hessian approximation. Stop via StopIteration."""

    x_cur = np.asarray(x_start, dtype=np.float64, order="C").ravel().copy()

    dim = int(bounds.shape[0])

    bds = [(float(bounds[i, 0]), float(bounds[i, 1])) for i in range(dim)]

    # Best iterate seen during L-BFGS-B (the last one returned by SciPy might be worse if maxfun / stop).
    # Tracking wrapper: records (x, f) during normal L-BFGS-B evaluations,
    # eliminating redundant obj() calls in the callback (~50% eval reduction).
    _best_x_seen = [x_cur.copy()]

    _best_fun_seen = [float(obj(x_cur))]

    _tracker_last_x = [x_cur.copy()]


    _orig_obj = obj

    def _tracking_obj(xv):
        f = float(_orig_obj(xv))
        _tracker_last_x[0] = np.asarray(xv, dtype=np.float64).ravel().copy()

        if f < float(_best_fun_seen[0]) - 1e-18:
            _best_fun_seen[0] = f
            _best_x_seen[0] = _tracker_last_x[0].copy()
        return f

    # Replace obj for minimize() so all evaluations are tracked
    obj_fn: Any = _tracking_obj

    state: dict[str, Any] = {
        "x": x_cur.copy(),
        "nfev": 0,
        "nit": 0,
        "last_fun": float(_best_fun_seen[0]),
    }

    last_ui_time = [0.0]

    class LBFGSBStop(Exception):
        pass

    def _cb(xk):

        state["nit"] += 1

        state["x"] = np.asarray(xk, dtype=np.float64).copy()

        # Use tracked best instead of re-evaluating obj (saves ~50% evals)
        state["last_fun"] = float(_best_fun_seen[0])

        now = time.monotonic()

        if now - last_ui_time[0] > 0.35:
            last_ui_time[0] = now

            if progress_cb:
                lo = int(np.clip(int(progress_lo), 0, 99))

                hi = int(np.clip(int(progress_hi), lo + 1, 100))

                span = max(1, hi - lo)

                frac = min(1.0, float(state["nit"]) / max(1.0, float(maxfun_total)))

                pct = float(lo) + float(span) * frac

                progress_cb(
                    pct,
                    f"Polish L-BFGS-B: iterations={state['nit']} | RMSE={float(np.sqrt(max(float(_best_fun_seen[0]), 0.0))):.6f}",
                )

            if live_cb and sigma_knots is not None:
                try:
                    xv = _best_x_seen[0]

                    live_cb(
                        _build_live_dict(_orig_obj.cfg, sigma_knots, xv, float(_best_fun_seen[0]), int(state["nit"]))
                    )

                except NUMERICAL_FAULT_EXCEPTIONS:
                    logging.getLogger("CERTUS").debug("live_cb failed in _polish_lbfgsb_chunked", exc_info=True)

        if stop_event.is_set():
            raise LBFGSBStop()

    # Attempt to combine fun+grad into single call (jac=True) to halve TMM evals.
    _minimize_fn: Any = obj_fn  # already the tracking wrapper
    _minimize_jac = None

    try:

        if spline_pwl_analytic_grad_supported(_orig_obj.cfg):
            _gt = _orig_obj.analytic_gradient(x_cur)

            if _gt is not None and np.all(np.isfinite(_gt)):
                _grad_fn = _orig_obj.analytic_gradient

                def _combined_fun_and_grad(xv):
                    f = obj_fn(xv)  # goes through tracking wrapper
                    g = _grad_fn(xv)
                    if g is None:
                        return f  # scipy falls back to FD
                    return f, g

                _minimize_fn = _combined_fun_and_grad
                _minimize_jac = True

    except NUMERICAL_FAULT_EXCEPTIONS:
        logging.getLogger("CERTUS").debug("Analytic gradient probe failed, falling back to numerical", exc_info=True)

    try:
        _fd_prefix = int(getattr(_orig_obj.cfg, "spline_polish_fd_prefix_maxfun", 3000) or 0)
        res = minimize_polish(_minimize_fn, obj_fn, x_cur, _minimize_jac, bds, int(maxfun_total), _fd_prefix, _cb)

        _xf = np.asarray(res.x, dtype=np.float64).ravel().copy()

        _ff = float(obj_fn(_xf))

        if _ff < float(_best_fun_seen[0]) - 1e-18:
            _best_fun_seen[0] = _ff

            _best_x_seen[0] = _xf.copy()

        state["x"] = np.asarray(_best_x_seen[0], dtype=np.float64).ravel().copy()

        state["last_fun"] = float(_best_fun_seen[0])

        state["nfev"] = int(getattr(res, "nfev", getattr(res, "nit", state["nit"])))

    except LBFGSBStop:
        # Last callback not necessarily the best: keep the minimal incumbent as done after minimize.

        state["x"] = np.asarray(_best_x_seen[0], dtype=np.float64).ravel().copy()

        state["last_fun"] = float(_best_fun_seen[0])

    except NUMERICAL_FAULT_EXCEPTIONS:  # a coherent (x, f): the best point seen, not the last iterate (L3-m4)
        state["x"] = np.asarray(_best_x_seen[0], dtype=np.float64).ravel().copy()
        state["last_fun"] = float(_best_fun_seen[0])
        logging.getLogger("CERTUS").warning("L-BFGS-B raised in _polish_lbfgsb_chunked: best point seen kept", exc_info=True)

    return np.asarray(state["x"], dtype=np.float64), float(state["last_fun"]), int(state["nfev"])


# ---------------------------------------------------------------------------
# Helpers extracted from _run_free_knot_stage (module-level, no closure state)
# ---------------------------------------------------------------------------


from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np


def _run_free_knot_stage(
    cfg: SplineOptConfig,
    base_result: dict,
    stop_event: Event,
    progress_cb,
    live_cb=None,
    *,
    optimize_n: bool = True,
    seq_label: str = "03",
    stage_name: str = "SOL 3",
    apply_result_finalize: bool = True,
) -> dict | None:
    """L-BFGS-B, free sigma knots: SOL3 (n, L, sigma_n, sigma_L) or SOL3b (fixed n, L and sigma_L)."""


    log = logging.getLogger("CERTUS")

    lam = np.asarray(cfg.lam_nm, dtype=np.float64).ravel()

    sig = 1.0 / np.maximum(lam, 1e-9)

    ev = "sol3" if optimize_n else "sol3b"

    mg = build_spline_objective_masked_grid(cfg)

    if mg is None:
        log.warning("_run_free_knot_stage (%s): empty objective mask.", stage_name)

        _log_spline_pipeline_json(
            log,
            f"{ev}_abort",
            seq=seq_label,
            reason="masked_grid_empty",
        )

        progress_cb(100, f"{stage_name}: Aborted (empty mask).")

        return None

    lam_f, sig_f, n_sub_f_mg, w_f, inv_npix, t_exp_f, r_exp_f = mg

    s_lo = float(np.min(sig))

    s_hi = float(np.max(sig))

    _span_sig = float(max(s_hi - s_lo, 1e-30))

    # sigma_knots_decode(encode(sk)) slightly moves the nodes (~1e-5 in σ, eps_s + cumsum).
    # The warm start n/L are defined on the sigma_knots of the SOL2/SOL3 result: for nk_from_x
    # we reuse this reference mesh as long as the decoded sk has not actually moved.
    _sigma_snap_atol = float(max(2.5e-5, 1e-6 * _span_sig, 1e-12))

    _ws = _free_knot_warm_state(base_result, cfg, optimize_n, seq_label, stage_name, ev, progress_cb, log)

    if _ws is None:
        return None

    sk0 = _ws["sk0"]

    skn0 = _ws["skn0"]

    skL0 = _ws["skL0"]

    d0 = _ws["d0"]

    nn0 = _ws["nn0"]

    LL0 = _ws["LL0"]

    K = _ws["K"]

    x_sol2_for_check = _ws["x_sol2_for_check"]

    M = K - 1

    lo_k = max(float(cfg.k_clip_lo), 1e-12)

    hi_k = max(float(cfg.k_clip_hi), lo_k * 1.0001)

    L_lo = float(np.log(lo_k))

    L_hi = float(np.log(hi_k))

    n_lo = float(N_MIN_LIMIT)

    n_hi = float(N_MAX_LIMIT)


    min_dlam_ratio_req = float(max(getattr(cfg, "spline_min_delta_lambda_over_lambda_mean", 0.0) or 0.0, 0.0))
    lam_lo = float(np.min(lam)) if lam.size else float("nan")
    lam_hi = float(np.max(lam)) if lam.size else float("nan")

    skn_spacing_ref = np.asarray(skn0, dtype=np.float64).ravel().copy()

    skL_spacing_ref = np.asarray(skL0, dtype=np.float64).ravel().copy()

    if min_dlam_ratio_req > 0.0:
        log.debug(
            "PIPELINE [%s] %s | free knot spacing: cfg min_delta_lambda/lambda_mean=%.5g ; "
            "penalty if min(Delta lambda)/lambda_mean **decreases** vs SOL2 mesh (lambda file [%.4f, %.4f] nm).",
            seq_label,
            stage_name,
            min_dlam_ratio_req,
            lam_lo,
            lam_hi,
        )

    s_lo = float(np.min(sig))
    s_hi = float(np.max(sig))

    if optimize_n:
        z0 = np.concatenate((
            [d0],
            sigma_knots_encode(skn0, s_lo, s_hi),
            sigma_knots_encode(skL0, s_lo, s_hi),
            np.clip(nn0, n_lo, n_hi),
            np.clip(LL0, L_lo, L_hi),
        ))

        if min_dlam_ratio_req > 0.0 and np.isfinite(lam_lo) and np.isfinite(lam_hi) and lam_hi > lam_lo:
            _r_sp_n = float(min_relative_lambda_spacing_ratio(skn0, lam_lo, lam_hi))
            _r_sp_L = float(min_relative_lambda_spacing_ratio(skL0, lam_lo, lam_hi))
            log.info(
                "PIPELINE [%s] %s | SOL3 init (SOL2 mesh): min(Delta lambda)/lambda_mean  sigma_n=%.6f  sigma_L=%.6f "
                "| cfg construction=%.6f (a short UV step can yield a ratio << cfg; "
                "SOL3 penalty only if this ratio **drops** vs this start).",
                seq_label,
                stage_name,
                _r_sp_n,
                _r_sp_L,
                min_dlam_ratio_req,
            )

        bnds = (
            [(float(cfg.d_lo), float(cfg.d_hi))]
            + [(-12.0, 12.0)] * M
            + [(-12.0, 12.0)] * M
            + [(n_lo, n_hi)] * K
            + [(L_lo, L_hi)] * K
        )
    else:
        z0 = np.concatenate(([d0], sigma_knots_encode(skL0, s_lo, s_hi), np.clip(LL0, L_lo, L_hi)))

        if min_dlam_ratio_req > 0.0 and np.isfinite(lam_lo) and np.isfinite(lam_hi) and lam_hi > lam_lo:
            _r_sp_Lb = float(min_relative_lambda_spacing_ratio(skL0, lam_lo, lam_hi))
            log.info(
                "PIPELINE [%s] %s | SOL3b init: min(Delta lambda)/lambda_mean (sigma_L)=%.6f | cfg construction=%.6f "
                "(penalty only if this ratio **drops** vs this start).",
                seq_label,
                stage_name,
                _r_sp_Lb,
                min_dlam_ratio_req,
            )

        bnds = [(float(cfg.d_lo), float(cfg.d_hi))] + [(-12.0, 12.0)] * M + [(L_lo, L_hi)] * K


    _nk_prof_sol3 = str(getattr(cfg, "nk_profile_interp", "smooth") or "smooth")

    ctx = FreeKnotStageContext(
        cfg=cfg,
        stop_event=stop_event,
        progress_cb=progress_cb,
        live_cb=live_cb,
        optimize_n=optimize_n,
        seq_label=seq_label,
        stage_name=stage_name,
        lam_f=lam_f,
        sig_f=sig_f,
        n_sub_f_mg=n_sub_f_mg,
        w_f=w_f,
        inv_npix=inv_npix,
        t_exp_f=t_exp_f,
        r_exp_f=r_exp_f,
        s_lo=s_lo,
        s_hi=s_hi,
        sigma_snap_atol=_sigma_snap_atol,
        sk0=sk0,
        skn0=skn0,
        skL0=skL0,
        d0=d0,
        nn0=nn0,
        LL0=LL0,
        K=K,
        M=M,
        lo_k=lo_k,
        hi_k=hi_k,
        L_lo=L_lo,
        L_hi=L_hi,
        n_lo=n_lo,
        n_hi=n_hi,
        lam=lam,
        sig=sig,
        nk_prof_sol3=_nk_prof_sol3,
        bnds=bnds,
        mxf1=0,
        mxf2=0,
        mxf3=0,
        phase_maxfun_list=[],
        phase_weight_total=1.0,
    )

    if optimize_n and x_sol2_for_check is not None:
        try:
            z0v = np.asarray(z0, dtype=np.float64).ravel()
            _n2, _k2 = nk_from_x_pwlnk(
                np.asarray(x_sol2_for_check, dtype=np.float64).ravel(),
                lam_f,
                sk0,
                lo_k,
                hi_k,
                sig_pre=sig_f,
                n_mono_band_nm=cfg.n_mono_band_nm,
                profile_interp=str(cfg.nk_profile_interp),
            )

            _mse_sol2_sp = float(
                spline_objective_mse_on_masked_grid(
                    cfg,
                    lam_f=lam_f,
                    n_sub_f=n_sub_f_mg,
                    w=w_f,
                    inv_npix=inv_npix,
                    t_exp_f=t_exp_f,
                    r_exp_f=r_exp_f,
                    n_l=_n2,
                    k_l=_k2,
                    d=float(x_sol2_for_check[0]),
                )
            )

            # SOL3 decoded by its own decoder: the SOL2 one read the encoded sigmas as n and L, so the warning below fired
            # every time and named a false cause (audit 2026-11-15, L3-m1).
            _mse_sol3_z0_sp = float(ctx.spectral_mse(z0v))

            _tol_m = 1e-6 * max(1.0, abs(_mse_sol2_sp))

            if abs(_mse_sol2_sp - _mse_sol3_z0_sp) > _tol_m:
                log.warning(
                    "PIPELINE [%s] %s | initial deviation SOL2 vs SOL3(z0) (spectral MSE masked grid): "
                    "%.6e vs %.6e (|Delta|=%.6e). Check n/L clip or sigma encoding.",
                    seq_label,
                    stage_name,
                    _mse_sol2_sp,
                    _mse_sol3_z0_sp,
                    abs(_mse_sol2_sp - _mse_sol3_z0_sp),
                )
            else:
                log.info(
                    "PIPELINE [%s] %s | initial alignment: spectral MSE SOL2 ``x`` == SOL3(z0) (~%.6e).",
                    seq_label,
                    stage_name,
                    _mse_sol2_sp,
                )
        except NUMERICAL_FAULT_EXCEPTIONS:
            log.debug(
                "PIPELINE [%s] %s | initial MSE SOL2/SOL3 check impossible",
                seq_label,
                stage_name,
                exc_info=True,
            )

    # Best z by **spectral MSE** (same grid / same nk_from_x as SOL2): display RMSE
    # cannot worsen vs the warm start along the selected trajectory.


    rmse_warm = float(np.sqrt(max(float(ctx.spectral_mse(z0)), 0.0)))

    if not optimize_n:
        rmse_ref = float(base_result.get("rmse", float("nan")))

        if np.isfinite(rmse_ref):
            min_gain = max(1e-7, 1e-4 * max(abs(rmse_ref), 1e-12))

            if rmse_warm > rmse_ref + min_gain:
                _log_spline_pipeline_json(
                    log,
                    "sol3b_projection_skip",
                    seq=seq_label,
                    rmse_before=float(rmse_ref),
                    rmse_warm_projected=float(rmse_warm),
                    delta_rmse=float(rmse_warm - rmse_ref),
                )

                log.info(
                    "PIPELINE [%s] %s skipped: projected warm-start RMSE %.6f > incoming %.6f "
                    "(Delta=%+.6f). Keeping previous solution.",
                    seq_label,
                    stage_name,
                    float(rmse_warm),
                    float(rmse_ref),
                    float(rmse_warm - rmse_ref),
                )

                progress_cb(100, f"{stage_name}: skipped (warm projection degrades RMSE).")

                return None

    ctx.mxf1, ctx.mxf2, ctx.mxf3, ctx.phase_maxfun_list, ctx.phase_weight_total = _free_knot_phase_budgets(cfg, optimize_n)
    opt_p1, opt_p2, opt_p3 = _free_knot_phase_options(ctx.mxf1, ctx.mxf2, ctx.mxf3)  # the context holds them (0b7f4f0d lost them)


    _free_knot_emit_phase_start(log, seq_label, stage_name, optimize_n, K, z0, rmse_warm, d0, ctx.mxf1, ctx.mxf2, ctx.mxf3, progress_cb)

    ctx.reset_obj_tracker(z0)

    r1 = ctx.run_lbfgsb_phase_with_progress(z0, opt_p1, 0)

    z1 = np.asarray(ctx.best_z[0], dtype=np.float64).ravel().copy()

    mse_1_spec = float(ctx.spectral_mse(z1))

    _x1_ret = np.asarray(getattr(r1, "x", z1), dtype=np.float64).ravel()

    _mse1_ret_spec = float(ctx.spectral_mse(_x1_ret))

    if _mse1_ret_spec > mse_1_spec + 1e-12 * max(1.0, abs(mse_1_spec)):
        log.info(
            "PIPELINE [%s] %s phase 1: last L-BFGS-B iterate worse (spectral MSE) than best seen; "
            "keeping the best one (%.6e -> %.6e).",
            seq_label,
            stage_name,
            _mse1_ret_spec,
            mse_1_spec,
        )

    rmse_1 = float(np.sqrt(max(mse_1_spec, 0.0)))

    if optimize_n:
        _log_spline_pipeline_json(
            log,
            "sol3_minimize_phase1_done",
            seq=seq_label,
            success=bool(getattr(r1, "success", False)),
            message=str(getattr(r1, "message", ""))[:160],
            nit=int(getattr(r1, "nit", 0) or 0),
            nfev=int(getattr(r1, "nfev", 0) or 0),
            status=int(getattr(r1, "status", -1)),
            rmse=float(rmse_1),
        )

        log.info(
            "PIPELINE [%s] %s phase 1 done | success=%s nit=%d | RMSE~%.6f | %s",
            seq_label,
            stage_name,
            getattr(r1, "success", False),
            int(getattr(r1, "nit", 0) or 0),
            rmse_1,
            str(getattr(r1, "message", ""))[:80],
        )

        _m1 = str(getattr(r1, "message", "")).upper()

        if optimize_n and "EXCEEDS" in _m1 and "LIMIT" in _m1:
            log.info(
                "PIPELINE [%s] %s phase 1 hint: L-BFGS-B budget hit (maxfun=%d). "
                "Increase sol3_phase1_maxfun (INDEX-SPLINE advanced panel) or SplineOptConfig.sol3_phase1_maxfun.",
                seq_label,
                stage_name,
                int(opt_p1.get("maxfun", 0) or 0),
            )

        progress_cb(ctx.phase_progress_bounds(1)[0], f"{stage_name}: polish {int(z0.size)} vars...")

    else:
        _log_spline_pipeline_json(
            log,
            "sol3b_minimize_phase1_done",
            seq=seq_label,
            success=bool(getattr(r1, "success", False)),
            message=str(getattr(r1, "message", ""))[:160],
            nit=int(getattr(r1, "nit", 0) or 0),
            nfev=int(getattr(r1, "nfev", 0) or 0),
            rmse=float(rmse_1),
        )

        log.info(
            "PIPELINE [%s] %s phase 1 | success=%s nit=%d | RMSE~%.6f",
            seq_label,
            stage_name,
            getattr(r1, "success", False),
            int(getattr(r1, "nit", 0) or 0),
            rmse_1,
        )

        progress_cb(ctx.phase_progress_bounds(1)[0], f"{stage_name}: ln k spline + free sigma_L (polish)...")

    ctx.reset_obj_tracker(z1)

    r2 = ctx.run_lbfgsb_phase_with_progress(z1, opt_p2, 1)

    zf = np.asarray(ctx.best_z[0], dtype=np.float64).ravel().copy()

    mse_f_spec = float(ctx.spectral_mse(zf))

    _x2_ret = np.asarray(getattr(r2, "x", zf), dtype=np.float64).ravel()

    _mse2_ret_spec = float(ctx.spectral_mse(_x2_ret))

    if _mse2_ret_spec > mse_f_spec + 1e-12 * max(1.0, abs(mse_f_spec)):
        log.info(
            "PIPELINE [%s] %s phase 2: last L-BFGS-B iterate worse (spectral MSE) than best seen; "
            "keeping the best one (%.6e -> %.6e).",
            seq_label,
            stage_name,
            _mse2_ret_spec,
            mse_f_spec,
        )

    if optimize_n:
        progress_cb(ctx.phase_progress_bounds(2)[0], f"{stage_name}: ultra-fine polish {int(z0.size)} vars...")

        ctx.reset_obj_tracker(zf)

        r3 = ctx.run_lbfgsb_phase_with_progress(zf, opt_p3, 2)

        z3 = np.asarray(ctx.best_z[0], dtype=np.float64).ravel().copy()

        mse_3_spec = float(ctx.spectral_mse(z3))

        _x3_ret = np.asarray(getattr(r3, "x", z3), dtype=np.float64).ravel()

        _mse3_ret_spec = float(ctx.spectral_mse(_x3_ret))

        if _mse3_ret_spec > mse_3_spec + 1e-12 * max(1.0, abs(mse_3_spec)):
            log.info(
                "PIPELINE [%s] %s phase 3: last L-BFGS-B iterate worse (spectral MSE) than best seen; "
                "keeping the best one (%.6e -> %.6e).",
                seq_label,
                stage_name,
                _mse3_ret_spec,
                mse_3_spec,
            )

        if mse_3_spec < mse_f_spec - 1e-18:
            zf = z3

            mse_f_spec = float(mse_3_spec)

        rmse_3 = float(np.sqrt(max(mse_3_spec, 0.0)))

        _log_spline_pipeline_json(
            log,
            "sol3_minimize_phase3_done",
            seq=seq_label,
            success=bool(getattr(r3, "success", False)),
            message=str(getattr(r3, "message", ""))[:160],
            nit=int(getattr(r3, "nit", 0) or 0),
            nfev=int(getattr(r3, "nfev", 0) or 0),
            status=int(getattr(r3, "status", -1)),
            rmse=float(rmse_3),
            delta_rmse_vs_phase2=float(rmse_3 - float(np.sqrt(max(float(ctx.spectral_mse(_x2_ret)), 0.0)))),
            delta_rmse_vs_warm=float(rmse_3 - rmse_warm),
        )

        log.info(
            "PIPELINE [%s] %s phase 3 (ultra-fine) | success=%s nit=%d | RMSE~%.6f",
            seq_label,
            stage_name,
            getattr(r3, "success", False),
            int(getattr(r3, "nit", 0) or 0),
            rmse_3,
        )

    if optimize_n:
        d_f, skn_f, skL_f, nn_f, LL_f = ctx.unpack(zf)

        skn_ff = np.asarray(skn_f, dtype=np.float64).ravel()

        skL_ff = np.asarray(skL_f, dtype=np.float64).ravel()

        nn_ff = np.asarray(nn_f, dtype=np.float64).ravel()

        LL_ff = np.asarray(LL_f, dtype=np.float64).ravel()

        sk_rf, nn_rf, LL_rf = _snap_nk_mesh_sol3_split(skn_ff, skL_ff, nn_ff, LL_ff, sk0, _sigma_snap_atol)

        xi_ff = physical_nodes_to_x_slice_n(nn_rf, sk_rf, cfg.n_mono_band_nm)

        x_f = np.concatenate((np.asarray([float(d_f)], dtype=np.float64), xi_ff.ravel(), LL_rf.ravel()))

        n_lf, k_lf = nk_from_x_pwlnk(
            x_f,
            lam,
            sk_rf,
            lo_k,
            hi_k,
            sig_pre=sig,
            n_mono_band_nm=cfg.n_mono_band_nm,
            profile_interp=_nk_prof_sol3,
        )

        d_f = float(x_f[0])

        if min_dlam_ratio_req > 0.0 and np.isfinite(lam_lo) and np.isfinite(lam_hi) and lam_hi > lam_lo:
            _rf_n = float(min_relative_lambda_spacing_ratio(skn_f, lam_lo, lam_hi))

            _rf_L = float(min_relative_lambda_spacing_ratio(skL_f, lam_lo, lam_hi))

            log.info(
                "PIPELINE [%s] %s | end: min(Delta lambda)/lambda_mean  sigma_n=%.6f  sigma_L=%.6f  (SOL2 start: %.6f / %.6f ; cfg=%.6f)",
                seq_label,
                stage_name,
                _rf_n,
                _rf_L,
                float(min_relative_lambda_spacing_ratio(skn_spacing_ref, lam_lo, lam_hi)),
                float(min_relative_lambda_spacing_ratio(skL_spacing_ref, lam_lo, lam_hi)),
                min_dlam_ratio_req,
            )

        mse_report = float(mse_f_spec)

        rmse_f = float(np.sqrt(max(mse_report, 0.0)))

        _log_spline_pipeline_json(
            log,
            "sol3_minimize_phase2_done",
            seq=seq_label,
            success=bool(getattr(r2, "success", False)),
            message=str(getattr(r2, "message", ""))[:160],
            nit=int(getattr(r2, "nit", 0) or 0),
            nfev=int(getattr(r2, "nfev", 0) or 0),
            status=int(getattr(r2, "status", -1)),
            rmse=float(rmse_f),
            rmse_after_phase1=float(rmse_1),
            delta_rmse_phases=float(rmse_f - rmse_1),
            delta_rmse_vs_warm=float(rmse_f - rmse_warm),
        )

        log.info(
            "PIPELINE [%s] %s phase 2 (polish) | success=%s nit=%d | RMSE %.6f -> %.6f (vs warm Delta=%+.6f)",
            seq_label,
            stage_name,
            getattr(r2, "success", False),
            int(getattr(r2, "nit", 0) or 0),
            rmse_1,
            rmse_f,
            float(rmse_f - rmse_warm),
        )

    else:
        d_f, skL_f, LL_f = ctx.unpack(zf)

        if min_dlam_ratio_req > 0.0 and np.isfinite(lam_lo) and np.isfinite(lam_hi) and lam_hi > lam_lo:
            _rf_L_end = float(min_relative_lambda_spacing_ratio(skL_f, lam_lo, lam_hi))

            log.info(
                "PIPELINE [%s] %s | end: min(Delta lambda)/lambda_mean (sigma_L)=%.6f (SOL2 start: %.6f ; cfg=%.6f)",
                seq_label,
                stage_name,
                _rf_L_end,
                float(min_relative_lambda_spacing_ratio(skL_spacing_ref, lam_lo, lam_hi)),
                min_dlam_ratio_req,
            )

        rmse_fb = float(np.sqrt(max(mse_f_spec, 0.0)))

        _log_spline_pipeline_json(
            log,
            "sol3b_minimize_phase2_done",
            seq=seq_label,
            success=bool(getattr(r2, "success", False)),
            message=str(getattr(r2, "message", ""))[:160],
            nit=int(getattr(r2, "nit", 0) or 0),
            nfev=int(getattr(r2, "nfev", 0) or 0),
            rmse=float(rmse_fb),
            rmse_after_phase1=float(rmse_1),
            delta_rmse_vs_warm=float(rmse_fb - rmse_warm),
        )

        log.info(
            "PIPELINE [%s] %s phase 2 | RMSE %.6f -> %.6f (vs entry Delta=%+.6f)",
            seq_label,
            stage_name,
            rmse_1,
            rmse_fb,
            float(rmse_fb - rmse_warm),
        )

        skL_fb = np.asarray(skL_f, dtype=np.float64).ravel()

        LL_fb = np.asarray(LL_f, dtype=np.float64).ravel()

        sk_rfb, n_at_f, LL_rfb = _snap_nk_mesh_sol3b(skL_fb, LL_fb, skL0, skn0, nn0, _sigma_snap_atol)

        xi_fb = physical_nodes_to_x_slice_n(n_at_f, sk_rfb, cfg.n_mono_band_nm)

        x_fb = np.concatenate((np.asarray([float(d_f)], dtype=np.float64), xi_fb.ravel(), LL_rfb))

        n_lf, k_lf = nk_from_x_pwlnk(
            x_fb,
            lam,
            sk_rfb,
            lo_k,
            hi_k,
            sig_pre=sig,
            n_mono_band_nm=cfg.n_mono_band_nm,
            profile_interp=_nk_prof_sol3,
        )

        d_f = float(x_fb[0])

    progress_cb(100, f"{stage_name}: done.")

    t_th = (
        _ratio_theoretical_from_nk(lam, n_lf, k_lf, d_f, cfg.n_sub)
        if cfg.t_is_ratio
        else _transmittance_absolute_from_nk(lam, n_lf, k_lf, d_f, cfg.n_sub)
    )

    r_th = None

    if cfg.data_type in (DataType.REFLECTION, DataType.BOTH) and cfg.r_exp is not None:
        r_th = (
            _reflectance_ratio_theoretical_from_nk(lam, n_lf, k_lf, d_f, cfg.n_sub)
            if cfg.t_is_ratio
            else _reflectance_absolute_backside_from_nk(lam, n_lf, k_lf, d_f, cfg.n_sub)
        )

    if optimize_n:
        out = {
            "x": zf,
            "sigma_knots": 0.5 * (skn_f + skL_f),
            "sigma_knots_n": skn_f,
            "sigma_knots_L": skL_f,
            "n_seg": K - 1,
            "lam_nm": lam,
            "n_lam": n_lf,
            "k_lam": k_lf,
            "d_nm": d_f,
            "mse": mse_report,
            "rmse": float(np.sqrt(max(mse_report, 0.0))),
            "t_theo": t_th,
            "r_theo": r_th,
            "nfev_pglobal": 0,
            "nit_polish": int(getattr(r2, "nit", 0)),
            "x_encoding": "split_sigma_free_knots",
            "n_nodes_physical": nn_f,
            "L_nodes": LL_f,
        }

    else:
        out = {
            "x": zf,
            "sigma_knots": 0.5 * (skn0 + skL_f) if skn0.size == skL_f.size else skL_f.copy(),
            "sigma_knots_n": skn0.copy(),
            "sigma_knots_L": skL_f.copy(),
            "n_seg": max(1, int(skL_f.size) - 1),
            "lam_nm": lam,
            "n_lam": n_lf,
            "k_lam": k_lf,
            "d_nm": d_f,
            "mse": float(mse_f_spec),
            "rmse": float(np.sqrt(max(float(mse_f_spec), 0.0))),
            "t_theo": t_th,
            "r_theo": r_th,
            "nfev_pglobal": 0,
            "nit_polish": int(getattr(r2, "nit", 0)),
            "x_encoding": "lnk_spline_free_knots",
            "n_nodes_physical": nn0.copy(),
            "L_nodes": LL_f.copy(),
        }

    if apply_result_finalize:
        out = snapshot_result_with_rmse_fit_meta(cfg, out)

        if live_cb is not None:
            live_cb(out)

    return out

def worker_auto_best_split_knot_refinement(
    base_result: dict,
    cfg: SplineOptConfig,
    stop_event: Event,
    progress_cb,
    live_cb=None,
) -> dict | None:
    """Auto-Best pass 2: same stage as SOL3 (free sigma_n/sigma_L), logged sequence ``AB2``."""

    out = _run_free_knot_stage(
        cfg,
        base_result,
        stop_event,
        progress_cb,
        None,
        optimize_n=True,
        seq_label="AB2",
        stage_name="Auto-Best split-knot",
        apply_result_finalize=False,
    )

    if out is None:
        return None

    out["stage_repli_local"] = False

    out["pglobal_trust_rho"] = None

    out["adaptive_mesh"] = False

    out["split_knots_refine"] = True

    out = snapshot_result_with_rmse_fit_meta(cfg, out)

    if live_cb is not None:
        live_cb(out)

    return out


def _log_factual_sol2_analysis(
    cfg: SplineOptConfig,
    sigma_knots: np.ndarray,
    x0_init: np.ndarray,
    x0_pre_clip: np.ndarray,
    mse_init: float,
    worker_rmse: float,
    manual_rmse: float,
) -> dict:
    """FACTUAL SOL 2: recompute and log worker-side diagnostics for Smart Init manual injection.

    Returns dict with keys: factuel_mse_sp, factuel_pen, factuel_tot, factuel_n_pix,
    factuel_rmse_pwl_contrast.
    """
    lgr = logging.getLogger("CERTUS")

    factuel_n_pix: int | None = None
    try:
        factuel_n_pix = int(np.count_nonzero(_spline_objective_lam_mask(cfg)))
    except (TypeError, ValueError, AttributeError, KeyError):
        lgr.debug("_spline_objective_lam_mask failed in FACTUAL", exc_info=True)
        factuel_n_pix = -1

    msp_d, pen_d, tot_d = decompose_spline_pwl_objective(cfg, sigma_knots, x0_init)
    factuel_mse_sp, factuel_pen, factuel_tot = float(msp_d), float(pen_d), float(tot_d)

    if not np.isfinite(tot_d) or abs(float(tot_d) - float(mse_init)) > max(1e-9, 1e-9 * abs(float(mse_init))):
        lgr.warning(
            "FACTUAL - decompose vs obj mismatch: total_decompose=%.6e vs mse_obj=%.6e",
            float(tot_d),
            float(mse_init),
        )

    nk_mode = str(getattr(cfg, "nk_profile_interp", "smooth") or "smooth").strip().lower()

    lgr.info("FACTUAL - SOL 2: IMMEDIATE RECALCULATION ON WORKER SIDE (spline objective)")

    lgr.info(
        " -> Objective context: nk_profile_interp=%s | lambda pixels (MSE mask)=%s | wT=%.4g wR=%.4g | "
        "t_is_ratio=%s | rmse_fit_lambda_nm=%s | n_mono_band_nm=%s",
        nk_mode,
        str(factuel_n_pix),
        float(getattr(cfg, "weight_t", 0.0)),
        float(getattr(cfg, "weight_r", 0.0)),
        str(bool(getattr(cfg, "t_is_ratio", False))),
        str(getattr(cfg, "rmse_fit_lambda_nm", None)),
        str(getattr(cfg, "n_mono_band_nm", None)),
    )

    lgr.info(
        " -> \u221aMSE decomposition (same clipped x0): MSE_spectral=%.6e | penalties=%.6e | total=%.6e",
        factuel_mse_sp,
        factuel_pen,
        factuel_tot,
    )

    lgr.info(
        " -> Dialog RMSE (stored): \u221aMSE_decl=%.8f | MSE_decl=%.6e vs worker total=%.6e (Delta=%.6e)",
        float(manual_rmse),
        float(manual_rmse) ** 2,
        factuel_tot,
        float(factuel_tot) - float(manual_rmse) ** 2,
    )

    lgr.info(" -> RMSE recomputed (worker, SplinePWLObjective on clipped x0) = %.8f", worker_rmse)

    k_nodes = int(sigma_knots.size)
    n_inj = x_slice_n_to_physical_nodes(x0_init[1 : 1 + k_nodes], sigma_knots, cfg.n_mono_band_nm)
    L_inj = np.asarray(x0_init[1 + k_nodes : 1 + 2 * k_nodes], dtype=np.float64).ravel()

    if abs(float(x0_pre_clip[0]) - float(x0_init[0])) > 1e-9:
        lgr.info(
            " -> Note: d before clip=%.6f nm -> after clip=%.6f nm",
            float(x0_pre_clip[0]),
            float(x0_init[0]),
        )

    try:
        _, rmse_like_dialog = rmse_at_spline_stage_x0_init(
            cfg, sigma_knots, n_inj, L_inj, float(x0_init[0]), relax_n_mono=True,
        )
        _, rmse_strict_mono = rmse_at_spline_stage_x0_init(
            cfg, sigma_knots, n_inj, L_inj, float(x0_init[0]), relax_n_mono=False,
        )
        lgr.info(
            " -> RMSE same (n,L,d) as post-clip, recomputed **like preview** (relax_n_mono=True) = %.8f",
            float(rmse_like_dialog),
        )
        lgr.info(
            " -> RMSE same (n,L,d), **strict worker** objective (relax_n_mono=False / \u03be mono) = %.8f",
            float(rmse_strict_mono),
        )
        if cfg.n_mono_band_nm is not None and abs(rmse_like_dialog - rmse_strict_mono) > 1e-6:
            lgr.warning(
                " => Preview vs strict gap: dialog may show RMSE without penalties / mono "
                "parametrization identical to worker (see rmse_at_spline_stage_x0_init + cfg n_mono_band_nm)."
            )
    except (TypeError, ValueError, AttributeError, RuntimeError) as exc:
        lgr.warning("FACTUAL: rmse_at_spline_stage_x0_init recompute failed: %s", exc)

    abs_rmse_diff = float(abs(worker_rmse - manual_rmse))
    diff_rel = 100.0 * abs_rmse_diff / max(manual_rmse, 1e-9)

    if diff_rel > 1.0:
        lgr.warning("!!! SIGNIFICANT GAP (worker vs dialog declared RMSE): %.1f%%", diff_rel)
        lgr.warning(
            " => Leads: dialog vs canonical K sigma (regrid); x0 clip; rmse_fit_lambda_nm; wT/wR; "
            "t_is_ratio; stale stored RMSE (config/spectrum changed between Keep and SOL2); relax_n_mono preview."
        )
    elif diff_rel > 0.25 or abs_rmse_diff > 2e-4:
        lgr.info(
            "  Residual dialog vs first worker cost: %.2f%% rel. (|Delta|=%.2e) - typ. x0 clip or rounding.",
            diff_rel,
            abs_rmse_diff,
        )
    else:
        lgr.info("  SOLUTION VALIDATED: dialog and worker in close agreement.")

    lgr.info(
        "FACTUAL - The following line ``INDEX_SPLINE stage ... RMSE start`` must coincide with the RMSE SOL2 here (± clip noise)."
    )
    lgr.info("=" * 60)

    return {
        "factuel_mse_sp": factuel_mse_sp,
        "factuel_pen": factuel_pen,
        "factuel_tot": factuel_tot,
        "factuel_n_pix": factuel_n_pix,
        "factuel_rmse_pwl_contrast": None,
    }


def _log_manual_start(cfg: SplineOptConfig, x0: np.ndarray, sigma_knots: np.ndarray, manual_rmse: float, lgr: logging.Logger) -> None:
    """Write the values that come from the manual dialog, node by node, to compare them with what the worker starts from."""
    lgr.info("=" * 60)
    lgr.info("FACTUAL - SOL 1: VALUES FROM THE MANUAL DIALOGUE")
    lgr.info(
        " -> Stored RMSE (worker mesh, same metric as SOL2 below) = %.8f",
        manual_rmse,
    )
    lgr.info(
        " -> If the Smart Init window displayed a better value: it was the preview; logs use the value above.",
    )
    lgr.info(
        " -> Regrid K_dialog -> K_worker: see ``INDEX_SPLINE_smart_init_Ksrc_to_worker_mesh`` (snap / interp / extrap)."
    )
    lgr.info(" -> d (x0 before clip) = %.6f nm", float(x0[0]))
    lgr.info(
        " -> sigma_knots (nm⁻¹) K=%d : %s",
        int(sigma_knots.size),
        np.array2string(np.asarray(sigma_knots, dtype=np.float64), precision=6, max_line_width=200),
    )
    k_nodes = int(sigma_knots.size)
    n_pre = x_slice_n_to_physical_nodes(x0[1 : 1 + k_nodes], sigma_knots, cfg.n_mono_band_nm)
    L_pre = np.asarray(x0[1 + k_nodes : 1 + 2 * k_nodes], dtype=np.float64).ravel()
    for ii in range(k_nodes):
        sig_ii = float(sigma_knots[ii])
        lam_ii = 1.0 / max(sig_ii, 1e-30)
        lgr.info(
            " -> Node %2d/%2d  sigma=%.6e nm⁻¹  lambda=%10.4f nm  n=%.6f  ln k=%.6f",
            ii + 1,
            k_nodes,
            sig_ii,
            lam_ii,
            float(n_pre[ii]),
            float(L_pre[ii]),
        )
    lgr.info("-" * 60)


def _run_single_spline_stage(
    cfg: SplineOptConfig,
    stop_event: Event,
    progress_cb,
    live_cb=None,
    *,
    progress_k_ref: list | None = None,
    pipeline_seq: str = "spline_stage",
    fatal_finish: Callable[[str], None] | None = None,
) -> tuple[dict | None, object | None]:
    """One local L-BFGS-B stage. progress_cb(pc:int, msg:str). live_cb(dict) optional.

    If ``progress_k_ref`` is a one-int list, it is updated with real K_sigma after

    ``make_bounds_and_x0`` (e.g. Smart Init -> 10 knots) for progress messages.

    sigma knot abscissas are fixed for this stage (``sigma_knots_override``); only

    ``d``, ``n_j`` and ``L_j`` are optimized until the next adaptive insertion.

    If ``stage_mandatory_local_maxfun`` > 0: mandatory L-BFGS-B on full bounds from

    the seed, then polish ``polish_maxfun`` on full physical bounds.

    """

    try:
        bounds_full, x0, sigma_knots = make_bounds_and_x0(cfg)

    except SmartInitPreviewCancelled:
        if fatal_finish is not None:
            fatal_finish("Stop  Smart Init preview cancelled")

        else:
            progress_cb(100, "Stop  Smart Init preview cancelled")

        return None, None

    # --- FACTUAL ANALYSIS SOL 1 (MANUAL) vs SOL 2 (WORKER) ---

    is_manual = False

    manual_rmse = 0.0

    lgr = logging.getLogger("CERTUS")

    if getattr(cfg, "smart_init_manual_force_restart", False):
        is_manual = True

        manual_rmse = float(getattr(cfg, "smart_preview_accepted_rmse", 0.0) or 0.0)

        # DO NOT re-call make_bounds_and_x0: dynamic attrs have already been

        # consumed by the 1st call (line 2514). bounds_full, x0, sigma_knots

        # already contain the correct manual values.

        cfg.smart_init_manual_force_restart = False

        _log_manual_start(cfg, x0, sigma_knots, manual_rmse, lgr)

    obj = SplinePWLObjective(cfg, sigma_knots)

    x0_pre_clip = np.asarray(x0, dtype=np.float64).ravel().copy()

    x0_init = clip_to_bounds(x0_pre_clip.copy(), bounds_full[:, 0], bounds_full[:, 1])

    delta_clip = np.abs(x0_init - x0_pre_clip)

    if np.any(delta_clip > 1e-15):
        hit = np.where(delta_clip > 1e-15)[0]

        lgr.info(
            "INDEX_SPLINE [x0 clip] %d component(s) changed by bounds clip (max |Delta|=%.6e): %s",
            int(hit.size),
            float(np.max(delta_clip)),
            np.array2string(hit, max_line_width=120),
        )

        for j in hit[: min(12, hit.size)]:
            ji = int(j)

            lgr.info(
                "   [clip] i=%d  before=%.8e  after=%.8e  bounds=[%.8e, %.8e]",
                ji,
                float(x0_pre_clip[ji]),
                float(x0_init[ji]),
                float(bounds_full[ji, 0]),
                float(bounds_full[ji, 1]),
            )

        if hit.size > 12:
            lgr.info("   [clip] … (%d more indices)", int(hit.size - 12))

    mse_init = float(obj(x0_init))

    worker_rmse = float(np.sqrt(max(mse_init, 0.0)))

    factuel_mse_sp: float | None = None
    factuel_pen: float | None = None

    factuel_n_pix: int | None = None
    factuel_rmse_pwl_contrast: float | None = None

    if is_manual:
        _fac = _log_factual_sol2_analysis(
            cfg, sigma_knots, x0_init, x0_pre_clip, mse_init, worker_rmse, manual_rmse,
        )
        factuel_mse_sp = _fac["factuel_mse_sp"]
        factuel_pen = _fac["factuel_pen"]

        factuel_n_pix = _fac["factuel_n_pix"]
        factuel_rmse_pwl_contrast = _fac["factuel_rmse_pwl_contrast"]

    if progress_k_ref is not None:
        if len(progress_k_ref) < 1:
            progress_k_ref.append(int(np.asarray(sigma_knots).size))

        else:
            progress_k_ref[0] = int(np.asarray(sigma_knots).size)

    dim = int(bounds_full.shape[0])

    local_only = True

    smlf = int(max(0, int(getattr(cfg, "stage_mandatory_local_maxfun", 0) or 0)))

    n_loc_pre = 0

    x_local = x0_init.copy()

    mse_local = float(obj(x_local))

    lgr = logging.getLogger("CERTUS")

    rmse_depart_local = float(np.sqrt(max(mse_local, 0.0)))

    lgr.info(
        "INDEX_SPLINE stage K_sigma=%s: Start RMSE (x0 after clip, before mandatory local) = %.6f  "
        "| = sqrt(total) FACTUAL SOL2 if manual Smart Init was just applied",
        int(sigma_knots.size),
        rmse_depart_local,
    )

    _log_spline_pipeline_json(
        lgr,
        "stage_enter",
        seq=pipeline_seq,
        K_sigma=int(sigma_knots.size),
        dim=int(dim),
        spline_local_only=bool(local_only),
        stage_mandatory_local_maxfun=int(smlf),
        polish_maxfun=int(cfg.polish_maxfun),
        rmse_depart_after_clip_x0=rmse_depart_local,
        d_x0=float(x0_init[0]),
        smart_init_manual=bool(is_manual),
        manual_rmse_dialog=float(manual_rmse) if is_manual else None,
        worker_rmse_recalc=float(worker_rmse) if is_manual else None,
        nk_profile_interp=str(getattr(cfg, "nk_profile_interp", "smooth")),
        factuel_mse_spectral=factuel_mse_sp,
        factuel_penalties=factuel_pen,
        factuel_n_pix_lambda=factuel_n_pix,
        factuel_rmse_pwl_contrast=factuel_rmse_pwl_contrast,
    )

    lgr.info(
        "PIPELINE [%s] Stage entry | K_sigma=%d dim=%d local_only=%s smlf=%d -> RMSE start=%.6f",
        pipeline_seq,
        int(sigma_knots.size),
        int(dim),
        local_only,
        int(smlf),
        rmse_depart_local,
    )

    if smlf > 0:
        if stop_event.is_set():
            return None, None

        progress_cb(5, f"Mandatory local descent (maxfun={smlf})...")

        x_local, mse_local, n_loc_pre = _polish_lbfgsb_chunked(
            obj,
            x0_init,
            bounds_full,
            smlf,
            stop_event,
            progress_cb=progress_cb,
            live_cb=live_cb,
            sigma_knots=sigma_knots,
            progress_lo=5,
            progress_hi=15,
        )

        if stop_event.is_set():
            return None, None

        rmse_after_mand = float(np.sqrt(max(mse_local, 0.0)))

        _log_spline_pipeline_json(
            lgr,
            "stage_mandatory_local_done",
            seq=pipeline_seq,
            rmse_before=float(rmse_depart_local),
            rmse_after=rmse_after_mand,
            nfev_local=int(n_loc_pre),
            delta_rmse=float(rmse_after_mand - rmse_depart_local),
        )

        lgr.info(
            "PIPELINE [%s] Mandatory local descent done | RMSE %.6f -> %.6f (nfev~%d)",
            pipeline_seq,
            rmse_depart_local,
            rmse_after_mand,
            int(n_loc_pre),
        )

    # Local only. `local_only` is always True, so the PGlobal stage that came after this polish never ran; the
    # published version had removed it, and it is gone here too since 2026-10-06 (the owner's decision,
    # reports/PARITE_ZENODO_ECARTS_LONGS_2026-10-06.md).
    lgr.info(
        "INDEX_SPLINE step K_sigma=%s: local-only optimization | This run stays in local L-BFGS-B mode from the current seed.",
        int(sigma_knots.size),
    )

    if stop_event.is_set():
        return None, None

    progress_cb(2, "L-BFGS-B only (polish)...")

    x_best, final_mse, nitp = _polish_lbfgsb_chunked(
        obj,
        x_local,
        bounds_full,
        int(cfg.polish_maxfun),
        stop_event,
        progress_cb=progress_cb,
        live_cb=live_cb,
        sigma_knots=sigma_knots,
        progress_lo=5,
        progress_hi=100,
    )

    nit_combined = int(n_loc_pre + nitp)

    rmse_fin_loc = float(np.sqrt(max(final_mse, 0.0)))

    rmse_in_polish = float(np.sqrt(max(mse_local, 0.0)))

    _log_spline_pipeline_json(
        lgr,
        "stage_local_only_complete",
        seq=pipeline_seq,
        rmse_after_mandatory_local=rmse_in_polish,
        rmse_after_polish_only=rmse_fin_loc,
        nfev_lbfgsb=int(nitp),
        nit_combined=int(nit_combined),
        pglobal_skipped=True,
    )

    lgr.info(
        "PIPELINE [%s] Stage local-only done | RMSE after polish=%.6f (nfev L-BFGS-B~%d)",
        pipeline_seq,
        rmse_fin_loc,
        int(nitp),
    )

    out = _pack_spline_stage_result(
        cfg,
        sigma_knots,
        x_best,
        final_mse,
        0,
        nit_combined,
        stage_repli_local=False,
        pglobal_trust_rho=None,
    )

    return out, None
