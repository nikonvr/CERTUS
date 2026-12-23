# =============================================================================
# CERTUS STRAT - Core numerical and physics logic
# =============================================================================
import concurrent.futures
import logging
import math
import threading
from typing import Any

import numpy as np

from certus.core.certus_strat_utils import _IdxWrapper

# Import access config
from certus.utils.certus_data import (
    PerformanceMonitor,
)

# Import context system (replaces global variables)
from certus.utils.certus_strat_context import (
    SYM_MISSING_DISTANCE,
    _clamp01,
    _compute_local_extrema_symmetry_score,
)

# Robust db clues (fixed xlsx)
from certus.utils.certus_strat_service import (
    NOISE_DISTRIBUTION_GAUSSIAN,
    _select_candidates_phase_a,
    generate_noise_array,
)
from certus.utils.certus_strat_service import (
    _validate_candidates_phase_a as _service_validate_candidates_phase_a,
)
from certus_physics import (  # STRAT-specific kernels (previously imported from certus.core._certus_physics_impl)
    CRASH_SENTINEL_MIN,
    K_MAX_LAYER_BACKSIDE,
    K_MAX_SUBSTRATE_BACKSIDE,
    NON_MONOTONIC_MODE_ATTENUATE,
    NON_MONOTONIC_MODE_REJECT,
    MaterialDatabase,
    arange_inclusive,
    calculate_detailed_growth,
    calculate_extrema_distances,
    calculate_RT_batch_kernel,
    calculate_RT_vectorized_real_HL,
    compute_batch_rmse,
    compute_dT_dd_kernel,
    compute_T_front_at_layer,
    compute_T_front_profile,
    find_nucleation_adaptive_kernel,
    precompute_matrix_cache_kernel,
    rank_nucleation_candidates_kernel,
    simulate_growth_kernel,
    simulate_stack_robustness_batch,
    update_run_states_kernel,
    validate_backside_real_clues,
    validate_wavelengths_batch,
)

_validate_phase_a_bridge_lock = threading.Lock()

# Global scientific display configuration

PERF_MONITOR = PerformanceMonitor()

# setup_numba_cache skipped (handled by configure_numba_env + file lock)

# PyQtGraph configured via COMMON utility

    # setup_pyqtgraph_defaults moved to UI initialization

# === CACHE SYSTEM FOR PLOTS ===
# PlotCache and ThreadSafeCounter have been extracted to certus_strat_context.
# Imported here for full backward compatibility.
from certus.utils.certus_strat_context import PlotCache, ThreadSafeCounter  # noqa: E402


def _mean_deposited_thickness(sim_nm: list[float], nominal_nm: float) -> float:
    """Mean thickness of the runs that ended their layer; the nominal one when they all crashed.

    A crashed run returns `nominal + cause * 1e6`: a code, not a thickness.
    """
    deposited = [t for t in sim_nm if not t > CRASH_SENTINEL_MIN]
    return np.mean(deposited) if deposited else float(nominal_nm)


