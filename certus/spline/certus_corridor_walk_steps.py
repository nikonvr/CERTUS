"""Steps of the one-sided d continuation (moved out of certus_corridor_exploration).

``_corridor_profile_walk_side`` keeps the loop and its state; these helpers hold the per-point
log, the spike check against the local parabola (with its retry), the adaptive step (secant,
parabola, span extension) and the stop on the first inadmissible point.
"""

import logging
from collections.abc import Callable

import numpy as np

from certus.core.certus_core import Any
from certus.spline.certus_corridor_utils import _detect_corridor_spike

log = logging.getLogger("CERTUS")
_LOG_PREFIX = "INDEX_SPLINE [CORRIDOR EXPLORE]"


def _seed_gate_values(fit: dict[str, Any]) -> tuple[bool, Any, Any]:
    """(has_seed_gate, rmse_seed_before_refit, rmse_refit_attempted) of a fit."""
    rmse_seed_fit = fit.get("rmse_seed_before_refit")
    rmse_refit_fit = fit.get("rmse_refit_attempted")
    has_seed_gate = (
        rmse_seed_fit is not None
        and rmse_refit_fit is not None
        and np.isfinite(float(rmse_seed_fit))
        and np.isfinite(float(rmse_refit_fit))
    )
    return has_seed_gate, rmse_seed_fit, rmse_refit_fit


def _walk_seed_gate(
    *,
    fit: dict[str, Any],
    dir_lbl: str,
    nsteps: int,
    eval_count: int,
    kept_count: int,
    deltas: list[float],
    maxfun_prof: int,
    auto_escalated: bool,
) -> tuple[int, int, int, bool]:
    """Count the seed-gate outcome of a fit; double maxfun once if the gate saturates early.

    ``deltas`` is appended in place. Returns (eval_count, kept_count, maxfun_prof, auto_escalated).
    """
    has_seed_gate, rmse_seed_fit, rmse_refit_fit = _seed_gate_values(fit)
    if has_seed_gate:
        eval_count += 1
        if bool(fit.get("seed_kept_over_refit", False)):
            kept_count += 1
        deltas.append(float(rmse_refit_fit) - float(rmse_seed_fit))  # type: ignore[arg-type]

    # P0.3 FIX: Auto-escalation if seed-gate saturating (>50% kept on first 3 evals)
    if eval_count >= 3 and nsteps <= 5:
        _kept_rate = float(kept_count) / float(eval_count)
        if _kept_rate > 0.5 and not auto_escalated:
            auto_escalated = True
            _old_maxfun = maxfun_prof
            maxfun_prof = int(maxfun_prof * 2.0)
            log.warning(
                "%s Walk %s: seed-gate saturation detected (%.0f%% kept). "
                "Auto-escalating maxfun %d -> %d. Consider increasing polish budget or enabling refit_pure_spectral.",
                _LOG_PREFIX,
                dir_lbl,
                100.0 * _kept_rate,
                _old_maxfun,
                maxfun_prof,
            )
    return eval_count, kept_count, maxfun_prof, auto_escalated


def _walk_admissible(
    *,
    use_lr: bool,
    rm: float,
    metricv: float,
    chi2_min: float,
    delta_chi2: float,
    rmse_thresh_active: float,
) -> tuple[Any, float, float]:
    """Admissibility of a walk point: (ok, signed distance to the threshold, chi2 or NaN)."""
    ok = False
    chi_v = float("nan")
    y_v = float("nan")

    if use_lr:
        chi_v = float(metricv)
        y_v = chi_v - (chi2_min + delta_chi2)
        ok = np.isfinite(chi_v) and np.isfinite(chi2_min) and (y_v <= 0)
    else:
        y_v = rm - rmse_thresh_active
        ok = rm <= rmse_thresh_active
    return ok, y_v, chi_v


