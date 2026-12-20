import logging
from typing import Any

import numpy as np

from certus.core.certus_core import CFG, NUMERICAL_FAULT_EXCEPTIONS, get_float_dtype
from certus.core.certus_design_core import (
    _design_compute_oblique_error_and_grad_analytic_common,
    _design_compute_oblique_error_common,
    _design_gradient_func_pglobal_common,
    _design_objective_wrapper_common,
    _design_optimization_callback_common,
    substrate_thickness_of,
)
from certus.core.certus_design_worker_utils import (
    build_pglobal_config_from_cfg,
    build_pglobal_optimizer,
    prepare_pglobal_inputs_from_state,
    prepare_pglobal_optimizer_runtime,
    run_pglobal_restart_loop,
)
from certus.core.certus_design_workers_dto import OptimWorkerResult
from certus.physics.design_fast_kernels import (
    compute_gradient_backside_cached_fast,
    compute_gradient_lossless_backside_fast,
    compute_gradient_lossless_front_fast,
    cost_lossless_backside_fast,
    cost_lossless_front_fast,
    precompute_oblique_optical_terms,
    prepare_normal_fast_context,
)
from certus.utils.certus_progress_tracker import StepState, build_progress_callback, build_progress_snapshot
from certus_physics import (
    PGlobalConfig,
    compute_gradient_all_layers_analytic,
    cost_numba_fast,
)


