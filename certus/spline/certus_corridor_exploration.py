import logging
import time

import numpy as np

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, Any
from certus.spline.certus_corridor_bootstrap import (
    _bootstrap_bands_result,
    _bootstrap_collect,
    _bootstrap_noisy_data,
    _bootstrap_pool_entry,
    _bootstrap_run_replicates,
    _bootstrap_single_replicate,
    _resample_residuals_block,
)
from certus.spline.certus_corridor_config import (
    CorridorLiveStreamer,
    CorridorWalkSideContext,
    ProfileCorridorConfig,
    RegularGridProfileContext,
    SplineOptConfig,
    _hetero_sigma_masked_from_base,
    clip_to_bounds,
    corridor_profile_refit_maxfun,
    x_slice_n_to_physical_nodes,
)
from certus.spline.certus_corridor_logger import _log_coaching_bootstrap_outcome
from certus.spline.certus_corridor_manual_grid_breakpoints import (
    _manual_grid_side_breakpoint,
    _ManualGridBreakpoints,
)
from certus.spline.certus_corridor_orchestrator_utils import (
    _best_fit_at_d,
    _build_emergency_fit_record,
    _generate_iso_phase_seed,
    _package_profile_grid_result,
    _profile_manual_grid_coverage_audit,
    _profile_p0_suspects,
    _theoretical_TR_from_base_result,
)
from certus.spline.certus_corridor_utils import (
    _bounds_for_nodes_only,
    _detect_corridor_spike,
    _extract_knots_and_nodes_from_result,
    _x_nodes0_from_mesh_x_if_consistent,
)
from certus.spline.certus_corridor_walk_steps import (
    _walk_adapt_step,
    _walk_admissible,
    _walk_log_point,
    _walk_seed_gate,
    _walk_spike_check,
    _walk_stop,
)