def _run_phase_a_hybrid_loop(
    params: dict[str, Any],
    p_thick_nominal: list[float],
    clues_at_wl: dict[float, dict[str, complex]],
    scan_wl_range: np.ndarray,
    num_layers: int,
    logger: logging.Logger,
    progress_signal: Any,
    l0: float,
) -> tuple[dict[int, list[dict[str, float]]], dict[int, dict[float, float]], dict[str, Any], bool]:
    raw_results_thickness: dict[int, list[dict[str, float]]] = {}
    full_dynamics_grid: dict[int, dict[float, float]] = {}
    num_runs = int(params.get("mc_runs_block", 100))
    phase_a_observability: dict[str, Any] = {
        "layers": [],
        "scan_wl_count": len(scan_wl_range),
        "mc_runs_block": int(num_runs),
    }
    run_states: list[dict[str, Any]] = [{"p_thick_sim": [], "M_cache_sim": {}} for _ in range(num_runs)]

    # The logger is a keyword argument of this function, but it was missing from
    # params: _validate_candidates_phase_a read it empty and Phase A elimination
    # was completely silent. Use explicit check instead of setdefault to avoid overwriting.
    # ⚠️ DO NOT USE `setdefault`: `params` is not always a dict. On the path
    # `phase_a_only=True` (certus_strat_workers.py, _execute_nucleation_and_cost_mapping)
    # it is a `StratParamsDTO`, which inherits from `Mapping` and not `MutableMapping`:
    # it exposes `get` and `__setitem__` but NOT `setdefault`. Calling `setdefault` raised
    # `AttributeError` and killed the entire pipeline in 13s, with RESULT=None.
    if params.get("logger") is None:
        params["logger"] = logger
    # Per-layer statistics reset: params may be reused between runs.
    params["phase_a_admissibility_stats"] = []

    try:
        noise_tol = float(params.get("reality_sim_params", {}).get("trigger_tolerance", 0.1)) / 100.0
    except KeyError:
        noise_tol = 0.001
    phase_a_seed = int(params.get("phase_a_seed", params.get("robustness_seed", 42)))
    params["phase_a_seed"] = phase_a_seed
    phase_a_rng = np.random.default_rng(phase_a_seed)

    global_noise_matrix = generate_noise_array(
        (num_runs, num_layers),
        noise_tol,
        NOISE_DISTRIBUTION_GAUSSIAN,
        rng=phase_a_rng,
    )

    idx_dict_opt = _IdxWrapper(clues_at_wl)
    block_start_running = 0

    for i_layer in range(num_layers):
        if params.get("stop_requested", False):
            logger.warning(f"Stop requested during Phase A at layer {i_layer}")
            break
        if progress_signal:
            pct = int((i_layer / num_layers) * 40)
            progress_signal.emit(pct, f"Phase A: Computing Layer {i_layer + 1}/{num_layers}")

        current_avg_stack: list[float] = []
        if i_layer > 0:
            for j in range(i_layer):
                avg_t = _mean_deposited_thickness([run["p_thick_sim"][j] for run in run_states], p_thick_nominal[j])
                current_avg_stack.append(avg_t)

        n_H_scan = np.array([idx_dict_opt[float(wl)]["H"] for wl in scan_wl_range], dtype=np.complex128)
        n_L_scan = np.array([idx_dict_opt[float(wl)]["L"] for wl in scan_wl_range], dtype=np.complex128)

        layer_matrix_cache = precompute_matrix_cache_kernel(
            scan_wl_range.astype(np.float64),
            n_H_scan,
            n_L_scan,
            np.array(current_avg_stack, dtype=np.float64),
            i_layer,
        )

        if i_layer > 0:
            prev_data = raw_results_thickness.get(i_layer - 1, [])
            params["prev_layer_wl"] = float(prev_data[0]["wl"]) if prev_data else -1.0
        else:
            params["prev_layer_wl"] = -1.0

        # --- UPSTREAM ERROR ACTUALLY ACCUMULATED, measured and not postulated -------
        #
        # This is the scale on which the compensation gain converts into
        # nanometers: gain x upstream_error = what the current layer inherits.
        # It is taken on the effectively propagated Monte-Carlo states, at the same
        # percentile as the local cost (P95), so that both terms of the cost
        # are the same statistic of the same magnitude.
        params["phase_a_prev_error_nm"] = 0.0
        if i_layer > 0:
            prev_sim = np.array(
                [run["p_thick_sim"][i_layer - 1] for run in run_states], dtype=np.float64
            )
            dev = np.abs(prev_sim - float(p_thick_nominal[i_layer - 1]))
            dev = dev[dev < 1e5]  # crashed runs are not a thickness error
            if dev.size:
                params["phase_a_prev_error_nm"] = float(np.percentile(dev, 95))

        # --- START OF THE CURRENT MONOCHROMATIC BLOCK ---------------------------
        # At unchanged lambda the monitoring signal is continuous: the
        # turning points already crossed remain exploitable. This is what gives
        # value to the blocks, and Phase A was blind to it. block_start_running is
        # kept up to date at the end of the iteration: here it is the index of the first
        # layer of the block to which the layer i_layer - 1 belongs.
        params["phase_a_block_start"] = block_start_running

        candidates, layer_full_dyn = _select_candidates_phase_a(
            scan_wl_range,
            i_layer,
            p_thick_nominal,
            clues_at_wl,
            layer_matrix_cache,
            scan_wl_range,
            params,
            l0,
            current_avg_stack=current_avg_stack,
        )
        full_dynamics_grid[i_layer] = layer_full_dyn

        results_thickness, sim_updates = _service_validate_candidates_phase_a(
            candidates,
            i_layer,
            num_runs,
            p_thick_nominal,
            clues_at_wl,
            params,
            run_states,
            global_noise_matrix[:, i_layer],
        )

        if i_layer == 0:
            nucleation_active = params.get("nucleation_wl") is not None
            if not nucleation_active:
                attenuation_factor = float(params.get("layer1_cost_attenuation_factor", 1.0))
                if 0.0 < attenuation_factor < 1.0:
                    for item in results_thickness:
                        item["cost"] *= attenuation_factor
                        item["std_dev"] *= attenuation_factor
                    logger.info(f"   -> Layer 1: Costs attenuated by factor {attenuation_factor}.")
                else:
                    logger.info("   -> Layer 1: No attenuation (factor >= 1.0).")
            else:
                logger.info("   -> Layer 1: Costs preserved (Smart Nucleation active).")

        raw_results_thickness[i_layer] = results_thickness
        best_cost = float(results_thickness[0]["cost"]) if results_thickness else None
        best_wl = float(results_thickness[0]["wl"]) if results_thickness else None

        best_entry = results_thickness[0] if results_thickness else {}
        phase_a_observability["layers"].append(
            {
                "layer": int(i_layer + 1),
                "selected_candidates_count": len(candidates),
                "validated_candidates_count": len(results_thickness),
                "best_wl": best_wl,
                "best_cost": best_cost,
                # The three quantities that now decide the ranking, so that
                # a difference of choice is readable afterwards without re-instrumenting.
                "best_cost_local": best_entry.get("cost_local"),
                "best_compensation_gain": best_entry.get("compensation_gain"),
                "best_crash_rate": best_entry.get("crash_rate"),
                "prev_error_nm": float(params.get("phase_a_prev_error_nm", 0.0)),
                "block_start": int(block_start_running),
                # Census of the admissibility rule for this layer:
                # offered, forbidden on crash, forbidden on gain<0,
                # survivors, minimum observed crash rate.
                "admissibility": next(
                    (
                        s
                        for s in reversed(params.get("phase_a_admissibility_stats", []))
                        if s.get("layer") == i_layer + 1
                    ),
                    None,
                ),
            }
        )

        # The current block continues as long as the selected wavelength does
        # not change; otherwise a new block opens at this layer.
        prev_wl_for_block = float(params.get("prev_layer_wl", -1.0))
        if i_layer == 0 or best_wl is None or prev_wl_for_block < 0.0 or abs(best_wl - prev_wl_for_block) > 0.1:
            block_start_running = i_layer

        for r_idx in range(num_runs):
            run_states[r_idx]["p_thick_sim"].append(sim_updates[r_idx])

    raw_results_thickness = _apply_block_aware_bonus(raw_results_thickness, num_layers, logger)

    return raw_results_thickness, full_dynamics_grid, phase_a_observability, params.get("stop_requested", False)

