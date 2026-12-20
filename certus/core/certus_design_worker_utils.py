# =============================================================================


# Testable helpers for design workers (without Qt) - same conventions as the GUI.


# =============================================================================


from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from certus.core.certus_core import CFG, NUMERICAL_FAULT_EXCEPTIONS, get_float_dtype
from certus.core.certus_design_cost_context import optim_prepare_stack_nk_back as optim_prepare_stack_nk_back
from certus.core.certus_design_cost_context import prepare_design_cost_context
from certus.physics.certus_inputs import PHASE_IMAG_OVERFLOW, is_s_polarization
from certus.physics.certus_substrate_absorption import DEFAULT_SUBSTRATE_THICKNESS_NM, substrate_thickness_nm_from_mm
from certus_physics import PGlobalConfig, PGlobalOptimizer

if TYPE_CHECKING:
    from threading import Event

    from certus.physics.certus_optimizers import PGlobalOptimizer
    from certus_physics.structures import Sample


def optim_calc_oblique_selected(
    wls_arr: np.ndarray,
    n_front_T: np.ndarray,
    d_front_arr: np.ndarray,
    n_sub_arr: np.ndarray,
    angle: float,
    pol: str,
    *,
    has_back_calc: bool,
    has_back_stack: bool,
    d_back: np.ndarray,
    n_back_T: np.ndarray,
    calc_spectrum_full_oblique_exact: Any,
    calc_spectrum_oblique_backside_vectorized: Any,
    calc_spectrum_oblique_vectorized: Any,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> tuple[np.ndarray, ...]:
    """Selects the oblique kernel (front-only, bare backside, backside with coating)."""

    if has_back_calc and has_back_stack:
        return calc_spectrum_full_oblique_exact(
            wls_arr,
            d_front_arr,
            n_front_T,
            d_back,
            n_back_T,
            n_sub_arr,
            float(angle),
            is_s_polarization(pol),
            float(substrate_thickness_nm),
        )

    if has_back_calc and (not has_back_stack):
        return calc_spectrum_oblique_backside_vectorized(
            wls_arr, n_front_T, d_front_arr, n_sub_arr, angle, pol, substrate_thickness_nm
        )

    return calc_spectrum_oblique_vectorized(wls_arr, n_front_T, d_front_arr, n_sub_arr, angle, pol)


def design_substrate_thickness_nm(ui: Any) -> float:
    """The substrate thickness of the DESIGN window in nm (its `sub_thickness_mm_spin`); 1 mm without the field."""
    spin = getattr(ui, "sub_thickness_mm_spin", None)
    return substrate_thickness_nm_from_mm(spin.value()) if spin is not None else DEFAULT_SUBSTRATE_THICKNESS_NM


def optim_post_optim_time_budget_seconds(n_layers: int) -> float:
    """

    Budget (s) for the post-optimization chain (cleanup / healing / needle) depending on the

    number of layers - same law as ``CertusDesign._on_optim_done``.

    """

    n = max(int(n_layers), 0)

    if n <= 10:
        return 30.0

    if n <= 26:
        return 30.0 + (n - 10) * (180.0 - 30.0) / (26 - 10)

    return 180.0 + (n - 26) * (600.0 - 180.0) / (40 - 26)


def optim_backside_flags_from_cfg(
    cfg: dict[str, Any],
) -> tuple[bool, bool, list]:
    """

    Backside flags as in OptimWorker.run:

    ``has_back_stack`` = backside coating enabled and non-empty stack;

    ``has_back_calc`` = backside calculation (Fresnel / stack) according to ``cfg['back']``.

    Also returns ``stack_back`` (list as in the configuration).

    """

    back_enabled = bool(cfg.get("back", False))

    use_back = bool(cfg.get("use_back_coat", False))

    stack_back = cfg.get("stack_back", []) or []

    has_back_stack = use_back and len(stack_back) > 0

    has_back_calc = back_enabled

    return has_back_stack, has_back_calc, stack_back


def optim_oblique_unique_display_keys(valid_targets: list) -> list[tuple[Any, Any]]:
    """

    Unique keys (angle, pol) for live plots, order of first appearance

    (same logic as OptimWorker.run).

    """

    display_keys: list[tuple[Any, Any]] = []

    seen: set[tuple[Any, Any]] = set()

    for tgt in valid_targets:
        key = (tgt.angle, tgt.pol)

        if key not in seen:
            seen.add(key)

            display_keys.append(key)

    return display_keys


def optim_oblique_group_targets_on_wavelengths(
    wls: np.ndarray,
    valid_targets: list,
) -> dict[tuple[Any, Any], dict[str, Any]]:
    """

    Groups oblique targets by (angle, pol): indices ``clues``, target values

    interpolated in lambda, types and weights (step 1 before assembling ``oblique_configs``).

    """

    config_groups: dict[tuple[Any, Any], dict[str, Any]] = {}

    for tgt in valid_targets:
        mask = (wls >= tgt.lmin) & (wls <= tgt.lmax)

        if not np.any(mask):
            continue

        key = (tgt.angle, tgt.pol)

        clues = np.where(mask)[0]

        if key not in config_groups:
            config_groups[key] = {"clues_set": set(), "targets": []}

        config_groups[key]["clues_set"].update(clues.tolist())

        wls_tgt = wls[clues]

        denom = max(tgt.lmax - tgt.lmin, 1e-9)

        slope = (tgt.tmax - tgt.tmin) / denom

        tgt_vals = tgt.tmin + slope * (wls_tgt - tgt.lmin)

        config_groups[key]["targets"].append(
            {
                "clues": clues,
                "tgt_vals": tgt_vals,
                "target_type": tgt.target_type,
                "weight": tgt.w,
            }
        )

    return config_groups


def optim_oblique_configs_from_groups(
    config_groups: dict[tuple[Any, Any], dict[str, Any]],
    wls: np.ndarray,
    n_sub: np.ndarray,
    n_layers_T: np.ndarray,
) -> list[dict[str, Any]]:
    """

    For each (angle, pol): sorted global indices, lambda / nk / thickness views,

    table idx->local (step 2 in OptimWorker.run).

    """

    oblique_configs: list[dict[str, Any]] = []

    for (angle, pol), group in config_groups.items():
        all_clues = np.array(sorted(group["clues_set"]), dtype=np.int64)

        idx_to_local = {idx: i for i, idx in enumerate(all_clues)}

        oblique_configs.append(
            {
                "angle": angle,
                "pol": pol,
                "is_s_pol": is_s_polarization(pol),
                "all_clues": all_clues,
                "wls_config": wls[all_clues],
                "n_sub_config": n_sub[all_clues],
                "n_layers_T_config": n_layers_T[all_clues, :],
                "idx_to_local": idx_to_local,
                "targets": group["targets"],
            }
        )

    return oblique_configs


def optim_oblique_attach_local_positions(oblique_configs: list[dict[str, Any]]) -> None:
    """Fills ``local_positions`` for each entry of ``targets`` (step 3)."""

    for config in oblique_configs:
        idx_to_local = config["idx_to_local"]

        for tgt_data in config["targets"]:
            tgt_data["local_positions"] = np.array(
                [idx_to_local[i] for i in tgt_data["clues"]],
                dtype=np.int64,
            )


def optim_oblique_config_weights(config: dict[str, Any]) -> np.ndarray:
    """Spectral weights of one (angle, polarization) group, its targets taken as separate bands (after step 3)."""

    from certus.domain.spectral_weights import spectral_rmse_weights_banded

    wls_config = np.asarray(config["wls_config"], dtype=np.float64)
    bands = [
        (float(wls_config[t["local_positions"]].min()), float(wls_config[t["local_positions"]].max()))
        for t in config["targets"]
        if len(t["local_positions"])
    ]
    return spectral_rmse_weights_banded(wls_config, bands)


def optim_display_wavelength_grid(
    cfg: dict[str, Any],
    *,
    n_points: int = 300,
    margin_fraction: float = 0.20,
    wls_display_min_floor: float = 200.0,
    float_dtype: Any = np.float64,
) -> np.ndarray:
    """

    lambda grid for live plots / refresh: spectral margin 20% by default,

    plausible floor 200 nm UV side (aligned on OptimWorker.__init__).

    """

    wls_min_cfg = float(cfg.get("wls_min", 380))

    wls_max_cfg = float(cfg.get("wls_max", 780))

    margin_min = wls_min_cfg * margin_fraction

    margin_max = wls_max_cfg * margin_fraction

    wls_min_display = max(wls_display_min_floor, wls_min_cfg - margin_min)

    wls_max_display = wls_max_cfg + margin_max

    return np.linspace(wls_min_display, wls_max_display, n_points).astype(float_dtype)


def optim_qwot_values_from_ep_stack(
    final_ep: np.ndarray,
    stack: list,
    mats: dict[str, Any],
    l0: float,
) -> list[float]:
    """

    QWOT list per layer: ``4 n d / lambda₀`` with ``n`` from ``mats[layer.mat].n4``

    (or dict ``n4``), aligned on ``CertusDesign._on_optim_done`` (user stop).

    """

    ep = np.asarray(final_ep, dtype=np.float64).ravel()

    qw: list[float] = []

    for i, layer in enumerate(stack):
        d_val = float(ep[i]) if i < ep.size else 0.0

        mat_obj = mats.get(layer.mat)

        n_val = 1.45

        if mat_obj:
            if hasattr(mat_obj, "n4"):
                n_val = mat_obj.n4

            elif isinstance(mat_obj, dict):
                n_val = mat_obj.get("n4", 1.45)

        val = (4.0 * float(n_val) * d_val) / l0 if abs(l0) > 1e-9 else 0.0

        qw.append(val)

    return qw


def optim_var_indices_from_stack(stack: list) -> np.ndarray:
    """Indices of layers with optimizable thickness (``layer.var``), as in OptimWorker.run."""

    return np.array([i for i, layer in enumerate(stack) if layer.var], dtype=np.int64)


def optim_bounds_thickness_local(
    ep0: np.ndarray,
    var_idx: np.ndarray,
    delta_nm: float,
    *,
    float_dtype: Any = np.float64,
    opaque_limits: np.ndarray | None = None,
) -> np.ndarray:
    """Bounds +/-Deltanm around initial thicknesses (local mode of OptimWorker); the upper one capped at
    ``opaque_limits`` when given (``optim_opaque_thickness_limits``)."""

    ep = np.asarray(ep0, dtype=float_dtype).ravel()

    rows = [(max(0.0, float(ep[int(i)]) - delta_nm), float(ep[int(i)]) + delta_nm) for i in var_idx]

    if opaque_limits is not None:
        rows = [(lo, max(min(hi, float(opaque_limits[int(i)])), lo)) for (lo, hi), i in zip(rows, var_idx, strict=True)]

    return np.array(rows, dtype=float_dtype)


def optim_opaque_thickness_limits(n_layers_T: np.ndarray | None, wls: np.ndarray | None) -> np.ndarray | None:
    """Per layer, the thickness at which the layer becomes opaque for the kernels (D46).

    Beyond it, ``|Im phase| = 2 pi |Im n| d / lambda`` passes ``PHASE_IMAG_OVERFLOW`` somewhere on the grid: the layer
    is the semi-infinite absorber, its response no longer moves with ``d``, and the kernels would answer
    ``(R, T) = (0, 0)``. An upper bound past it lets the optimiser ask for that answer -- a metal in the infrared, whose
    real index is tiny, gets a "quarter wave" of hundreds of micrometres. 1 % under the limit, ``inf`` for a layer that
    does not absorb; ``None`` when the indices are not given.
    """
    if n_layers_T is None or wls is None:
        return None
    k_max = np.max(np.abs(np.asarray(n_layers_T).imag), axis=0)
    lam_min = float(np.min(np.asarray(wls, dtype=np.float64)))
    with np.errstate(divide="ignore"):
        return np.where(k_max > 0.0, 0.99 * PHASE_IMAG_OVERFLOW * lam_min / (2.0 * np.pi * k_max), np.inf)


def optim_bounds_thickness_healing(
    ep0: np.ndarray,
    var_idx: np.ndarray,
    stack: list,
    mats: dict[str, Any],
    l0: float,
    *,
    float_dtype: Any = np.float64,
    opaque_limits: np.ndarray | None = None,
) -> np.ndarray:
    """

    Healing bounds: Deltad = lambda₀/(10·n(lambda₀)) (healing mode of OptimWorker), the upper one capped at
    ``opaque_limits`` when given (``optim_opaque_thickness_limits``).

    """

    ep = np.asarray(ep0, dtype=float_dtype).ravel()

    wls_l0 = np.array([float(l0)], dtype=float_dtype)

    bounds_list: list[tuple[float, float]] = []

    for i in var_idx:
        ii = int(i)

        mat_obj = mats.get(stack[ii].mat)

        n_val = 1.45

        if mat_obj:
            try:
                n_val = float(mat_obj.get_nk(wls_l0)[0].real)

            except NUMERICAL_FAULT_EXCEPTIONS as e:
                logging.warning(f"Could not get n for bounds (using 1.45): {e}")

        delta_d = float(l0) / (10.0 * max(n_val, 1.0))

        lower = max(0.0, float(ep[ii]) - delta_d)
        upper = max(float(ep[ii]) + delta_d, delta_d)
        if opaque_limits is not None:
            upper = max(min(upper, float(opaque_limits[ii])), lower)
        bounds_list.append((lower, upper))

    return np.array(bounds_list, dtype=float_dtype)


def optim_bounds_thickness_global(
    ep0: np.ndarray,
    var_idx: np.ndarray,
    stack: list,
    mats: dict[str, Any],
    l0: float,
    *,
    float_dtype: Any = np.float64,
    opaque_limits: np.ndarray | None = None,
) -> np.ndarray:
    """Lower bound 0, upper max(physical limit, 1.2xep₀) - global mode of OptimWorker; capped at ``opaque_limits`` when given."""

    ep = np.asarray(ep0, dtype=float_dtype).ravel()

    rows = []

    lf = float(l0)

    for i in var_idx:
        ii = int(i)

        n4 = float(mats[stack[ii].mat].n4)

        upper = max(1.2 * lf / (4.0 * n4), float(ep[ii]) * 1.2)
        if opaque_limits is not None:
            upper = min(upper, float(opaque_limits[ii]))

        rows.append((0.0, upper))

    return np.array(rows, dtype=float_dtype)


def optim_rmse_is_valid_for_log(rmse: Any) -> bool:
    """True if RMSE is defined, finite and >= 0 (display / design logs)."""

    return bool(rmse is not None and np.isfinite(rmse) and float(rmse) >= 0.0)


def optim_rmse_display_string(rmse: Any, *, ndigits: int = 6) -> str:
    """Fixed format for logs or the N/A string - aligned with ``CertusDesign._on_optim_done``."""

    if not optim_rmse_is_valid_for_log(rmse):
        return "N/A"

    return f"{float(rmse):.{ndigits}f}"


def build_pglobal_config_from_cfg(
    cfg: dict[str, Any],
    *,
    mode: str,
    dim: int,
    conv_tol: float,
) -> tuple[PGlobalConfig, int]:
    """Build PGlobal configuration and max iteration budget from mode and dimensions."""
    if mode == "local":
        pg_conf = PGlobalConfig.for_local(
            dim=dim,
            max_feval=cfg.get("max_feval", 10000),
            convergence_tol=conv_tol,
        )
        max_iter_run = 15
    elif mode == "healing":
        scale = max(1.0, dim / 10.0)
        
        # Base config (Optimal parameters found via 18h grid search)
        n_samples = 500
        alpha = 0.1
        reduction_ratio = 0.3
        local_search_budget = 2000
        max_active_clusters = min(40, max(10, dim * 2))
        
        import json
        import os
        env_params = os.environ.get("CERTUS_PGLOBAL_PARAMS")
        if env_params:
            try:
                p = json.loads(env_params)
                if "n_samples" in p:
                    n_samples = int(p["n_samples"] * scale)
                if "alpha" in p:
                    alpha = float(p["alpha"])
                if "reduction_ratio" in p:
                    reduction_ratio = float(p["reduction_ratio"])
                if "local_budget" in p:
                    local_search_budget = int(p["local_budget"])
                if "max_clusters" in p:
                    max_active_clusters = int(p["max_clusters"])
            except Exception as e:
                import logging
                logging.error(f"Failed to parse CERTUS_PGLOBAL_PARAMS: {e}")

        pg_conf = PGlobalConfig(
            n_samples_per_iter=n_samples,
            alpha=alpha,
            reduction_ratio=reduction_ratio,
            local_search_budget=local_search_budget,
            max_active_clusters=max_active_clusters,
            max_feval=cfg.get("max_feval", 50000000),
            convergence_tol=conv_tol,
        )
        max_iter_run = cfg.get("max_iter", 10)
    else:
        pg_conf = PGlobalConfig.for_dimension(
            dim=dim,
            base_samples=cfg.get("n100", 6000),
            max_feval=cfg.get("max_feval", 50000000),
        )
        user_clusters = cfg.get("max_clusters")
        overrides = {}
        if user_clusters is not None:
            overrides["max_active_clusters"] = user_clusters
        if conv_tol != 1e-8:
            overrides["convergence_tol"] = conv_tol
        if "alpha" in cfg:
            overrides["alpha"] = cfg["alpha"]
        if "reduction_ratio" in cfg:
            overrides["reduction_ratio"] = cfg["reduction_ratio"]
        if "local_search_budget" in cfg:
            overrides["local_search_budget"] = cfg["local_search_budget"]
        if overrides:
            pg_conf = pg_conf.with_overrides(**overrides)
        max_iter_run = cfg.get("max_iter", 50)

    # A seed for every mode: unseeded, two identical DESIGN runs returned two designs (audit 2026-11-15, L1-m5, owner's
    # decision of 2026-11-16). 0 when the run has none.
    pg_conf = pg_conf.with_overrides(random_seed=int(cfg.get("run_seed", 0) or 0))

    return pg_conf, int(max_iter_run)


def prepare_pglobal_inputs_from_state(
    *,
    var_idx: list[int],
    mode: str,
    cfg: dict[str, Any],
    signal_emit: Any,
    gradient_func: Any,
) -> tuple[int, Any, PGlobalConfig, int]:
    """Build PGlobal preamble objects and emit initial progress line."""
    dim = len(var_idx)
    conv_tol = 1e-8
    pg_conf, max_iter_run = build_pglobal_config_from_cfg(
        cfg=cfg,
        mode=mode,
        dim=dim,
        conv_tol=conv_tol,
    )
    signal_emit(0, f"Config:  dim={dim}, samples/iter={pg_conf.n_samples_per_iter}")
    return dim, gradient_func, pg_conf, max_iter_run


def build_pglobal_optimizer(
    *,
    objective_wrapper: Callable[..., Any],
    bounds: np.ndarray,
    stop_event: Event | None,
    pg_conf: Any,
    x0_start: np.ndarray | None,
    gradient_func: Callable[..., Any] | None,
) -> PGlobalOptimizer:
    """Instantiate a PGlobalOptimizer with the standard CERTUS wiring."""
    return PGlobalOptimizer(
        objective_wrapper,
        bounds,
        config=pg_conf,
        stop_event=stop_event,
        x0=x0_start,
        gradient_func=gradient_func,
    )


def prepare_pglobal_optimizer_runtime(
    *,
    optimizer: Any,
    mode: str,
    max_iter_run: int,
    dim: int,
    progress_emit: Any,
    best_rmse_seen: float,
    callback_counter: int,
) -> tuple[Any, float]:
    """Emit progress/log preamble and return optimizer + start timestamp."""
    if mode == "local":
        progress_emit(0, "Fast Local Polish (PGLOBAL)...")
    elif mode == "healing":
        progress_emit(0, "Healing: Restricted Global Search (+/-Deltad)...")
    else:
        progress_emit(0, "Starting PGLOBAL Global Optimization...")

    opt_start_time = time.time()
    logging.info(f"OptimWorker: Starting PGLOBAL optimization - mode={mode}, max_iter={max_iter_run}, dim={dim}")
    logging.info(
        f"OptimWorker: Initial state - best_rmse_seen={best_rmse_seen:.6e}, callback_counter={callback_counter}"
    )
    return optimizer, opt_start_time


def run_pglobal_restart_loop(
    *,
    mode: str,
    optimizer: Any,
    objective_wrapper: Callable[..., Any],
    bounds: np.ndarray,
    pg_conf: Any,
    gradient_func_to_use: Callable[..., Any] | None,
    max_iter_run: int,
    callback: Callable[..., Any] | None,
    opt_start_time: float,
    stop_event: Event,
    progress_emit: Callable[..., Any],
    cfg: dict[str, Any],
    callback_counter_getter: Any,
    set_optimizer: Any,
) -> Sample | None:
    """Run the auto-restart loop and return the best sample found."""
    best_sample_overall = None
    restarts = 3 if mode == "global" else 1
    restart_no_gain = 0
    restart_rel_gain_min = float(cfg.get("restart_rel_gain_min", 2e-4))
    restart_no_gain_patience = int(cfg.get("restart_no_gain_patience", 1))

    for restart_idx in range(restarts):
        if stop_event.is_set():
            break

        if restarts > 1:
            progress_emit(0, f"Starting PGLOBAL Auto-Restart {restart_idx + 1}/{restarts}...")

        if restart_idx > 0 and best_sample_overall is not None:
            optimizer = PGlobalOptimizer(
                objective_wrapper,
                bounds,
                config=pg_conf,
                stop_event=stop_event,
                x0=best_sample_overall.x.copy(),
                gradient_func=gradient_func_to_use,
            )
            set_optimizer(optimizer)

        try:
            prev_best_y = best_sample_overall.y if best_sample_overall is not None else float("inf")
            best_sample = optimizer.optimize(max_iter=max_iter_run, callback=callback)
            opt_time = time.time() - opt_start_time
            logging.info(
                f"OptimWorker [Restart {restart_idx + 1}]: optimizer.optimize() returned after {opt_time:.2f}s - best_sample={best_sample is not None}, callback_count={callback_counter_getter()}"
            )
            if best_sample:
                logging.info(
                    f"OptimWorker [Restart {restart_idx + 1}]: Best sample - rmse={np.sqrt(best_sample.y):.6e}, n_evals={optimizer.n_evals}"
                )
                if best_sample_overall is None or best_sample.y < best_sample_overall.y:
                    best_sample_overall = best_sample

            curr_best_y = best_sample_overall.y if best_sample_overall is not None else float("inf")
            if np.isfinite(prev_best_y) and np.isfinite(curr_best_y):
                rel_gain = (prev_best_y - curr_best_y) / max(abs(prev_best_y), 1e-12)
                if rel_gain < restart_rel_gain_min:
                    restart_no_gain += 1
                else:
                    restart_no_gain = 0
            else:
                restart_no_gain = 0

            if mode == "global" and restart_idx < restarts - 1 and restart_no_gain > restart_no_gain_patience:
                logging.info(
                    "OptimWorker: auto-restart stopped on stagnation "
                    f"({restart_no_gain} consecutive restart(s) below {restart_rel_gain_min * 100:.3f}% gain)."
                )
                break
        except NUMERICAL_FAULT_EXCEPTIONS as opt_err:
            opt_time = time.time() - opt_start_time
            logging.error(
                f"OptimWorker: Error during optimizer.optimize() after {opt_time:.2f}s: {opt_err}",
                exc_info=True,
            )
            raise

    return best_sample_overall


def run_coord_descent_5cycles(
    *,
    ep_current: Any,
    best_cost: Any,
    var_idx: Any,
    oblique_mode: Any,
    compute_oblique_error: Any,
    compute_oblique_error_and_grad_analytic: Any,
    n_layers_T: Any,
    n_sub: np.ndarray,
    wls: np.ndarray,
    tgt_vals: Any,
    tgt_weights: Any,
    has_back_calc: Any,
    n_back_T: Any,
    d_back: Any,
    cfg: dict[str, Any],
    evaluate_thicknesses: Any,
    get_gradient_analytic: Any,
    lower_bounds: np.ndarray | None = None,
    normal_fast_ctx: dict[str, Any] | None = None,
    progress_emit: Callable[..., Any],
    best_rmse_seen: float,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[np.ndarray, float, float]:
    """Run the final 5-cycle refinement and return updated state.

    ``should_stop`` (ALG-13): asked before each cycle, gradient step and coordinate sweep, where ``ep_current`` holds the
    best point; True ends the refinement there. None asks nothing, as before.
    """
    use_gradient = True
    cycle_no_gain = 0
    cycle_rel_gain_min = float(cfg.get("cycle_rel_gain_min", 2e-4))
    cycle_no_gain_patience = int(cfg.get("cycle_no_gain_patience", 1))
    min_d_var = (
        np.maximum(CFG.MIN_THICKNESS, np.asarray(lower_bounds, dtype=get_float_dtype()))
        if lower_bounds is not None
        else None
    )

    from certus.core.certus_design_workers_dto import DESIGN_OPTIONAL_STEPS

    gn_max_iter = int(cfg.get("gauss_newton_max_iter", DESIGN_OPTIONAL_STEPS["gauss_newton_max_iter"]))
    if gn_max_iter > 0 and not oblique_mode and normal_fast_ctx is not None and normal_fast_ctx.get("use_real_approx"):
        try:
            from certus.physics.design_fast_kernels import gauss_newton_refine_normal

            lb_gn = (
                min_d_var
                if min_d_var is not None
                else np.full(len(var_idx), float(CFG.MIN_THICKNESS), dtype=np.float64)
            )
            ep_gn, cost_gn = gauss_newton_refine_normal(
                ep_current,
                ctx=normal_fast_ctx,
                tgt_vals=tgt_vals,
                tgt_weights=tgt_weights,
                var_idx=var_idx,
                lower_bounds=lb_gn,
                max_iter=gn_max_iter,
            )
            if cost_gn < best_cost:
                ep_current = ep_gn
                best_cost = float(cost_gn)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as gn_err:
            logging.debug(f"Gauss-Newton refinement skipped: {gn_err}")

    for cycle in range(5):
        if should_stop is not None and should_stop():
            break
        cycle_start_best = float(best_cost)
        ep_current.copy()
        float_dtype = get_float_dtype()
        n_vars = len(var_idx)
        steps = np.full(n_vars, 2.0, dtype=float_dtype)
        min_step_val = 1e-4
        min_steps = np.full(n_vars, min_step_val, dtype=float_dtype)

        if use_gradient:
            for _ in range(50):
                if should_stop is not None and should_stop():
                    return ep_current, best_cost, best_rmse_seen
                try:
                    cost_curr, grad = get_gradient_analytic(
                        ep_current,
                        oblique_mode=oblique_mode,
                        compute_oblique_error_and_grad_analytic=compute_oblique_error_and_grad_analytic,
                        n_layers_T=n_layers_T,
                        n_sub=n_sub,
                        wls=wls,
                        tgt_vals=tgt_vals,
                        tgt_weights=tgt_weights,
                        has_back_calc=has_back_calc,
                        n_back_T=n_back_T,
                        d_back=d_back,
                        var_idx=var_idx,
                    )
                    if cost_curr < best_cost:
                        best_cost = cost_curr
                    if min_d_var is not None:
                        grad = np.where((ep_current[var_idx] <= min_d_var) & (grad > 0.0), 0.0, grad)
                    grad_norm = np.linalg.norm(grad)
                    if grad_norm < 1e-8:
                        break
                    direction = -grad / grad_norm
                    alpha = 2.0
                    improved_step = False
                    for _ in range(10):
                        ep_trial = ep_current.copy()
                        for i, v_idx in enumerate(var_idx):
                            ep_trial[v_idx] += alpha * direction[i]
                            lo_i = CFG.MIN_THICKNESS if min_d_var is None else float(min_d_var[i])
                            ep_trial[v_idx] = max(lo_i, ep_trial[v_idx])
                        cost_trial = evaluate_thicknesses(
                            ep_trial,
                            oblique_mode=oblique_mode,
                            compute_oblique_error=compute_oblique_error,
                            n_layers_T=n_layers_T,
                            n_sub=n_sub,
                            wls=wls,
                            tgt_vals=tgt_vals,
                            tgt_weights=tgt_weights,
                            has_back_calc=has_back_calc,
                            n_back_T=n_back_T,
                            d_back=d_back,
                        )
                        if cost_trial < best_cost - 1e-8 * alpha * grad_norm:
                            ep_current = ep_trial
                            best_cost = cost_trial
                            improved_step = True
                            break
                        alpha *= 0.5
                    if not improved_step:
                        break
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as e:
                    logging.debug(f"Gradient optimization failed, fallback to coordinate descent: {e}")
                    use_gradient = False
                    break

        if not use_gradient:
            for _ in range(200):
                if should_stop is not None and should_stop():
                    return ep_current, best_cost, best_rmse_seen
                improved = False
                for i, v_idx in enumerate(var_idx):
                    if steps[i] < min_steps[i]:
                        continue
                    original_val = ep_current[v_idx]
                    step = steps[i]
                    lo_i = CFG.MIN_THICKNESS if min_d_var is None else float(min_d_var[i])
                    ep_current[v_idx] = max(lo_i, original_val + step)
                    cost_plus = evaluate_thicknesses(
                        ep_current,
                        oblique_mode=oblique_mode,
                        compute_oblique_error=compute_oblique_error,
                        n_layers_T=n_layers_T,
                        n_sub=n_sub,
                        wls=wls,
                        tgt_vals=tgt_vals,
                        tgt_weights=tgt_weights,
                        has_back_calc=has_back_calc,
                        n_back_T=n_back_T,
                        d_back=d_back,
                    )
                    if cost_plus < best_cost:
                        best_cost = cost_plus
                        steps[i] *= 1.2
                        improved = True
                        continue
                    ep_current[v_idx] = max(lo_i, original_val - step)
                    cost_minus = evaluate_thicknesses(
                        ep_current,
                        oblique_mode=oblique_mode,
                        compute_oblique_error=compute_oblique_error,
                        n_layers_T=n_layers_T,
                        n_sub=n_sub,
                        wls=wls,
                        tgt_vals=tgt_vals,
                        tgt_weights=tgt_weights,
                        has_back_calc=has_back_calc,
                        n_back_T=n_back_T,
                        d_back=d_back,
                    )
                    if cost_minus < best_cost:
                        best_cost = cost_minus
                        steps[i] *= 1.2
                        improved = True
                    else:
                        ep_current[v_idx] = original_val
                        steps[i] *= 0.5
                if not improved:
                    break

        current_rmse = np.sqrt(best_cost) if best_cost < 1e20 else 1e9
        if current_rmse < best_rmse_seen:
            best_rmse_seen = current_rmse
        progress_emit(95 + cycle, f"Refine cycle {cycle + 1}/5 - RMSE: {current_rmse:.6f}")
        if np.isfinite(cycle_start_best) and np.isfinite(best_cost):
            rel_gain_cycle = (cycle_start_best - best_cost) / max(abs(cycle_start_best), 1e-12)
            if rel_gain_cycle < cycle_rel_gain_min:
                cycle_no_gain += 1
            else:
                cycle_no_gain = 0
            if cycle_no_gain > cycle_no_gain_patience:
                logging.info(
                    "OptimWorker: final refinement stopped on stagnation "
                    f"({cycle_no_gain} cycle(s) below {cycle_rel_gain_min * 100:.3f}% gain)."
                )
                break

    return ep_current, best_cost, best_rmse_seen


def optim_grid_indices(
    wls: np.ndarray,
    mats: Any,
    stack: Any,
    stack_back: Any,
    n_back_T: Any,
    *,
    float_dtype: Any,
    complex_dtype: Any,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, Any]:
    """The grid and the indices of the substrate, the layers and the back coating (``stack_back``; None keeps
    ``n_back_T``) on a new wavelength grid."""
    wls = np.ascontiguousarray(wls.astype(float_dtype))
    _, n_sub, n_layers_t, rear, _ = optim_prepare_stack_nk_back(
        mats, stack, wls, stack_back=stack_back or (), ep_back=(), has_back_stack=stack_back is not None,
        float_dtype=float_dtype, complex_dtype=complex_dtype, substrate_key="substrate",
    )
    return wls, n_sub, n_layers_t, rear if stack_back is not None else n_back_T


def maybe_refine_grid_auto(
    *,
    ep_current: Any,
    mats: Any,
    stack: Any,
    tgts: Any,
    wls: np.ndarray,
    float_dtype: Any,
    complex_dtype: Any,
    has_back_calc: bool,
    has_back_stack: Any,
    stack_back: Any,
    d_back: np.ndarray,
    n_sub: np.ndarray,
    n_layers_T: Any,
    n_back_T: Any,
    tgt_vals: Any,
    tgt_weights: Any,
    rel_tol: float,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> tuple[Any, ...]:
    """The grid that finds its own points (``auto_wavelength_grid``, normal incidence), in place of
    ``maybe_upgrade_grid_tikhonravov``: ``refine_grid`` on the design ``ep_current``, then the arrays on the new grid.

    Evaluate transmission with the same backside setting as the optimization. Keep the original grid when
    the quadrature is already resolved or preparation fails.
    """
    from certus.core.certus_design_auto_grid import refine_grid, target_values_and_weights
    from certus.physics.certus_tmm_matrix import calculate_RT_no_backside
    from certus.physics.certus_tmm_oblique import calc_spectrum_full_oblique_exact

    try:
        active = [t for t in tgts if t.valid()]
        ep = np.ascontiguousarray(np.asarray(ep_current, dtype=np.float64))
        back_stack = stack_back if has_back_stack else []

        def squared_residual(lam: np.ndarray) -> np.ndarray:
            empty_back = np.empty((len(lam), 0), dtype=np.complex128)
            lam, substrate, front, back = optim_grid_indices(
                lam, mats, stack, back_stack or None, empty_back,
                float_dtype=np.float64, complex_dtype=np.complex128,
            )
            substrate = np.ascontiguousarray(substrate, dtype=np.complex128)
            if has_back_calc:
                _r, t = calc_spectrum_full_oblique_exact(
                    lam, ep, front, d_back, back, substrate, 0.0, True, float(substrate_thickness_nm)
                )
            else:
                _r, t = calculate_RT_no_backside(ep, front, substrate, lam)
            vals, weights = target_values_and_weights(active, lam)
            return weights * (np.asarray(t, dtype=np.float64) - vals) ** 2

        refined = refine_grid([(t.lmin, t.lmax) for t in active], np.asarray(wls, dtype=np.float64), squared_residual,
                              rel_tol=rel_tol)
        new = refined.wavelengths
        logging.info(
            f"Auto grid: {len(wls)} -> {len(new)} points in {refined.rounds} round(s), estimated quadrature error "
            f"{refined.error / max(refined.merit, 1e-300):.2%} of the merit{'' if refined.converged else ' (not converged)'}"
        )
        if len(new) == len(wls) and np.allclose(new, np.sort(np.asarray(wls, dtype=np.float64)), rtol=0.0, atol=0.0):
            return wls, n_sub, n_layers_T, n_back_T, tgt_vals, tgt_weights
        context = prepare_design_cost_context(
            mats, stack, new, tgts, stack_back=back_stack, ep_back=d_back, has_back_stack=has_back_stack,
            has_back_calc=has_back_calc, substrate_key="substrate", float_dtype=float_dtype, complex_dtype=complex_dtype,
        )
        new_tgt_vals, new_tgt_weights = context.normal_targets()
    except NUMERICAL_FAULT_EXCEPTIONS as err:
        logging.warning(f"Auto grid refinement failed, grid unchanged: {err}")
        return wls, n_sub, n_layers_T, n_back_T, tgt_vals, tgt_weights
    return context.wls, context.n_sub, context.n_front, context.n_back, new_tgt_vals, new_tgt_weights


def maybe_upgrade_grid_tikhonravov(
    *,
    ep_current: Any,
    mats: Any,
    stack: Any,
    tgts: Any,
    oblique_mode: Any,
    oblique_tgts: Any,
    wls: np.ndarray,
    float_dtype: Any,
    complex_dtype: Any,
    has_back_stack: Any,
    stack_back: Any,
    ep_back: Any,
    n_sub: np.ndarray,
    n_layers_T: Any,
    n_back_T: Any,
    tgt_vals: Any,
    tgt_weights: Any,
) -> tuple[Any, ...]:
    """Optionally densify the wavelength grid before final refinement."""
    try:
        lambda_min = min(t.lmin for t in tgts if t.valid()) if not oblique_mode else min(t.lmin for t in oblique_tgts if t.valid())
        lambda_max = max(t.lmax for t in tgts if t.valid()) if not oblique_mode else max(t.lmax for t in oblique_tgts if t.valid())
        wl_ref = (lambda_min + lambda_max) / 2.0
        L_total = 0.0
        for i, layer in enumerate(stack):
            if i >= len(ep_current):
                continue
            mat_obj = mats.get(layer.mat)
            if mat_obj:
                n_ref = mat_obj.get_nk(np.array([wl_ref]))[0].real
                L_total += n_ref * ep_current[i]
        if L_total > 1e-6 and lambda_max > lambda_min:
            nu_min = 1.0 / lambda_max
            nu_max = 1.0 / lambda_min
            delta_nu = nu_max - nu_min
            marge = 10.0
            N_tikhon = int(np.ceil(2.0 * L_total * delta_nu * marge))
            N_tikhon = max(10, min(5000, N_tikhon))
            current_n_points = len(wls)
            if N_tikhon > current_n_points * 1.15:
                logging.info(
                    f"Tikhonravov: Upgrading grid from {current_n_points} to {N_tikhon} points for final refinement"
                )
                active_tgts_for_grid = [t for t in (oblique_tgts if oblique_mode else tgts) if t.valid()]
                wls_list_new = []
                for t in active_tgts_for_grid:
                    start = max(t.lmin, 1e-3)
                    end = max(t.lmax, start + 1e-3)
                    sigma_min = 1.0 / end
                    sigma_max = 1.0 / start
                    sigma_grid = np.linspace(sigma_min, sigma_max, N_tikhon)
                    wls_list_new.append(1.0 / sigma_grid)
                wls = np.unique(np.concatenate(wls_list_new))
                context = prepare_design_cost_context(
                    mats, stack, wls, None if oblique_mode else tgts,
                    stack_back=stack_back, ep_back=ep_back, has_back_stack=has_back_stack,
                    substrate_key="substrate", float_dtype=float_dtype, complex_dtype=complex_dtype,
                )
                wls, n_sub, n_layers_T = context.wls, context.n_sub, context.n_front
                if has_back_stack:
                    n_back_T = context.n_back
                if not oblique_mode:
                    tgt_vals, tgt_weights = context.normal_targets()
                else:
                    config_groups = optim_oblique_group_targets_on_wavelengths(wls, [t for t in oblique_tgts if t.valid()])
                    oblique_configs = optim_oblique_configs_from_groups(config_groups, wls, n_sub, n_layers_T)
                    optim_oblique_attach_local_positions(oblique_configs)
                logging.info(f"Tikhonravov: Grid upgraded successfully to {len(wls)} points")
    except NUMERICAL_FAULT_EXCEPTIONS as tikhon_err:
        logging.warning(f"Tikhonravov grid update failed, using original grid: {tikhon_err}")

    return wls, n_sub, n_layers_T, n_back_T, tgt_vals, tgt_weights


def build_needle_scan_mask(
    stack: list,
    mats_nk: dict,
    *,
    excluded_layers: list | set | tuple | None = None,
) -> tuple[list[str], np.ndarray]:
    """Build per-layer candidate needle material names and scan mask."""
    N = len(stack)
    excluded = set(excluded_layers or [])
    needle_mat_names = [""] * N
    scan_mask = np.zeros(N, dtype=np.int64)
    for i, layer in enumerate(stack):
        if i in excluded:
            continue
        nm = "L" if layer.mat == "H" else "H"
        if nm in mats_nk:
            needle_mat_names[i] = nm
            scan_mask[i] = 1
    return needle_mat_names, scan_mask


def stop_qt_worker_thread_safely(thread: Any, worker: Any = None, *, timeout_ms: int = 2000, logger: Any | None = None) -> bool:
    """Request a cooperative stop on a Qt worker thread without unsafe termination.

    The helper is intentionally defensive and testable with simple dummy objects.
    It never calls terminate(); callers can decide what to do if the thread does
    not stop within the timeout.
    """

    if thread is None:
        return True

    try:
        is_running = bool(thread.isRunning())
    except AttributeError:
        return True

    if not is_running:
        return True

    try:
        if worker is not None and hasattr(worker, "request_stop"):
            worker.request_stop()
    except (RuntimeError, AttributeError) as exc:
        if logger is not None:
            logger.debug("Worker stop request failed: %s", exc)

    try:
        if hasattr(thread, "requestInterruption"):
            thread.requestInterruption()
    except (RuntimeError, AttributeError) as exc:
        if logger is not None:
            logger.debug("Thread interruption request failed: %s", exc)

    try:
        if hasattr(thread, "quit"):
            thread.quit()
    except (RuntimeError, AttributeError) as exc:
        if logger is not None:
            logger.debug("Thread quit request failed: %s", exc)

    try:
        return bool(thread.wait(timeout_ms))
    except (RuntimeError, AttributeError) as exc:
        if logger is not None:
            logger.debug("Thread wait failed: %s", exc)
        return False