log = logging.getLogger('CERTUS')
_LOG_PREFIX = "INDEX_SPLINE [CORRIDOR EXPLORE]"
def _corridor_profile_walk_side(
    walk_sign: float,
    pconf: ProfileCorridorConfig,
    cfg: SplineOptConfig,
    sk: np.ndarray,
    d0: float,
    x_nodes_center: np.ndarray,
    x0_default: np.ndarray,
    bounds_nodes: np.ndarray,
    maxfun_prof: int,
    use_lr: bool,
    chi2_min: float,
    delta_chi2: float,
    rmse_thresh_active: float,
    rmse_opt: float,
    sig_t: float,
    sig_r: float,
    sigma_t_f_hetero: np.ndarray | None,
    sigma_r_f_hetero: np.ndarray | None,
    live_streamer: CorridorLiveStreamer | None = None,
    target_min_span: float = 0.0,
) -> dict[str, Any]:
    """One-sided d continuation (+d or -d). Use distinct ``pconf.rng_seed`` per thread when running in parallel."""
    d_vals: list[float] = []

    n_curves: list[np.ndarray] = []

    k_curves: list[np.ndarray] = []

    x_curves: list[np.ndarray] = []

    rmse_vals: list[float] = []

    chi2_vals: list[float] = []

    fit_nfev_values: list[float] = []

    fit_nit_values: list[float] = []

    fit_try_values: list[float] = []

    fit_fail_values: list[float] = []

    n_refines = 0
    seed_gate_eval_count = 0
    seed_gate_kept_count = 0
    seed_gate_delta_refit_minus_seed: list[float] = []

    # --- For local parabola tracking ---
    clean_d_vals: list[float] = [float(d0)]
    clean_rmse_vals: list[float] = [float(rmse_opt)]
    # B4 FIX: unbiased spike detection — track ALL evaluated points (ok or not)
    # so the parabola reflects the true RMSE(d) trend, not just accepted points.
    all_d_vals: list[float] = [float(d0)]
    all_rmse_vals: list[float] = [float(rmse_opt)]

    ctx = CorridorWalkSideContext(
        pconf=pconf,
        cfg=cfg,
        sk=sk,
        x_nodes_center=x_nodes_center,
        x0_default=x0_default,
        bounds_nodes=bounds_nodes,
        maxfun_prof=maxfun_prof,
        use_lr=use_lr,
        sig_t=sig_t,
        sig_r=sig_r,
        chi2_min=chi2_min,
        delta_chi2=delta_chi2,
        sigma_t_f_hetero=sigma_t_f_hetero,
        sigma_r_f_hetero=sigma_r_f_hetero,
        rmse_thresh_active=rmse_thresh_active,
        live_point_cb=live_streamer,
        d_vals=d_vals,
        n_curves=n_curves,
        k_curves=k_curves,
        rmse_vals=rmse_vals,
        chi2_vals=chi2_vals,
    )


    d_prev = float(d0)

    x_prev = np.asarray(x_nodes_center, dtype=np.float64).copy()

    step = float(max(1e-6, getattr(pconf, "step_nm_initial", pconf.step_nm)))

    step_growth = float(max(getattr(pconf, "step_growth", 1.4) or 1.4, 1.0))

    step_cap = float(max(getattr(pconf, "step_nm_max", pconf.step_nm), 1e-6))

    span = 0.0

    nsteps = 0

    effective_max_span = float(pconf.max_span_nm)
    _d_range = float(abs(max(cfg.d_lo, cfg.d_hi) - min(cfg.d_lo, cfg.d_hi)))
    _max_span_safety = min(_d_range * 0.45, max(effective_max_span * 30.0, 300.0))
    _span_hist: list[float] = [0.0]
    _rmse_hist: list[float] = [float(rmse_opt) if np.isfinite(float(rmse_opt)) else float("nan")]

    last_good_d: float | None = None

    last_good_x: np.ndarray | None = None
    last_good_y: float = -delta_chi2 if use_lr else (rmse_opt - rmse_thresh_active)

    dir_lbl = "+d" if float(walk_sign) > 0 else "-d"

    n_valid_side = 0
    _auto_escalated: bool = False  # P0.3: tracks if seed-gate escalation triggered

    log.info(
        "%s Walk %s: start d=%.6f nm | step=%.4g nm | span_max=%.4g nm",
        _LOG_PREFIX,
        dir_lbl,
        d_prev,
        step,
        float(pconf.max_span_nm),
    )

    while nsteps < int(pconf.max_steps_each_side) and span < effective_max_span:
        d_try = float(d_prev + walk_sign * step)

        if d_try < float(min(cfg.d_lo, cfg.d_hi)) - 1e-9 or d_try > float(max(cfg.d_lo, cfg.d_hi)) + 1e-9:
            log.info(
                "%s Walk %s: stop (d bound) | d_try=%.6f nm not in [%.6f, %.6f]",
                _LOG_PREFIX,
                dir_lbl,
                d_try,
                float(min(cfg.d_lo, cfg.d_hi)),
                float(max(cfg.d_lo, cfg.d_hi)),
            )

            break

        # --- Iso-Phase Warm-Start (Physics scaling) ---
        # Optical path invariant: n * d ~ constant. To stay exactly in the interference
        # valley without forcing the optimizer to slide down the gradient, we project n.
        x_smart_seed = _generate_iso_phase_seed(x_prev, sk, d_prev, d_try, cfg)

        fit, _, metricv = _best_fit_at_d(
            cfg,
            sk=sk,
            d_nm=float(d_try),
            x_seed_primary=x_smart_seed,
            x_seed_secondary=x_nodes_center,
            x_seed_default=x0_default,
            bounds_nodes=bounds_nodes,
            maxfun=maxfun_prof,
            use_lr=use_lr,
            sig_t=sig_t,
            sig_r=sig_r,
            chi2_min_ref=float(chi2_min) if (use_lr and np.isfinite(chi2_min)) else None,
            delta_chi2=float(delta_chi2) if np.isfinite(delta_chi2) else 0.0,
            pconf=pconf,
            stage_label=f"Step {dir_lbl}",
            sigma_t_f=sigma_t_f_hetero,
            sigma_r_f=sigma_r_f_hetero,
        )

        if fit is None or not np.isfinite(float(fit.get("rmse", float("nan")))):
            log.info("%s Walk %s: stop (fit invalid) | d=%.6f nm", _LOG_PREFIX, dir_lbl, d_try)

            break

        rm = float(fit["rmse"])
        seed_gate_eval_count, seed_gate_kept_count, maxfun_prof, _auto_escalated = _walk_seed_gate(
            fit=fit,
            dir_lbl=dir_lbl,
            nsteps=nsteps,
            eval_count=seed_gate_eval_count,
            kept_count=seed_gate_kept_count,
            deltas=seed_gate_delta_refit_minus_seed,
            maxfun_prof=maxfun_prof,
            auto_escalated=_auto_escalated,
        )

        ok, y_v, chi_v = _walk_admissible(
            use_lr=use_lr,
            rm=rm,
            metricv=metricv,
            chi2_min=chi2_min,
            delta_chi2=delta_chi2,
            rmse_thresh_active=rmse_thresh_active,
        )

        _walk_log_point(
            dir_lbl=dir_lbl,
            d_try=d_try,
            rm=rm,
            fit=fit,
            use_lr=use_lr,
            chi_v=chi_v,
            chi2_min=chi2_min,
            rmse_opt=rmse_opt,
        )

        fit_first = fit
        fit, rm, is_spike, maxfun_prof, pconf, metricv = _walk_spike_check(
            fit_at_d=_best_fit_at_d,
            metricv=metricv,
            cfg=cfg,
            sk=sk,
            pconf=pconf,
            maxfun_prof=maxfun_prof,
            d0=d0,
            d_try=d_try,
            rm=rm,
            fit=fit,
            all_d_vals=all_d_vals,
            all_rmse_vals=all_rmse_vals,
            dir_lbl=dir_lbl,
            x_smart_seed=x_smart_seed,
            x_nodes_center=x_nodes_center,
            x0_default=x0_default,
            bounds_nodes=bounds_nodes,
            use_lr=use_lr,
            sig_t=sig_t,
            sig_r=sig_r,
            chi2_min=chi2_min,
            delta_chi2=delta_chi2,
            sigma_t_f_hetero=sigma_t_f_hetero,
            sigma_r_f_hetero=sigma_r_f_hetero,
        )

        if is_spike:
            # Advance thickness to avoid looping, but do not add the point to results
            # and do not validate the step.
            d_prev = float(d_try)
            span = abs(float(d_try) - float(d0))
            nsteps += 1
            # x_prev remains the last stable point, favouring a good seed at the next step.
            continue

        if fit is not fit_first:
            # The retry replaced the fit: judge the point on the fit that is kept.
            ok, y_v, chi_v = _walk_admissible(
                use_lr=use_lr,
                rm=rm,
                metricv=metricv,
                chi2_min=chi2_min,
                delta_chi2=delta_chi2,
                rmse_thresh_active=rmse_thresh_active,
            )

        force_points = (
            nsteps < max(3, int(getattr(pconf, "min_valid_each_side", 0)))
            or (target_min_span > 0.0 and span < target_min_span)
        )

        if ok or force_points:
            d_vals.append(float(d_try))

            n_curves.append(np.asarray(fit["n_lam"], dtype=np.float64))

            k_curves.append(np.asarray(fit["k_lam"], dtype=np.float64))

            x_curves.append(np.asarray(fit["x_nodes_best"], dtype=np.float64).ravel().copy())

            rmse_vals.append(rm)

            chi2_vals.append(float(chi_v) if np.isfinite(chi_v) else float("nan"))
            if live_streamer is not None:
                live_streamer.push_point(
                    float(d_try),
                    float(rm),
                    np.asarray(fit["n_lam"], dtype=np.float64).ravel(),
                    np.asarray(fit["k_lam"], dtype=np.float64).ravel(),
                    float(chi_v) if np.isfinite(chi_v) else float("nan"),
                )

            fit_nfev_values.append(float(fit.get("nfev", float("nan"))))

            fit_nit_values.append(float(fit.get("nit", float("nan"))))

            fit_try_values.append(float(fit.get("n_try", float("nan"))))

            fit_fail_values.append(float(fit.get("n_failed_fit", float("nan"))))

            x_prev = np.asarray(fit["x_nodes_best"], dtype=np.float64).ravel().copy()

            d_prev = float(d_try)

            span = abs(d_prev - float(d0))
            if ok:
                last_good_d = float(d_prev)
                last_good_x = x_prev.copy()
                last_good_y = float(y_v)
                # Update the "clean" history for the parabola
                clean_d_vals.append(float(d_prev))
                clean_rmse_vals.append(float(rm))

            nsteps += 1

            step = min(step_cap, step * step_growth)

            _span_hist.append(span)
            _rmse_hist.append(rm)
            step, effective_max_span = _walk_adapt_step(
                step=step,
                step_cap=step_cap,
                span=span,
                rm=rm,
                rmse_thresh_active=rmse_thresh_active,
                span_hist=_span_hist,
                rmse_hist=_rmse_hist,
                clean_d_vals=clean_d_vals,
                clean_rmse_vals=clean_rmse_vals,
                use_lr=use_lr,
                d0=d0,
                d_prev=d_prev,
                walk_sign=walk_sign,
                effective_max_span=effective_max_span,
                max_span_safety=_max_span_safety,
                dir_lbl=dir_lbl,
            )

            if ok:
                n_valid_side += 1

            continue

        n_refines += _walk_stop(
            ctx=ctx,
            ok=bool(ok),
            force_points=bool(force_points),
            last_good_d=last_good_d,
            last_good_x=last_good_x,
            last_good_y=last_good_y,
            d_try=d_try,
            y_v=y_v,
            walk_sign=walk_sign,
            dir_lbl=dir_lbl,
            use_lr=use_lr,
            chi_v=chi_v,
            chi2_min=chi2_min,
            delta_chi2=delta_chi2,
            rm=rm,
            rmse_thresh_active=rmse_thresh_active,
        )

        break

    return {
        "d_vals": d_vals,
        "n_curves": n_curves,
        "k_curves": k_curves,
        "x_curves": x_curves,
        "rmse_vals": rmse_vals,
        "chi2_vals": chi2_vals,
        "fit_nfev_values": fit_nfev_values,
        "fit_nit_values": fit_nit_values,
        "fit_try_values": fit_try_values,
        "fit_fail_values": fit_fail_values,
        "n_valid_side": int(n_valid_side),
        "n_refines": int(n_refines),
        "seed_gate_eval_count": int(seed_gate_eval_count),
        "seed_gate_kept_count": int(seed_gate_kept_count),
        "seed_gate_delta_refit_minus_seed": seed_gate_delta_refit_minus_seed,
        "seed_gate_auto_escalated": bool(_auto_escalated),
    }
