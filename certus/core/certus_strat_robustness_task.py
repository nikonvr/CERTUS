"""CERTUS STRAT ROBUSTNESS - the robustness task of ONE strategy, run in a worker (moved out of certus_strat_robustness.py, S5.2)."""

import logging
from typing import Any

import numpy as np

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS
from certus.core.certus_strat_robustness_diagnostics import (
    _critical_layer,
    _margin_profile_sparse,
    _nominal_crash_rate,
    _nominal_noise_amp,
    _phase_a_forced_layers,
    _resolve_witness_resets,
    _strategy_final_score,
    _worst_layer_swing,
    dynamics_alerts,
)
from certus.core.certus_strat_robustness_gate import (
    CRASH_GATE_CONFIDENCE_KEY,
    CRASH_RATE_TOLERANCE,
    _crash_gate_rejects,
    crash_rate_lower_bound,
)
from certus.core.certus_strat_robustness_noise import (
    INDEX_CORRIDOR_DEFAULT,
    _affine_stream_seed,
    _get_cached_sobol_noise,
    _index_stream_seed,
    _resolution_noise_factor,
    _signal_noise_stream_seed,
    corridor_monitor_span,
)
from certus.core.certus_strat_robustness_slit import _strategy_resolution
from certus.core.certus_strat_robustness_wrappers import _IdxWrapper
from certus.physics.certus_strat_readings import stop_model_flags
from certus_physics import (
    CRASH_LEVEL_UNREACHABLE,
    CRASH_NON_MONOTONIC,
    CRASH_NOT_ARMED,
    CRASH_SENTINEL_MIN,
    CRASH_SENTINEL_UNIT,
    CRASH_TP_MISCOUNT,
    NON_MONOTONIC_MODE_ATTENUATE,
    PHOTOMETRIC_CURVATURE_AMP,
    calculate_RT_batch_kernel,
    compute_batch_rmse,
    corridor_wl_range,
    simulate_stack_robustness_batch,
)

#: The causes a deposition can fail by: `(the sentinel of the kernel, the key of the rate by cause, the key of the count per layer)`.
_CRASH_CAUSES = (
    (CRASH_LEVEL_UNREACHABLE, "p_level_unreachable", "level_unreachable"),
    (CRASH_TP_MISCOUNT, "p_tp_miscount", "tp_miscount"),
    (CRASH_NON_MONOTONIC, "p_non_monotonic", "non_monotonic"),
    (CRASH_NOT_ARMED, "p_not_armed", "not_armed"),
)
_CRASH_RATE_KEYS = tuple(rate_key for _, rate_key, _ in _CRASH_CAUSES)
_CRASH_LAYER_KEYS = ("total", *(layer_key for _, _, layer_key in _CRASH_CAUSES))


def task_numba_threads() -> int:
    """Numba threads of one robustness task: 4 on a machine with 16 or more logical cores (measured 11-13 % faster than 2,
    bit-identical results), else 2; never above what Numba was started with (a frozen build runs one thread)."""
    import os

    import numba

    wanted = 4 if (os.cpu_count() or 1) >= 16 else 2
    return max(1, min(wanted, int(numba.config.NUMBA_NUM_THREADS)))


#: Default floor of the reading hysteresis, T units (owner, 2026-10-20): the hysteresis of the lowest standard level,
#: 1.66 x 0.025 / 100, equal to it to the bit, so the three standard levels keep their bits; below them it stops the
#: miscount (3 000 stops in 3 000 at the noise / 100 on the r75 and r75x2 winners, 7 and 0 with the floor). 0 = off.
TP_HYSTERESIS_FLOOR_DEFAULT: float = 0.000415


def reading_hysteresis(factor: float, floor: float, noise_val: float, is_absolute: bool, dT_dd: Any = None) -> float:
    """Turning-point hysteresis of the machine's read rule, in units of T.

    It follows the noise level (`tp_hysteresis_factor`, 0 = historical rule). `floor` (`tp_hysteresis_floor`, T units,
    0 = inactive, so the path is unchanged) keeps it from vanishing with the noise: measured 2026-10-20, with the optical
    noise divided by 100 the slit-bias ripple was counted as turning points and every deposition of the STRAT winners of
    r75 and r75x2 stopped (TP_MISCOUNT, `reports/STRAT_r75_budget_et_affinage_2026-10-20/bilan.md`).
    """
    hysteresis = 0.0
    if factor > 0.0:
        if is_absolute:
            hysteresis = factor * float(np.median(np.abs(np.asarray(dT_dd, dtype=np.float64)))) * noise_val
        else:
            hysteresis = factor * noise_val / 100.0
    if floor > 0.0:
        hysteresis = max(hysteresis, floor)
    return hysteresis