def _apply_block_aware_bonus(
    raw_results_thickness: dict[int, list[dict[str, float]]],
    num_layers: int,
    logger: logging.Logger
) -> dict[int, list[dict[str, float]]]:
    """
    Detects wavelengths that remain valid over multiple consecutive layers 
    (a "validity streak") and boosts their score (reduces their cost) so 
    they survive the Phase B DP `top_k` truncation.
    """
    # 1. Build streak map (forward pass)
    streak_fwd: dict[tuple[int, float], int] = {}
    for i in range(num_layers):
        for c in raw_results_thickness.get(i, []):
            wl = c["wl"]
            if i > 0 and (i - 1, wl) in streak_fwd:
                streak_fwd[(i, wl)] = streak_fwd[(i - 1, wl)] + 1
            else:
                streak_fwd[(i, wl)] = 1
                
    # 2. Build max streak map (backward pass)
    max_streak: dict[tuple[int, float], int] = {}
    for i in range(num_layers - 1, -1, -1):
        for c in raw_results_thickness.get(i, []):
            wl = c["wl"]
            sl = streak_fwd.get((i, wl), 0)
            if i < num_layers - 1 and (i + 1, wl) in streak_fwd and streak_fwd[(i + 1, wl)] > 1:
                max_streak[(i, wl)] = max_streak[(i + 1, wl)]
            else:
                max_streak[(i, wl)] = sl
                
    # 3. Apply bonus
    boosted_count = 0
    for i in range(num_layers):
        cands = raw_results_thickness.get(i, [])
        for c in cands:
            wl = c["wl"]
            ms = max_streak.get((i, wl), 1)
            # Require at least 2 layers to form a block
            if ms >= 2:
                # Reduce cost proportionally to the square root of the streak length.
                # This gives a strong advantage to long blocks during DP beam search.
                c["cost"] = c["cost"] / math.sqrt(ms)
                c["block_streak_bonus"] = ms
                boosted_count += 1
                
        # Re-sort layer by new cost so that top_k in DP picks them up!
        if cands:
            cands.sort(key=lambda x: x["cost"])
            raw_results_thickness[i] = cands

    if boosted_count > 0:
        logger.info(f"   [BLOCK-AWARE] Phase A boosted {boosted_count} candidate points forming blocks >= 2 layers.")
        
    return raw_results_thickness