def compute_bootstrap_corridors_by_d(
    cfg: SplineOptConfig,
    base_result: dict,
    *,
    pconf: ProfileCorridorConfig,
    n_boot: int,
    percentile: float = 0.95,
    seed: int = 0,
    sigma_t: float | None = None,
    sigma_r: float | None = None,
    mode: str = "parametric",
    block_len: int = 1,
    quick_refit_maxfun: int | None = None,
    n_workers: int | None = None,
) -> dict[str, Any]:
    """V2.4: parametric bootstrap for bands.

    Builds B synthetic (T/R) datasets by adding Gaussian noise (sigma_T, sigma_R),

    reruns ``compute_profiled_corridors_by_d`` and aggregates:

      - n/k corridor percentiles (on lambda)

      - distribution of d_interval bounds.

    ``n_workers``: parallelism for replicates (``ProcessPoolExecutor``). Default: ``cfg.corridor_bootstrap_n_workers`` or 1.

    On failure (pickle, worker), falls back to sequential.

    """

    B = int(max(0, n_boot))

    if B <= 0:
        return {}

    p = float(np.clip(percentile, 0.5, 0.999999))

    q_lo = 0.5 * (1.0 - p)

    q_hi = 1.0 - q_lo

    rng = np.random.default_rng(int(seed))

    mode = str(mode or "parametric").strip().lower()

    if mode not in ("parametric", "residual"):
        mode = "parametric"

    blk = int(max(1, block_len))

    # Default sigma: consistent with LR mode (auto := RMSE_opt) when not provided.

    rmse_opt = float(base_result.get("rmse", float("nan")))

    sigma_auto = float(rmse_opt) if np.isfinite(rmse_opt) and rmse_opt > 0 else 1.0

    sig_t = float(sigma_t) if (sigma_t is not None and float(sigma_t) > 0) else sigma_auto

    sig_r = float(sigma_r) if (sigma_r is not None and float(sigma_r) > 0) else sigma_auto

    lam = np.asarray(cfg.lam_nm, dtype=np.float64).ravel()

    t0 = np.asarray(cfg.t_exp, dtype=np.float64).ravel() if cfg.t_exp is not None else None

    r0 = np.asarray(cfg.r_exp, dtype=np.float64).ravel() if cfg.r_exp is not None else None

    if lam.size < 3:
        return {}

    if t0 is not None and t0.size != lam.size:
        return {}

    if r0 is not None and r0.size != lam.size:
        return {}

    from certus.spline.spline_objective import _spline_objective_lam_mask

    qref = int(quick_refit_maxfun) if quick_refit_maxfun is not None else 0

    hetero_param = bool(getattr(cfg, "corridor_profile_d_sigma_hetero", False)) and mode == "parametric"

    floor_abs = max(1e-8, 0.01 * float(sigma_auto))

    h_scale = float(max(getattr(cfg, "corridor_profile_d_sigma_hetero_scale", 1.0) or 0.0, 0.0))

    st_hetero, sr_hetero = _hetero_sigma_masked_from_base(cfg, base_result, scale=h_scale, floor_abs=floor_abs)

    sigma_T_full: np.ndarray | None = None

    sigma_R_full: np.ndarray | None = None

    if hetero_param:
        mobj = _spline_objective_lam_mask(cfg)

        if st_hetero is not None and t0 is not None:
            sigma_T_full = np.full(lam.size, float(sig_t), dtype=np.float64)

            sigma_T_full[mobj] = np.asarray(st_hetero, dtype=np.float64).ravel()

        if sr_hetero is not None and r0 is not None:
            sigma_R_full = np.full(lam.size, float(sig_r), dtype=np.float64)

            sigma_R_full[mobj] = np.asarray(sr_hetero, dtype=np.float64).ravel()

    d_lo_list: list[float] = []

    d_hi_list: list[float] = []

    n_lo_list: list[np.ndarray] = []

    n_hi_list: list[np.ndarray] = []

    k_lo_list: list[np.ndarray] = []

    k_hi_list: list[np.ndarray] = []

    run_b: list[int] = []

    run_ok: list[int] = []

    run_dlo: list[float] = []

    run_dhi: list[float] = []

    run_nvalid: list[int] = []

    log.info(
        "%s [BOOT] start | mode=%s blk=%d | B=%d | p=%.3f (q=[%.4f,%.4f]) | sigma_T=%.6g sigma_R=%.6g | prof_mode=%s | "
        "hetero_sigma(lambda)=%s | quick_refit_maxfun=%d",
        _LOG_PREFIX,
        str(mode),
        int(blk),
        int(B),
        float(p),
        float(q_lo),
        float(q_hi),
        float(sig_t),
        float(sig_r),
        str(getattr(pconf, "mode", "alpha")),
        bool(hetero_param),
        int(qref),
    )

    # Residual mode: needs T_th / R_th and residuals.

    t_th0, r_th0 = (None, None)

    eT0, eR0 = (None, None)

    if mode == "residual":
        t_th0, r_th0 = _theoretical_TR_from_base_result(cfg, base_result)

        if t0 is not None and t_th0 is not None:
            m = np.isfinite(t0) & np.isfinite(t_th0)

            eT0 = (t0[m] - t_th0[m]).astype(np.float64, copy=False)

        if r0 is not None and r_th0 is not None:
            m = np.isfinite(r0) & np.isfinite(r_th0)

            eR0 = (r0[m] - r_th0[m]).astype(np.float64, copy=False)

        if (t0 is not None and (t_th0 is None or eT0 is None or eT0.size < 3)) and (r0 is None):
            return {}

        if (r0 is not None and (r_th0 is None or eR0 is None or eR0.size < 3)) and (t0 is None):
            return {}

    nw = int(n_workers) if n_workers is not None else int(getattr(cfg, "corridor_bootstrap_n_workers", 1) or 1)

    nw = max(1, nw)

    replicates: list[tuple[int, SplineOptConfig]] = []

    for b in range(B):
        t_b, r_b = _bootstrap_noisy_data(
            cfg,
            mode=mode,
            t0=t0,
            r0=r0,
            hetero_param=hetero_param,
            sigma_T_full=sigma_T_full,
            sigma_R_full=sigma_R_full,
            sig_t=sig_t,
            sig_r=sig_r,
            t_th0=t_th0,
            r_th0=r_th0,
            eT0=eT0,
            eR0=eR0,
            blk=blk,
            rng=rng,
        )

        cfg_b = cfg.replace(t_exp=t_b, r_exp=r_b)

        replicates.append((int(b), cfg_b))

    batch_out, boot_workers_effective = _bootstrap_run_replicates(
        replicates,
        base_result=base_result,
        pconf=pconf,
        qref=qref,
        lam=lam,
        nw=nw,
        B=B,
        run_replicate=_bootstrap_single_replicate,
    )

    n_ok = _bootstrap_collect(
        batch_out,
        B,
        d_lo_list=d_lo_list,
        d_hi_list=d_hi_list,
        n_lo_list=n_lo_list,
        n_hi_list=n_hi_list,
        k_lo_list=k_lo_list,
        k_hi_list=k_hi_list,
        run_b=run_b,
        run_ok=run_ok,
        run_dlo=run_dlo,
        run_dhi=run_dhi,
        run_nvalid=run_nvalid,
    )

    if n_ok < 3:
        log.warning("%s [BOOT] stop | too few valid runs (%d/%d)", _LOG_PREFIX, int(n_ok), int(B))

        _log_coaching_bootstrap_outcome(
            B=int(B),
            n_ok=int(n_ok),
            p=float(p),
            mode=str(mode),
            qref=int(qref),
            d_lo_q=float("nan"),
            d_hi_q=float("nan"),
        )

        return {}

    out = _bootstrap_bands_result(
        d_lo_list=d_lo_list,
        d_hi_list=d_hi_list,
        n_lo_list=n_lo_list,
        n_hi_list=n_hi_list,
        k_lo_list=k_lo_list,
        k_hi_list=k_hi_list,
        q_lo=q_lo,
        q_hi=q_hi,
        B=B,
        n_ok=n_ok,
        seed=seed,
        p=p,
        sig_t=sig_t,
        sig_r=sig_r,
        mode=mode,
        blk=blk,
        run_b=run_b,
        run_ok=run_ok,
        run_dlo=run_dlo,
        run_dhi=run_dhi,
        run_nvalid=run_nvalid,
        qref=qref,
        hetero_param=hetero_param,
        boot_workers_effective=boot_workers_effective,
    )

    log.info(
        "%s [BOOT] done | ok=%d/%d | d_lo q=%.4f | d_hi q=%.4f",
        _LOG_PREFIX,
        int(n_ok),
        int(B),
        float(out["boot_d_lo_q_nm"]),
        float(out["boot_d_hi_q_nm"]),
    )

    _log_coaching_bootstrap_outcome(
        B=int(B),
        n_ok=int(n_ok),
        p=float(p),
        mode=str(mode),
        qref=int(qref),
        d_lo_q=float(out["boot_d_lo_q_nm"]),
        d_hi_q=float(out["boot_d_hi_q_nm"]),
    )

    return out
