"""Choice of the best STRAT result: admissibility rule and ranking."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np


def _apply_the_admissibility_rule(candidates, i_layer, params, candidate_wls, results_fast, results_thickness, _EXT_KEYS, crash_tol, gain_weight, err_prev_nm):
    """Split the validated candidates into survivors and eliminated ones on their crash rate and compensation gain, record and log the census, and fall back on the least crashing ones when none survives; return the survivors."""
    eliminated = []
    # Census per layer of the two prohibition reasons. An aggregate counter would
    # not say if the filter sorts (intermediate regime) or if it is vacuous /
    # total: it is the layer-by-layer distribution that answers.
    n_forbidden_crash = 0
    n_forbidden_gain = 0
    # Each candidate is counted under ONE prohibition reason, crash first; a negative gain is also
    # counted on its own, so the census shows whether the gain rule ever sees a case the crash gate
    # has not already caught (D17).
    n_gain_negative = 0
    crash_rates_all: list[float] = []
    for idx, wl in enumerate(candidate_wls):
        rmse = float(results_fast[idx, 0])
        std = float(results_fast[idx, 1])
        crash_rate = float(results_fast[idx, 2])
        gain = float(results_fast[idx, 3])
        crash_rates_all.append(crash_rate)
        entry: dict[str, Any] = {
            "wl": float(wl),
            "cost": rmse,
            "std_dev": std,
            "crash_rate": crash_rate,
            "compensation_gain": gain,
            "cost_local": rmse,
        }
        if gain >= 0.0 and err_prev_nm > 0.0:
            entry["cost"] = rmse + gain_weight * gain * err_prev_nm
        # Carry over extrema and dynamics metadata from candidate (required by mining)
        src = candidates[idx]
        for k in _EXT_KEYS:
            if k in src:
                entry[k] = src[k]
        # gain < 0: not measurable (deposition does not finish even with zero noise)
        if gain < 0.0:
            n_gain_negative += 1
        if crash_rate >= crash_tol or gain < 0.0:
            if crash_rate >= crash_tol:
                n_forbidden_crash += 1
            else:
                n_forbidden_gain += 1
            eliminated.append(entry)
            continue
        results_thickness.append(entry)

    # Same idiom as the other functions in this module (cf. lines 489, 546, 615,
    # 810): without a fallback, a params without logger made this elimination silent.
    logger = params.get("logger", logging.getLogger("ThinFilm"))

    # The admissibility rule of a control lambda applied without leaving
    # any trace: impossible to verify that it had played, nor to know
    # WHICH lambdas were forbidden on WHICH layers. We always emit it,
    # even when nothing is forbidden — a silence should not be read as an
    # inert filter, nor the reverse.
    crash_min = min(crash_rates_all) if crash_rates_all else float("nan")
    admissibility_stats = {
        "layer": int(i_layer + 1),
        "offered": len(candidate_wls),
        "forbidden_crash": int(n_forbidden_crash),
        "forbidden_gain_negative": int(n_forbidden_gain),
        "gain_negative_any": int(n_gain_negative),
        "survivors": len(results_thickness),
        "crash_rate_min_observed": crash_min,
        "crash_tolerance": float(crash_tol),
    }
    # Same precaution as upstream: `params` can be a `StratParamsDTO`, which does not have
    #`setdefault`. See _run_phase_a_hybrid_loop's comment.
    _stats = params.get("phase_a_admissibility_stats")
    if _stats is None:
        _stats = []
        params["phase_a_admissibility_stats"] = _stats
    _stats.append(admissibility_stats)
    logger.info(
        f"   [ADMISSIBILITY] Layer {i_layer + 1}: {len(candidate_wls)} offered "
        f"-> forbidden crash>={crash_tol:.3%}: {n_forbidden_crash} "
        f"| forbidden gain<0: {n_forbidden_gain} of {n_gain_negative} with gain<0 "
        f"| survivors: {len(results_thickness)} "
        f"| min crash rate observed: {crash_min:.3%}"
    )

    if not results_thickness and eliminated:
        # No wavelength is safe on this layer. We cannot
        # return an empty list — Phase A would stop there — but we absolutely
        # must not be silent: we keep the least bad and say it.
        best_crash = min(e["crash_rate"] for e in eliminated)
        results_thickness = [e for e in eliminated if e["crash_rate"] <= best_crash + 1e-12]
        admissibility_stats["fallback_on_min_crash"] = True
        admissibility_stats["survivors"] = len(results_thickness)
        logger.warning(
            f"   [CRASH] Layer {i_layer + 1}: NO wavelength under the threshold of "
            f"{crash_tol:.3%} unfinishable depositions. Fallback to the minimum "
            f"observed rate ({best_crash:.3%}) — the layer is a hard point."
        )
    return results_thickness


def select_best_strat_result(strategies_results: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the best finite-ranked strategy result.

    The list is usually pre-sorted, but older or partially populated payloads may
    keep placeholder zeros at the top. We therefore prefer the first finite,
    strictly positive score while preserving the existing ranking order.
    """
    if not strategies_results:
        return None

    score_keys = ("robustness_score", "rmse_p95", "rmse_mean", "rmse", "final_rmse")
    for item in strategies_results:
        if not isinstance(item, dict):
            continue
        for key in score_keys:
            value = item.get(key)
            if value is None:
                continue
            try:
                score = float(value)
            except (TypeError, ValueError):
                continue
            if np.isfinite(score) and score > 0:
                return item

    return strategies_results[0]


def extract_best_rmse(strategies_results: list[dict[str, Any]]) -> float:
    """Extract the best finite RMSE score from the strategies results."""
    best_item = select_best_strat_result(strategies_results)
    if not best_item:
        return 0.0

    score_keys = ("robustness_score", "rmse_p95", "rmse_mean", "rmse", "final_rmse")
    for key in score_keys:
        val = best_item.get(key)
        if val is None:
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        if np.isfinite(fval):
            if 0.0 <= fval < 1e-7:
                from certus.utils.errors import PhysicsConvergenceError
                raise PhysicsConvergenceError(
                    f"RMSE calculation resulted in abnormally low/null value: {fval} (< 1e-7). "
                    "This is physically impossible for a noisy real deposition signal and suggests a convergence failure."
                )
            if fval > 0.0:
                return fval
    return 0.0
