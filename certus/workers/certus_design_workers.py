"""

CERTUS-DESIGN.py - Optical Filter Design & Optimization

=========================================================

"""
from certus.core.certus_core import __version__, create_module_environment

env = create_module_environment(__file__, 'CERTUS_DESIGN')
script_dir = env['script_dir']
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, QThread

from certus.core.certus_core import (
    CFG,
    NUMERICAL_FAULT_EXCEPTIONS,
    ensure_numpy_array,
    get_complex_dtype,
    get_float_dtype,
)
from certus.core.certus_design_cost_context import prepare_design_cost_context
from certus.core.certus_design_worker_utils import (
    optim_backside_flags_from_cfg,
    optim_bounds_thickness_global,
    optim_bounds_thickness_healing,
    optim_bounds_thickness_local,
    optim_calc_oblique_selected,
    optim_display_wavelength_grid,
    optim_oblique_attach_local_positions,
    optim_oblique_config_weights,
    optim_oblique_configs_from_groups,
    optim_oblique_group_targets_on_wavelengths,
    optim_oblique_unique_display_keys,
    optim_opaque_thickness_limits,
    optim_prepare_stack_nk_back,
    optim_var_indices_from_stack,
    run_coord_descent_5cycles,
    run_pglobal_restart_loop,
)
from certus.core.certus_design_workers_dto import (
    ColorWorkerRequest,
    ColorWorkerResult,
    NeedleWorkerRequest,
    NeedleWorkerResult,
    OptimWorkerRequest,
    OptimWorkerResult,
)
from certus.physics.certus_substrate_absorption import substrate_thickness_nm_of
from certus.utils.certus_logging import get_structured_logger
from certus.utils.certus_progress_tracker import StepState, build_progress_callback, build_progress_snapshot
from certus.workers.certus_base_workers import WorkerSignals
from certus.workers.certus_design_workers_needle_strat import NeedleOptimizationStrategy
from certus.workers.certus_design_workers_strat import DesignOptimizationStrategy
from certus_physics import (
    PGlobalConfig,
    PGlobalOptimizer,
    calc_spectrum_front_wrapper,
    calc_spectrum_full_exact_wrapper,
    calc_spectrum_full_oblique_exact,
    calc_spectrum_full_wrapper,
    calc_spectrum_oblique_backside_vectorized,
    calc_spectrum_oblique_vectorized,
    xyz_from_spectrum,
    xyz_to_lab,
)

calc_spectrum_front = calc_spectrum_front_wrapper
calc_spectrum_full = calc_spectrum_full_wrapper
calc_spectrum_full_exact = calc_spectrum_full_exact_wrapper

QWOT_EXCESS_PENALTY = 1e-2  # memetic stage: cost per squared QWOT above memetic_qwot_max (costs are ~1e-6 to 1e-9)