def _update_margin_profile_excluding_post_crash(
    margin_profile: dict[str, np.ndarray],
    crashed_cells: np.ndarray,
    m_level_batch: np.ndarray,
    m_missed_batch: np.ndarray,
    m_fab_batch: np.ndarray,
) -> None:
    """Update per-layer min margins, ignoring layers strictly downstream of a crash.

    A crash at layer ``i`` leaves downstream layers ``j > i`` with sentinel
    thicknesses (>1e6 nm) whose degenerate margins (-2000 A) would otherwise mask
    the initiating layer in ``critical_layer``. The crashing layer ``i`` itself
    keeps ``prior_crashed[:, i] == False`` and remains included.
    """
    prior_crashed = np.zeros_like(crashed_cells, dtype=bool)
    if crashed_cells.shape[1] > 1:
        prior_crashed[:, 1:] = np.maximum.accumulate(crashed_cells[:, :-1], axis=1)

    for _key, _mat in (
        ("level", m_level_batch),
        ("missed", m_missed_batch),
        ("fabricated", m_fab_batch),
    ):
        valid = (_mat < 1e17) & (~prior_crashed)
        if valid.any():
            per_layer_min = np.where(
                valid.any(axis=0),
                np.where(valid, _mat, np.inf).min(axis=0),
                np.inf,
            )
            prev = margin_profile[_key]
            margin_profile[_key] = np.minimum(prev, per_layer_min)


_TOMS_FKT_CODE_MAP: dict[str, int] = {
    "BACKWARD": 0,
    "BACKWARD_2": 0,
    "FORWARD": 1,
    "FORWARD_2": 1,
    "OFFSET": 2,
    "SHIFT": 2,
    "ABSOLUTE": 3,
}


def build_toms_kernel_params(
    strategy: dict[str, Any],
    params: dict[str, Any],
    num_layers: int,
) -> np.ndarray | None:
    """Pack optional TOMS kernel parameters for `simulate_stack_robustness_batch`.

    Returns ``None`` when all TOMS kernel extensions are at their C1 defaults.
    """
    rate_turn_nm = float(params.get("toms_rate_turn_nm", 0.0) or 0.0)
    rate_win = int(params.get("toms_rate_control_window", 0) or 0)
    tp_det_pct = float(params.get("toms_tp_detection_release_pct", 0.0) or 0.0)
    trig_tp_pct = float(params.get("toms_trigger_tp_release_pct", 0.0) or 0.0)

    raw_global_fkt = strategy.get("trigger_point_fkt") or params.get("trigger_point_fkt")
    global_fkt = _TOMS_FKT_CODE_MAP.get(str(raw_global_fkt or "BACKWARD_2").strip().upper(), 0)
    raw_layer_fkts = strategy.get("trigger_point_fkts")

    if (
        rate_turn_nm <= 0.0
        and rate_win <= 0
        and tp_det_pct <= 0.0
        and trig_tp_pct <= 0.0
        and global_fkt == 0
        and not raw_layer_fkts
    ):
        return None

    size = 5 + num_layers if (raw_layer_fkts and len(raw_layer_fkts) == num_layers) else 5
    arr = np.zeros(size, dtype=np.float64)
    arr[0] = rate_turn_nm
    arr[1] = float(rate_win)
    arr[2] = float(global_fkt)
    arr[3] = tp_det_pct
    arr[4] = trig_tp_pct
    if size > 5 and raw_layer_fkts is not None:
        for idx, fkt_name in enumerate(raw_layer_fkts):
            arr[5 + idx] = float(_TOMS_FKT_CODE_MAP.get(str(fkt_name or "BACKWARD_2").strip().upper(), global_fkt))
    return arr