def _nominal_base_for_grid(cfg: SplineOptConfig, base_result: dict) -> tuple[dict[str, Any], bool]:
    """The result the grid starts from: the scientific nominal one when the result holds it (True), else the result itself."""
    from certus.spline.spline_finalize import extract_nominal_best_polished_corridor_reference

    nom_pack = extract_nominal_best_polished_corridor_reference(base_result)


    if nom_pack is None:
        return dict(base_result), False
    skn = np.asarray(nom_pack["sigma_knots"], dtype=np.float64).ravel()

    xsg = nom_pack.get("x_seg_spline_sigma")

    base_eff = dict(base_result)

    base_eff["n_lam"] = np.asarray(nom_pack["n_lam"], dtype=np.float64).copy()

    base_eff["k_lam"] = np.asarray(nom_pack["k_lam"], dtype=np.float64).copy()

    base_eff["d_nm"] = float(nom_pack["d_nm"])

    if skn.size >= 2:
        base_eff["sigma_knots"] = skn.copy()

    if xsg is not None:
        xa = np.asarray(xsg, dtype=np.float64).ravel()

        k_sig = int(skn.size)

        if xa.size == 1 + 2 * k_sig:
            base_eff["x_seg_spline_sigma"] = xa.copy()

            base_eff["x"] = xa.copy()

            n_slice_x = xa[1 : 1 + k_sig]

            L_slice_x = xa[1 + k_sig : 1 + 2 * k_sig]

            base_eff["L_nodes"] = np.asarray(L_slice_x, dtype=np.float64).copy()

            if cfg.n_mono_band_nm is None:
                base_eff["n_nodes_physical"] = np.asarray(n_slice_x, dtype=np.float64).copy()

            else:
                base_eff["n_nodes_physical"] = x_slice_n_to_physical_nodes(n_slice_x, skn, cfg.n_mono_band_nm)
    return base_eff, True