def _normalize_phase_a_results(
    raw_results_thickness: dict[int, list[dict[str, float]]],
    num_layers: int,
) -> dict[int, list[dict[str, float]]]:
    total_sum_thick = 0.0
    total_count_thick = 0
    for i in range(num_layers):
        t_data = raw_results_thickness.get(i, [])
        if t_data:
            total_sum_thick += sum(item["cost"] for item in t_data)
            total_count_thick += len(t_data)
    mean_thickness = (total_sum_thick / total_count_thick) if total_count_thick > 0 else 1.0
    if abs(mean_thickness) < 1e-12:
        mean_thickness = 1.0

    raw_results_sq: dict[int, list[dict[str, float]]] = {}
    for i in range(num_layers):
        t_data = raw_results_thickness.get(i, [])
        if not t_data:
            continue
        sq_layer = []
        for item in t_data:
            cost_raw = item["cost"]
            cost_norm = cost_raw / mean_thickness
            sq_layer.append(
                {
                    "wl": item["wl"],
                    "cost": (cost_norm**2),
                    "cost_raw": cost_raw,
                }
            )
        sq_layer.sort(key=lambda x: x["cost"])
        raw_results_sq[i] = sq_layer
    return raw_results_sq

def build_M_before_cache(
    layer_wavelengths: np.ndarray,
    n_H_vals: np.ndarray,
    n_L_vals: np.ndarray,
    p_thick_arr: np.ndarray,
    num_layers: int,
) -> np.ndarray:
    """M_before matrices of each layer, one kernel call per spectral block.

    This cache only depends on the nominal stack and the wavelength
    block splitting. It was built TWICE per evaluated strategy,
    identically: here for dT/dd, and a second time in
    ``_test_strategy_robustness_task`` for the theoretical layer profile.
    """
    M_before_all = np.zeros((num_layers, 2, 2), dtype=np.complex128)
    if num_layers == 0:
        return M_before_all
    M_before_all[0] = np.eye(2, dtype=np.complex128)

    # Precompute M_before per wavelength block to avoid O(N²) recomputation (C2 fix).
    # Within a block all layers share the same monitoring wavelength, so one
    # precompute_matrix_cache_kernel call covers every layer in that block.
    block_starts = [0]
    for i in range(1, num_layers):
        if abs(float(layer_wavelengths[i]) - float(layer_wavelengths[block_starts[-1]])) > 1e-3:
            block_starts.append(i)

    for b_idx in range(len(block_starts)):
        b_start = block_starts[b_idx]
        b_end = block_starts[b_idx + 1] if b_idx + 1 < len(block_starts) else num_layers
        wl_b = float(layer_wavelengths[b_start])
        if wl_b < 0.1 or b_end <= 1:
            continue
        last_layer = b_end - 1
        if last_layer > 0:
            cache = precompute_matrix_cache_kernel(
                np.array([wl_b], dtype=np.float64),
                np.array([n_H_vals[b_start]], dtype=np.complex128),
                np.array([n_L_vals[b_start]], dtype=np.complex128),
                p_thick_arr[:last_layer],
                last_layer,
            )
            for i in range(max(1, b_start), b_end):
                if i - 1 < cache.shape[0]:
                    M_before_all[i] = cache[i - 1, 0, :, :]

    return M_before_all