def _build_theoretical_layer_profiles(
    layer_wavelengths: np.ndarray,
    M_before_cache: np.ndarray,
    n_H_vals: np.ndarray,
    n_L_vals: np.ndarray,
    n_Sub_vals: np.ndarray,
    p_thick_nominal: np.ndarray,
    num_layers: int,
) -> tuple[list[dict[str, float]], list[dict[str, Any]]]:
    """Compute per-layer extrema distances and theoretical profiles from cached matrices."""
    from certus.core.certus_strat_objectives import _compute_theoretical_layer_profile

    extrema_dist_info: list[dict[str, float]] = []
    theoretical_layer_profile: list[dict[str, Any]] = []
    for i_layer in range(num_layers):
        n_current = n_H_vals[i_layer] if i_layer % 2 == 0 else n_L_vals[i_layer]
        layer_profile = _compute_theoretical_layer_profile(
            float(layer_wavelengths[i_layer]),
            n_current,
            n_Sub_vals[i_layer],
            float(p_thick_nominal[i_layer]),
            M_before_cache[i_layer],
        )
        extrema_dist_info.append(
            {
                "prev_start": float(layer_profile["dist_prev_start"]),
                "next_start": float(layer_profile["dist_next_start"]),
                "prev_end": float(layer_profile["dist_prev_end"]),
                "next_end": float(layer_profile["dist_next_end"]),
            }
        )
        theoretical_layer_profile.append(layer_profile)
    return extrema_dist_info, theoretical_layer_profile


def _attach_toms_strategy_diagnostics(
    strategy: dict[str, Any],
    theoretical_layer_profile: list[dict[str, Any]],
    layer_wavelengths: np.ndarray,
    rate_layers: list[int] | tuple[int, ...] | set[int],
    witness_resets: list[int] | tuple[int, ...] | set[int],
    num_layers: int,
    poem_enabled: bool,
    logger: Any,
) -> None:
    """Attach pre-TP warnings, ABSOLUTE fallback layers, and OMS5100 switch counts."""
    pre_tp_warnings = [
        {
            "layer": idx + 1,
            "nearest_end_type": p.get("next_end_type"),
            "next_end_dist_nm": p.get("next_end_dist_nm"),
            "dist_next_end_ot_nm": p.get("dist_next_end"),
            "margin_next_T": p.get("margin_next_T"),
            "margin_next_pct_swing": p.get("margin_next_pct_swing"),
            "reason": p.get("pre_tp_reason", ""),
        }
        for idx, p in enumerate(theoretical_layer_profile)
        if p.get("pre_tp_warning")
    ]
    strategy["pre_tp_warnings"] = pre_tp_warnings
    if pre_tp_warnings:
        flagged = ", ".join(f"L{w['layer']} ({w['reason']})" for w in pre_tp_warnings)
        logger.info(f"   [PRE-TP] strat {strategy.get('strategy_id', '?')} : {flagged}")

    from certus.core.certus_strat_robustness_slit import oms5100_band_switch_info

    abs_fallback_layers: list[int] = []
    block_tp_count = 0
    rate_set = {int(r_idx) for r_idx in rate_layers}
    reset_set = {int(w_idx) for w_idx in witness_resets}
    for idx in range(num_layers):
        is_new_block = (
            idx == 0
            or idx in reset_set
            or (idx - 1) in rate_set
            or abs(float(layer_wavelengths[idx]) - float(layer_wavelengths[idx - 1])) > 1e-6
        )
        if is_new_block:
            block_tp_count = 1 if (idx == 0 or idx in reset_set) else 0
        if idx in rate_set:
            continue
        block_tp_count += int(theoretical_layer_profile[idx].get("extrema_count", 0) or 0)
        if (not poem_enabled) or block_tp_count < 2:
            abs_fallback_layers.append(idx + 1)
    strategy["absolute_fallback_layers"] = abs_fallback_layers

    sw_counts = {"filter_switches": 0, "grating_switches": 0, "detector_switches": 0, "total_switches": 0}
    for idx in range(1, num_layers):
        sw = oms5100_band_switch_info(float(layer_wavelengths[idx - 1]), float(layer_wavelengths[idx]))
        if sw["filter_switch"]:
            sw_counts["filter_switches"] += 1
        if sw["grating_switch"]:
            sw_counts["grating_switches"] += 1
        if sw["detector_switch"]:
            sw_counts["detector_switches"] += 1
        if sw["any_switch"]:
            sw_counts["total_switches"] += 1
    strategy["oms5100_switches"] = sw_counts


def _build_block_wavelength_penalty(
    blocks: list[dict[str, Any]],
    num_layers: int,
    penalty_factor: float,
) -> np.ndarray:
    """Build per-layer noise penalty vector applied at wavelength switches."""
    penalty_vector = np.ones(num_layers, dtype=np.float64)
    sorted_blocks = sorted(blocks, key=lambda b: b["start"])
    prev_wl = -1.0
    for i, blk in enumerate(sorted_blocks):
        current_wl = float(blk["wavelength"])
        if i > 0 and abs(current_wl - prev_wl) > 1e-3:
            start_layer_idx = blk["start"]
            if start_layer_idx < num_layers:
                penalty_vector[start_layer_idx] = penalty_factor
        prev_wl = current_wl
    return penalty_vector