def _grid_start_nodes(cfg: SplineOptConfig, base_eff: dict[str, Any]) -> tuple[np.ndarray, float, np.ndarray, np.ndarray]:
    """(sigma knots, thickness, start vector of the nodes n and ln k inside their bounds, these bounds)."""
    sk, _n_phys0, _L0, d0, _ = _extract_knots_and_nodes_from_result(base_eff)


    x_nodes0 = _x_nodes0_from_mesh_x_if_consistent(base_eff, sk=sk, d0_nm=float(d0))

    if x_nodes0 is None:
        if cfg.n_mono_band_nm is None:
            n_slice0 = np.asarray(_n_phys0, dtype=np.float64).copy()

        else:
            from certus.spline.spline_objective import physical_nodes_to_x_slice_n

            n_slice0 = physical_nodes_to_x_slice_n(_n_phys0, sk, cfg.n_mono_band_nm)

        x_nodes0 = np.concatenate((n_slice0, np.asarray(_L0, dtype=np.float64).copy()))

    # P1.3 FIX: Pass k_hard_lower_bound to enforce physical k >= 0 constraint
    bounds_nodes, _ = _bounds_for_nodes_only(cfg, int(sk.size), k_hard_lower_bound=0.0)

    x_nodes0 = clip_to_bounds(np.asarray(x_nodes0, dtype=np.float64).ravel(), bounds_nodes[:, 0], bounds_nodes[:, 1])
    return sk, d0, x_nodes0, bounds_nodes


