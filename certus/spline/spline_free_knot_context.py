"""Free-knot stage of the index spline: phase budgets, warm state, context, snapping of the mesh, packed result."""

from __future__ import annotations

__lazy_modules__ = ["scipy", "scipy.optimize"]  # loaded at their first use, not when a window opens (PEP 810)

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.optimize import minimize

from certus.spline.certus_index_spline_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
    SplineOptConfig,
    _log_spline_pipeline_json,
    _reflectance_absolute_backside_from_nk,
    enforce_k_floor_on_nodes,
    min_relative_lambda_spacing_ratio,
    nan_nk_outside_rmse_lambda_window,
    sol3_phase1_maxfun_effective,
)
from certus.spline.spline_objective import (
    nk_from_x_pwlnk,
    physical_nodes_to_x_slice_n,
    sigma_knots_decode,
    spline_objective_mse_on_masked_grid,
    spline_spectral_mse_from_xy_nk,
    x_slice_n_to_physical_nodes,
)
from certus.utils.certus_index_utils import (
    DataType,
    _ratio_theoretical_from_nk,
    _reflectance_ratio_theoretical_from_nk,
    _transmittance_absolute_from_nk,
)


def _build_theoretical_outputs(cfg: SplineOptConfig, lam: np.ndarray, n_l: np.ndarray, k_l: np.ndarray, d_nm: float, n_sub_full: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    t_th = _ratio_theoretical_from_nk(lam, n_l, k_l, d_nm, n_sub_full) if cfg.t_is_ratio else _transmittance_absolute_from_nk(lam, n_l, k_l, d_nm, n_sub_full)
    r_th = None
    if cfg.r_exp is not None:
        r_th = _reflectance_ratio_theoretical_from_nk(lam, n_l, k_l, d_nm, n_sub_full) if cfg.t_is_ratio else _reflectance_absolute_backside_from_nk(lam, n_l, k_l, d_nm, n_sub_full)
    return t_th, r_th


def _build_spline_view_payload(cfg: SplineOptConfig, sigma_knots: np.ndarray, xv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, float, np.ndarray, np.ndarray, np.ndarray | None]:
    lam = np.asarray(cfg.lam_nm, dtype=np.float64).ravel()
    n_sub_full = np.asarray(cfg.n_sub, dtype=np.float64).ravel()
    sk = np.asarray(sigma_knots, dtype=np.float64).ravel()
    xv = np.asarray(xv, dtype=np.float64).ravel()
    sig_full = 1.0 / np.maximum(lam, 1e-9)
    n_l, k_l = nk_from_x_pwlnk(xv, lam, sk, cfg.k_clip_lo, cfg.k_clip_hi, sig_pre=sig_full, n_mono_band_nm=cfg.n_mono_band_nm, profile_interp=cfg.nk_profile_interp)
    d_nm = float(xv[0])
    t_th, r_th = _build_theoretical_outputs(cfg, lam, n_l, k_l, d_nm, n_sub_full)
    return lam, sk, xv, n_l, k_l, d_nm, n_sub_full, t_th, r_th


def _build_live_dict(
    cfg: SplineOptConfig,
    sigma_knots: np.ndarray,
    xv: np.ndarray,
    mse: float,
    progress_meta: int,
) -> dict:
    """Same spectral grid as file / cfg.lam_nm (not only masked lam_f) for GUI display."""

    lam, sk, xv, n_l, k_l, d_nm, _n_sub_full, t_th, r_th = _build_spline_view_payload(cfg, sigma_knots, xv)
    t_is_ratio_val = bool(cfg.t_is_ratio)

    k_nodes = int(sk.size)
    n_nodes_phys = x_slice_n_to_physical_nodes(xv[1 : 1 + k_nodes], sk, cfg.n_mono_band_nm)
    L_nodes = np.asarray(xv[1 + k_nodes : 1 + 2 * k_nodes], dtype=np.float64).copy()

    mse_ui = float(mse)
    if float(getattr(cfg, "n_lambda_rising_penalty_weight", 0.0) or 0.0) > 0.0:
        ms_sp = spline_spectral_mse_from_xy_nk(cfg, lam, n_l, k_l, d_nm)
        if ms_sp is not None and np.isfinite(ms_sp):
            mse_ui = float(ms_sp)

    n_l, k_l = nan_nk_outside_rmse_lambda_window(lam, n_l, k_l, cfg.rmse_fit_lambda_nm)

    return {
        "lam_nm": lam,
        "n_lam": n_l,
        "k_lam": k_l,
        "sigma_knots": sk,
        "t_theo": t_th,
        "r_theo": r_th,
        "mse": mse_ui,
        "rmse": float(np.sqrt(max(mse_ui, 0.0))),
        "d_nm": d_nm,
        "live_progress_meta": int(progress_meta),
        "t_is_ratio": t_is_ratio_val,
        "x": xv.copy(),
        "n_nodes_physical": np.asarray(n_nodes_phys, dtype=np.float64).copy(),
        "L_nodes": L_nodes,
        "n_mono_band_nm": cfg.n_mono_band_nm,
        "x_encoding": "xi_n_mono" if cfg.n_mono_band_nm is not None else "n_physical",
    }


def _free_knot_phase_budgets(cfg: SplineOptConfig, optimize_n: bool) -> tuple[int, int, int, list[int], float]:
    """Phase budgets of the free-knot stage: a quarter of the former 10 000 / 20 000 / 40 000 (owner, 2026-11-20)."""
    mxf1 = int(sol3_phase1_maxfun_effective(cfg)) // 4
    mxf2 = int(max(16000, 8 * mxf1)) // 4
    mxf3 = int(max(40000, 16 * mxf1)) // 4
    phase_list = [mxf1, mxf2] + ([mxf3] if optimize_n else [])
    weight_total = float(max(1, sum(max(1, int(v)) for v in phase_list)))
    return mxf1, mxf2, mxf3, phase_list, weight_total


def _free_knot_phase_options(mxf1: int, mxf2: int, mxf3: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build SciPy option dicts for the three free-knot phases."""
    opt_p1 = {"maxiter": 1200, "maxfun": int(mxf1), "ftol": 5e-13, "gtol": 1e-12}
    opt_p2 = {"maxiter": 3000, "maxfun": int(mxf2), "ftol": 1e-14, "gtol": 1e-14}
    opt_p3 = {"maxiter": 6000, "maxfun": int(mxf3), "ftol": 1e-16, "gtol": 1e-16}
    return opt_p1, opt_p2, opt_p3


def _free_knot_emit_phase_start(log: Any, seq_label: str, stage_name: str, optimize_n: bool, K: int, z0: np.ndarray, rmse_warm: float, d0: float, mxf1: int, mxf2: int, mxf3: int, progress_cb: Callable) -> None:
    """Emit the phase-start logs for SOL3/SOL3b."""
    if optimize_n:
        _log_spline_pipeline_json(log, "sol3_minimize_enter", seq=seq_label, K_sigma=int(K), n_vars=int(z0.size), rmse_warm_sol2=rmse_warm, d_warm=float(d0), phase1_maxfun=int(mxf1), phase2_maxfun=int(mxf2), phase3_maxfun=int(mxf3))
        log.debug("PIPELINE [%s] %s L-BFGS-B - phase 1/2 | %d variables | RMSE warm (SOL2)~%.6f | phase1 maxfun=%d", seq_label, stage_name, int(z0.size), float(rmse_warm), int(mxf1))
        progress_cb(0, f"{stage_name}: L-BFGS-B {int(z0.size)} vars (descent)...")
    else:
        _log_spline_pipeline_json(log, "sol3b_minimize_enter", seq=seq_label, K_sigma_L=int(K), n_vars=int(z0.size), rmse_warm_before=float(rmse_warm), phase1_maxfun=int(mxf1), phase2_maxfun=int(mxf2))
        log.debug("PIPELINE [%s] %s - phase 1/2 | %d vars | RMSE entry=%.6f | phase1 maxfun=%d", seq_label, stage_name, int(z0.size), float(rmse_warm), int(mxf1))
        progress_cb(0, f"{stage_name}: ln k spline + free sigma_L (descent)...")


def _pack_spline_stage_result(
    cfg: SplineOptConfig,
    sigma_knots: np.ndarray,
    x_best: np.ndarray,
    final_mse: float,
    nfev_pglobal: int,
    nit_polish: int,
    *,
    stage_repli_local: bool = False,
    pglobal_trust_rho: float | None = None,
) -> dict[str, Any]:
    """Build the result dict for one spline stage (PGlobal + polish)."""

    lam, sk, x_best, n_l, k_l, d_nm, n_sub_full, t_th, r_th = _build_spline_view_payload(cfg, sigma_knots, x_best)
    n_sub_full = np.asarray(n_sub_full, dtype=np.float64)
    n_l = np.asarray(n_l, dtype=np.float64)
    k_l = np.asarray(k_l, dtype=np.float64)

    k_nodes = int(sk.size)

    L_nodes = np.asarray(x_best[1 + k_nodes : 1 + 2 * k_nodes], dtype=np.float64).copy()

    # Clamp + flat only (same K as x): insertion disabled here

    _, L_nodes_f, k_floor_mod = enforce_k_floor_on_nodes(sk, L_nodes, k_floor=float(cfg.k_clip_lo), allow_insert=False)

    if k_floor_mod:
        x_best[1 + k_nodes : 1 + 2 * k_nodes] = L_nodes_f

        logging.getLogger("CERTUS").info("k_floor enforce: L nodes adjusted (clamp/flat) in _pack_spline_stage_result")

    n_nodes_phys = x_slice_n_to_physical_nodes(x_best[1 : 1 + k_nodes], sk, cfg.n_mono_band_nm)

    mse_report = float(final_mse)

    w_pen = float(getattr(cfg, "n_lambda_rising_penalty_weight", 0.0) or 0.0)

    if k_floor_mod or w_pen > 0.0:
        ms_sp = spline_spectral_mse_from_xy_nk(cfg, lam, n_l, k_l, d_nm)

        if ms_sp is not None and np.isfinite(ms_sp):
            mse_report = float(ms_sp)

    return {
        "x": x_best,
        "sigma_knots": sigma_knots,
        "n_seg": int(np.asarray(sigma_knots, dtype=np.float64).size - 1),
        "lam_nm": lam,
        "n_lam": n_l,
        "k_lam": k_l,
        "d_nm": d_nm,
        "mse": float(mse_report),
        "rmse": float(np.sqrt(max(mse_report, 0.0))),
        "t_theo": t_th,
        "r_theo": r_th,
        "nfev_pglobal": int(nfev_pglobal),
        "nit_polish": int(nit_polish),
        "stage_repli_local": bool(stage_repli_local),
        "pglobal_trust_rho": None if pglobal_trust_rho is None else float(pglobal_trust_rho),
        "n_mono_band_nm": cfg.n_mono_band_nm,
        "n_mono_continuous_penalty": float(cfg.n_mono_continuous_penalty),
        "x_encoding": "xi_n_mono" if cfg.n_mono_band_nm is not None else "n_physical",
        "n_nodes_physical": n_nodes_phys,
        "L_nodes": L_nodes,
        "nk_profile_interp": str(cfg.nk_profile_interp),
    }


def _free_knot_warm_state(
    base_result: dict,
    cfg: Any,
    optimize_n: bool,
    seq_label: str,
    stage_name: str,
    ev: str,
    progress_cb: Callable,
    log: Any,
) -> dict | None:
    """Extract and validate warm-start knot/nk state from *base_result*.

    Returns a mapping with keys ``sk0``, ``skn0``, ``skL0``, ``d0``, ``nn0``, ``LL0``,
    ``K``, ``x_sol2_for_check`` on success.  Returns ``None`` when the warm state is
    invalid; *progress_cb* has already been notified in that case.
    """
    sk0 = np.asarray(base_result.get("sigma_knots", []), dtype=np.float64).ravel()
    skn0 = np.asarray(base_result.get("sigma_knots_n", sk0), dtype=np.float64).ravel()
    skL0 = np.asarray(base_result.get("sigma_knots_L", sk0), dtype=np.float64).ravel()
    d0 = float(base_result.get("d_nm", 0.5 * (cfg.d_lo + cfg.d_hi)))
    nn0 = np.asarray(base_result.get("n_nodes_physical", []), dtype=np.float64).ravel()
    LL0 = np.asarray(base_result.get("L_nodes", []), dtype=np.float64).ravel()

    # Vector ``x`` from stage SOL2: source of truth (d, physical xi_n->n, L) after "best-seen" polish.
    x_sol2_for_check: np.ndarray | None = None
    _xp = base_result.get("x")
    if _xp is not None:
        _xv = np.asarray(_xp, dtype=np.float64).ravel()
        _k_mesh = int(sk0.size)
        if _k_mesh >= 2 and int(_xv.size) == 1 + 2 * _k_mesh:
            d0 = float(_xv[0])
            nn0 = x_slice_n_to_physical_nodes(_xv[1 : 1 + _k_mesh], sk0, cfg.n_mono_band_nm)
            LL0 = np.asarray(_xv[1 + _k_mesh : 1 + 2 * _k_mesh], dtype=np.float64).ravel()
            x_sol2_for_check = _xv.copy()
            log.info(
                "PIPELINE [%s] %s | warm d, n_phys, L from SOL2 packed ``x`` (best-ever incumbent; len=%d, K=%d).",
                seq_label,
                stage_name,
                int(_xv.size),
                _k_mesh,
            )
        elif (not optimize_n) and _k_mesh >= 2 and int(_xv.size) == 4 * _k_mesh - 1:
            log.info(
                "PIPELINE [%s] %s | split SOL3 format ``x`` (len=%d, K=%d); warm via sigma_knots_* / n_nodes / L_nodes.",
                seq_label,
                stage_name,
                int(_xv.size),
                _k_mesh,
            )
        elif int(_xv.size) > 0:
            log.warning(
                "PIPELINE [%s] %s | SOL2 ``x`` len=%d incompatible with K=%d; using n_nodes_physical / L_nodes.",
                seq_label,
                stage_name,
                int(_xv.size),
                _k_mesh,
            )
    else:
        log.warning(
            "PIPELINE [%s] %s | no ``x`` in base_result; warm from d_nm / n_nodes_physical / L_nodes (legacy).",
            seq_label,
            stage_name,
        )

    if optimize_n:
        if sk0.size < 2 or nn0.size != sk0.size or LL0.size != sk0.size:
            log.warning("_run_free_knot_stage (%s): invalid warm state.", stage_name)
            _log_spline_pipeline_json(
                log,
                f"{ev}_abort",
                seq=seq_label,
                reason="invalid_warm_state",
                sk0=int(sk0.size),
                n0=int(nn0.size),
                L0=int(LL0.size),
            )
            progress_cb(100, f"{stage_name}: abort (invalid warm state).")
            return None
        K = int(sk0.size)
    else:
        if skn0.size < 2 or skL0.size < 2 or nn0.size != skn0.size or LL0.size != skL0.size:
            log.warning("_run_free_knot_stage (%s): invalid warm state.", stage_name)
            _log_spline_pipeline_json(
                log,
                f"{ev}_abort",
                seq=seq_label,
                reason="invalid_warm_state",
            )
            progress_cb(100, f"{stage_name}: abort (invalid warm state).")
            return None
        K = int(skL0.size)

    return {
        "sk0": sk0,
        "skn0": skn0,
        "skL0": skL0,
        "d0": d0,
        "nn0": nn0,
        "LL0": LL0,
        "K": K,
        "x_sol2_for_check": x_sol2_for_check,
    }


def _lbfgsb_phase_with_progress(
    z_start: np.ndarray,
    options: dict[str, Any],
    phase_idx: int,
    phase_lo: float,
    phase_hi: float,
    phase_name: str,
    phase_count: int,
    bnds: Any,
    stage_name: str,
    progress_cb: Callable,
    obj_tracked_fn: Callable,
) -> Any:
    """Run one L-BFGS-B phase and emit periodic progress via *progress_cb*.

    Extracted from the inner function previously defined inside
    ``_run_free_knot_stage`` to allow independent testing and reuse.
    """
    maxfun_phase = int(max(1, options.get("maxfun", 1) or 1))
    state: dict[str, Any] = {
        "nfev": 0,
        "nit": 0,
        "t0": time.monotonic(),
        "last_emit": 0.0,
        "last_fun": float("nan"),
    }

    def _emit(force: bool = False) -> None:
        now = time.monotonic()
        frac = min(1.0, float(state["nfev"]) / float(maxfun_phase))
        pct = phase_lo + (phase_hi - phase_lo) * frac
        if force or now - float(state["last_emit"]) >= 5.0:
            state["last_emit"] = now
            progress_cb(
                pct,
                f"{stage_name}: {phase_name} {phase_idx + 1}/{phase_count}"
                f" | evals={int(state['nfev'])}/{maxfun_phase}"
                f" | nit={int(state['nit'])}"
                f" | RMSE={float(np.sqrt(max(float(state['last_fun']), 0.0))):.6f}"
                f" | elapsed={now - float(state['t0']):.0f}s",
            )
            logging.info(
                f"[LIVE VIEW] Emitted 5s live refresh signal | Spline RMSE={float(np.sqrt(max(float(state['last_fun']), 0.0))):.6f}"
            )

    def _obj_phase(z: np.ndarray) -> float:
        state["nfev"] += 1
        val = float(obj_tracked_fn(z))
        state["last_fun"] = val
        _emit(force=False)
        return val

    def _cb_phase(_xk: np.ndarray) -> None:
        state["nit"] += 1
        _emit(force=False)

    progress_cb(
        phase_lo,
        f"{stage_name}: {phase_name} {phase_idx + 1}/{phase_count} started | eval budget={maxfun_phase}",
    )
    res = minimize(_obj_phase, z_start, method="L-BFGS-B", bounds=bnds, options=options, callback=_cb_phase)
    state["nfev"] = max(int(state["nfev"]), int(getattr(res, "nfev", 0) or 0))
    state["nit"] = max(int(state["nit"]), int(getattr(res, "nit", 0) or 0))
    _emit(force=True)
    return res


@dataclass
class FreeKnotStageContext:
    cfg: Any
    stop_event: Any
    progress_cb: Callable
    live_cb: Any
    optimize_n: bool
    seq_label: str
    stage_name: str
    
    lam_f: np.ndarray
    sig_f: np.ndarray
    n_sub_f_mg: np.ndarray
    w_f: np.ndarray
    inv_npix: float
    t_exp_f: np.ndarray | None
    r_exp_f: np.ndarray | None
    
    s_lo: float
    s_hi: float
    sigma_snap_atol: float
    
    sk0: np.ndarray
    skn0: np.ndarray
    skL0: np.ndarray
    d0: float
    nn0: np.ndarray
    LL0: np.ndarray
    K: int
    M: int
    
    lo_k: float
    hi_k: float
    L_lo: float
    L_hi: float
    n_lo: float
    n_hi: float
    
    lam: np.ndarray
    sig: np.ndarray
    nk_prof_sol3: str
    
    bnds: list
    mxf1: int
    mxf2: int
    mxf3: int
    phase_maxfun_list: list
    phase_weight_total: float
    
    decode_work: dict = field(default_factory=dict)
    best_z: list = field(default_factory=list)
    best_spec_mse: list = field(default_factory=list)

    def s2s(self, raw: np.ndarray) -> np.ndarray:
        return sigma_knots_decode(raw, self.s_lo, self.s_hi, work=self.decode_work, reuse_output=True)

    def unpack(self, z: np.ndarray):
        zz = z.ravel()
        if self.optimize_n:
            # s2s decode with work=self.decode_work and reuse_output=True: it returns
            # THE SAME array object on each call. Both meshes were therefore
            # decoded in the same buffer, and the second OVERWROTE the first — verified
            # at runtime, `a is b` is True. sigma_n was actually sigma_L, the
            # n mesh was lost without error.
            sigma_n = self.s2s(zz[1 : 1 + self.M]).copy()
            sigma_L = self.s2s(zz[1 + self.M : 1 + 2 * self.M])

            return (
                float(zz[0]),
                sigma_n,
                sigma_L,
                zz[1 + 2 * self.M : 1 + 2 * self.M + self.K],
                zz[1 + 2 * self.M + self.K : 1 + 2 * self.M + 2 * self.K],
            )
        else:
            d = float(zz[0])
            skL = self.s2s(zz[1 : 1 + self.M])
            LL = zz[1 + self.M : 1 + self.M + self.K]
            return d, skL, LL

    def sol3_split_to_nk_masked(self, z: np.ndarray):
        d, skn, skL, nn, LL = self.unpack(z)
        skn_a = np.asarray(skn, dtype=np.float64).ravel()
        skL_a = np.asarray(skL, dtype=np.float64).ravel()
        nn_a = np.asarray(nn, dtype=np.float64).ravel()
        LL_v = np.asarray(LL, dtype=np.float64).ravel()

        sk_ref, nn_at, LL_at = _snap_nk_mesh_sol3_split(skn_a, skL_a, nn_a, LL_v, self.sk0, self.sigma_snap_atol)
        xi_n = physical_nodes_to_x_slice_n(nn_at, sk_ref, self.cfg.n_mono_band_nm)
        x_pack = np.concatenate((
            np.asarray([float(d)], dtype=np.float64),
            np.asarray(xi_n, dtype=np.float64).ravel(),
            np.asarray(LL_at, dtype=np.float64).ravel(),
        ))
        n_l, k_l = nk_from_x_pwlnk(
            x_pack, self.lam_f, sk_ref, self.lo_k, self.hi_k,
            sig_pre=self.sig_f, n_mono_band_nm=self.cfg.n_mono_band_nm, profile_interp=self.nk_prof_sol3,
        )
        return n_l, k_l, float(d), skn_a, nn_a

    def sol3b_to_nk_masked(self, z: np.ndarray):
        d, skL, LL = self.unpack(z)
        skL_a = np.asarray(skL, dtype=np.float64).ravel()
        LL_a = np.asarray(LL, dtype=np.float64).ravel()
        sk_ref, n_at, LL_at = _snap_nk_mesh_sol3b(skL_a, LL_a, self.skL0, self.skn0, self.nn0, self.sigma_snap_atol)
        xi = physical_nodes_to_x_slice_n(n_at, sk_ref, self.cfg.n_mono_band_nm)
        x_pack = np.concatenate((
            np.asarray([float(d)], dtype=np.float64),
            np.asarray(xi, dtype=np.float64).ravel(),
            LL_at,
        ))
        n_l, k_l = nk_from_x_pwlnk(
            x_pack, self.lam_f, sk_ref, self.lo_k, self.hi_k,
            sig_pre=self.sig_f, n_mono_band_nm=self.cfg.n_mono_band_nm, profile_interp=self.nk_prof_sol3,
        )
        return n_l, k_l, float(d), LL_a

    def obj(self, z: np.ndarray) -> float:
        if self.stop_event.is_set():
            return 1e30
        return self.spectral_mse(z)

    def spectral_mse(self, z: np.ndarray) -> float:
        """The spectral MSE of z, without the stop guard of ``obj``: after a stop, ``obj`` returns 1e30 to end the
        optimiser, and the stage reported RMSE 1e15 with a valid n, k (audit 2026-11-15, L3-m2)."""
        if self.optimize_n:
            n_l, k_l, d, _, _ = self.sol3_split_to_nk_masked(z)
        else:
            n_l, k_l, d, _ = self.sol3b_to_nk_masked(z)
        return float(
            spline_objective_mse_on_masked_grid(
                self.cfg, lam_f=self.lam_f, n_sub_f=self.n_sub_f_mg, w=self.w_f,
                inv_npix=self.inv_npix, t_exp_f=self.t_exp_f, r_exp_f=self.r_exp_f,
                n_l=n_l, k_l=k_l, d=d,
            )
        )

    def reset_obj_tracker(self, z_init: np.ndarray) -> None:
        zi = np.asarray(z_init, dtype=np.float64).ravel().copy()
        self.best_z.clear()
        self.best_spec_mse.clear()
        self.best_z.append(zi)
        self.best_spec_mse.append(float(self.spectral_mse(zi)))

    def obj_tracked(self, z: np.ndarray) -> float:
        v = float(self.obj(z))
        if v < float(self.best_spec_mse[0]) - 1e-18:
            self.best_spec_mse[0] = v
            self.best_z[0] = np.asarray(z, dtype=np.float64).ravel().copy()
        return v

    def phase_progress_bounds(self, phase_idx: int) -> tuple[float, float]:
        done_before = float(sum(max(1, int(v)) for v in self.phase_maxfun_list[:phase_idx]))
        done_after = done_before + float(max(1, int(self.phase_maxfun_list[phase_idx])))
        return 100.0 * done_before / self.phase_weight_total, 100.0 * done_after / self.phase_weight_total

    def phase_display_name(self, phase_idx: int) -> str:
        if self.optimize_n:
            return ("descent", "polish", "deep polish")[phase_idx]
        return ("descent", "polish")[phase_idx]

    def run_lbfgsb_phase_with_progress(self, z_start: np.ndarray, options: dict, phase_idx: int) -> Any:
        ph_lo, ph_hi = self.phase_progress_bounds(phase_idx)
        ph_name = self.phase_display_name(phase_idx)
        ph_count = 3 if self.optimize_n else 2
        return _lbfgsb_phase_with_progress(
            z_start, options, phase_idx, ph_lo, ph_hi, ph_name, ph_count,
            self.bnds, self.stage_name, self.progress_cb, self.obj_tracked,
        )

    def run_phase(self, log: logging.Logger, z_start: np.ndarray, options: dict, phase_idx: int) -> tuple[Any, np.ndarray, float, np.ndarray]:
        """One L-BFGS-B phase: its raw result, the best z seen, the spectral MSE of that z, and the last iterate.

        The last iterate is not always the best one: the best one is kept, and the journal says so.
        """
        self.reset_obj_tracker(z_start)
        res = self.run_lbfgsb_phase_with_progress(z_start, options, phase_idx)
        z_best = np.asarray(self.best_z[0], dtype=np.float64).ravel().copy()
        mse_best = float(self.spectral_mse(z_best))
        x_last = np.asarray(getattr(res, "x", z_best), dtype=np.float64).ravel()
        mse_last = float(self.spectral_mse(x_last))
        if mse_last > mse_best + 1e-12 * max(1.0, abs(mse_best)):
            log.info(
                "PIPELINE [%s] %s phase %d: last L-BFGS-B iterate worse (spectral MSE) than best seen; "
                "keeping the best one (%.6e -> %.6e).",
                self.seq_label,
                self.stage_name,
                phase_idx + 1,
                mse_last,
                mse_best,
            )
        return res, z_best, mse_best, x_last


def _sk_max_abs_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Max absolute element-wise difference between two sigma-knot arrays."""
    aa = np.asarray(a, dtype=np.float64).ravel()
    bb = np.asarray(b, dtype=np.float64).ravel()
    if aa.size != bb.size:
        return float("inf")
    return float(np.max(np.abs(aa - bb)))


def _snap_nk_mesh_sol3_split(
    skn_a: np.ndarray,
    skL_a: np.ndarray,
    nn_a: np.ndarray,
    LL_v: np.ndarray,
    sk0: np.ndarray,
    sigma_snap_atol: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Snap decoded sigma knots to SOL2 reference mesh when drift is within tolerance.

    If both skn_a and skL_a are close enough to sk0 (within *sigma_snap_atol*),
    reuse sk0 as canonical mesh (avoids cumulative encode/decode drift).
    Otherwise interpolate n/L onto the decoded skn mesh.
    """
    skn_a = np.asarray(skn_a, dtype=np.float64).ravel()
    skL_a = np.asarray(skL_a, dtype=np.float64).ravel()
    nn_a = np.asarray(nn_a, dtype=np.float64).ravel()
    LL_v = np.asarray(LL_v, dtype=np.float64).ravel()

    if (
        int(sk0.size) == int(skn_a.size)
        and _sk_max_abs_delta(skn_a, sk0) <= sigma_snap_atol
        and _sk_max_abs_delta(skL_a, sk0) <= sigma_snap_atol
    ):
        sk_ref = np.asarray(sk0, dtype=np.float64).ravel()
        nn_at = np.asarray(nn_a, dtype=np.float64).ravel().copy()
        LL_at = np.asarray(LL_v, dtype=np.float64).ravel().copy()
    else:
        sk_ref = skn_a
        nn_at = np.interp(sk_ref, skn_a, nn_a)
        LL_at = np.interp(sk_ref, skL_a, LL_v)

    return sk_ref, nn_at, LL_at


def _snap_nk_mesh_sol3b(
    skL_a: np.ndarray,
    LL_v: np.ndarray,
    skL0: np.ndarray,
    skn0: np.ndarray,
    nn0: np.ndarray,
    sigma_snap_atol: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Snap decoded sigma-L knots to SOL2 reference (SOL3b variant, fixed n)."""
    skL_a = np.asarray(skL_a, dtype=np.float64).ravel()
    LL_v = np.asarray(LL_v, dtype=np.float64).ravel()

    if int(skL0.size) == int(skL_a.size) and _sk_max_abs_delta(skL_a, skL0) <= sigma_snap_atol:
        sk_ref = np.asarray(skL0, dtype=np.float64).ravel()
        LL_at = np.asarray(LL_v, dtype=np.float64).ravel().copy()
    else:
        sk_ref = skL_a
        LL_at = np.interp(sk_ref, skL_a, LL_v)

    if int(skn0.size) == int(sk_ref.size) and _sk_max_abs_delta(sk_ref, skn0) <= sigma_snap_atol:
        n_at = np.asarray(nn0, dtype=np.float64).ravel().copy()
    else:
        n_at = np.interp(sk_ref, skn0, nn0)

    return sk_ref, n_at, LL_at


def _check_sol2_alignment(ctx: FreeKnotStageContext, log: logging.Logger, z0: np.ndarray, x_sol2: np.ndarray) -> None:
    """Say whether SOL3 starts from the spectral MSE that SOL2 ended with."""
    cfg = ctx.cfg
    try:
        x_sol2 = np.asarray(x_sol2, dtype=np.float64).ravel()
        n_2, k_2 = nk_from_x_pwlnk(
            x_sol2,
            ctx.lam_f,
            ctx.sk0,
            ctx.lo_k,
            ctx.hi_k,
            sig_pre=ctx.sig_f,
            n_mono_band_nm=cfg.n_mono_band_nm,
            profile_interp=str(cfg.nk_profile_interp),
        )
        mse_sol2 = float(
            spline_objective_mse_on_masked_grid(
                cfg,
                lam_f=ctx.lam_f,
                n_sub_f=ctx.n_sub_f_mg,
                w=ctx.w_f,
                inv_npix=ctx.inv_npix,
                t_exp_f=ctx.t_exp_f,
                r_exp_f=ctx.r_exp_f,
                n_l=n_2,
                k_l=k_2,
                d=float(x_sol2[0]),
            )
        )

        # SOL3 decoded by its own decoder: the SOL2 one read the encoded sigmas as n and L, so the warning below fired
        # every time and named a false cause (audit 2026-11-15, L3-m1).
        mse_sol3 = float(ctx.spectral_mse(np.asarray(z0, dtype=np.float64).ravel()))

        if abs(mse_sol2 - mse_sol3) > 1e-6 * max(1.0, abs(mse_sol2)):
            log.warning(
                "PIPELINE [%s] %s | initial deviation SOL2 vs SOL3(z0) (spectral MSE masked grid): "
                "%.6e vs %.6e (|Delta|=%.6e). Check n/L clip or sigma encoding.",
                ctx.seq_label,
                ctx.stage_name,
                mse_sol2,
                mse_sol3,
                abs(mse_sol2 - mse_sol3),
            )
        else:
            log.info(
                "PIPELINE [%s] %s | initial alignment: spectral MSE SOL2 ``x`` == SOL3(z0) (~%.6e).",
                ctx.seq_label,
                ctx.stage_name,
                mse_sol2,
            )
    except NUMERICAL_FAULT_EXCEPTIONS:
        log.debug(
            "PIPELINE [%s] %s | initial MSE SOL2/SOL3 check impossible",
            ctx.seq_label,
            ctx.stage_name,
            exc_info=True,
        )


def _projection_degrades(ctx: FreeKnotStageContext, log: logging.Logger, rmse_warm: float, rmse_ref: float) -> bool:
    """True when the start projected for SOL3b is already worse than the solution that comes in: the stage is skipped."""
    if not np.isfinite(rmse_ref) or not rmse_warm > rmse_ref + max(1e-7, 1e-4 * max(abs(rmse_ref), 1e-12)):
        return False
    _log_spline_pipeline_json(
        log,
        "sol3b_projection_skip",
        seq=ctx.seq_label,
        rmse_before=float(rmse_ref),
        rmse_warm_projected=float(rmse_warm),
        delta_rmse=float(rmse_warm - rmse_ref),
    )
    log.info(
        "PIPELINE [%s] %s skipped: projected warm-start RMSE %.6f > incoming %.6f "
        "(Delta=%+.6f). Keeping previous solution.",
        ctx.seq_label,
        ctx.stage_name,
        float(rmse_warm),
        float(rmse_ref),
        float(rmse_warm - rmse_ref),
    )
    ctx.progress_cb(100, f"{ctx.stage_name}: skipped (warm projection degrades RMSE).")
    return True


def _lbfgsb_outcome(res: Any, *, status: bool = True) -> dict[str, Any]:
    """What the journal keeps of an L-BFGS-B result."""
    outcome = {
        "success": bool(getattr(res, "success", False)),
        "message": str(getattr(res, "message", ""))[:160],
        "nit": int(getattr(res, "nit", 0) or 0),
        "nfev": int(getattr(res, "nfev", 0) or 0),
    }
    if status:
        outcome["status"] = int(getattr(res, "status", -1))
    return outcome


def _report_phase_1(ctx: FreeKnotStageContext, log: logging.Logger, r1: Any, rmse_1: float, options: dict, n_vars: int) -> None:
    """Journal and progress at the end of the first phase."""
    if not ctx.optimize_n:
        _log_spline_pipeline_json(log, "sol3b_minimize_phase1_done", seq=ctx.seq_label, **_lbfgsb_outcome(r1, status=False), rmse=float(rmse_1))
        log.info(
            "PIPELINE [%s] %s phase 1 | success=%s nit=%d | RMSE~%.6f",
            ctx.seq_label,
            ctx.stage_name,
            getattr(r1, "success", False),
            int(getattr(r1, "nit", 0) or 0),
            rmse_1,
        )
        ctx.progress_cb(ctx.phase_progress_bounds(1)[0], f"{ctx.stage_name}: ln k spline + free sigma_L (polish)...")
        return

    _log_spline_pipeline_json(log, "sol3_minimize_phase1_done", seq=ctx.seq_label, **_lbfgsb_outcome(r1), rmse=float(rmse_1))
    log.info(
        "PIPELINE [%s] %s phase 1 done | success=%s nit=%d | RMSE~%.6f | %s",
        ctx.seq_label,
        ctx.stage_name,
        getattr(r1, "success", False),
        int(getattr(r1, "nit", 0) or 0),
        rmse_1,
        str(getattr(r1, "message", ""))[:80],
    )
    message = str(getattr(r1, "message", "")).upper()
    if "EXCEEDS" in message and "LIMIT" in message:
        log.info(
            "PIPELINE [%s] %s phase 1 hint: L-BFGS-B budget hit (maxfun=%d). "
            "Increase sol3_phase1_maxfun (INDEX-SPLINE advanced panel) or SplineOptConfig.sol3_phase1_maxfun.",
            ctx.seq_label,
            ctx.stage_name,
            int(options.get("maxfun", 0) or 0),
        )
    ctx.progress_cb(ctx.phase_progress_bounds(1)[0], f"{ctx.stage_name}: polish {n_vars} vars...")


def _run_phase_3(
    ctx: FreeKnotStageContext,
    log: logging.Logger,
    zf: np.ndarray,
    mse_f: float,
    options: dict,
    x2_last: np.ndarray,
    rmse_warm: float,
) -> tuple[np.ndarray, float]:
    """The ultra-fine phase of SOL3; returns its z only when it beats the one of phase 2."""
    ctx.progress_cb(ctx.phase_progress_bounds(2)[0], f"{ctx.stage_name}: ultra-fine polish {int(zf.size)} vars...")
    r3, z3, mse_3, _ = ctx.run_phase(log, zf, options, 2)
    if mse_3 < mse_f - 1e-18:
        zf, mse_f = z3, float(mse_3)
    rmse_3 = float(np.sqrt(max(mse_3, 0.0)))
    _log_spline_pipeline_json(
        log,
        "sol3_minimize_phase3_done",
        seq=ctx.seq_label,
        **_lbfgsb_outcome(r3),
        rmse=float(rmse_3),
        delta_rmse_vs_phase2=float(rmse_3 - float(np.sqrt(max(float(ctx.spectral_mse(x2_last)), 0.0)))),
        delta_rmse_vs_warm=float(rmse_3 - rmse_warm),
    )
    log.info(
        "PIPELINE [%s] %s phase 3 (ultra-fine) | success=%s nit=%d | RMSE~%.6f",
        ctx.seq_label,
        ctx.stage_name,
        getattr(r3, "success", False),
        int(getattr(r3, "nit", 0) or 0),
        rmse_3,
    )
    return zf, mse_f


def _packed_nk(ctx: FreeKnotStageContext, d: float, sk: np.ndarray, n_nodes: np.ndarray, L_nodes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """n and k on the whole wavelength grid of the file, from the snapped nodes."""
    xi = physical_nodes_to_x_slice_n(n_nodes, sk, ctx.cfg.n_mono_band_nm)
    x = np.concatenate((np.asarray([float(d)], dtype=np.float64), xi.ravel(), L_nodes.ravel()))
    return nk_from_x_pwlnk(
        x,
        ctx.lam,
        sk,
        ctx.lo_k,
        ctx.hi_k,
        sig_pre=ctx.sig,
        n_mono_band_nm=ctx.cfg.n_mono_band_nm,
        profile_interp=ctx.nk_prof_sol3,
    )


def _stage_curves(ctx: FreeKnotStageContext, n_l: np.ndarray, k_l: np.ndarray, d: float) -> tuple[np.ndarray, np.ndarray | None]:
    """T, and R when the fit reads it, of the final n and k."""
    cfg, lam = ctx.cfg, ctx.lam
    t_th = _ratio_theoretical_from_nk(lam, n_l, k_l, d, cfg.n_sub) if cfg.t_is_ratio else _transmittance_absolute_from_nk(lam, n_l, k_l, d, cfg.n_sub)
    if cfg.data_type not in (DataType.REFLECTION, DataType.BOTH) or cfg.r_exp is None:
        return t_th, None
    reflectance = _reflectance_ratio_theoretical_from_nk if cfg.t_is_ratio else _reflectance_absolute_backside_from_nk
    return t_th, reflectance(lam, n_l, k_l, d, cfg.n_sub)


def _finish_sol3(
    ctx: FreeKnotStageContext,
    log: logging.Logger,
    zf: np.ndarray,
    mse_f: float,
    r2: Any,
    rmse_1: float,
    rmse_warm: float,
    spacing: tuple[float, float, float, np.ndarray, np.ndarray] | None,
) -> dict[str, Any]:
    """Result of SOL3 (n, ln k and both meshes free), with the report of phase 2."""
    d_f, skn_f, skL_f, nn_f, LL_f = ctx.unpack(zf)
    sk_rf, nn_rf, LL_rf = _snap_nk_mesh_sol3_split(
        np.asarray(skn_f, dtype=np.float64).ravel(),
        np.asarray(skL_f, dtype=np.float64).ravel(),
        np.asarray(nn_f, dtype=np.float64).ravel(),
        np.asarray(LL_f, dtype=np.float64).ravel(),
        ctx.sk0,
        ctx.sigma_snap_atol,
    )
    n_lf, k_lf = _packed_nk(ctx, d_f, sk_rf, nn_rf, LL_rf)

    if spacing is not None:
        required, lam_lo, lam_hi, skn_ref, skL_ref = spacing
        log.info(
            "PIPELINE [%s] %s | end: min(Delta lambda)/lambda_mean  sigma_n=%.6f  sigma_L=%.6f  (SOL2 start: %.6f / %.6f ; cfg=%.6f)",
            ctx.seq_label,
            ctx.stage_name,
            float(min_relative_lambda_spacing_ratio(skn_f, lam_lo, lam_hi)),
            float(min_relative_lambda_spacing_ratio(skL_f, lam_lo, lam_hi)),
            float(min_relative_lambda_spacing_ratio(skn_ref, lam_lo, lam_hi)),
            float(min_relative_lambda_spacing_ratio(skL_ref, lam_lo, lam_hi)),
            required,
        )

    rmse_f = float(np.sqrt(max(mse_f, 0.0)))
    _log_spline_pipeline_json(
        log,
        "sol3_minimize_phase2_done",
        seq=ctx.seq_label,
        **_lbfgsb_outcome(r2),
        rmse=float(rmse_f),
        rmse_after_phase1=float(rmse_1),
        delta_rmse_phases=float(rmse_f - rmse_1),
        delta_rmse_vs_warm=float(rmse_f - rmse_warm),
    )
    log.info(
        "PIPELINE [%s] %s phase 2 (polish) | success=%s nit=%d | RMSE %.6f -> %.6f (vs warm Delta=%+.6f)",
        ctx.seq_label,
        ctx.stage_name,
        getattr(r2, "success", False),
        int(getattr(r2, "nit", 0) or 0),
        rmse_1,
        rmse_f,
        float(rmse_f - rmse_warm),
    )
    ctx.progress_cb(100, f"{ctx.stage_name}: done.")
    t_th, r_th = _stage_curves(ctx, n_lf, k_lf, d_f)
    return {
        "x": zf,
        "sigma_knots": 0.5 * (skn_f + skL_f),
        "sigma_knots_n": skn_f,
        "sigma_knots_L": skL_f,
        "n_seg": ctx.K - 1,
        "lam_nm": ctx.lam,
        "n_lam": n_lf,
        "k_lam": k_lf,
        "d_nm": d_f,
        "mse": mse_f,
        "rmse": rmse_f,
        "t_theo": t_th,
        "r_theo": r_th,
        "nfev_pglobal": 0,
        "nit_polish": int(getattr(r2, "nit", 0)),
        "x_encoding": "split_sigma_free_knots",
        "n_nodes_physical": nn_f,
        "L_nodes": LL_f,
    }


def _finish_sol3b(
    ctx: FreeKnotStageContext,
    log: logging.Logger,
    zf: np.ndarray,
    mse_f: float,
    r2: Any,
    rmse_1: float,
    rmse_warm: float,
    spacing: tuple[float, float, float, np.ndarray, np.ndarray] | None,
) -> dict[str, Any]:
    """Result of SOL3b (n fixed, ln k and its mesh free), with the report of phase 2."""
    d_f, skL_f, LL_f = ctx.unpack(zf)

    if spacing is not None:
        required, lam_lo, lam_hi, _skn_ref, skL_ref = spacing
        log.info(
            "PIPELINE [%s] %s | end: min(Delta lambda)/lambda_mean (sigma_L)=%.6f (SOL2 start: %.6f ; cfg=%.6f)",
            ctx.seq_label,
            ctx.stage_name,
            float(min_relative_lambda_spacing_ratio(skL_f, lam_lo, lam_hi)),
            float(min_relative_lambda_spacing_ratio(skL_ref, lam_lo, lam_hi)),
            required,
        )

    rmse_f = float(np.sqrt(max(mse_f, 0.0)))
    _log_spline_pipeline_json(
        log,
        "sol3b_minimize_phase2_done",
        seq=ctx.seq_label,
        **_lbfgsb_outcome(r2, status=False),
        rmse=float(rmse_f),
        rmse_after_phase1=float(rmse_1),
        delta_rmse_vs_warm=float(rmse_f - rmse_warm),
    )
    log.info(
        "PIPELINE [%s] %s phase 2 | RMSE %.6f -> %.6f (vs entry Delta=%+.6f)",
        ctx.seq_label,
        ctx.stage_name,
        rmse_1,
        rmse_f,
        float(rmse_f - rmse_warm),
    )
    sk_rf, n_at, LL_rf = _snap_nk_mesh_sol3b(
        np.asarray(skL_f, dtype=np.float64).ravel(), np.asarray(LL_f, dtype=np.float64).ravel(), ctx.skL0, ctx.skn0, ctx.nn0, ctx.sigma_snap_atol
    )
    n_lf, k_lf = _packed_nk(ctx, d_f, sk_rf, n_at, LL_rf)
    ctx.progress_cb(100, f"{ctx.stage_name}: done.")
    t_th, r_th = _stage_curves(ctx, n_lf, k_lf, d_f)
    return {
        "x": zf,
        "sigma_knots": 0.5 * (ctx.skn0 + skL_f) if ctx.skn0.size == skL_f.size else skL_f.copy(),
        "sigma_knots_n": ctx.skn0.copy(),
        "sigma_knots_L": skL_f.copy(),
        "n_seg": max(1, int(skL_f.size) - 1),
        "lam_nm": ctx.lam,
        "n_lam": n_lf,
        "k_lam": k_lf,
        "d_nm": d_f,
        "mse": mse_f,
        "rmse": rmse_f,
        "t_theo": t_th,
        "r_theo": r_th,
        "nfev_pglobal": 0,
        "nit_polish": int(getattr(r2, "nit", 0)),
        "x_encoding": "lnk_spline_free_knots",
        "n_nodes_physical": ctx.nn0.copy(),
        "L_nodes": LL_f.copy(),
    }