def _walk_log_point(
    *,
    dir_lbl: str,
    d_try: float,
    rm: float,
    fit: dict[str, Any],
    use_lr: bool,
    chi_v: float,
    chi2_min: float,
    rmse_opt: float,
) -> None:
    has_seed_gate, rmse_seed_fit, rmse_refit_fit = _seed_gate_values(fit)
    if use_lr:
        log.info(
            "%s Walk %s: d=%.6f nm | chi2=%.8f | Deltachi2=%+.8f | RMSE=%.8f | nit=%d nfev=%d",
            _LOG_PREFIX,
            dir_lbl,
            float(d_try),
            float(chi_v),
            float(chi_v - chi2_min) if np.isfinite(chi2_min) else float("nan"),
            float(rm),
            int(fit.get("nit", 0)),
            int(fit.get("nfev", 0)),
        )

    else:
        log.info(
            "%s Walk %s: d=%.6f nm | RMSE=%.8f | DeltaRMSE(vs_ref_best)=%+.8f | seed_gate=%s | DeltaRMSE(refit-seed)=%s | nit=%d nfev=%d",
            _LOG_PREFIX,
            dir_lbl,
            float(d_try),
            float(rm),
            float(rm - rmse_opt) if np.isfinite(rmse_opt) else float("nan"),
            "kept" if bool(fit.get("seed_kept_over_refit", False)) else "refit",
            (f"{(float(rmse_refit_fit) - float(rmse_seed_fit)):+.8f}" if has_seed_gate else "n/a"),
            int(fit.get("nit", 0)),
            int(fit.get("nfev", 0)),
        )


def _walk_spike_check(
    *,
    fit_at_d: Callable[..., tuple[dict[str, Any] | None, bool, float]],
    metricv: float,
    cfg: Any,
    sk: np.ndarray,
    pconf: Any,
    maxfun_prof: int,
    d0: float,
    d_try: float,
    rm: float,
    fit: dict[str, Any],
    all_d_vals: list[float],
    all_rmse_vals: list[float],
    dir_lbl: str,
    x_smart_seed: np.ndarray,
    x_nodes_center: np.ndarray,
    x0_default: np.ndarray,
    bounds_nodes: np.ndarray,
    use_lr: bool,
    sig_t: float,
    sig_r: float,
    chi2_min: float,
    delta_chi2: float,
    sigma_t_f_hetero: np.ndarray | None,
    sigma_r_f_hetero: np.ndarray | None,
) -> tuple[dict[str, Any], float, bool, int, Any, float]:
    """Spike check of the new point; returns (fit, rmse, rejected, maxfun_prof, pconf, metric of the fit kept)."""
    # --- Spike detection vs local parabola ---
    # B4 FIX: use all_d_vals/all_rmse_vals (every evaluated point) instead of
    # d_vals/rmse_vals (accepted-only). This prevents the parabola from being
    # biased toward low-RMSE points and incorrectly flagging natural RMSE rises.
    # Detection MUST occur BEFORE adding the current point to the history.
    #
    # The two append() calls preceded the invocation: the tested point was thus included in
    # the parabola meant to PREDICT it. A point always fits a fit that
    # contains it — spike detection was thus largely neutralized, especially
    # since the history is short (at the beginning of the corridor, the parabola passed
    # exactly through the point and the deviation was zero by construction).
    parab_tol_abs = float(getattr(pconf, "parabola_spike_tolerance_abs", 2e-5))
    is_spike, rm_pred, _tol_eff, _sigma = _detect_corridor_spike(
        all_d_vals, all_rmse_vals, d_try, rm, float(d0), parab_tol_abs
    )

    all_d_vals.append(float(d_try))
    all_rmse_vals.append(float(rm))

    # Smart escalation: if the points are too dispersed vs parabola, the optimizations
    # are insufficiently pushed. Increase rigor globally for this corridor side.
    if np.isfinite(_sigma) and _sigma > max(parab_tol_abs, 2e-5) * 1.5:
        if maxfun_prof < 2000:
            _old_maxfun = maxfun_prof
            maxfun_prof = int(maxfun_prof * 1.5)
            pconf = pconf.replace(n_starts=max(4, int(pconf.n_starts) + 1))
            log.warning(
                "%s Walk %s: high dispersion vs parabola (sigma=%.6f > tol). "
                "Intelligently pushing optimizations further: maxfun %d -> %d, n_starts -> %d.",
                _LOG_PREFIX, dir_lbl, _sigma, _old_maxfun, maxfun_prof, pconf.n_starts
            )
            if not is_spike and rm > rm_pred:
                # Point might be slightly off but not a massive spike, still force a retry
                # to clean it up under the new rigorous settings.
                is_spike = True

    if is_spike:
        log.info(
            "%s Walk %s: spike/noise detected at d=%.6f nm (RMSE=%.8f vs pred=%.8f). Retrying with jitter...",
            _LOG_PREFIX,
            dir_lbl,
            d_try,
            rm,
            rm_pred,
        )
        pconf_retry = pconf.replace(n_starts=max(4, int(pconf.n_starts) + 2))

        fit_retry, _, metric_retry = fit_at_d(
            cfg,
            sk=sk,
            d_nm=float(d_try),
            x_seed_primary=x_smart_seed,
            x_seed_secondary=x_nodes_center,
            x_seed_default=x0_default,
            bounds_nodes=bounds_nodes,
            maxfun=maxfun_prof * 2,
            use_lr=use_lr,
            sig_t=sig_t,
            sig_r=sig_r,
            chi2_min_ref=chi2_min if use_lr else None,
            delta_chi2=delta_chi2,
            pconf=pconf_retry,
            stage_label=f"Retry {dir_lbl}",
            sigma_t_f=sigma_t_f_hetero,
            sigma_r_f=sigma_r_f_hetero,
        )

        if fit_retry is not None:
            rm_retry = float(fit_retry.get("rmse", float("inf")))
            if rm_retry < rm:
                log.info("%s Walk %s: retry improved RMSE %.8f -> %.8f", _LOG_PREFIX, dir_lbl, rm, rm_retry)
                fit = fit_retry
                rm = rm_retry
                metricv = float(metric_retry)
                all_rmse_vals[-1] = rm  # P0.3 FIX: Update the tracked history with the improved value
                # Re-check after retry
                if rm <= rm_pred + _tol_eff:
                    is_spike = False
                    log.info("%s Walk %s: retry recovered point at d=%.6f nm", _LOG_PREFIX, dir_lbl, d_try)

    if is_spike:
        log.warning(
            "%s Walk %s: rejecting point at d=%.6f nm (persistent spike RMSE=%.8f vs pred=%.8f).",
            _LOG_PREFIX,
            dir_lbl,
            d_try,
            rm,
            rm_pred,
        )
        # Remove the rejected point from the history so it doesn't corrupt future parabola fits
        all_d_vals.pop()
        all_rmse_vals.pop()

    return fit, rm, bool(is_spike), maxfun_prof, pconf, metricv