def _unique_thicknesses(d_targets_nm: np.ndarray) -> np.ndarray:
    """The finite thicknesses, increasing, without those that repeat within 1e-9 nm."""
    raw = np.asarray(d_targets_nm, dtype=np.float64).ravel()
    d_unique: list[float] = []
    for v in sorted({float(x) for x in raw[np.isfinite(raw)].tolist()}):
        if not d_unique or abs(v - d_unique[-1]) > 1e-9:
            d_unique.append(v)
    return np.asarray(d_unique, dtype=np.float64)


def _grid_visit_order(d_arr: np.ndarray, visit_anchor_nm: float | None, d0_nm: float) -> tuple[int, list[int]]:
    """(index of the centre, indices in visiting order: the centre, then right and left in turn)."""
    # Sweep center: requested grid (visit_anchor_nm or target median), not the nominal pack d.
    # Otherwise the "first/last" order remains anchored on the old thickness after GUI recentering.
    if visit_anchor_nm is not None and np.isfinite(float(visit_anchor_nm)):
        d_visit_anchor = float(visit_anchor_nm)

    else:
        d_visit_anchor = float(np.median(d_arr)) if d_arr.size else d0_nm

    i_center = int(np.argmin(np.abs(d_arr - float(d_visit_anchor))))

    visit_indices: list[int] = [i_center]

    for ofs in range(1, int(d_arr.size)):
        i_r = i_center + ofs

        if i_r < int(d_arr.size):
            visit_indices.append(int(i_r))

        i_l = i_center - ofs

        if i_l >= 0:
            visit_indices.append(int(i_l))

    if visit_indices:
        order_dbg = np.asarray([float(d_arr[i]) for i in visit_indices], dtype=np.float64)
        log.info(
            "%s manual RMSE(d) grid strategy | visit_start_d=%.6f nm (anchor=%.6f) | nominal_pack_d=%.6f nm | "
            "visit_order=%d pts | first=%s | last=%s",
            _LOG_PREFIX,
            float(d_arr[i_center]),
            float(d_visit_anchor),
            d0_nm,
            int(order_dbg.size),
            (", ".join(f"{v:.4f}" for v in order_dbg[: min(5, int(order_dbg.size))]) if order_dbg.size > 0 else "-"),
            (
                ", ".join(f"{v:.4f}" for v in order_dbg[max(0, int(order_dbg.size) - 5) :])
                if order_dbg.size > 0
                else "-"
            ),
        )
    return i_center, visit_indices


