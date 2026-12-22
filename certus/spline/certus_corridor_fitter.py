__lazy_modules__ = ["scipy", "scipy.optimize"]  # loaded at their first use, not when a window opens (PEP 810)

import logging
from collections.abc import Callable

import numpy as np
from scipy.optimize import minimize

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, Any
from certus.spline.certus_corridor_config import (
    SplineOptConfig,
    clip_to_bounds,
    x_slice_n_to_physical_nodes,
)
from certus.spline.certus_corridor_utils import _chi2_masked_constant_sigma, _robust_sigma_from_mad
from certus.spline.spline_objective import (
    SplinePWLObjective,
    build_spline_objective_masked_grid,
    nk_from_x_pwlnk,
    spectral_mse_rmse_masked_from_nk,
    spline_pwl_analytic_grad_supported,
)

log = logging.getLogger('CERTUS')
_LOG_PREFIX = "INDEX_SPLINE [CORRIDOR FITTER]"

def _fit_local_quadratic_rmse_profile(
    d_s: np.ndarray,
    r_s: np.ndarray,
    i_anchor: int,
    half_window_pts: int,
    delta_rmse: float = 0.0,
) -> dict[str, Any]:

    d_arr = np.asarray(d_s, dtype=np.float64).ravel()

    r_arr = np.asarray(r_s, dtype=np.float64).ravel()

    out: dict[str, Any] = {
        "ok": False,
        "d_center": float("nan"),
        "d_lo": float("nan"),
        "d_hi": float("nan"),
        "slope_at_anchor": float("nan"),
        "curvature": float("nan"),
        "anchor_nm": float("nan"),
        "window_nm": (float("nan"), float("nan")),
        "coeffs": (float("nan"), float("nan"), float("nan")),
        "fit_error": float("nan"),
        "fit_error_tol": float("nan"),
        "n_fit_points": 0,
    }

    if d_arr.size < 5 or r_arr.size != d_arr.size:
        return out

    ia = int(i_anchor)

    if ia < 0 or ia >= int(d_arr.size):
        return out

    half_start = max(1, int(half_window_pts))
    half_max = max(half_start, int(max(1, d_arr.size // 2)))
    d_anchor = float(d_arr[ia])
    min_pts = 5
    # "Substantial but reasonable": wide relative tolerance + absolute safeguard.
    rel_tol = 0.20
    abs_tol = 4.0e-4

    best_candidate: dict[str, Any] | None = None
    best_half = -1
    best_err = float("inf")

    for half in range(half_start, half_max + 1):
        i0 = int(max(0, ia - half))
        i1 = int(min(d_arr.size, ia + half + 1))
        if i1 - i0 < min_pts:
            continue

        d_loc = np.asarray(d_arr[i0:i1], dtype=np.float64)
        r_loc = np.asarray(r_arr[i0:i1], dtype=np.float64)

        if r_loc.size >= 4:
            r_med = float(np.median(r_loc))
            r_mad = float(np.median(np.abs(r_loc - r_med)))
            mask = r_loc <= r_med + max(4.0 * r_mad, 1e-4)
            if np.sum(mask) >= min_pts:
                d_loc = d_loc[mask]
                r_loc = r_loc[mask]
        if d_loc.size < min_pts:
            continue

        x = d_loc - d_anchor
        try:
            c2, c1, c0 = np.polyfit(x, r_loc, 2)
        except NUMERICAL_FAULT_EXCEPTIONS:
            continue
        if (not np.isfinite(c2)) or (not np.isfinite(c1)) or (not np.isfinite(c0)) or c2 <= 0.0:
            continue

        d_center = float(d_anchor - c1 / (2.0 * c2))
        d_lo_win = float(np.min(d_loc))
        d_hi_win = float(np.max(d_loc))
        win_span = float(max(1e-9, d_hi_win - d_lo_win))
        step_ref = float(np.nanmedian(np.abs(np.diff(d_loc)))) if d_loc.size >= 2 else 0.0
        tol_center = float(max(1e-9, step_ref, 0.25 * win_span))
        if (not np.isfinite(d_center)) or d_center < d_lo_win - tol_center or d_center > d_hi_win + tol_center:
            continue

        r_fit = float(c2) * x * x + float(c1) * x + float(c0)
        resid = np.asarray(r_loc - r_fit, dtype=np.float64).ravel()
        sigma_rob = _robust_sigma_from_mad(resid)
        sigma_rms = float(np.sqrt(np.mean(np.square(resid)))) if resid.size else float("nan")
        fit_err = float(np.nanmax(np.asarray([sigma_rob, sigma_rms], dtype=np.float64)))
        r_ref = float(max(np.nanmedian(r_loc), 1e-12))
        err_tol = float(max(abs_tol, rel_tol * r_ref))
        if (not np.isfinite(fit_err)) or fit_err > err_tol:
            continue

        dd_raw = float(np.sqrt(max(float(delta_rmse), 0.0) / c2)) if np.isfinite(float(delta_rmse)) else float("nan")
        min_excursion = float(max(1e-6, 0.002 * abs(d_anchor)))
        max_excursion = float(win_span * 2.5)
        if np.isfinite(dd_raw):
            dd = float(np.clip(dd_raw, min_excursion, max_excursion))
        else:
            dd = min_excursion

        cand = {
            "ok": True,
            "d_center": d_center,
            "d_lo": float(d_center - dd),
            "d_hi": float(d_center + dd),
            "slope_at_anchor": float(c1),
            "curvature": float(c2),
            "anchor_nm": d_anchor,
            "window_nm": (d_lo_win, d_hi_win),
            "coeffs": (float(c2), float(c1), float(c0)),
            "fit_error": float(fit_err),
            "fit_error_tol": float(err_tol),
            "n_fit_points": int(d_loc.size),
        }

        # B6 FIX: Arbitrate between window width and fit quality.
        # Previously we strictly preferred the widest window, which could artificially flatten curvature.
        # Now we only prefer a wider window if its fit error is acceptable and comparable.
        is_better = False
        if best_candidate is None:
            is_better = True
        else:
            if fit_err < best_err * 0.5:
                is_better = True  # significantly better fit
            elif half > best_half and fit_err <= best_err * 1.5 and fit_err <= err_tol:
                is_better = True  # slightly worse fit but wider window, and acceptable
            elif half == best_half and fit_err < best_err:
                is_better = True

        if is_better:
            best_candidate = cand
            best_half = half
            best_err = fit_err

    if best_candidate is None:
        return out
    out.update(best_candidate)
    return out
def _chi2_gradient(
    cfg: SplineOptConfig,
    sigma_knots: np.ndarray,
    sig_t: float,
    sig_r: float,
    sigma_t_f: np.ndarray | None,
    sigma_r_f: np.ndarray | None,
) -> Callable[[np.ndarray], np.ndarray | None]:
    """Derivative of the chi2 of the likelihood ratio mode, with respect to x = [d, n_slice..., L_slice...].

    Chi2 is the sum of w (e / sigma)^2 over the masked grid, channel by channel. Each channel is the mean square error of
    ``SplinePWLObjective`` with its weights divided by sigma^2, so its analytic derivative serves, times the number of points.
    """
    channels: list[tuple[SplinePWLObjective, float]] = []
    for name, sig, sig_f in (("weight_t", sig_t, sigma_t_f), ("weight_r", sig_r, sigma_r_f)):
        only = {"weight_t": 0.0, "weight_r": 0.0, name: 1.0}
        objective = SplinePWLObjective(cfg.replace(spline_pure_spectral_objective=True, **only), sigma_knots)
        weight = float(getattr(cfg, name))
        if weight <= 0.0 or not (objective._use_t or objective._use_r):
            continue
        noise = float(sig) if sig_f is None else np.asarray(sig_f, dtype=np.float64).ravel()
        objective.w_t = objective.w_t / noise**2
        channels.append((objective, weight * objective.n_pix))

    def gradient(x_full: np.ndarray) -> np.ndarray | None:
        total = np.zeros(np.asarray(x_full).size, dtype=np.float64)
        for objective, scale in channels:
            part = objective.analytic_gradient(x_full)
            if part is None:
                return None
            total += scale * part
        return total

    return gradient


class _NodesObjective:
    """What the refit at fixed d minimises over the nodes, with its derivative: the mean square error, or chi2 in
    likelihood ratio mode. Both add the penalty on the curvature of ln k, except with a pure spectral objective.
    """

    def __init__(
        self,
        cfg: SplineOptConfig,
        sk: np.ndarray,
        d_nm: float,
        obj_stage: SplinePWLObjective,
        *,
        use_lr: bool,
        sig_t: float,
        sig_r: float,
        sigma_t_f: np.ndarray | None,
        sigma_r_f: np.ndarray | None,
        masked_grid: tuple | None,
    ) -> None:
        self.cfg, self.sk, self.d_nm, self.obj_stage, self.use_lr = cfg, sk, float(d_nm), obj_stage, use_lr
        self.lam_full = np.asarray(cfg.lam_nm, dtype=np.float64).ravel()
        pure = bool(getattr(cfg, "spline_pure_spectral_objective", False))
        self.reg_w = 0.0 if pure else float(max(getattr(cfg, "lnk_spline_reg_weight", 0.0) or 0.0, 0.0))
        self.sig_t, self.sig_r, self.sigma_t_f, self.sigma_r_f = float(sig_t), float(sig_r), sigma_t_f, sigma_r_f
        # The grid is built once, not at each evaluation.
        self._masked_grid = build_spline_objective_masked_grid(cfg) if use_lr and masked_grid is None else masked_grid
        self._chi2_gradient_x: Callable[[np.ndarray], np.ndarray | None] | None = None
        self.last_nk: tuple[np.ndarray, np.ndarray] | None = None  # n and k of the last chi2, read again after the refit

    def pack(self, x_nodes: np.ndarray) -> np.ndarray:
        """x of the whole fit, [d, n_slice..., L_slice...], from the nodes alone."""
        return np.concatenate((np.asarray([self.d_nm], dtype=np.float64), x_nodes))

    def nk(self, x_nodes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """n and k on the whole wavelength grid of the file."""
        n_lam, k_lam = nk_from_x_pwlnk(
            self.pack(x_nodes),
            self.lam_full,
            self.sk,
            self.cfg.k_clip_lo,
            self.cfg.k_clip_hi,
            sig_pre=None,
            n_mono_band_nm=self.cfg.n_mono_band_nm,
            profile_interp=str(self.cfg.nk_profile_interp or "smooth"),
        )
        return np.asarray(n_lam, dtype=np.float64).ravel(), np.asarray(k_lam, dtype=np.float64).ravel()

    def _curvature(self, x_nodes: np.ndarray) -> np.ndarray:
        """Second difference of the ln k nodes; empty when there is nothing to penalise."""
        L_nodes = np.asarray(x_nodes, dtype=np.float64).ravel()[int(self.sk.size) :]
        return np.diff(L_nodes, n=2) if self.reg_w > 0.0 and L_nodes.size >= 3 else np.empty(0, dtype=np.float64)

    def __call__(self, x_nodes: np.ndarray) -> float:
        value = self._chi2(x_nodes) if self.use_lr else float(self.obj_stage(self.pack(x_nodes)))
        if not np.isfinite(value):
            return 1e30
        d2 = self._curvature(x_nodes)
        return float(value + self.reg_w * float(np.mean(d2 * d2))) if d2.size else float(value)

    def _chi2(self, x_nodes: np.ndarray) -> float:
        if self._masked_grid is None:
            return float("nan")
        self.last_nk = self.nk(x_nodes)
        return _chi2_masked_constant_sigma(
            self.cfg,
            sigma_t=self.sig_t,
            sigma_r=self.sig_r,
            n_lam_full=self.last_nk[0],
            k_lam_full=self.last_nk[1],
            d_nm=self.d_nm,
            sigma_t_f=self.sigma_t_f,
            sigma_r_f=self.sigma_r_f,
            masked_grid=self._masked_grid,
        )

    def _gradient_x(self) -> Callable[[np.ndarray], np.ndarray | None]:
        """The derivative of the objective in use, with respect to x.

        Until 2026-12-22 the likelihood ratio mode received the one of the mean square error, about 1e5 times too small: the
        refit stopped at once, with a chi2 several times too large.
        """
        if not self.use_lr:
            return self.obj_stage.analytic_gradient
        if self._chi2_gradient_x is None:
            self._chi2_gradient_x = _chi2_gradient(self.cfg, self.sk, self.sig_t, self.sig_r, self.sigma_t_f, self.sigma_r_f)
        return self._chi2_gradient_x

    def gradient(self, x_nodes: np.ndarray) -> np.ndarray | None:
        """Derivative of the call with respect to the nodes; None when it has no analytic form."""
        if not spline_pwl_analytic_grad_supported(self.cfg):
            return None
        g_full = self._gradient_x()(self.pack(x_nodes))
        if g_full is None:
            return None
        gn = np.asarray(g_full[1:], dtype=np.float64).ravel().copy()
        d2 = self._curvature(x_nodes)
        if d2.size:
            fac = (self.reg_w * 2.0 / float(d2.size)) * d2
            # Stencil: gn[k+j] += fac[j], gn[k+j+1] -= 2*fac[j], gn[k+j+2] += fac[j]
            first = int(self.sk.size) + np.arange(d2.size)
            np.add.at(gn, first, fac)
            np.add.at(gn, first + 1, -2.0 * fac)
            np.add.at(gn, first + 2, fac)
        return gn

    def value_and_gradient(self, x_nodes: np.ndarray) -> tuple[float, np.ndarray]:
        """Both in one pass; only for the mean square error without penalty on ln k."""
        cost, grad_full = self.obj_stage.cost_and_grad(self.pack(x_nodes))
        return cost, np.asarray(grad_full[1:], dtype=np.float64).ravel().copy()


def _spectral_mse_rmse(cfg: SplineOptConfig, lam_full: np.ndarray, n_lam: np.ndarray, k_lam: np.ndarray, d_nm: float) -> tuple[float, float]:
    """Spectral MSE and RMSE of n and k, NaN when they are not finite."""
    mse, rmse = spectral_mse_rmse_masked_from_nk(cfg, {}, lam_full, n_lam, k_lam, d_nm)
    return float(mse) if np.isfinite(float(mse)) else float("nan"), float(rmse) if np.isfinite(float(rmse)) else float("nan")


def _fit_nodes_at_fixed_d(
    cfg: SplineOptConfig,
    sigma_knots: np.ndarray,
    d_target_nm: float,
    x_nodes_init: np.ndarray,
    bounds_nodes: np.ndarray,
    *,
    maxfun: int = 4000,
    keep_nominal_seed_if_refit_worse: bool = True,
    seed_keep_tol_rel: float = 0.0,
    seed_keep_tol_abs: float = 1e-5,
    pure_spectral: bool = False,
    # P0.1 FIX: LR mode objective coherence parameters
    use_lr: bool = False,
    sig_t: float = 1.0,
    sig_r: float = 1.0,
    sigma_t_f: np.ndarray | None = None,
    sigma_r_f: np.ndarray | None = None,
    masked_grid_cache: tuple | None = None,
    cfg_effective: SplineOptConfig | None = None,
    obj_stage_cache: SplinePWLObjective | None = None,
    bds_cache: list[tuple[float, float]] | None = None,
) -> dict[str, Any] | None:
    """Optimize (n_slice, L_slice) at fixed d and return a minimal snapshot.

    Returns None if the masked objective is empty or dimensions are inconsistent.

    """

    sk = np.asarray(sigma_knots, dtype=np.float64).ravel()

    k = int(sk.size)

    if k < 2:
        return None

    b = np.asarray(bounds_nodes, dtype=np.float64)

    x0 = np.asarray(x_nodes_init, dtype=np.float64).ravel().copy()

    if b.shape != (2 * k, 2) or x0.size != 2 * k:
        return None

    # Optionally receive a pre-built effective config/objective for multi-start reuse.
    if cfg_effective is not None:
        cfg = cfg_effective
    elif pure_spectral:
        # Pure-spectral mode: disable n_lambda_rising penalty and lnk regularization so L-BFGS-B
        # genuinely minimises spectral RMSE at the target d instead of fleeing the nominal solution.
        cfg = cfg.replace(spline_pure_spectral_objective=True)
        log.debug(
            "%s _fit_nodes_at_fixed_d d=%.5g nm: pure_spectral=True -> n_lambda_rising penalty disabled for refit.",
            _LOG_PREFIX,
            float(d_target_nm),
        )

    # Masked objective (same weights / RMSE window); if empty, cannot profile.

    obj_stage = obj_stage_cache if obj_stage_cache is not None else SplinePWLObjective(cfg, sk)

    x0 = clip_to_bounds(x0, b[:, 0], b[:, 1])

    objective = _NodesObjective(
        cfg, sk, d_target_nm, obj_stage, use_lr=use_lr, sig_t=sig_t, sig_r=sig_r, sigma_t_f=sigma_t_f, sigma_r_f=sigma_r_f, masked_grid=masked_grid_cache
    )

    m0 = float(objective(x0))

    if not np.isfinite(m0) or m0 >= 1e29:
        return None

    lam_full = objective.lam_full

    fun: Callable[[np.ndarray], Any] = objective
    jac: Any = objective.gradient
    g0 = objective.gradient(x0)
    if g0 is None or not np.all(np.isfinite(g0)):
        jac = None
    elif not use_lr and objective.reg_w <= 0.0:
        fun, jac = objective.value_and_gradient, True  # one evaluation of n, k, T and R instead of two

    bds = bds_cache if bds_cache is not None else [(float(b[i, 0]), float(b[i, 1])) for i in range(int(b.shape[0]))]

    options: dict[str, Any] = {"maxfun": int(max(300, maxfun)), "ftol": 1e-11, "gtol": 1e-8}
    if use_lr:
        # Chi2 lies in a long flat valley. With the default memory of 10 steps the descent needed about 8 500 evaluations to
        # cross it on TSIO2-1700-1, far beyond its budget; with 50 it needs about 600 for the same chi2 (2026-12-22).
        options["maxcor"] = 50
    res = minimize(fun, x0, method="L-BFGS-B", jac=jac, bounds=bds, options=options)

    x_best = np.asarray(getattr(res, "x", x0), dtype=np.float64).ravel()

    x_best = clip_to_bounds(x_best, b[:, 0], b[:, 1])

    m_best_obj = float(objective(x_best))  # P0.1 FIX: Consistent with minimize objective

    if not np.isfinite(m_best_obj) or m_best_obj >= 1e29:
        return None

    # The chi2 of x_best, just above, has already computed its n and k.
    n_lam, k_lam = objective.last_nk if objective.last_nk is not None else objective.nk(x_best)

    mse_spec, rmse = _spectral_mse_rmse(cfg, lam_full, n_lam, k_lam, float(d_target_nm))
    # Guarantee a finite RMSE per requested d grid point whenever the objective is finite.
    # Some corner cases can yield NaN from the external spectral recomputation even though the
    # internal masked objective returns a valid MSE (pure_spectral mode).
    if not np.isfinite(rmse):
        rmse = float(np.sqrt(max(m_best_obj, 0.0)))
        if not np.isfinite(mse_spec):
            mse_spec = float(m_best_obj)

    rmse_refit_attempt = float(rmse)

    # B1 FIX (2026-05-07): Seed-gate compares *spectral RMSE* (not composite objective).
    # The composite objective (m0, m_best_obj) includes regularization penalty (reg_w)
    # which can bias the decision: a refit with better spectral RMSE but worse
    # regularization penalty would be incorrectly rejected, narrowing the corridor.
    keep_seed = False
    keep_seed_tol = float("nan")  # reported as such when the gate is off: no tolerance was applied
    if bool(keep_nominal_seed_if_refit_worse):
        n_seed, k_seed = objective.nk(x0)
        mse_seed, rmse_seed = _spectral_mse_rmse(cfg, lam_full, n_seed, k_seed, float(d_target_nm))
        keep_seed_tol = max(float(seed_keep_tol_abs), float(seed_keep_tol_rel) * max(rmse_seed, 1e-12))
        keep_seed = bool(np.isfinite(rmse_seed) and rmse > rmse_seed + keep_seed_tol)

        if keep_seed:
            log.info(
                "Corridor fixed-d refit d=%.5g nm: kept nominal seed (spectral RMSE refit=%.5g > seed=%.5g + tol=%.5g).",
                float(d_target_nm),
                rmse_refit_attempt,
                rmse_seed,
                keep_seed_tol,
            )
            x_best, m_best_obj = x0.copy(), m0
            n_lam, k_lam, mse_spec, rmse = n_seed, k_seed, mse_seed, rmse_seed

    # For reporting: physical n_nodes (useful for export) when n_mono is active.

    n_slice = x_best[:k]

    n_nodes_phys = (
        np.asarray(n_slice, dtype=np.float64).copy()
        if cfg.n_mono_band_nm is None
        else x_slice_n_to_physical_nodes(n_slice, sk, cfg.n_mono_band_nm)
    )

    L_nodes = x_best[k:].copy()

    _msg = str(getattr(res, "message", ""))[:160]

    if keep_seed:
        _msg = f"{_msg} | seed_kept_over_refit(spectral_RMSE)"[:160]

    return {
        "success": bool(getattr(res, "success", False)),
        "message": _msg,
        "nit": int(getattr(res, "nit", 0) or 0),
        "nfev": int(getattr(res, "nfev", 0) or 0),
        "d_nm": float(d_target_nm),
        "mse": mse_spec,
        "mse_objective": float(m_best_obj),
        "rmse": rmse,
        "rmse_seed_before_refit": rmse if keep_seed else None,
        "seed_kept_over_refit": bool(keep_seed),
        "seed_keep_tolerance": keep_seed_tol,
        "seed_keep_rule": (
            "spectral_rmse_refit_gt_seed_plus_tol" if bool(keep_nominal_seed_if_refit_worse) else "disabled"
        ),
        "rmse_refit_attempted": float(rmse_refit_attempt) if np.isfinite(rmse_refit_attempt) else None,
        "chi2": None,
        # Exact warm start (same x space as optimizer: n_slice (physical or ξ) + L_nodes)
        "x_nodes_best": x_best,
        "sigma_knots": sk,
        "n_nodes_physical": n_nodes_phys,
        "L_nodes": L_nodes,
        "n_lam": n_lam,
        "k_lam": k_lam,
    }