def _walk_adapt_step(
    *,
    step: float,
    step_cap: float,
    span: float,
    rm: float,
    rmse_thresh_active: float,
    span_hist: list[float],
    rmse_hist: list[float],
    clean_d_vals: list[float],
    clean_rmse_vals: list[float],
    use_lr: bool,
    d0: float,
    d_prev: float,
    walk_sign: float,
    effective_max_span: float,
    max_span_safety: float,
    dir_lbl: str,
) -> tuple[float, float]:
    """Secant and parabola step predictions, and span extension; returns (step, effective_max_span)."""
    _span_hist = span_hist
    _rmse_hist = rmse_hist
    _max_span_safety = max_span_safety
    if len(_span_hist) >= 3 and rm < rmse_thresh_active and np.isfinite(rmse_thresh_active) and np.isfinite(rm):
        _slope = float("nan")
        _nm_remaining = float("nan")
        _ds = _span_hist[-1] - _span_hist[-2]
        _dr = _rmse_hist[-1] - _rmse_hist[-2]
        if _ds > 1e-10 and _dr > 1e-15:
            _slope = _dr / _ds
            _nm_remaining = (rmse_thresh_active - rm) / _slope
            secant_step = float(np.clip(_nm_remaining, step, step_cap * 2.0))
            if secant_step > step:
                step = secant_step

        # Parabolic prediction: fit quadratic on last 3 clean points to estimate
        # distance to threshold more accurately than the linear secant.
        if len(clean_d_vals) >= 3 and not use_lr:
            try:
                _cd = np.asarray(clean_d_vals[-3:], dtype=np.float64) - float(d0)
                _cr = np.asarray(clean_rmse_vals[-3:], dtype=np.float64)
                _pa, _pb, _pc = np.polyfit(_cd, _cr, 2)
                if np.isfinite(_pa) and _pa > 0.0:
                    _disc = _pb**2 - 4.0 * _pa * (_pc - float(rmse_thresh_active))
                    if _disc >= 0.0:
                        _root = (-_pb + float(walk_sign) * np.sqrt(_disc)) / (2.0 * _pa)
                        _d_pred = float(d0) + float(_root)
                        _para_step = abs(_d_pred - float(d_prev)) * 0.85
                        if np.isfinite(_para_step) and _para_step > step:
                            step = float(np.clip(_para_step, step, step_cap * 3.0))
                            log.debug(
                                "%s Walk %s: parabolic step prediction d_boundary~%.4f nm -> step %.4g nm",
                                _LOG_PREFIX,
                                dir_lbl,
                                float(_d_pred),
                                float(step),
                            )
            except (np.linalg.LinAlgError, ValueError):
                log.debug("%s parabola fit failed at d=%.6f nm (non-critical)", _LOG_PREFIX, float(d0))

        if np.isfinite(_slope) and np.isfinite(_nm_remaining) and _nm_remaining > 0.0:
            _projected = span + _nm_remaining * 1.15
            if _projected > effective_max_span:
                _new_span = min(_projected, _max_span_safety)
                if _new_span > effective_max_span + 0.5:
                    log.info(
                        "%s Walk %s: auto-extend span %.1f -> %.1f nm "
                        "(RMSE slope=%.3g /nm, ~%.1f nm to threshold)",
                        _LOG_PREFIX,
                        dir_lbl,
                        effective_max_span,
                        _new_span,
                        _slope,
                        _nm_remaining,
                    )
                effective_max_span = max(effective_max_span, _new_span)
    return step, effective_max_span