def _walk_manual_grid(
    ctx: RegularGridProfileContext,
    brk: _ManualGridBreakpoints,
    x_nodes0: np.ndarray,
    visit_indices: list[int],
    i_center: int,
    progress_cb: Any | None,
) -> np.ndarray:
    """Fit each thickness from the end of its neighbour on the same side; the records go to `ctx`. Returns the centre's end."""
    x_seed_center = np.asarray(x_nodes0, dtype=np.float64).ravel().copy()

    x_seed_right = np.asarray(x_nodes0, dtype=np.float64).ravel().copy()

    x_seed_left = np.asarray(x_nodes0, dtype=np.float64).ravel().copy()
    for step_i, ji in enumerate(visit_indices):
        if ctx.stop_check is not None and bool(ctx.stop_check()):
            log.info("%s manual grid: stop requested after %d/%d points", _LOG_PREFIX, step_i, ctx.n_tot)

            break

        d_t = float(ctx.d_arr[int(ji)])

        if progress_cb is not None:
            try:
                progress_cb(float(step_i) / float(max(1, ctx.n_tot)), f"RMSE grid: d={d_t:.4f} nm ({step_i + 1}/{ctx.n_tot})")

            except (TypeError, ValueError, RuntimeError, AttributeError):
                log.debug("%s failed to invoke progress_cb in _execute_manual_grid (non-critical)", _LOG_PREFIX)

        if int(ji) == i_center:
            x_seed_in = x_seed_center

            side = 0

        elif int(ji) > i_center:
            x_seed_in = x_seed_right

            side = +1

        else:
            x_seed_in = x_seed_left

            side = -1

        fit = ctx._fit_point_with_extra_polish(float(d_t), x_seed_in)

        if fit is None:
            log.info("%s manual grid: refit failed at d=%.6f nm", _LOG_PREFIX, d_t)

            continue

        point_status_code = 0
        if bool(fit.get("fallback_from_objective", False)):
            point_status_code = 2
        elif bool(fit.get("fallback_from_seed", False)):
            point_status_code = 1
        if not ctx._append_fit_record(
            d_t,
            fit,
            point_kind=0,
            point_status_code=int(point_status_code),
        ):
            continue

        x_seed_new = np.asarray(fit.get("x_nodes_best", x_seed_in), dtype=np.float64).ravel().copy()

        if int(ji) == i_center:
            x_seed_center = x_seed_new

            x_seed_right = x_seed_new.copy()

            x_seed_left = x_seed_new.copy()

        elif int(ji) > i_center:
            x_seed_right = x_seed_new

        else:
            x_seed_left = x_seed_new

        ctx._emit_live(float(d_t), float(step_i + 1) / float(max(1, ctx.n_tot)))

        if side != 0:
            x_seed_rev_end = _manual_grid_side_breakpoint(
                brk,
                ctx,
                side=int(side),
                ji=int(ji),
                step_i=int(step_i),
                d_t=float(d_t),
                fit=fit,
                x_seed_new=x_seed_new,
            )
            if x_seed_rev_end is not None:
                if side > 0:
                    x_seed_left = x_seed_rev_end
                else:
                    x_seed_right = x_seed_rev_end
    return x_seed_center