def _compute_dT_dd_per_layer(
    layer_wavelengths: np.ndarray,
    n_H_vals: np.ndarray,
    n_L_vals: np.ndarray,
    n_Sub_vals: np.ndarray,
    p_thick_nominal: list[float],
    h_nm: float = 0.5,
    M_before_all: np.ndarray | None = None,
) -> np.ndarray:
    """

    Compute dT/dd at nominal thickness for each layer (transmission sensitivity).

    Used when noise_domain is thickness_nm to convert thickness noise to transmission noise.

    ``M_before_all`` avoids rebuilding the matrix cache when the caller
    already has it; left at None, the behavior is unchanged.
    """

    num_layers = len(p_thick_nominal)

    p_thick_arr = np.array(p_thick_nominal, dtype=np.float64)

    if M_before_all is None:
        M_before_all = build_M_before_cache(
            layer_wavelengths, n_H_vals, n_L_vals, p_thick_arr, num_layers
        )

    # Final loop deported into a single compiled kernel: it chained two
    # njit calls per layer from Python.
    return compute_dT_dd_kernel(
        np.ascontiguousarray(layer_wavelengths, dtype=np.float64),
        np.ascontiguousarray(n_H_vals, dtype=np.complex128),
        np.ascontiguousarray(n_L_vals, dtype=np.complex128),
        np.ascontiguousarray(n_Sub_vals, dtype=np.complex128),
        p_thick_arr,
        M_before_all,
        float(h_nm),
    )

def _extract_local_extrema_points(d_vals: np.ndarray, t_vals: np.ndarray, eps: float = 1e-10) -> list[dict[str, Any]]:
    """Find local extrema from sampled T(d) curve."""

    extrema: list[dict[str, Any]] = []

    if len(d_vals) < 3 or len(t_vals) < 3:
        return extrema

    # Vectorized comparisons, then loop over the ONLY extrema.
    #
    # The previous version looped over the whole grid in Python — one loop per
    # nanometer of thickness — and converted three numpy scalars to float
    # each time, whereas extrema can be counted on one hand.
    # Strict comparisons and output order are preserved.
    prev_v = t_vals[:-2]
    cur_v = t_vals[1:-1]
    next_v = t_vals[2:]

    is_max = ((cur_v - prev_v) > eps) & ((cur_v - next_v) > eps)
    is_min = ((prev_v - cur_v) > eps) & ((next_v - cur_v) > eps)

    for j in np.flatnonzero(is_max | is_min):
        i = int(j) + 1
        extrema.append(
            {
                "type": "max" if is_max[j] else "min",
                "d_nm": float(d_vals[i]),
                "T": float(t_vals[i]),
            }
        )

    return extrema

PRE_TP_OT_THRESHOLD_NM: float = 15.0
PRE_TP_SWING_PCT_THRESHOLD: float = 5.0

# Official Bühler TOMS v1.9.10.0 MonitoringStrategyLimits defaults & TP threshold:
TOMS_SWING_IN_MIN_PCT: float = 1.0
TOMS_SWING_OUT_MIN_PCT: float = 1.0
TOMS_SWING_OUT_MAX_ONE_TP_PCT: float = 80.0
TOMS_SWING_OUT_MAX_MANY_TP_PCT: float = 95.0
TOMS_MIN_AMPLITUDE_PCT: float = 1.0
TOMS_TP_DETECTION_THRESHOLD_QWOT: float = 0.005