def _walk_stop(
    *,
    ctx: Any,
    ok: bool,
    force_points: bool,
    last_good_d: float | None,
    last_good_x: np.ndarray | None,
    last_good_y: float,
    d_try: float,
    y_v: float,
    walk_sign: float,
    dir_lbl: str,
    use_lr: bool,
    chi_v: float,
    chi2_min: float,
    delta_chi2: float,
    rm: float,
    rmse_thresh_active: float,
) -> int:
    """Boundary refinement and stop log on the first inadmissible point; returns the refinements made."""
    n_refines = 0
    if not ok and not force_points and last_good_d is not None and last_good_x is not None:
        rb = ctx.refine_bracket(last_good_d, last_good_x, last_good_y, float(d_try), y_v, walk_sign)

        if rb is not None:
            n_refines += 1

            log.info(
                "%s Walk %s: refined boundary on admissible side ~ d=%.6f nm",
                _LOG_PREFIX,
                dir_lbl,
                float(rb[0]),
            )

    if use_lr and np.isfinite(chi_v) and np.isfinite(chi2_min):
        chi_lim = float(chi2_min) + float(delta_chi2)

        log.info(
            "%s Walk %s: stop (LR Deltaχ²) | d=%.6f nm χ²=%.6g > χ²_center+Delta=%.6g "
            "(Deltaχ² vs center=%+.6g | RMSE=%.8f; the alpha×RMSE threshold logged above does not apply to the LR criterion)",
            _LOG_PREFIX,
            dir_lbl,
            float(d_try),
            float(chi_v),
            float(chi_lim),
            float(chi_v - chi2_min),
            float(rm),
        )

    else:
        log.info(
            "%s Walk %s: stop (RMSE > threshold) | d=%.6f nm RMSE=%.8f > %.8f",
            _LOG_PREFIX,
            dir_lbl,
            float(d_try),
            float(rm),
            float(rmse_thresh_active),
        )
    return n_refines