def compute_regular_grid_rmse_profile(
    cfg: SplineOptConfig,
    base_result: dict,
    d_targets_nm: np.ndarray,
    *,
    profile_polish_maxfun: int | None = None,
    breakpoint_lookback_points: int = 5,
    visit_anchor_nm: float | None = None,
    progress_cb: Any | None = None,
    stop_check: Any | None = None,
    live_cb: Any | None = None,
) -> dict[str, Any]:
    """Recompute RMSE(d) on an imposed thickness grid (refit n,L at fixed d).

    Same convention as corridor profiling ("scientific nominal" base if available,

    otherwise ``base_result`` as-is). Returns ``profile_d_*`` keys to merge into the GUI result dict.

    """


    t0 = time.perf_counter()

    base_eff, nom_pack_present = _nominal_base_for_grid(cfg, base_result)
    sk, d0, x_nodes0, bounds_nodes = _grid_start_nodes(cfg, base_eff)
    k = int(sk.size)

    d_arr = _unique_thicknesses(d_targets_nm)
    if d_arr.size == 0:
        return {"profile_d_status": "manual_grid_empty", "profile_d_manual_grid_note": "no finite d targets"}
    i_center, visit_indices = _grid_visit_order(d_arr, visit_anchor_nm, float(d0))

    maxfun_base = int(corridor_profile_refit_maxfun(cfg, profile_polish_maxfun))

    # User request: push per-point refit/polish further for RMSE(d) grid.
    maxfun = int(max(maxfun_base, round(1.8 * float(maxfun_base))))

    maxfun_polish = int(max(maxfun + 1, round(1.35 * float(maxfun))))

    lam_full = np.asarray(cfg.lam_nm, dtype=np.float64).ravel()

    d_list: list[float] = []

    r_list: list[float] = []

    n_list: list[np.ndarray] = []

    k_list: list[np.ndarray] = []

    nit_list: list[float] = []

    nfev_list: list[float] = []

    point_kind_list: list[int] = []
    # 0=fit, 1=fallback_seed, 2=fallback_objective, 3=fallback_emergency
    point_status_code_list: list[int] = []
    # x_nodes_best per point — used by P0 re-pass to identify the global-best seed.
    x_nodes_best_list: list[np.ndarray] = []

    n_tot = len(visit_indices)

    step_ref = float(np.nanmedian(np.abs(np.diff(d_arr)))) if d_arr.size >= 2 else 1.0

    step_ref = float(max(step_ref, 1e-4))

    branch_events: list[dict[str, float]] = []

    max_branch_events = 6

    max_extra_per_event = 30

    d_lo_grid = float(np.min(d_arr))

    d_hi_grid = float(np.max(d_arr))

    # Important: do NOT constrain manual grid exploration by the initial stage-2 d bounds.
    # We keep a local envelope around the user-requested RMSE(d) grid and allow reverse extras.
    d_lo_b = float(d_lo_grid - float(max_extra_per_event) * 0.5 * float(step_ref))

    d_hi_b = float(d_hi_grid + float(max_extra_per_event) * 0.5 * float(step_ref))

    rmse_abs_candidates = [
        float(base_result.get("rmse", float("nan"))),
        float(base_result.get("spectral_rmse_best_value", float("nan"))),
        float(base_result.get("spectral_rmse_segments", float("nan"))),
        float(base_eff.get("rmse", float("nan"))),
        float(base_eff.get("spectral_rmse_best_value", float("nan"))),
        float(base_eff.get("spectral_rmse_segments", float("nan"))),
    ]
    rmse_abs_ref = float(min([v for v in rmse_abs_candidates if np.isfinite(v)], default=float("nan")))
    # Baseline nominal RMSE (before any global-opt update) to compare against the discrete grid minimum.
    rmse_nominal_baseline_for_grid = float(rmse_abs_ref)

    abs_best_seen_rmse = float("inf")


    lookback_points = int(max(2, breakpoint_lookback_points))
    min_gain_abs_prevn = 2e-6
    min_gain_rel_prevn = 5e-4
    min_gain_abs_parab = 2e-6
    min_breakpoint_spacing_points = max(6, int(lookback_points))

    brk = _ManualGridBreakpoints(
        cfg=cfg,
        sk=sk,
        k=k,
        base_eff=base_eff,
        lookback_points=lookback_points,
        min_gain_abs_prevn=min_gain_abs_prevn,
        min_gain_rel_prevn=min_gain_rel_prevn,
        min_gain_abs_parab=min_gain_abs_parab,
        min_breakpoint_spacing_points=min_breakpoint_spacing_points,
        max_branch_events=max_branch_events,
        maxfun_global=int(max(300, maxfun_polish, maxfun, maxfun_base)),
        rmse_abs_ref=rmse_abs_ref,
        branch_events=branch_events,
    )

    log.info(
        "%s manual RMSE(d) grid budgets | base_maxfun=%d | point_maxfun=%d | polish_maxfun=%d | break_lookback=%d | explore_bounds=[%.6f, %.6f] nm",
        _LOG_PREFIX,
        int(maxfun_base),
        int(maxfun),
        int(maxfun_polish),
        int(lookback_points),
        float(d_lo_b),
        float(d_hi_b),
    )

    ctx = RegularGridProfileContext(
        cfg=cfg, sk=sk, bounds_nodes=bounds_nodes, lam_full=lam_full,
        maxfun=maxfun, maxfun_polish=maxfun_polish, live_cb=live_cb,
        d_arr=d_arr, n_tot=n_tot, step_ref=step_ref, d_lo_b=d_lo_b, d_hi_b=d_hi_b,
        stop_check=stop_check, max_extra_per_event=max_extra_per_event, k=k,
        abs_best_seen_rmse=abs_best_seen_rmse,
        d_list=d_list, r_list=r_list, n_list=n_list, k_list=k_list,
        nit_list=nit_list, nfev_list=nfev_list,
        point_kind_list=point_kind_list, point_status_code_list=point_status_code_list,
        x_nodes_best_list=x_nodes_best_list, branch_events=branch_events
    )

    x_seed_center = _walk_manual_grid(ctx, brk, x_nodes0, visit_indices, i_center, progress_cb)

    # -- P0 re-pass: rescue points trapped in a local (n,k) minimum ----------
    # Problem: chained warm-start (each point seeded from its neighbor)
    # can propagate a bad local minimum across an entire exploration arm.
    # Solution: after the main loop, re-fit each "suspect" point once
    # using the seed from the global optimum.
    _profile_p0_suspects(
        d_list,
        r_list,
        x_nodes_best_list,
        n_list,
        k_list,
        nfev_list,
        k,
        lam_full,
        stop_check,
        ctx._fit_point_with_extra_polish,
        ctx._touch_absolute_best,
    )
    # ─────────────────────────────────────────────────────────────────────────────

    coverage_complete = _profile_manual_grid_coverage_audit(
        d_arr,
        d_list,
        point_kind_list,
        x_seed_center,
        x_nodes0,
        bounds_nodes,
        lam_full,
        sk,
        cfg,
        base_eff,
        r_list,
        brk.rmse_abs_ref,
        k,
        _build_emergency_fit_record,
        ctx._append_fit_record,
        ctx._emit_live,
    )

    return _package_profile_grid_result(
        d_list=d_list,
        r_list=r_list,
        n_list=n_list,
        k_list=k_list,
        nit_list=nit_list,
        nfev_list=nfev_list,
        point_kind_list=point_kind_list,
        point_status_code_list=point_status_code_list,
        x_nodes_best_list=x_nodes_best_list,
        t0=t0,
        d_arr=d_arr,
        d0=d0,
        i_center=i_center,
        nom_pack_present=nom_pack_present,
        n_branch_trigger=brk.n_branch_trigger,
        n_branch_extra_points=brk.n_branch_extra_points,
        n_global_opt_runs=brk.n_global_opt_runs,
        n_global_opt_improved=brk.n_global_opt_improved,
        branch_events=branch_events,
        global_opt_events=brk.global_opt_events,
        best_global_rmse=brk.best_global_rmse,
        best_global_result=brk.best_global_result,
        rmse_nominal_baseline_for_grid=rmse_nominal_baseline_for_grid,
        rmse_abs_ref=brk.rmse_abs_ref,
        sk=sk,
        cfg=cfg,
        base_eff=base_eff,
        k=k,
        coverage_complete=coverage_complete,
    )