def _find_first_extremum_after_end(
    wl_nm: float,
    n_current: complex,
    n_sub: complex,
    d_nom: float,
    M00: complex,
    M01: complex,
    M10: complex,
    M11: complex,
) -> tuple[float | None, str | None, float | None]:
    """Scan forward from ``d_nom`` to find the first turning point after layer end."""
    if wl_nm < 0.1 or d_nom <= 0.0:
        return (None, None, None)

    step = 0.5
    n_real = max(float(n_current.real), 1.0)
    lookahead_nm = min(max(40.0, d_nom), wl_nm / (2.0 * n_real) + 2.0, 250.0)
    d_start = max(0.0, d_nom - step)
    n_pts = max(4, int(np.ceil((d_nom + lookahead_nm - d_start) / step)) + 1)
    d_fwd = d_start + np.arange(n_pts, dtype=np.float64) * step
    t_fwd = compute_T_front_profile(wl_nm, n_current, n_sub, M00, M01, M10, M11, d_fwd)

    eps = 1e-10
    for k in range(1, len(d_fwd) - 1):
        d_left = float(t_fwd[k] - t_fwd[k - 1])
        d_right = float(t_fwd[k + 1] - t_fwd[k])
        is_max = (d_left > eps) and (d_right < -eps)
        is_min = (d_left < -eps) and (d_right > eps)
        if not (is_max or is_min):
            continue

        denom = float(t_fwd[k + 1] - 2.0 * t_fwd[k] + t_fwd[k - 1])
        slope_2 = float(t_fwd[k + 1] - t_fwd[k - 1])
        if abs(denom) > 1e-15:
            d_ext = float(d_fwd[k] - 0.5 * step * slope_2 / denom)
            t_ext = float(t_fwd[k] - 0.125 * (slope_2 * slope_2) / denom)
        else:
            d_ext = float(d_fwd[k])
            t_ext = float(t_fwd[k])

        if d_ext < d_nom - 1e-6:
            continue
        return (max(0.0, d_ext - d_nom), "max" if is_max else "min", t_ext)

    return (None, None, None)