def _resolve_ranking_target(
    params: dict[str, Any],
    wl_arr: np.ndarray,
    T_nom_aligned: np.ndarray,
    logger: Any,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Return weighted ranking target arrays, falling back to nominal when unset/unusable."""
    T_rank_target = T_nom_aligned
    rank_weights: np.ndarray | None = None
    _raw_targets = params.get("targets")
    if not _raw_targets:
        return T_rank_target, rank_weights
    try:
        from certus_physics import prepare_targets_vectorized
        from certus_physics.structures import Target

        _tgts = [
            t
            if isinstance(t, Target)
            else Target(
                lmin=float(t["lmin"]),
                lmax=float(t["lmax"]),
                tmin=float(t["tmin"]),
                tmax=float(t["tmax"]),
                w=float(t.get("w", 1.0)),
                on=bool(t.get("on", True)),
            )
            for t in _raw_targets
        ]
        _vals, _w = prepare_targets_vectorized(wl_arr.astype(np.float64), _tgts)
        if float(np.sum(_w)) > 0.0:
            T_rank_target = np.asarray(_vals, dtype=np.float64)
            rank_weights = np.asarray(_w, dtype=np.float64)
        else:
            logger.warning(
                "[TARGET] %d zone(s) provided but none covers the grid %.0f-%.0f nm: fallback to the nominal spectrum.",
                len(_tgts),
                float(wl_arr[0]),
                float(wl_arr[-1]),
            )
    except NUMERICAL_FAULT_EXCEPTIONS as exc:
        logger.error(
            "[TARGET] unusable zones (%r): fallback to the nominal spectrum. "
            "The ranking then DOES NOT measure compliance with the target.",
            exc,
        )
    return T_rank_target, rank_weights


def _build_layer_optical_arrays(
    blocks: list[dict[str, Any]],
    clues_at_wl: Any,
    num_layers: int,
    nH_arr: np.ndarray,
    nL_arr: np.ndarray,
    n_layers_matrix_precomp: Any,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Assemble per-layer monitoring wavelengths, indices, and full index matrix."""
    layer_wavelengths = np.zeros(num_layers, dtype=np.float64)
    n_H_vals = np.zeros(num_layers, dtype=np.complex128)
    n_L_vals = np.zeros(num_layers, dtype=np.complex128)
    n_Sub_vals = np.zeros(num_layers, dtype=np.complex128)
    if n_layers_matrix_precomp is not None:
        n_layers_matrix = n_layers_matrix_precomp
    else:
        nH_c128 = nH_arr.astype(np.complex128)
        nL_c128 = nL_arr.astype(np.complex128)
        parity = np.arange(num_layers) % 2 == 0
        n_layers_matrix = np.where(parity[np.newaxis, :], nH_c128[:, np.newaxis], nL_c128[:, np.newaxis])
    idx_dict = _IdxWrapper(clues_at_wl)
    for block in blocks:
        b_wl = float(block["wavelength"])
        idx_data = idx_dict[b_wl]
        b_nH = idx_data["H"]
        b_nL = idx_data["L"]
        b_nSub = idx_data.get("substrate", 1.0)
        for i in range(block["start"], block["end"]):
            layer_wavelengths[i] = b_wl
            n_H_vals[i] = b_nH
            n_L_vals[i] = b_nL
            n_Sub_vals[i] = b_nSub
    return layer_wavelengths, n_H_vals, n_L_vals, n_Sub_vals, n_layers_matrix


def _build_strategy_growth_flags(
    strategy: dict[str, Any],
    params: dict[str, Any],
    num_layers: int,
) -> tuple[bool, np.ndarray | None, list[Any], np.ndarray | None, list[int], np.ndarray | None]:
    """Resolve POEM, slit-bias profile, rate-layer, and witness-reset flag arrays."""
    poem_enabled = bool(params.get("poem_enabled", True))
    slit_profiles: np.ndarray | None = None
    if bool(params.get("slit_bias_enabled", True)):
        prof = strategy.get("slit_profile")
        if prof is not None and len(prof) == num_layers:
            slit_profiles = np.ascontiguousarray(prof, dtype=np.float64)

    rate_layers = list(strategy.get("rate_layers") or [])
    rate_flags: np.ndarray | None = None
    if rate_layers:
        rate_flags = np.zeros(num_layers, dtype=np.bool_)
        for _idx in rate_layers:
            if 0 <= int(_idx) < rate_flags.size:
                rate_flags[int(_idx)] = True

    witness_resets = list(
        _resolve_witness_resets(strategy.get("witness_reset_layers"))
        or _resolve_witness_resets(params.get("witness_reset_layers"))
        or []
    )
    witness_reset_flags: np.ndarray | None = None
    if witness_resets:
        witness_reset_flags = np.zeros(num_layers, dtype=np.bool_)
        for _idx in witness_resets:
            if 0 < int(_idx) < witness_reset_flags.size:
                witness_reset_flags[int(_idx)] = True
        if not witness_reset_flags.any():
            witness_reset_flags = None
    return poem_enabled, slit_profiles, rate_layers, rate_flags, witness_resets, witness_reset_flags


def _evaluate_robustness_noise_level(
    *,
    noise_idx: int,
    noise_val: float,
    num_runs: int,
    num_layers: int,
    base_seed: int,
    is_absolute: bool,
    dT_dd: Any,
    penalty_vector: np.ndarray,
    signal_noise_on: bool,
    tp_hysteresis_factor: float,
    tp_hysteresis_floor: float,
    p_thick_nom_arr: np.ndarray,
    layer_wavelengths: np.ndarray,
    n_H_vals: np.ndarray,
    n_L_vals: np.ndarray,
    n_Sub_vals: np.ndarray,
    offset_val: float,
    factor_val: float,
    poem_enabled: bool,
    slit_profiles: np.ndarray | None,
    rate_flags: np.ndarray | None,
    witness_reset_flags: np.ndarray | None,
    strategy: dict[str, Any],
    params: dict[str, Any],
    wl_arr: np.ndarray,
    nSub_arr: np.ndarray,
    T_rank_target: np.ndarray,
    n_layers_matrix: np.ndarray,
    rank_weights: np.ndarray | None,
    full_dyn_grid: Any,
    strat_slit: Any,
    rescale: float,
    crash_rates_by_noise: dict[str, float],
    crash_rates_by_cause: dict[str, float],
    crash_layer_profile: dict[str, np.ndarray],
    margin_profile: dict[str, np.ndarray],
    logger: Any,
) -> tuple[dict[str, Any], float, int]:
    """Run one robustness noise level, updating crash/margin accumulators in place."""
    noise_total = int(params.get("noise_total_layers", 0) or 0) or num_layers
    noise_off = int(params.get("noise_layer_offset", 0) or 0)
    if noise_off < 0 or noise_off + num_layers > noise_total:
        raise ValueError(
            f"noise slice out of bounds: offset {noise_off} + {num_layers} layers > {noise_total}. "
            "A sub-stack must declare its position inside the deposition."
        )
    raw_noise = _get_cached_sobol_noise(base_seed, noise_idx, num_runs, noise_total)
    if noise_total != num_layers:
        raw_noise = np.ascontiguousarray(raw_noise[:, noise_off:noise_off + num_layers])
    noise_matrix = dT_dd * raw_noise * noise_val * penalty_vector if is_absolute else raw_noise * (noise_val / 100.0) * penalty_vector

    signal_noise_scale: np.ndarray | None = None
    signal_noise_seed = 0
    if signal_noise_on:
        signal_noise_scale = (
            np.abs(np.asarray(dT_dd, dtype=np.float64)) * noise_val
            if is_absolute
            else np.full(num_layers, noise_val / 100.0, dtype=np.float64)
        )
        signal_noise_seed = _signal_noise_stream_seed(base_seed, noise_idx)

    tp_hysteresis = reading_hysteresis(tp_hysteresis_factor, tp_hysteresis_floor, noise_val, is_absolute, dT_dd)
    affine_scale_amp = float(params.get("affine_scale_amp", 0.0) or 0.0)
    photo_curvature_amp = float(params.get("photometric_curvature_amp", PHOTOMETRIC_CURVATURE_AMP) or 0.0)
    affine_offset_amp = float(params.get("affine_offset_amp", 0.0) or 0.0)
    oms_calibration_error_amp = float(params.get("oms_calibration_error_amp", 0.0) or 0.0)
    toms_kernel_params = build_toms_kernel_params(strategy, params, num_layers)
    affine_seed = _affine_stream_seed(base_seed, noise_idx)
    smoothing_window = int(params.get("reading_smoothing_window", 1) or 1)
    index_corridor = float(params.get("index_corridor", INDEX_CORRIDOR_DEFAULT) or 0.0)
    index_seed = _index_stream_seed(base_seed, noise_idx)
    corridor_lo, corridor_hi = corridor_wl_range(
        wl_arr.astype(np.float64), corridor_monitor_span(params, layer_wavelengths, wl_arr)
    )
    nm_mode = params.get("non_monotonic_mode", NON_MONOTONIC_MODE_ATTENUATE)

    sim_thick_batch, avg_dyns_batch, m_level_batch, m_missed_batch, m_fab_batch = simulate_stack_robustness_batch(
        p_thick_nom_arr, layer_wavelengths, n_H_vals, n_L_vals, n_Sub_vals, noise_matrix,
        offset_val, factor_val, nm_mode, signal_noise_scale, signal_noise_seed, tp_hysteresis,
        affine_scale_amp, affine_offset_amp, photo_curvature_amp, affine_seed, poem_enabled,
        smoothing_window, index_corridor, index_seed, corridor_lo, corridor_hi,
        rate_flags, slit_profiles, witness_reset_flags, *stop_model_flags(params),
        oms_calibration_error_amp, toms_kernel_params,
    )

    for level, message in dynamics_alerts(layer_wavelengths, full_dyn_grid, avg_dyns_batch, num_layers):
        getattr(logger, level)(message)

    crashed_cells = sim_thick_batch > CRASH_SENTINEL_MIN
    crash_cause = np.where(crashed_cells, np.floor(sim_thick_batch / CRASH_SENTINEL_UNIT), 0.0)
    n_crash_run = int(np.count_nonzero(np.any(crashed_cells, axis=1)))
    level_rate = n_crash_run / max(1, num_runs)
    crash_rates_by_noise[f"{float(noise_val):g}"] = level_rate
    for cause_id, cause_key, _ in _CRASH_CAUSES:
        rate = float(np.count_nonzero(np.any(crash_cause == cause_id, axis=1))) / max(1, num_runs)
        crash_rates_by_cause[cause_key] = max(crash_rates_by_cause[cause_key], rate)

    _update_margin_profile_excluding_post_crash(margin_profile, crashed_cells, m_level_batch, m_missed_batch, m_fab_batch)

    per_layer = crashed_cells.sum(axis=0).astype(int)
    if per_layer.sum():
        crash_layer_profile["total"] = np.maximum(crash_layer_profile["total"], per_layer)
        for cause_id, _, cause_key in _CRASH_CAUSES:
            counts = (crash_cause == cause_id).sum(axis=0).astype(int)
            crash_layer_profile[cause_key] = np.maximum(crash_layer_profile[cause_key], counts)

    run_rmses = compute_batch_rmse(
        sim_thick_batch, wl_arr.astype(np.float64),
        np.empty(0, dtype=np.complex128), np.empty(0, dtype=np.complex128),
        nSub_arr.astype(np.complex128), T_rank_target, n_layers_matrix, rank_weights,
        index_corridor, index_seed, corridor_lo, corridor_hi,
    )
    entry = {
        "noise_level": noise_val,
        "noise_level_run": noise_val / rescale if strat_slit is not None else noise_val,
        "rmse_mean": float(np.mean(run_rmses)),
        "rmse_std": float(np.std(run_rmses)),
        "rmse_p95": float(np.percentile(run_rmses, 95)),
        "rmse_p99": float(np.percentile(run_rmses, 99)),
        "rmse_all": run_rmses.tolist(),
        "thicknesses_all": sim_thick_batch.tolist(),
        "avg_dynamics": avg_dyns_batch.tolist(),
    }
    return entry, level_rate, n_crash_run


def _test_strategy_robustness_task(
    strategy: dict[str, Any],
    _strat_idx: int,
    noise_levels: Any,
    num_runs: int,
    p_thick_nominal: Any,
    clues_at_wl: Any,
    params: dict[str, Any],
    wl_arr: np.ndarray,
    nH_arr: np.ndarray,
    nL_arr: np.ndarray,
    nSub_arr: np.ndarray,
    T_nom: Any,
    full_dyn_grid: Any,
    n_layers_matrix_precomp: Any = None,
    compute_layer_profile: bool = True,
) -> dict:
    import numba

    from certus.core.certus_strat_config import SYM_DEFAULT_EXTREMA_WINDOW_OT, _emit_stat
    from certus.core.certus_strat_objectives import (
        _compute_dT_dd_per_layer,
        _compute_strategy_symmetry_score_percent,
        build_M_before_cache,
    )
    from certus.utils.certus_strat_service import compute_probe_offset_nm_from_ratio

    numba.set_num_threads(task_numba_threads())
    logger = logging.getLogger("certus_strat")
    strategy = dict(strategy)
    blocks = strategy["blocks"]
    strat_slit = strategy.get("monochromator_resolution_nm")
    rescale = 1.0
    if strat_slit is not None:
        rescale = _resolution_noise_factor({"monochromator_resolution_nm": strat_slit}) / (
            _resolution_noise_factor(params) or 1.0
        )
        if rescale != 1.0:
            noise_levels = [lv * rescale for lv in noise_levels]

    p_thick_nom_arr = np.array(p_thick_nominal, dtype=np.float64)
    num_layers = len(p_thick_nominal)
    offset_val = compute_probe_offset_nm_from_ratio(params)
    factor_val = float(params.get("non_monotonic_error_factor", 2.0))
    penalty_vector = _build_block_wavelength_penalty(
        blocks, num_layers, float(params.get("wavelength_change_penalty", 1.0))
    )

    results_per_noise: list[dict[str, Any]] = []
    crash_rate_max = 0.0
    crash_count_max = 0
    crash_rates_by_noise: dict[str, float] = {}
    crash_rates_by_cause = dict.fromkeys(_CRASH_RATE_KEYS, 0.0)
    crash_layer_profile = {k: np.zeros(num_layers, dtype=int) for k in _CRASH_LAYER_KEYS}
    margin_profile = {k: np.full(num_layers, np.inf) for k in ("level", "missed", "fabricated")}

    unique_wls = len({b["wavelength"] for b in blocks})
    complexity = unique_wls / len(blocks) if blocks else 0
    _, T_clean_batch = calculate_RT_batch_kernel(
        wl_arr, nH_arr.astype(np.complex128), nL_arr.astype(np.complex128),
        nSub_arr.astype(np.complex128), p_thick_nom_arr.reshape(1, -1),
    )
    T_nom_aligned = T_clean_batch[0].astype(np.float64)
    T_rank_target, rank_weights = _resolve_ranking_target(params, wl_arr, T_nom_aligned, logger)
    layer_wavelengths, n_H_vals, n_L_vals, n_Sub_vals, n_layers_matrix = _build_layer_optical_arrays(
        blocks, clues_at_wl, num_layers, nH_arr, nL_arr, n_layers_matrix_precomp,
    )
    _M_before_cache = build_M_before_cache(layer_wavelengths, n_H_vals, n_L_vals, p_thick_nom_arr, num_layers)
    is_absolute = params.get("thickness_tolerance_nm") is not None
    dT_dd = (
        _compute_dT_dd_per_layer(
            layer_wavelengths, n_H_vals, n_L_vals, n_Sub_vals, p_thick_nominal, M_before_all=_M_before_cache,
        )
        if is_absolute
        else None
    )
    base_seed = int(params.get("robustness_seed", 42)) if params.get("robustness_seed") is not None else 42
    signal_noise_on = bool(params.get("poem_anchor_noise", False))
    tp_hysteresis_factor = float(params.get("tp_hysteresis_factor", 0.0) or 0.0)
    tp_hysteresis_floor = float(params.get("tp_hysteresis_floor", TP_HYSTERESIS_FLOOR_DEFAULT) or 0.0)
    poem_enabled, slit_profiles, rate_layers, rate_flags, witness_resets, witness_reset_flags = (
        _build_strategy_growth_flags(strategy, params, num_layers)
    )

    for noise_idx, noise_val in enumerate(noise_levels):
        entry, level_rate, n_crash_run = _evaluate_robustness_noise_level(
            noise_idx=noise_idx, noise_val=noise_val, num_runs=num_runs, num_layers=num_layers,
            base_seed=base_seed, is_absolute=is_absolute, dT_dd=dT_dd, penalty_vector=penalty_vector,
            signal_noise_on=signal_noise_on, tp_hysteresis_factor=tp_hysteresis_factor,
            tp_hysteresis_floor=tp_hysteresis_floor, p_thick_nom_arr=p_thick_nom_arr,
            layer_wavelengths=layer_wavelengths, n_H_vals=n_H_vals, n_L_vals=n_L_vals,
            n_Sub_vals=n_Sub_vals, offset_val=offset_val, factor_val=factor_val,
            poem_enabled=poem_enabled, slit_profiles=slit_profiles, rate_flags=rate_flags,
            witness_reset_flags=witness_reset_flags, strategy=strategy, params=params,
            wl_arr=wl_arr, nSub_arr=nSub_arr, T_rank_target=T_rank_target,
            n_layers_matrix=n_layers_matrix, rank_weights=rank_weights, full_dyn_grid=full_dyn_grid,
            strat_slit=strat_slit, rescale=rescale, crash_rates_by_noise=crash_rates_by_noise,
            crash_rates_by_cause=crash_rates_by_cause, crash_layer_profile=crash_layer_profile,
            margin_profile=margin_profile, logger=logger,
        )
        crash_rate_max = max(crash_rate_max, level_rate)
        crash_count_max = max(crash_count_max, n_crash_run)
        results_per_noise.append(entry)

    _emit_stat("MCS", num_runs * len(noise_levels))
    final_score = _strategy_final_score(strategy, results_per_noise)
    _gate_rejects = _crash_gate_rejects(crash_count_max, num_runs, crash_rate_max, params)
    if _gate_rejects:
        final_score = float("inf")

    if bool(params.get(CRASH_GATE_CONFIDENCE_KEY, 0.0) or 0.0):
        _hist_rejects = crash_rate_max >= CRASH_RATE_TOLERANCE
        if _hist_rejects != _gate_rejects:
            logger.info(
                f"   [GATE] strat {strategy.get('strategy_id', '?')}: the confidence bound "
                f"{'SPARES' if _hist_rejects else 'ALSO REJECTS'} -- crash "
                f"{crash_rate_max:.2%} ({crash_count_max}/{num_runs}), lower bound "
                f"{crash_rate_lower_bound(crash_count_max, num_runs, float(params.get(CRASH_GATE_CONFIDENCE_KEY))):.2%}"  # type: ignore[arg-type]
            )

    if compute_layer_profile:
        extrema_dist_info, theoretical_layer_profile = _build_theoretical_layer_profiles(
            layer_wavelengths, _M_before_cache, n_H_vals, n_L_vals, n_Sub_vals, p_thick_nominal, num_layers,
        )
        strategy["extrema_distances"] = extrema_dist_info
        strategy["theoretical_layer_profile"] = theoretical_layer_profile
        _attach_toms_strategy_diagnostics(
            strategy, theoretical_layer_profile, layer_wavelengths,
            rate_layers, witness_resets, num_layers, poem_enabled, logger,
        )
        strategy["symmetry_score_pct"] = _compute_strategy_symmetry_score_percent(
            theoretical_layer_profile,
            float(params.get("sym_extrema_window", SYM_DEFAULT_EXTREMA_WINDOW_OT)),
        )

    if crash_rate_max > 0.0:
        logger.info(
            f"   [CRASH-CAUSE] strat {strategy.get('strategy_id', '?')} : total "
            f"{crash_rate_max:.1%} | unreachable level "
            f"{crash_rates_by_cause['p_level_unreachable']:.1%} | divergent count "
            f"{crash_rates_by_cause['p_tp_miscount']:.1%} | non monotonic "
            f"{crash_rates_by_cause['p_non_monotonic']:.1%} | not armed "
            f"{crash_rates_by_cause['p_not_armed']:.1%}"
        )

    strat_res_nm = _strategy_resolution(strategy, params)
    nom_amp = _nominal_noise_amp(noise_levels, params, dT_dd)
    return {
        "strategy_id": strategy["strategy_id"],
        "strategy": strategy,
        "results_per_noise": results_per_noise,
        "robustness_score": final_score,
        "crash_rate": crash_rate_max,
        "crash_rates_by_noise": dict(crash_rates_by_noise),
        "crash_rate_nominal": _nominal_crash_rate(crash_rates_by_noise, noise_levels, params),
        "crash_causes": dict(crash_rates_by_cause),
        "crash_by_layer": {k: v.tolist() for k, v in crash_layer_profile.items()},
        "worst_layer_swing": _worst_layer_swing(results_per_noise),
        "phase_a_forced": _phase_a_forced_layers(params),
        "rate_layers": list(rate_layers),
        "monochromator_resolution_nm": strat_res_nm,
        "resolution_noise_factor": _resolution_noise_factor({"monochromator_resolution_nm": strat_res_nm}),
        "critical_layer": _critical_layer(margin_profile, nom_amp),
        "margin_by_layer": _margin_profile_sparse(margin_profile, nom_amp),
        "symmetry_score_pct": float(strategy.get("symmetry_score_pct", 0.0)),
        "num_unique_wavelengths": unique_wls,
        "complexity_score": complexity,
    }