class OptimWorker(QObject):
    """PGLOBAL Optimization Worker"""

    def __init__(self, cfg: dict[str, Any] | OptimWorkerRequest) -> None:
        super().__init__()
        self.design_strat = DesignOptimizationStrategy()
        self.request = cfg if isinstance(cfg, OptimWorkerRequest) else OptimWorkerRequest.from_legacy(cfg)
        self.cfg = dict(self.request.cfg)
        self._substrate_thickness_nm = substrate_thickness_nm_of(self.cfg)
        self.signals = WorkerSignals()
        self.on_progress_snapshot = self.signals.progress_snapshot.emit
        self.on_update_stats = self.signals.update_stats.emit
        self.on_result = self.signals.result.emit
        self._stop_event = Event()
        float_dtype = get_float_dtype()
        self._wls_display = optim_display_wavelength_grid(self.cfg, float_dtype=float_dtype)
        self.best_rmse_seen = float('inf')
        self.best_ep_final: np.ndarray | None = None
        self.best_rmse_final = float('inf')
        self._callback_counter = 0
        self._last_result_emit_time = 0.0
        self._last_live_emit_time = 0.0
        self._progress_snapshot_sent = False
        self._normal_fast_ctx: dict[str, Any] | None = None

    def isInterruptionRequested(self) -> bool:
        return QThread.currentThread().isInterruptionRequested()

    def request_stop(self) -> None:
        self._stop_event.set()

    def _compute_oblique_error(self, ep_test) -> Any:
        return self.design_strat._compute_oblique_error(self, ep_test)

    def _compute_oblique_error_and_grad_analytic(self, ep_test) -> Any:
        return self.design_strat._compute_oblique_error_and_grad_analytic(self, ep_test)

    def _objective_wrapper(self, x) -> Any:
        return self.design_strat._objective_wrapper(self, x)

    def _gradient_func_pglobal(self, x) -> Any:
        return self.design_strat._gradient_func_pglobal(self, x)

    def _optimization_callback(self, sample) -> Any:
        if not self._progress_snapshot_sent:
            snap = build_progress_snapshot(
                message="Design optimization",
                sub_message="PGLOBAL restart",
                progress_ratio=0.0,
                display_ratio=0.0,
                eta_seconds=None,
                confidence=0.25,
                state=StepState.RUNNING,
                module="DESIGN",
                phase="PGLOBAL",
                metadata={"y": float(getattr(sample, 'y', float('inf')))},
            )
            try:
                self.signals.progress_snapshot.emit(snap)
                self._progress_snapshot_sent = True
            except Exception:
                logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)
        return self.design_strat._optimization_callback(self, sample)

    def _run_pre_polish(self, x0_start, var_idx, gradient_func_to_use, objective_wrapper) -> Any:
        return self.design_strat._run_pre_polish(self, x0_start, var_idx, gradient_func_to_use, objective_wrapper)

    def _run_pglobal_setup(self, mode, max_iter_run, dim, objective_wrapper, bounds, pg_conf, x0_start, gradient_func_to_use) -> tuple:
        return self.design_strat._run_pglobal_setup(self, mode, max_iter_run, dim, objective_wrapper, bounds, pg_conf, x0_start, gradient_func_to_use)

    def _run_pglobal_restart_loop(self, *, mode, optimizer, objective_wrapper, bounds, pg_conf, gradient_func_to_use, max_iter_run, callback, opt_start_time) -> Any:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._run_pglobal_restart_loop(self, **kwargs)

    def _evaluate_thicknesses(self, ep_test, *, oblique_mode, compute_oblique_error, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back) -> Any:
        kwargs = locals().copy()
        kwargs.pop('self')
        kwargs.pop('ep_test')
        return self.design_strat._evaluate_thicknesses(self, ep_test, **kwargs)

    def _get_gradient_analytic(self, ep_test, *, oblique_mode, compute_oblique_error_and_grad_analytic, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back, var_idx) -> Any:
        kwargs = locals().copy()
        kwargs.pop('self')
        kwargs.pop('ep_test')
        return self.design_strat._get_gradient_analytic(self, ep_test, **kwargs)

    def _run_coord_descent_5cycles(self, *, ep_current, best_cost, var_idx, oblique_mode, compute_oblique_error, compute_oblique_error_and_grad_analytic, n_layers_T, n_sub, wls, tgt_vals, tgt_weights, has_back_calc, n_back_T, d_back) -> tuple:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._run_coord_descent_5cycles(self, **kwargs)

    def _finalize_and_emit_optimization_result(self, ep_current, best_cost) -> None:
        return self.design_strat._finalize_and_emit_optimization_result(self, ep_current, best_cost)

    def _build_pglobal_config(self, *, mode: str, dim: int, conv_tol: float) -> tuple[PGlobalConfig, int]:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._build_pglobal_config(self, **kwargs)

    def _initialize_runtime_state_for_optimization(self, *, has_back_calc: bool, has_back_stack: bool, d_back: float, n_back_T: np.ndarray, var_idx: list[int], ep0: np.ndarray, wls: np.ndarray, tgt_vals, tgt_weights, n_layers_T: np.ndarray, n_sub: np.ndarray, oblique_mode: bool, oblique_configs, display_oblique_keys, oblique_tgts, n_lay_T_disp: np.ndarray, n_sub_disp: np.ndarray, n_back_T_disp: np.ndarray) -> None:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._initialize_runtime_state_for_optimization(self, **kwargs)

    def _prepare_optimizer_entry(self, *, ep0: np.ndarray, var_idx: list[int], mode: str, gradient_func_to_use) -> tuple:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._prepare_optimizer_entry(self, **kwargs)

    def _abort_if_no_variable_layers(self, var_idx: list[int]) -> bool:
        """Emit an error and return True when no variable layer is available."""
        if len(var_idx) == 0:
            self.signals.error.emit('No variable layers')
            return True
        return False

    def _emit_best_if_stopped(self) -> bool:
        """Emit best-so-far solution and return True when stop event is raised."""
        if self._stop_event.is_set() and hasattr(self, 'best_ep_final') and (self.best_ep_final is not None):
            self.signals.finished.emit({'ok': True, 'ep': self.best_ep_final, 'rmse': self.best_rmse_final})
            return True
        return False

    def _prepare_pglobal_inputs(self, *, var_idx: list[int], mode: str) -> tuple:
        kwargs = locals().copy()
        kwargs.pop('self')
        return self.design_strat._prepare_pglobal_inputs(self, **kwargs)

    def _optional_step(self, name: str) -> Any:
        """The file's value of an optional DESIGN step, or its default (the behaviour before the step existed)."""
        from certus.core.certus_design_workers_dto import DESIGN_OPTIONAL_STEPS

        return self.cfg.get(name, DESIGN_OPTIONAL_STEPS[name])

    def _run_memetic_global(self, *, bounds, x0_start, var_idx, stack, mats, l0, children, gradient_func, callback) -> Any:
        """Global stage by the memetic search (``memetic_children`` > 0); returns an object with ``x`` and ``y``.

        Its bounds are those of the global stage, each upper bound raised to ``memetic_layer_qwot_max``
        quarter waves (default 3): the global stage caps a layer at 1.2 QWOT, which excludes the best
        known designs of the 50/50 splitter (layers of 1.6 to 1.9 QWOT). Layers under
        ``memetic_absent_below_nm`` (default 5) are evaluated and returned as absent. Every layer is
        bounded below by ``memetic_floor_nm`` (default 5 nm, the final rule; 0 lets layers vanish):
        on the 50/50 splitter the workflow then ends at RMSE 0.000332 instead of 0.000951.
        ``memetic_qwot_max`` caps the total optical thickness of the variable layers (penalty).
        """
        from certus.core.certus_design_memetic import run_memetic, widen_upper_bounds

        qwot_nm = np.array([float(l0) / (4.0 * float(mats[stack[int(i)].mat].n4)) for i in var_idx])
        wide = widen_upper_bounds(bounds, qwot_nm, float(self._optional_step('memetic_layer_qwot_max')))
        ot_min = self.cfg.get('memetic_min_ot_nm')
        if ot_min:
            # The file states the floor as an optical thickness n4 * d (min_layer_ot_nm): one floor per material.
            floor_nm = np.array([float(ot_min) / float(mats[stack[int(i)].mat].n4) for i in var_idx])
        else:
            floor_nm = np.full(len(var_idx), float(self.cfg.get('memetic_floor_nm', 5.0) or 0.0))
        # Every layer kept at its floor or more: no layer can vanish, and the cost has no jump at the final rule.
        wide[:, 0] = np.maximum(wide[:, 0], floor_nm)
        if self._optional_step('final_refine_lower_bounds'):
            bounds[:, 0] = wide[:, 0]  # the floor also reaches the starts and the final refinement
        population = int(self.cfg.get('memetic_population', 30))
        logging.getLogger('CERTUS').info(f'[OPTIM] Memetic global stage: population={population}, children={children}, dim={len(var_idx)}')
        # A layer under MIN_THICKNESS costs 1e30 in the shared gradient: that cliff stops L-BFGS-B line
        # searches. Below `memetic_absent_below_nm` (default 5 nm, the final rule of the workflow) a layer is
        # evaluated as absent (0 nm), so that the designs found survive that rule unchanged.
        # With an optical-thickness floor the per-layer floors replace that 5 nm threshold.
        absent_below = float(CFG.MIN_THICKNESS) if ot_min else float(self.cfg.get('memetic_absent_below_nm', 5.0))
        min_d = max(float(CFG.MIN_THICKNESS), absent_below)

        # Optional ceiling on the total optical thickness of the variable layers (QWOT at l0, n4 convention, as
        # DESIGN counts QWOT): quadratic penalty on the excess, with its gradient. None: no ceiling.
        qwot_max = self.cfg.get('memetic_qwot_max')
        q_per_nm = 1.0 / qwot_nm

        def cost_and_grad(x):
            c, g = gradient_func(np.where(x < min_d, 0.0, x))
            if qwot_max is not None:
                excess = float(q_per_nm @ x) - float(qwot_max)
                if excess > 0.0:
                    c = c + QWOT_EXCESS_PENALTY * excess * excess
                    g = np.asarray(g, dtype=np.float64) + 2.0 * QWOT_EXCESS_PENALTY * excess * q_per_nm
            return c, g

        # `memetic_workers` threads polish designs at once; each thread keeps NUMBA_NUM_THREADS // threads Numba
        # threads, as in PGLOBAL's pool (2026-10-30, 50/50 cost and gradient call: one caller with 8 Numba threads
        # 193 calls/s, 7 callers with one thread each 313 calls/s; envelope_v2/DESIGN_PLAN.md).
        workers = int(self._optional_step('memetic_workers'))
        if workers == 0:
            workers = PGlobalOptimizer._resolve_worker_count()
        pool = None
        if workers > 1:
            pool = ThreadPoolExecutor(max_workers=workers, initializer=PGlobalOptimizer._init_pool_thread,
                                      initargs=(PGlobalOptimizer._inner_numba_threads(workers),))
            logging.getLogger('CERTUS').info(f'[OPTIM] Memetic global stage: {workers} designs polished at once')
        polisher = None
        choice = self._optional_step('memetic_polisher')
        robust_sigma = float(self._optional_step('memetic_robust_sigma_nm') or 0.0)
        if choice in ('lm', 'lbfgs_then_lm'):
            from certus.core.certus_design_lm import build_memetic_lm_polisher

            probe = np.asarray(x0_start, dtype=np.float64) if x0_start is not None and len(x0_start) == len(var_idx) \
                else wide.mean(axis=1)
            polisher, why = build_memetic_lm_polisher(
                cost_and_grad, fast_ctx=getattr(self, '_normal_fast_ctx', None), ep_full=self._ep_buffer, var_idx=var_idx,
                tgt_vals=self._tgt_vals, tgt_weights=self._tgt_weights, bounds=wide, min_d=min_d, probe=probe,
                qwot_max=qwot_max, q_per_nm=q_per_nm, qwot_penalty=QWOT_EXCESS_PENALTY,
                after_lbfgs=(choice == 'lbfgs_then_lm'), robust_sigma_nm=robust_sigma)
            logging.getLogger('CERTUS').info(f'[OPTIM] Memetic polisher: {choice}' if polisher is not None
                                             else f'[OPTIM] Memetic polisher: L-BFGS-B kept, Levenberg-Marquardt not usable: {why}')
        try:
            result = run_memetic(cost_and_grad, wide, x0=x0_start, population=population, children=children,
                                 seed=self.cfg.get('memetic_seed'), screen_maxiter=int(self.cfg.get('memetic_screen_maxiter', 0)),
                                 stop_event=self._stop_event, on_improve=callback, init_bounds=bounds,
                                 merge_shift_every=int(self._optional_step('memetic_merge_shift_every')),
                                 pool=pool, batch=workers, polisher=polisher)
        finally:
            if pool is not None:
                pool.shutdown(wait=True)
        result.x = np.where(result.x < min_d, 0.0, result.x)
        if robust_sigma > 0.0:
            if polisher is None:
                logging.getLogger('CERTUS').warning('[OPTIM] memetic_robust_sigma_nm ignored: it needs the Levenberg-Marquardt polisher')
            else:
                result.y = float(cost_and_grad(result.x)[0])  # the nominal cost, from which the final refinement starts
        logging.getLogger('CERTUS').info(f'[OPTIM] Memetic global stage done: best cost={result.y:.6e}, cost calls={result.evaluations}')
        return result

    def run(self) -> None:
        """

        Execute the optimization worker thread.

        This method runs the complete optimization workflow including:

        - Spectral evaluation

        - Local and global optimization

        - Target calculationations

        - Result processing

        Args:

            self: OptimWorker instance

        Returns:

            None

        Notes:

            - Logs operation details

            - Includes error handling

            - Emits progress signals during execution

        """
        try:
            logger: Any = logging.getLogger("CERTUS")
            if hasattr(self.request.trace, "run_id") and self.request.trace.run_id:
                logger = get_structured_logger(
                    logger, 
                    run_context=getattr(self.request, "run_context", None),
                    run_id=self.request.trace.run_id,
                    app_id="CERTUS_DESIGN"
                )
            
            initiated_by = getattr(self.request, "initiated_by", "unknown") or "unknown"
            logger.info(f"[OPTIM] Starting optimization worker. Initiated by: {initiated_by}")

            mats = self.cfg['mats']
            stack = self.cfg['stack']
            float_dtype = get_float_dtype()
            complex_dtype = get_complex_dtype()
            ep0 = ensure_numpy_array(self.cfg['ep0'], dtype=float_dtype)
            wls = self.cfg['wls']
            tgts = self.cfg['tgts']
            l0 = self.cfg['l0']
            mode = self.cfg.get('mode', 'global')
            ep_back = ensure_numpy_array(self.cfg.get('ep_back', []), dtype=float_dtype)
            has_back_stack, has_back_calc, stack_back = optim_backside_flags_from_cfg(self.cfg)
            oblique_mode = self.cfg.get('oblique_mode', False)
            context = prepare_design_cost_context(
                mats, stack, wls, None if oblique_mode else tgts, stack_back=stack_back, ep_back=ep_back,
                has_back_stack=has_back_stack, has_back_calc=has_back_calc,
                float_dtype=float_dtype, complex_dtype=complex_dtype,
            )
            wls, n_sub, n_layers_T = context.wls, context.n_sub, context.n_front
            n_back_T, d_back = context.n_back, context.d_back
            oblique_tgts = self.cfg.get('oblique_tgts', [])
            if oblique_mode and has_back_calc and has_back_stack:
                logging.info('[OPTIM] Oblique+backside with back coating: using full oblique exact kernel.')
            elif oblique_mode and has_back_calc:
                logging.info('[OPTIM] Oblique+backside (bare substrate): using oblique backside kernel.')
            if oblique_mode:
                valid_targets = [tgt for tgt in oblique_tgts if tgt.valid()]
                display_oblique_keys = optim_oblique_unique_display_keys(valid_targets)
                config_groups = optim_oblique_group_targets_on_wavelengths(wls, valid_targets)
                oblique_configs = optim_oblique_configs_from_groups(config_groups, wls, n_sub, n_layers_T)
                optim_oblique_attach_local_positions(oblique_configs)
                for config in oblique_configs:
                    config['sw_cfg'] = optim_oblique_config_weights(config)
                tgt_vals = None
                tgt_weights = None
            else:
                self._compute_oblique_error = None  # type: ignore[assignment,method-assign]
                self._compute_oblique_error_and_grad_analytic = None  # type: ignore[assignment,method-assign]
                tgt_vals, tgt_weights = context.normal_targets()
                display_oblique_keys = []
            var_idx_arr = optim_var_indices_from_stack(stack)
            var_idx = [int(i) for i in var_idx_arr]
            if self._abort_if_no_variable_layers(var_idx):
                return
            float_dtype = get_float_dtype()
            if mode == 'local':
                delta_nm = self.cfg.get('local_delta_nm', 2.0)
                bounds = optim_bounds_thickness_local(ep0, var_idx_arr, delta_nm, float_dtype=float_dtype, opaque_limits=optim_opaque_thickness_limits(n_layers_T, wls))
            elif mode == 'healing':
                bounds = optim_bounds_thickness_healing(ep0, var_idx_arr, stack, mats, l0, float_dtype=float_dtype, opaque_limits=optim_opaque_thickness_limits(n_layers_T, wls))
            else:
                bounds = optim_bounds_thickness_global(ep0, var_idx_arr, stack, mats, l0, float_dtype=float_dtype, opaque_limits=optim_opaque_thickness_limits(n_layers_T, wls))
            layer_floor = self.cfg.get('layer_floor_nm')
            if layer_floor is not None and len(layer_floor) == len(stack):
                # Floor applied at the end of the workflow (window's floor_at_end): every layer stays at or above it.
                low = np.asarray(layer_floor, dtype=float_dtype)[np.asarray(var_idx, dtype=int)]
                bounds = np.array(bounds, dtype=float_dtype, copy=True)
                bounds[:, 0] = np.maximum(bounds[:, 0], low)
                bounds[:, 1] = np.maximum(bounds[:, 1], bounds[:, 0])
            complex_dtype = get_complex_dtype()
            _mats_disp, n_sub_disp, n_lay_T_disp, n_back_T_disp, _d_back_disp = optim_prepare_stack_nk_back(mats, stack, self._wls_display, stack_back=stack_back, ep_back=ep_back, has_back_stack=has_back_stack, complex_dtype=complex_dtype, float_dtype=float_dtype)
            self._initialize_runtime_state_for_optimization(has_back_calc=has_back_calc, has_back_stack=has_back_stack, d_back=float(d_back) if np.ndim(d_back) == 0 else d_back, n_back_T=n_back_T, var_idx=var_idx, ep0=ep0, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, n_layers_T=n_layers_T, n_sub=n_sub, oblique_mode=oblique_mode, oblique_configs=oblique_configs if oblique_mode else None, display_oblique_keys=display_oblique_keys, oblique_tgts=oblique_tgts, n_lay_T_disp=n_lay_T_disp, n_sub_disp=n_sub_disp, n_back_T_disp=n_back_T_disp)  # type: ignore[arg-type]
            dim, gradient_func_to_use, pg_conf, max_iter_run = self._prepare_pglobal_inputs(var_idx=var_idx, mode=mode)
            x0_start, objective_wrapper, callback, compute_oblique_error, compute_oblique_error_and_grad_analytic = self._prepare_optimizer_entry(ep0=ep0, var_idx=var_idx, mode=mode, gradient_func_to_use=gradient_func_to_use)
            optimizer, opt_start_time = self._run_pglobal_setup(mode, max_iter_run, dim, objective_wrapper, bounds, pg_conf, x0_start, gradient_func_to_use)
            pglobal_progress = build_progress_callback(self.signals.progress_snapshot.emit, "DESIGN", "PGLOBAL")
            memetic_children = int(self.cfg.get('memetic_children', 0) or 0)
            if mode == 'global' and memetic_children > 0 and not oblique_mode:
                best_sample_overall = self._run_memetic_global(bounds=bounds, x0_start=x0_start, var_idx=var_idx, stack=stack, mats=mats, l0=l0, children=memetic_children, gradient_func=gradient_func_to_use, callback=callback)
            else:
                best_sample_overall = run_pglobal_restart_loop(mode=mode, optimizer=optimizer, objective_wrapper=objective_wrapper, bounds=bounds, pg_conf=pg_conf, gradient_func_to_use=gradient_func_to_use, max_iter_run=max_iter_run, callback=callback, opt_start_time=opt_start_time, stop_event=self._stop_event, progress_emit=pglobal_progress, cfg=self.cfg, callback_counter_getter=lambda: self._callback_counter, set_optimizer=lambda opt: setattr(self, '_optimizer', opt))
            if self._emit_best_if_stopped():
                return
            if best_sample_overall:
                ep_current = ep0.copy()
                ep_current[var_idx] = best_sample_overall.x
                best_cost = best_sample_overall.y
                from certus.core.certus_design_worker_utils import (
                    maybe_refine_grid_auto,
                    maybe_upgrade_grid_tikhonravov,
                )
                from certus.physics.design_fast_kernels import prepare_normal_fast_context
                had_weak_k = bool(self._normal_fast_ctx is not None and self._normal_fast_ctx.get("has_weak_k"))
                wls_prev_len = len(wls)
                if self._optional_step('auto_wavelength_grid') and not oblique_mode:
                    old_wls = wls
                    wls, n_sub, n_layers_T, n_back_T, tgt_vals, tgt_weights = maybe_refine_grid_auto(
                        ep_current=ep_current, mats=mats, stack=stack, tgts=tgts, wls=wls,
                        float_dtype=float_dtype, complex_dtype=complex_dtype,
                        has_back_calc=has_back_calc, has_back_stack=has_back_stack, stack_back=stack_back,
                        d_back=d_back, n_sub=n_sub, n_layers_T=n_layers_T, n_back_T=n_back_T,
                        tgt_vals=tgt_vals, tgt_weights=tgt_weights, rel_tol=float(self._optional_step('auto_grid_rel_tol')),
                        substrate_thickness_nm=self._substrate_thickness_nm,
                    )
                    grid_changed = wls is not old_wls
                else:
                    wls, n_sub, n_layers_T, n_back_T, tgt_vals, tgt_weights = maybe_upgrade_grid_tikhonravov(ep_current=ep_current, mats=mats, stack=stack, tgts=tgts, oblique_mode=oblique_mode, oblique_tgts=oblique_tgts, wls=wls, float_dtype=float_dtype, complex_dtype=complex_dtype, has_back_stack=has_back_stack, stack_back=stack_back, ep_back=ep_back, n_sub=n_sub, n_layers_T=n_layers_T, n_back_T=n_back_T, tgt_vals=tgt_vals, tgt_weights=tgt_weights)
                    grid_changed = len(wls) != wls_prev_len
                if oblique_mode and grid_changed:
                    # ALG-03: the oblique cost reads self._oblique_configs, still built on the initial grid. Rebuild them
                    # on the densified grid, as the run's setup does, and score the start point there.
                    valid_targets = [tgt for tgt in oblique_tgts if tgt.valid()]
                    dense_configs = optim_oblique_configs_from_groups(
                        optim_oblique_group_targets_on_wavelengths(wls, valid_targets), wls, n_sub, n_layers_T
                    )
                    optim_oblique_attach_local_positions(dense_configs)
                    for config in dense_configs:
                        config['sw_cfg'] = optim_oblique_config_weights(config)
                    self._oblique_configs = dense_configs
                    best_cost = float(
                        self._evaluate_thicknesses(
                            ep_current, oblique_mode=oblique_mode, compute_oblique_error=compute_oblique_error,
                            n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights,
                            has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back,
                        )
                    )
                if not oblique_mode:
                    self._wls = wls
                    self._n_sub = n_sub
                    self._n_layers_T = n_layers_T
                    self._n_back_T = n_back_T
                    self._tgt_vals = tgt_vals
                    self._tgt_weights = tgt_weights
                    self._normal_fast_ctx = prepare_normal_fast_context(
                        wls=wls,
                        n_layers_T=n_layers_T,
                        n_sub=n_sub,
                        has_back_calc=has_back_calc,
                        n_back_T=n_back_T,
                        d_back=d_back,
                        k_real_threshold=1e-14,
                        substrate_thickness_nm=self._substrate_thickness_nm,
                    )
                    if had_weak_k or grid_changed:
                        best_cost = float(
                            self._evaluate_thicknesses(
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
                        )
                        if self._optional_step("auto_wavelength_grid") and grid_changed:
                            # The callback's earlier score belongs to the previous grid.
                            self.best_ep_final = ep_current.copy()
                            self.best_rmse_seen = self.best_rmse_final = float(np.sqrt(max(best_cost, 0.0)))
                        elif had_weak_k and hasattr(self, "best_rmse_final"):
                            self.best_rmse_final = float("inf")
                try:
                    self.signals.progress_snapshot.emit(build_progress_snapshot(message='Final refinement (5x coordinate descent)...', display_ratio=0.95, progress_ratio=0.95, eta_seconds=None, confidence=0.25, state=StepState.RUNNING, module='DESIGN', phase='FINAL_REFINEMENT'))
                except RuntimeError:
                    logging.debug('OptimWorker: signals already deleted, aborting final refinement.')
                    return
                refine_progress = build_progress_callback(self.signals.progress_snapshot.emit, "DESIGN", "FINAL_REFINEMENT")
                lower_bounds = (
                    bounds[:, 0]
                    if self._optional_step('final_refine_lower_bounds') and np.any(bounds[:, 0] > CFG.MIN_THICKNESS)
                    else None
                )
                ep_current, best_cost, self.best_rmse_seen = run_coord_descent_5cycles(ep_current=ep_current, best_cost=best_cost, var_idx=var_idx, oblique_mode=oblique_mode, compute_oblique_error=compute_oblique_error, compute_oblique_error_and_grad_analytic=compute_oblique_error_and_grad_analytic, n_layers_T=n_layers_T, n_sub=n_sub, wls=wls, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back_calc=has_back_calc, n_back_T=n_back_T, d_back=d_back, cfg=self.cfg, evaluate_thicknesses=self._evaluate_thicknesses, get_gradient_analytic=self._get_gradient_analytic, progress_emit=refine_progress, best_rmse_seen=self.best_rmse_seen, should_stop=self._stop_event.is_set, lower_bounds=lower_bounds, normal_fast_ctx=getattr(self, "_normal_fast_ctx", None))
                self._finalize_and_emit_optimization_result(ep_current, best_cost)
            else:
                self.signals.finished.emit(OptimWorkerResult.failure(
                    trace=self.request.trace,
                ).to_legacy_dict())
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            logging.error(f'Optimization worker error: {e}')
            try:
                self.signals.error.emit(traceback.format_exc())
            except RuntimeError:
                logging.debug('OptimWorker: signals already deleted, skipping error emit.')

class ColorWorker(QObject):
    """Worker for Monte Carlo color analysis"""

    def __init__(self, cfg: dict[str, Any] | ColorWorkerRequest) -> None:
        super().__init__()
        self.request = cfg if isinstance(cfg, ColorWorkerRequest) else ColorWorkerRequest.from_legacy(cfg)
        self.cfg = dict(self.request.cfg)
        self._substrate_thickness_nm = substrate_thickness_nm_of(self.cfg)
        self.signals = WorkerSignals()

    def isInterruptionRequested(self) -> bool:
        return QThread.currentThread().isInterruptionRequested()

    def run(self) -> None:
        try:
            float_dtype = get_float_dtype()
            complex_dtype = get_complex_dtype()
            stack = self.request.params.stack
            ep0 = np.array(self.request.params.ep, dtype=float_dtype)
            mats = self.request.params.mats
            n_samples = self.request.params.n if self.request.params.n is not None else 100
            sigma = self.request.params.sigma if self.request.params.sigma is not None else 0.0
            rng_seed = self.request.params.run_seed
            rng = np.random.default_rng(rng_seed)
            wls = np.linspace(380, 780, 81).astype(float_dtype)
            mats_nk = {k: m.get_nk(wls) for k, m in mats.items()}
            n_layers = np.array([mats_nk[layer.mat] for layer in stack], dtype=complex_dtype)
            n_layers_T = np.ascontiguousarray(n_layers.T)
            _sub_key_c = 'substrate' if 'substrate' in mats_nk else 'Substrate'
            n_sub = np.ascontiguousarray(mats_nk[_sub_key_c])
            _, Rs_nom = calc_spectrum_front(wls, n_layers_T, ep0, n_sub)
            xyz_nom = xyz_from_spectrum(wls, Rs_nom)
            lab_nom = xyz_to_lab(xyz_nom)
            labs = np.empty((n_samples, 3), dtype=np.float64)
            for i in range(n_samples):
                ep_perturbed = ep0 + rng.normal(0, sigma, len(ep0))
                ep_perturbed = np.maximum(ep_perturbed, 0.0)
                _, Rs = calc_spectrum_front(wls, n_layers_T, ep_perturbed, n_sub)
                labs[i] = xyz_to_lab(xyz_from_spectrum(wls, Rs))
                
                if i % max(1, n_samples // 20) == 0:
                    pct = int(100 * i / n_samples)
                    self.signals.progress_snapshot.emit(build_progress_snapshot(message=f"Monte Carlo: {i}/{n_samples}", display_ratio=pct / 100.0, progress_ratio=pct / 100.0, eta_seconds=None, confidence=0.25, state=StepState.RUNNING, module='DESIGN', phase='MONTE_CARLO', metadata={'sample': i, 'total_samples': n_samples}))
            result_payload = ColorWorkerResult.success(
                lab_nom=[float(v) for v in lab_nom],
                labs=labs,
                trace=self.request.trace,
            )
            self.signals.finished.emit(result_payload.to_legacy_dict())
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            logging.error(f'Color optimization worker error: {e}')
            self.signals.error.emit(traceback.format_exc())

class SpectralMCWorker(QObject):
    """Worker for the spectral Monte Carlo of the RMSE (absolute, relative and optical-thickness errors).

    Front face at normal incidence, with the cost kernel of DESIGN (``design_cost_function``); the result dict holds
    the fields of ``SpectralMonteCarlo``.
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        super().__init__()
        self.cfg = dict(cfg)
        self.signals = WorkerSignals()

    def isInterruptionRequested(self) -> bool:
        return QThread.currentThread().isInterruptionRequested()

    def run(self) -> None:
        from certus.core.certus_design_tolerance import design_cost_function, spectral_monte_carlo

        try:
            cfg = self.cfg
            mats, stack = cfg["mats"], cfg["stack"]
            wls = np.asarray(cfg["wls"], dtype=np.float64)
            ep = np.asarray(cfg["ep"], dtype=np.float64)
            l0 = float(cfg.get("l0", 550.0))
            n_real = np.array([float(np.real(mats[layer.mat].get_nk(np.array([l0]))[0])) for layer in stack])
            draws = int(cfg.get("draws", 1000))

            def progress(done: int, total: int) -> None:
                if done % max(1, total // 20) == 0:
                    self.signals.progress_snapshot.emit(build_progress_snapshot(
                        message=f"Spectral Monte Carlo: {done}/{total}", display_ratio=done / total,
                        progress_ratio=done / total, eta_seconds=None, confidence=0.25, state=StepState.RUNNING,
                        module='DESIGN', phase='MONTE_CARLO', metadata={'sample': done, 'total_samples': total}))

            mc = spectral_monte_carlo(
                design_cost_function(mats, stack, wls, cfg["tgts"]), ep, n_real=n_real,
                sigma_abs_nm=float(cfg.get("sigma_abs_nm", 0.0)), sigma_rel=float(cfg.get("sigma_rel", 0.0)),
                sigma_ot_nm=float(cfg.get("sigma_ot_nm", 0.0)), draws=draws, seed=int(cfg.get("seed", 0)),
                rmse_threshold=cfg.get("rmse_threshold"), progress=progress, stop=self.isInterruptionRequested)
            self.signals.finished.emit({"ok": True, "nominal": mc.nominal, "mean": mc.mean, "rms": mc.rms,
                                        "p95": mc.p95, "cvar95": mc.cvar95, "yield_fraction": mc.yield_fraction,
                                        "draws": mc.draws, "samples": mc.samples, "l0": l0})
        except (*NUMERICAL_FAULT_EXCEPTIONS, KeyError) as e:
            logging.error(f'Spectral Monte Carlo worker error: {e}')
            self.signals.error.emit(traceback.format_exc())


class BarrierWorker(QObject):
    """Worker for the RMSE barrier between two designs along their aligned path (``certus_design_landscape``).

    ``cfg``: mats, wls, tgts, the superset ``materials``, ``ep_a`` and ``ep_b`` (physical nm), ``images`` and
    ``iterations``. Front face at normal incidence, DESIGN's cost. The result dict holds the fields of ``Barrier``.
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        super().__init__()
        self.cfg = dict(cfg)
        self.signals = WorkerSignals()

    def isInterruptionRequested(self) -> bool:
        return QThread.currentThread().isInterruptionRequested()

    def run(self) -> None:
        from certus.core.certus_design_landscape import design_residual_jacobian, mf_barrier

        try:
            cfg = self.cfg
            rj = design_residual_jacobian(cfg["mats"], cfg["materials"], np.asarray(cfg["wls"], dtype=np.float64),
                                          cfg["tgts"])
            iterations = int(cfg.get("iterations", 3000))

            def progress(done: int, total: int) -> None:
                if done % max(1, total // 50) == 0:
                    self.signals.progress_snapshot.emit(build_progress_snapshot(
                        message=f"Barrier: string iteration {done}/{total}", display_ratio=done / total,
                        progress_ratio=done / total, eta_seconds=None, confidence=0.25, state=StepState.RUNNING,
                        module='DESIGN', phase='BARRIER', metadata={'iteration': done, 'total_iterations': total}))

            b = mf_barrier(rj, np.asarray(cfg["ep_a"], dtype=np.float64), np.asarray(cfg["ep_b"], dtype=np.float64),
                           images=int(cfg.get("images", 33)), iterations=iterations, progress=progress,
                           stop=self.isInterruptionRequested)
            self.signals.finished.emit({"ok": True, "rmse_a": b.rmse_a, "rmse_b": b.rmse_b,
                                        "rmse_straight": b.rmse_straight, "rmse_string": b.rmse_string,
                                        "barrier": b.barrier, "total_variation": b.total_variation,
                                        "local_minima": b.local_minima, "iterations": b.iterations})
        except (*NUMERICAL_FAULT_EXCEPTIONS, KeyError, StopIteration) as e:
            logging.error(f'Barrier worker error: {e}')
            self.signals.error.emit(traceback.format_exc())


class NeedleWorker(QObject):
    """Worker for layer insertion (Needle algorithm)"""

    def __init__(self, cfg: dict[str, Any] | NeedleWorkerRequest) -> None:
        super().__init__()
        self.needle_strat = NeedleOptimizationStrategy()
        self.request = cfg if isinstance(cfg, NeedleWorkerRequest) else NeedleWorkerRequest.from_legacy(cfg)
        self.cfg = dict(self.request.cfg)
        self._substrate_thickness_nm = substrate_thickness_nm_of(self.cfg)
        self.signals = WorkerSignals()

    def isInterruptionRequested(self) -> bool:
        return QThread.currentThread().isInterruptionRequested()

    def _compute_oblique_error(self, ep_test) -> Any:
        return self.needle_strat._compute_oblique_error(self, ep_test)

    def _compute_oblique_error_and_grad_analytic(self, ep_test) -> Any:
        return self.needle_strat._compute_oblique_error_and_grad_analytic(self, ep_test)

    def _objective_wrapper(self, x) -> Any:
        return self.needle_strat._objective_wrapper(self, x)

    def _gradient_func_pglobal(self, x) -> Any:
        return self.needle_strat._gradient_func_pglobal(self, x)

    def _optimization_callback(self, sample) -> Any:
        return self.needle_strat._optimization_callback(self, sample)

    def run(self) -> Any:
        try:
            float_dtype = get_float_dtype()
            complex_dtype = get_complex_dtype()
            stack = self.request.params.stack
            mats = self.request.params.mats
            ep_base = np.array(self.request.params.ep if self.request.params.ep is not None else [], dtype=float_dtype)
            wls = self.request.params.wls if self.request.params.wls is not None else np.array([])
            tgts = self.request.params.tgts if self.request.params.tgts is not None else []
            current_layers = len(stack)
            if current_layers >= CFG.MAX_LAYERS:
                self.signals.finished.emit(NeedleWorkerResult.action_only(
                    'max_layers_reached',
                    trace=self.request.trace,
                ).to_legacy_dict())
                return
            oblique_mode = self.request.params.oblique_mode
            oblique_tgts = self.request.params.oblique_tgts
            # Backface extraction
            has_back = self.request.params.has_back
            n_back_T = self.request.params.n_back_T
            d_back = self.request.params.d_back
            if n_back_T is None:
                n_back_T = np.zeros((len(wls), 0), dtype=complex_dtype)
            if d_back is None:
                d_back = np.zeros(0, dtype=float_dtype)
            has_back_stack = n_back_T.shape[1] > 0 and len(d_back) > 0
            if not stack:
                self.signals.finished.emit(NeedleWorkerResult.action_only(
                    'empty_init',
                    trace=self.request.trace,
                ).to_legacy_dict())
                return
            context = prepare_design_cost_context(
                mats, stack, wls, None if oblique_mode else tgts, has_back_calc=has_back, substrate_key="substrate",
                float_dtype=float_dtype, complex_dtype=complex_dtype,
            )
            wls, mats_nk = context.wls, context.mats_nk
            n_sub, n_layers_T_orig = context.n_sub, context.n_front
            if oblique_mode:
                valid_targets = [tgt for tgt in oblique_tgts if tgt.valid()]
                config_groups = optim_oblique_group_targets_on_wavelengths(wls, valid_targets)
                oblique_configs_needle = optim_oblique_configs_from_groups(config_groups, wls, n_sub, n_layers_T_orig)
                optim_oblique_attach_local_positions(oblique_configs_needle)

                def compute_oblique_error_needle(ep_test, n_layers_T_test) -> Any:
                    """Calculate oblique mode error - grouped by (angle, pol)"""
                    total_err = 0.0
                    total_wt = 0.0
                    for config in oblique_configs_needle:
                        n_layers_T_config = n_layers_T_test[config['all_clues'], :]
                        n_back_cfg = n_back_T[config['all_clues'], :] if (has_back_stack and n_back_T is not None and 'all_clues' in config) else n_back_T
                        R_config, T_config = optim_calc_oblique_selected(config['wls_config'], n_layers_T_config, ep_test, config['n_sub_config'], config['angle'], config['pol'], has_back_calc=has_back, has_back_stack=has_back_stack, d_back=d_back, n_back_T=n_back_cfg, calc_spectrum_full_oblique_exact=calc_spectrum_full_oblique_exact, calc_spectrum_oblique_backside_vectorized=calc_spectrum_oblique_backside_vectorized, calc_spectrum_oblique_vectorized=calc_spectrum_oblique_vectorized, substrate_thickness_nm=self._substrate_thickness_nm)
                        _sw_cfg = optim_oblique_config_weights(config)
                        for tgt_data in config['targets']:
                            local_positions = tgt_data['local_positions']
                            if tgt_data['target_type'] == 'R':
                                vals = R_config[local_positions]
                            else:
                                vals = T_config[local_positions]
                            diff = vals - tgt_data['tgt_vals']
                            _sw = _sw_cfg[local_positions]
                            err = np.sum(_sw * diff * diff) * tgt_data['weight']
                            total_err += err
                            total_wt += tgt_data['weight'] * np.sum(_sw)
                    if total_wt < 1e-12:
                        return 1e+30
                    return total_err / total_wt
            else:
                tgt_vals, tgt_weights = context.normal_targets()
            STEP_NM = 1.0
            PROBE_THICKNESS = 0.01
            best_res = None
            N = len(stack)
            needle_mat_names, scan_mask = self._build_needle_scan_mask(stack, mats_nk)
            use_cached = not oblique_mode  # the back side has its cached kernel (needle_scan_cached_backside)
            if use_cached:
                best_res = self._run_needle_cached_scan(N=N, scan_mask=scan_mask, needle_mat_names=needle_mat_names, mats_nk=mats_nk, complex_dtype=complex_dtype, wls=wls, n_layers_T_orig=n_layers_T_orig, n_sub=n_sub, ep_base=ep_base, tgt_vals=tgt_vals, tgt_weights=tgt_weights, STEP_NM=STEP_NM, PROBE_THICKNESS=PROBE_THICKNESS, has_back=has_back, n_back_T=n_back_T, d_back=d_back, float_dtype=float_dtype)
            else:
                best_res = self._run_needle_fallback_scan(stack=stack, ep_base=ep_base, n_layers_T_orig=n_layers_T_orig, needle_mat_names=needle_mat_names, mats_nk=mats_nk, float_dtype=float_dtype, wls=wls, oblique_mode=oblique_mode, compute_oblique_error_needle=compute_oblique_error_needle if oblique_mode else None, n_sub=n_sub, tgt_vals=tgt_vals if not oblique_mode else None, tgt_weights=tgt_weights if not oblique_mode else None, has_back=has_back, n_back_T=n_back_T, d_back=d_back, STEP_NM=STEP_NM, PROBE_THICKNESS=PROBE_THICKNESS)
            if best_res is not None:
                best_res["run_id"] = self.request.trace.run_id  # legacy compat if needed
            result_payload = NeedleWorkerResult.from_legacy(best_res)
            self.signals.finished.emit(result_payload.to_legacy_dict())
        except NUMERICAL_FAULT_EXCEPTIONS as e:
            logging.error(f'Needle optimization worker error: {e}')
            self.signals.error.emit(traceback.format_exc())

    def _run_needle_cached_scan(self, *, N: int, scan_mask: np.ndarray, needle_mat_names: list[str], mats_nk: dict, complex_dtype, wls: np.ndarray, n_layers_T_orig: np.ndarray, n_sub: np.ndarray, ep_base: np.ndarray, tgt_vals: np.ndarray, tgt_weights: np.ndarray, STEP_NM: float, PROBE_THICKNESS: float, has_back: bool, n_back_T: np.ndarray, d_back: np.ndarray, float_dtype) -> dict[str, Any] | None:
        return self.needle_strat._run_needle_cached_scan(self, N=N, scan_mask=scan_mask, needle_mat_names=needle_mat_names, mats_nk=mats_nk, complex_dtype=complex_dtype, wls=wls, n_layers_T_orig=n_layers_T_orig, n_sub=n_sub, ep_base=ep_base, tgt_vals=tgt_vals, tgt_weights=tgt_weights, STEP_NM=STEP_NM, PROBE_THICKNESS=PROBE_THICKNESS, has_back=has_back, n_back_T=n_back_T, d_back=d_back, float_dtype=float_dtype)

    def _build_needle_scan_mask(self, stack: list, mats_nk: dict) -> tuple[list[str], np.ndarray]:
        return self.needle_strat._build_needle_scan_mask(self, stack, mats_nk)

    def _run_needle_fallback_scan(self, *, stack: list, ep_base: np.ndarray, n_layers_T_orig: np.ndarray, needle_mat_names: list[str], mats_nk: dict, float_dtype, wls: np.ndarray, oblique_mode: bool, compute_oblique_error_needle, n_sub: np.ndarray, tgt_vals, tgt_weights, has_back: bool, n_back_T: np.ndarray, d_back: np.ndarray, STEP_NM: float, PROBE_THICKNESS: float) -> dict[str, Any] | None:
        return self.needle_strat._run_needle_fallback_scan(self, stack=stack, ep_base=ep_base, n_layers_T_orig=n_layers_T_orig, needle_mat_names=needle_mat_names, mats_nk=mats_nk, float_dtype=float_dtype, wls=wls, oblique_mode=oblique_mode, compute_oblique_error_needle=compute_oblique_error_needle, n_sub=n_sub, tgt_vals=tgt_vals, tgt_weights=tgt_weights, has_back=has_back, n_back_T=n_back_T, d_back=d_back, STEP_NM=STEP_NM, PROBE_THICKNESS=PROBE_THICKNESS)