def _compute_theoretical_layer_profile(
    wl_nm: float,
    n_current: complex,
    n_sub: complex,
    nominal_thickness: float,
    M_before: np.ndarray,
) -> dict[str, Any]:
    """Theoretical no-noise profile for one layer: Tinit/Textrema/Tfinal + distances."""

    M00, M01, M10, M11 = (
        M_before[0, 0],
        M_before[0, 1],
        M_before[1, 0],
        M_before[1, 1],
    )

    d_nom = float(max(0.0, nominal_thickness))

    n_steps = max(3, int(np.ceil(d_nom / 1.0)) + 1)

    d_grid = np.linspace(0.0, d_nom, n_steps, dtype=np.float64)

    # A single compiled call for the whole grid, instead of one per nanometer.
    # The loop is moved to the njit side (compute_T_front_profile): same
    # point-by-point arithmetic, but ~200 Python->njit boundary crossings
    # saved per layer.
    t_grid = compute_T_front_profile(wl_nm, n_current, n_sub, M00, M01, M10, M11, d_grid)

    t_init = float(t_grid[0])

    t_final = float(t_grid[-1])

    swing_T = float(np.max(t_grid) - np.min(t_grid))

    extrema = _extract_local_extrema_points(d_grid, t_grid)

    dist_ps, dist_ns, dist_pe, dist_ne = calculate_extrema_distances(
        float(wl_nm), complex(n_current), complex(n_sub), d_nom, M_before
    )

    d_end_nearest = float(min(dist_pe, dist_ne))

    margin_prev_T: float | None = (
        float(abs(t_final - float(extrema[-1]["T"]))) if extrema else None
    )

    next_end_dist_nm, next_end_type, next_end_T = _find_first_extremum_after_end(
        float(wl_nm), complex(n_current), complex(n_sub), d_nom, M00, M01, M10, M11
    )
    margin_next_T: float | None = (
        float(abs(next_end_T - t_final)) if next_end_T is not None else None
    )
    margin_next_pct_swing: float | None = (
        float(100.0 * margin_next_T / swing_T)
        if (margin_next_T is not None and swing_T > 1e-12)
        else None
    )

    prev_phys_nm: float | None = (
        float(max(0.0, d_nom - float(extrema[-1]["d_nm"]))) if extrema else None
    )
    prev_type: str | None = (
        str(extrema[-1].get("type", "between")).lower() if extrema else None
    )

    # Compare pre-TP and post-TP distances consistently in physical nm so an
    # interior extremum no longer hides a much closer extremum right after d_nom.
    if next_end_dist_nm is not None and (
        prev_phys_nm is None or next_end_dist_nm <= prev_phys_nm
    ):
        nearest_curve_dist = float(next_end_dist_nm)
        nearest_end_type = str(next_end_type)
        stop_side = "pre-TP"
    elif prev_phys_nm is not None:
        nearest_curve_dist = float(prev_phys_nm)
        nearest_end_type = str(prev_type)
        stop_side = "post-TP"
    else:
        n_real = max(float(n_current.real), 1e-9)
        nearest_curve_dist = float(d_end_nearest / n_real) if d_end_nearest < 999.0 else 999.0
        nearest_end_type = "between"
        stop_side = "between"

    if nearest_end_type in {"min", "max"} and nearest_curve_dist <= 2.0:
        tfinal_class = f"near {nearest_end_type}"
    else:
        tfinal_class = "between"

    pre_tp_by_ot = bool(dist_ne <= PRE_TP_OT_THRESHOLD_NM)
    pre_tp_by_swing = bool(
        margin_next_pct_swing is not None
        and margin_next_pct_swing < PRE_TP_SWING_PCT_THRESHOLD
    )
    pre_tp_warning = pre_tp_by_ot or pre_tp_by_swing
    if pre_tp_warning:
        dist_txt = f"+{next_end_dist_nm:.2f} nm" if next_end_dist_nm is not None else "n/a"
        ot_txt = f"+{dist_ne:.1f} nm OT" if dist_ne < 999.0 else ">16 nm OT"
        m_txt = f"{margin_next_T * 100:.2f} pt" if margin_next_T is not None else "n/a"
        pct_txt = (
            f"{margin_next_pct_swing:.1f}% swing"
            if margin_next_pct_swing is not None
            else "n/a"
        )
        pre_tp_reason = (
            f"pre-TP stop before {next_end_type or 'extremum'} "
            f"({dist_txt} / {ot_txt}, m_next={m_txt}, {pct_txt})"
        )
    else:
        pre_tp_reason = ""

    amplitude_pct = float(swing_T * 100.0)
    if extrema:
        swing_in_pct = (
            float(100.0 * abs(float(extrema[0]["T"]) - t_init) / swing_T)
            if swing_T > 1e-12
            else 0.0
        )
        t_last_tp = float(extrema[-1]["T"])
        if next_end_T is not None and abs(next_end_T - t_last_tp) > 1e-12:
            swing_out_pct = float(
                min(
                    100.0,
                    max(0.0, 100.0 * abs(t_final - t_last_tp) / abs(next_end_T - t_last_tp)),
                )
            )
        else:
            swing_out_pct = (
                float(100.0 * abs(t_final - t_last_tp) / swing_T)
                if swing_T > 1e-12
                else 0.0
            )
    else:
        if next_end_T is not None and abs(next_end_T - t_init) > 1e-12:
            frac_pct = float(
                min(100.0, max(0.0, 100.0 * abs(t_final - t_init) / abs(next_end_T - t_init)))
            )
        else:
            frac_pct = 100.0 if swing_T > 1e-12 else 0.0
        swing_in_pct = frac_pct
        swing_out_pct = frac_pct

    n_real_toms = max(float(n_current.real), 1e-9)
    toms_next_tp_qwot: float | None = (
        float(4.0 * n_real_toms * next_end_dist_nm / wl_nm)
        if (next_end_dist_nm is not None and wl_nm > 1e-9)
        else None
    )
    toms_tp_qwot_flag = bool(
        toms_next_tp_qwot is not None and toms_next_tp_qwot <= TOMS_TP_DETECTION_THRESHOLD_QWOT
    )
    swing_out_max_limit = (
        TOMS_SWING_OUT_MAX_MANY_TP_PCT
        if len(extrema) >= 2
        else TOMS_SWING_OUT_MAX_ONE_TP_PCT
    )
    toms_strategy_reasons: list[str] = []
    if amplitude_pct < TOMS_MIN_AMPLITUDE_PCT:
        toms_strategy_reasons.append(
            f"amplitude {amplitude_pct:.2f}% < {TOMS_MIN_AMPLITUDE_PCT:.1f}%"
        )
    if swing_in_pct < TOMS_SWING_IN_MIN_PCT:
        toms_strategy_reasons.append(
            f"swing_in {swing_in_pct:.2f}% < {TOMS_SWING_IN_MIN_PCT:.1f}%"
        )
    if swing_out_pct < TOMS_SWING_OUT_MIN_PCT:
        toms_strategy_reasons.append(
            f"swing_out {swing_out_pct:.2f}% < {TOMS_SWING_OUT_MIN_PCT:.1f}%"
        )
    if swing_out_pct > swing_out_max_limit:
        toms_strategy_reasons.append(
            f"swing_out {swing_out_pct:.1f}% > {swing_out_max_limit:.0f}% ({len(extrema)} TP)"
        )
    toms_strategy_ok = len(toms_strategy_reasons) == 0

    return {
        "Tinit": t_init,
        "Tfinal": t_final,
        "Textrema": extrema,
        "d_nom_nm": d_nom,
        "swing_T": swing_T,
        "margin_prev_T": margin_prev_T,
        "margin_next_T": margin_next_T,
        "margin_next_pct_swing": margin_next_pct_swing,
        "next_end_dist_nm": next_end_dist_nm,
        "next_end_type": next_end_type,
        "stop_side": stop_side,
        "pre_tp_warning": pre_tp_warning,
        "pre_tp_reason": pre_tp_reason,
        "amplitude_pct": amplitude_pct,
        "swing_in_pct": swing_in_pct,
        "swing_out_pct": swing_out_pct,
        "toms_next_tp_qwot": toms_next_tp_qwot,
        "toms_tp_qwot_flag": toms_tp_qwot_flag,
        "toms_strategy_ok": toms_strategy_ok,
        "toms_strategy_reasons": toms_strategy_reasons,
        "ext_prev_start": float(dist_ps),
        "ext_next_start": float(dist_ns),
        "ext_prev_end": float(dist_pe),
        "ext_next_end": float(dist_ne),
        "dist_prev_start": float(dist_ps),
        "dist_next_start": float(dist_ns),
        "dist_prev_end": float(dist_pe),
        "dist_next_end": float(dist_ne),
        "dist_end_nearest": d_end_nearest,
        "nearest_end_type": nearest_end_type,
        "nearest_end_dist_nm": nearest_curve_dist,
        "tfinal_class": tfinal_class,
        "extrema_count": len(extrema),
    }