class DesignOptimizationStrategy:
    @staticmethod
    def _compute_oblique_error(worker, ep_test) -> Any:
        return _design_compute_oblique_error_common(worker, ep_test)

    @staticmethod

    def _compute_oblique_error_and_grad_analytic(worker, ep_test) -> Any:
        return _design_compute_oblique_error_and_grad_analytic_common(worker, ep_test)

    @staticmethod

    def _objective_wrapper(worker, x) -> Any:
        return _design_objective_wrapper_common(worker, x)

    @staticmethod

    def _gradient_func_pglobal(worker, x) -> Any:
        return _design_gradient_func_pglobal_common(worker, x)

    @staticmethod

    def _optimization_callback(worker, sample) -> Any:
        return _design_optimization_callback_common(worker, sample)

    @staticmethod

    def _run_pre_polish(worker, x0_start, var_idx, gradient_func_to_use, objective_wrapper) -> Any:
        """Run a short local gradient descent before global search.
    
            Performs up to 50 backtracking-line-search iterations starting from
            ``x0_start``, respecting the ``CFG.MIN_THICKNESS`` lower bound and the
            worker stop event. Emits a single ``progress`` start signal, then a
            terminal ``Pre-Polish complete. RMSE: ...`` signal at the end.
    
            Parameters
            ----------
            x0_start : np.ndarray
                Initial point in the variable subspace (length == ``len(var_idx)``).
            var_idx : Sequence[int]
                Index list of optimizable layers (used only to size the bounds clip).
            gradient_func_to_use : Callable
                Returns ``(cost, grad)`` for a candidate point.
            objective_wrapper : Callable
                Returns ``cost`` for a candidate point.
    
            Returns
            -------
            np.ndarray
                Polished starting point (caller-side replacement of ``x0_start``).
            """
        worker.signals.progress_snapshot.emit(build_progress_snapshot(message='Pre-Polish: Running local gradient descent...', display_ratio=0.0, progress_ratio=0.0, eta_seconds=None, confidence=0.25, state=StepState.RUNNING, module='DESIGN', phase='PRE_POLISH'))
        can_use_grad = True
        pp_current_x = x0_start.copy()
        pp_current_cost = objective_wrapper(pp_current_x)
        for pp_iter in range(50):
            if worker._stop_event.is_set():
                break
            if can_use_grad:
                _c, g = gradient_func_to_use(pp_current_x)
            g_norm = np.linalg.norm(g)
            if g_norm < 1e-08:
                break
            direction = -g / g_norm
            alpha = 1.0
            if pp_iter > 0:
                alpha = 2.0
            improved_step = False
            for _ in range(10):
                x_trial = pp_current_x + alpha * direction
                for i_b, _ in enumerate(var_idx):
                    if x_trial[i_b] < CFG.MIN_THICKNESS:
                        x_trial[i_b] = CFG.MIN_THICKNESS
                c_trial = objective_wrapper(x_trial)
                if c_trial < pp_current_cost:
                    pp_current_x = x_trial
                    pp_current_cost = c_trial
                    improved_step = True
                    break
                alpha *= 0.5
            if not improved_step:
                break
        pp_rmse_str = f'{np.sqrt(pp_current_cost):.6f}' if pp_current_cost < 1e+20 else 'N/A'
        worker.signals.progress_snapshot.emit(build_progress_snapshot(message=f'Pre-Polish complete. RMSE: {pp_rmse_str}', display_ratio=0.0, progress_ratio=0.0, eta_seconds=None, confidence=0.25, state=StepState.RUNNING, module='DESIGN', phase='PRE_POLISH', metadata={'rmse': pp_rmse_str}))
        return pp_current_x

    @staticmethod

    def _run_pglobal_setup(worker, mode, max_iter_run, dim, objective_wrapper, bounds, pg_conf, x0_start, gradient_func_to_use) -> tuple:
        """Build and configure the PGlobalOptimizer for the current run.
    
            Creates the optimizer with analytic gradient (L-BFGS-B), stores it on
            ``self._optimizer`` for live introspection, emits the appropriate
            progress message based on ``mode``, captures the start timestamp and
            logs the initial state.
    
            Parameters
            ----------
            mode : str
                Optimization mode: ``'local'``, ``'healing'`` or anything else
                (treated as global).
            max_iter_run : int
                Iteration budget for the run (used for logging only here).
            dim : int
                Problem dimensionality (used for logging only here).
            objective_wrapper, bounds, pg_conf : Any
                Forwarded directly to ``PGlobalOptimizer``.
            x0_start : np.ndarray
                Initial point used to densify sampling around the start design.
            gradient_func_to_use : Callable
                Analytic gradient routine forwarded to L-BFGS-B.
    
            Returns
            -------
            tuple
                ``(optimizer, opt_start_time)`` to be consumed by the restart loop.
            """
        optimizer = build_pglobal_optimizer(objective_wrapper=objective_wrapper, bounds=bounds, stop_event=worker._stop_event, pg_conf=pg_conf, x0_start=x0_start, gradient_func=gradient_func_to_use)
        worker._optimizer = optimizer
        pglobal_progress = build_progress_callback(worker.signals.progress_snapshot.emit, "DESIGN", "PGLOBAL")
        return prepare_pglobal_optimizer_runtime(optimizer=optimizer, mode=mode, max_iter_run=max_iter_run, dim=dim, progress_emit=pglobal_progress, best_rmse_seen=worker.best_rmse_seen, callback_counter=worker._callback_counter)

    @staticmethod

    def _run_pglobal_restart_loop(worker, *, mode, optimizer, objective_wrapper, bounds, pg_conf, gradient_func_to_use, max_iter_run, callback, opt_start_time) -> Any:
        """Run the PGLOBAL auto-restart loop and return the best sample found."""
        pglobal_progress = build_progress_callback(worker.signals.progress_snapshot.emit, "DESIGN", "PGLOBAL")
        return run_pglobal_restart_loop(mode=mode, optimizer=optimizer, objective_wrapper=objective_wrapper, bounds=bounds, pg_conf=pg_conf, gradient_func_to_use=gradient_func_to_use, max_iter_run=max_iter_run, callback=callback, opt_start_time=opt_start_time, stop_event=worker._stop_event, progress_emit=pglobal_progress, cfg=worker.cfg, callback_counter_getter=lambda: worker._callback_counter, set_optimizer=lambda new_optimizer: setattr(worker, '_optimizer', new_optimizer))

    @staticmethod

    def _evaluate_thicknesses(worker, ep_test, *, oblique_mode, compute_oblique_error, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back) -> Any:
        """Evaluate a thickness configuration."""
        if oblique_mode:
            return compute_oblique_error(ep_test)
        fast_ctx = getattr(worker, "_normal_fast_ctx", None)
        if fast_ctx is not None and fast_ctx.get("use_real_approx") and len(wls) == len(fast_ctx["wls"]):
            if not np.any((ep_test > 1e-12) & (ep_test < CFG.MIN_THICKNESS)):
                if has_back_calc:
                    return cost_lossless_backside_fast(
                        ep_test,
                        fast_ctx["n_layers_real"],
                        fast_ctx["inv_n_layers_real"],
                        fast_ctx["n_sub_real"],
                        fast_ctx["k0_wls"],
                        fast_ctx["rb_prime"],
                        fast_ctx["tb"],
                        tgt_vals,
                        tgt_weights,
                    )
                return cost_lossless_front_fast(
                    ep_test,
                    fast_ctx["n_layers_real"],
                    fast_ctx["inv_n_layers_real"],
                    fast_ctx["n_sub_real"],
                    fast_ctx["k0_wls"],
                    tgt_vals,
                    tgt_weights,
                )
        return cost_numba_fast(ep_test, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, CFG.MIN_THICKNESS, has_back_calc, n_back_T, d_back, substrate_thickness_of(worker))

    @staticmethod

    def _get_gradient_analytic(worker, ep_test, *, oblique_mode, compute_oblique_error_and_grad_analytic, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back, var_idx) -> Any:
        """Compute cost and analytic gradient for refinement."""
        if oblique_mode:
            return compute_oblique_error_and_grad_analytic(ep_test)
        fast_ctx = getattr(worker, "_normal_fast_ctx", None)
        if fast_ctx is not None and len(wls) == len(fast_ctx["wls"]):
            if not np.any((ep_test > 1e-12) & (ep_test < CFG.MIN_THICKNESS)):
                if fast_ctx.get("use_real_approx"):
                    if has_back_calc:
                        return compute_gradient_lossless_backside_fast(
                            ep_test,
                            fast_ctx["n_layers_real"],
                            fast_ctx["inv_n_layers_real"],
                            fast_ctx["n_sub_real"],
                            fast_ctx["k0_wls"],
                            fast_ctx["rb_prime"],
                            fast_ctx["tb"],
                            tgt_vals,
                            tgt_weights,
                            var_idx,
                        )
                    return compute_gradient_lossless_front_fast(
                        ep_test,
                        fast_ctx["n_layers_real"],
                        fast_ctx["inv_n_layers_real"],
                        fast_ctx["n_sub_real"],
                        fast_ctx["k0_wls"],
                        tgt_vals,
                        tgt_weights,
                        var_idx,
                    )
                if has_back_calc:
                    return compute_gradient_backside_cached_fast(
                        ep_test,
                        n_layers_T,
                        n_sub,
                        wls,
                        fast_ctx["rb_prime"],
                        fast_ctx["tb"],
                        tgt_vals,
                        tgt_weights,
                        var_idx,
                        CFG.MIN_THICKNESS,
                    )
        cost, grad = compute_gradient_all_layers_analytic(ep_test, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, CFG.MIN_THICKNESS, has_back_calc, n_back_T, d_back, var_idx, substrate_thickness_nm=substrate_thickness_of(worker))
        return (cost, grad)

    @staticmethod

    def _run_coord_descent_5cycles(worker, *, ep_current, best_cost, var_idx, oblique_mode, compute_oblique_error, compute_oblique_error_and_grad_analytic, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back) -> tuple:
        """Run final 5-cycle coordinate-descent refinement and return updated state."""
        use_gradient = True
        cycle_no_gain = 0
        cycle_rel_gain_min = float(worker.cfg.get('cycle_rel_gain_min', 0.0002))
        cycle_no_gain_patience = int(worker.cfg.get('cycle_no_gain_patience', 1))
        for cycle in range(5):
            if worker._stop_event.is_set():
                break
            cycle_start_best = float(best_cost)
            ep_current.copy()
            float_dtype = get_float_dtype()
            n_vars = len(var_idx)
            steps = np.full(n_vars, 2.0, dtype=float_dtype)
            min_step_val = 0.0001
            min_steps = np.full(n_vars, min_step_val, dtype=float_dtype)
            if use_gradient:
                for _ in range(50):
                    try:
                        cost_curr, grad = worker._get_gradient_analytic(ep_current, oblique_mode=oblique_mode, compute_oblique_error_and_grad_analytic=compute_oblique_error_and_grad_analytic, n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back, var_idx=var_idx)
                        if cost_curr < best_cost:
                            best_cost = cost_curr
                        grad_norm = np.linalg.norm(grad)
                        if grad_norm < 1e-08:
                            break
                        direction = -grad / grad_norm
                        alpha = 2.0
                        improved_step = False
                        for _ in range(10):
                            ep_trial = ep_current.copy()
                            for i, v_idx in enumerate(var_idx):
                                ep_trial[v_idx] += alpha * direction[i]
                                ep_trial[v_idx] = max(CFG.MIN_THICKNESS, ep_trial[v_idx])
                            cost_trial = worker._evaluate_thicknesses(ep_trial, oblique_mode=oblique_mode, compute_oblique_error=compute_oblique_error, n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back)
                            if cost_trial < best_cost - 1e-08 * alpha * grad_norm:
                                ep_current = ep_trial
                                best_cost = cost_trial
                                improved_step = True
                                break
                            alpha *= 0.5
                        if not improved_step:
                            break
                    except (ValueError, RuntimeError, np.linalg.LinAlgError) as e:
                        logging.debug(f'Gradient optimization failed, fallback to coordinate descent: {e}')
                        use_gradient = False
                        break
            if not use_gradient:
                for _ in range(200):
                    improved = False
                    for i, v_idx in enumerate(var_idx):
                        if steps[i] < min_steps[i]:
                            continue
                        original_val = ep_current[v_idx]
                        step = steps[i]
                        ep_current[v_idx] = original_val + step
                        ep_current[v_idx] = max(CFG.MIN_THICKNESS, ep_current[v_idx])
                        cost_plus = worker._evaluate_thicknesses(ep_current, oblique_mode=oblique_mode, compute_oblique_error=compute_oblique_error, n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back)
                        if cost_plus < best_cost:
                            best_cost = cost_plus
                            steps[i] *= 1.2
                            improved = True
                            continue
                        ep_current[v_idx] = original_val - step
                        ep_current[v_idx] = max(CFG.MIN_THICKNESS, ep_current[v_idx])
                        cost_minus = worker._evaluate_thicknesses(ep_current, oblique_mode=oblique_mode, compute_oblique_error=compute_oblique_error, n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back)
                        if cost_minus < best_cost:
                            best_cost = cost_minus
                            steps[i] *= 1.2
                            improved = True
                        else:
                            ep_current[v_idx] = original_val
                            steps[i] *= 0.5
                    if not improved:
                        break
            current_rmse = np.sqrt(best_cost) if best_cost < 1e+20 else 1000000000.0
            if current_rmse < worker.best_rmse_seen:
                worker.best_rmse_seen = current_rmse
            worker.signals.progress_snapshot.emit(build_progress_snapshot(message=f'Refine cycle {cycle + 1}/5 - RMSE: {current_rmse:.6f}', display_ratio=(95 + cycle) / 100.0, progress_ratio=(95 + cycle) / 100.0, eta_seconds=None, confidence=0.25, state=StepState.RUNNING, module='DESIGN', phase='FINAL_REFINEMENT', metadata={'cycle': cycle + 1, 'rmse': current_rmse}))
            if np.isfinite(cycle_start_best) and np.isfinite(best_cost):
                rel_gain_cycle = (cycle_start_best - best_cost) / max(abs(cycle_start_best), 1e-12)
                if rel_gain_cycle < cycle_rel_gain_min:
                    cycle_no_gain += 1
                else:
                    cycle_no_gain = 0
                if cycle_no_gain > cycle_no_gain_patience:
                    logging.info(f'OptimWorker: final refinement stopped on stagnation ({cycle_no_gain} cycle(s) below {cycle_rel_gain_min * 100:.3f}% gain).')
                    break
        return (ep_current, best_cost)

    @staticmethod

    def _finalize_and_emit_optimization_result(worker, ep_current, best_cost) -> None:
        """Finalize best solution selection and emit success payload."""
        ep_final = ep_current.copy()
        final_rmse = np.sqrt(best_cost) if best_cost < 1e+20 else 1000000000.0
        
        # Compare against the callback's best_rmse_final, not best_rmse_seen
        # (because best_rmse_seen was already updated by coord descent itself)
        callback_best_rmse = getattr(worker, 'best_rmse_final', float('inf'))
        
        if final_rmse <= callback_best_rmse:
            worker.best_rmse_seen = final_rmse
            worker.best_ep_final = ep_final.copy()
            worker.best_rmse_final = final_rmse
        elif hasattr(worker, 'best_ep_final') and worker.best_ep_final is not None:
            ep_final = worker.best_ep_final
            final_rmse = worker.best_rmse_final
            logging.info(f'OptimWorker: Keeping callback best (RMSE={final_rmse:.6e}) over coord descent (RMSE={np.sqrt(best_cost):.6e})')
        else:
            worker.best_ep_final = ep_final.copy()
            worker.best_rmse_final = final_rmse
        result_payload = OptimWorkerResult.success(
            ep=ep_final,
            rmse=float(final_rmse),
            trace=worker.request.trace,
        )
        worker.signals.finished.emit(result_payload.to_legacy_dict())

    @staticmethod

    def _build_pglobal_config(worker, *, mode: str, dim: int, conv_tol: float) -> tuple[PGlobalConfig, int]:
        """Build PGlobal configuration and max iteration budget from mode and dimensions."""
        return build_pglobal_config_from_cfg(cfg=worker.cfg, mode=mode, dim=dim, conv_tol=conv_tol)

    @staticmethod

    def _initialize_runtime_state_for_optimization(worker, *, has_back_calc: bool, has_back_stack: bool, d_back: float, n_back_T: np.ndarray, var_idx: list[int], ep0: np.ndarray, wls: np.ndarray, tgt_vals, tgt_weights, n_layers_T: np.ndarray, n_sub: np.ndarray, oblique_mode: bool, oblique_configs, display_oblique_keys, oblique_tgts, n_lay_T_disp: np.ndarray, n_sub_disp: np.ndarray, n_back_T_disp: np.ndarray) -> None:
        """Store run-time state on ``self`` and perform fixed-layer sanity checks once."""
        all_variable = len(var_idx) == len(ep0)
        worker._has_back_calc = has_back_calc
        worker._has_back_stack = has_back_stack
        worker._d_back = d_back
        worker._n_back_T = n_back_T
        worker._var_idx = var_idx
        worker._ep0 = ep0
        worker._wls = wls
        worker._tgt_vals = tgt_vals
        worker._tgt_weights = tgt_weights
        worker._n_layers_T = n_layers_T
        worker._n_sub = n_sub
        worker._oblique_mode = oblique_mode
        if oblique_configs is not None:
            worker._oblique_configs = oblique_configs
        if display_oblique_keys is not None:
            worker._display_oblique_keys = display_oblique_keys
        if oblique_tgts is not None:
            worker._oblique_tgts = oblique_tgts
        worker._n_lay_T_disp = n_lay_T_disp
        worker._n_sub_disp = n_sub_disp
        worker._n_back_T_disp = n_back_T_disp
        worker._all_variable = all_variable
        worker._ep_buffer = np.array(ep0, dtype=np.float64, copy=True)
        if not all_variable:
            min_thick = CFG.MIN_THICKNESS
            fixed_mask = np.ones(len(ep0), dtype=bool)
            fixed_mask[var_idx] = False
            if np.any((ep0[fixed_mask] > 1e-12) & (ep0[fixed_mask] < min_thick)):
                logging.warning('Fixed layer violates MIN_THICKNESS')
        worker.cost_func = worker._objective_wrapper
        worker._last_cost_func = worker._objective_wrapper
        mode_run = str(getattr(worker, "cfg", {}).get("mode", "global"))
        k_thresh = float(getattr(worker, "cfg", {}).get("k_real_threshold", 1e-4 if mode_run == "global" else 1e-14))
        if not oblique_mode:
            worker._normal_fast_ctx = prepare_normal_fast_context(
                wls=wls,
                n_layers_T=n_layers_T,
                n_sub=n_sub,
                has_back_calc=has_back_calc,
                n_back_T=n_back_T,
                d_back=np.asarray(d_back, dtype=np.float64),
                k_real_threshold=k_thresh,
                substrate_thickness_nm=substrate_thickness_of(worker),
            )
        else:
            worker._normal_fast_ctx = None
            if oblique_configs is not None:
                for config in oblique_configs:
                    wls_cfg = config["wls_config"]
                    n_layers_cfg = config["n_layers_T_config"]
                    n_sub_cfg = config["n_sub_config"]
                    sw_cfg = config["sw_cfg"]
                    angle = float(config["angle"])
                    is_s_pol = bool(config["is_s_pol"])
                    precomp_targets: list[dict[str, Any] | None] = []
                    for tgt_data in config["targets"]:
                        loc = tgt_data["local_positions"]
                        if loc.size == 0:
                            precomp_targets.append(None)
                            continue
                        n_back_sel = (
                            n_back_T[config["all_clues"], :][loc, :]
                            if (has_back_calc and has_back_stack)
                            else None
                        )
                        pre = precompute_oblique_optical_terms(
                            wls=wls_cfg[loc],
                            n_layers_T=n_layers_cfg[loc, :],
                            n_sub=n_sub_cfg[loc],
                            angle_deg=angle,
                            is_s_pol=is_s_pol,
                            has_back_calc=has_back_calc,
                            n_back_T=n_back_sel,
                            d_back=np.asarray(d_back, dtype=np.float64) if (has_back_calc and has_back_stack and d_back is not None) else None,
                            substrate_thickness_nm=substrate_thickness_of(worker),
                        )
                        precomp_targets.append(
                            {
                                "pre": pre,
                                "tgt_vals": np.asarray(tgt_data["tgt_vals"], dtype=np.float64),
                                "tgt_w": sw_cfg[loc] * float(tgt_data["weight"]),
                                "is_reflectance": bool(tgt_data["target_type"] == "R"),
                            }
                        )
                    config["precomputed_targets"] = precomp_targets

    @staticmethod

    def _prepare_optimizer_entry(worker, *, ep0: np.ndarray, var_idx: list[int], mode: str, gradient_func_to_use) -> tuple:
        """Prepare entry point objects for PGlobal (x0, objective, callback, oblique helpers)."""
        x0_start = ep0[var_idx].copy()
        objective_wrapper = worker._objective_wrapper
        callback = worker._optimization_callback
        compute_oblique_error = worker._compute_oblique_error
        compute_oblique_error_and_grad_analytic = worker._compute_oblique_error_and_grad_analytic
        if worker.cfg.get('pre_polish') and len(var_idx) > 0 and (mode == 'global'):
            x0_start = worker._run_pre_polish(x0_start, var_idx, gradient_func_to_use, objective_wrapper)
        return (x0_start, objective_wrapper, callback, compute_oblique_error, compute_oblique_error_and_grad_analytic)

    @staticmethod

    def _prepare_pglobal_inputs(worker, *, var_idx: list[int], mode: str) -> tuple:
        """Build PGlobal preamble objects and emit initial progress line."""
        pglobal_progress = build_progress_callback(worker.signals.progress_snapshot.emit, "DESIGN", "PGLOBAL")
        return prepare_pglobal_inputs_from_state(var_idx=var_idx, mode=mode, cfg=worker.cfg, signal_emit=pglobal_progress, gradient_func=worker._gradient_func_pglobal)