def _compute_strategy_symmetry_score_percent(
    theoretical_layer_profile: list[dict[str, Any]],
    window_ot: float,
) -> float:
    """

    Strategy-level symmetry score on [0, 100].

    Per layer, evaluate start/end local symmetry around extrema and keep the best

    (pseudo-symmetry included via the local score balance term), then average.

    """

    if not theoretical_layer_profile:
        return 0.0

    layer_scores: list[float] = []

    for prof in theoretical_layer_profile:
        try:
            s_start = _compute_local_extrema_symmetry_score(
                float(prof.get("ext_prev_start", prof.get("dist_prev_start", SYM_MISSING_DISTANCE))),
                float(prof.get("ext_next_start", prof.get("dist_next_start", SYM_MISSING_DISTANCE))),
                float(window_ot),
            )

            s_end = _compute_local_extrema_symmetry_score(
                float(prof.get("ext_prev_end", prof.get("dist_prev_end", SYM_MISSING_DISTANCE))),
                float(prof.get("ext_next_end", prof.get("dist_next_end", SYM_MISSING_DISTANCE))),
                float(window_ot),
            )

            layer_scores.append(max(float(s_start), float(s_end)))

        except (TypeError, ValueError) as exc:
            logging.getLogger("CERTUS").warning("Failed to compute symmetry score for layer: %s", exc)
            layer_scores.append(0.0)

    if not layer_scores:
        return 0.0

    return float(100.0 * _clamp01(float(np.mean(np.array(layer_scores, dtype=np.float64)))))
