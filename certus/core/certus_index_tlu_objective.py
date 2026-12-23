"""Objective of the Tauc-Lorentz-Urbach fit."""

import logging
from typing import Any

import numpy as np

from certus.core.certus_core import (
    HC_EV_NM,
    K_MAX_LIMIT,
    N_MAX_LIMIT,
    N_MIN_LIMIT,
    NUMERICAL_FAULT_EXCEPTIONS,
    SMALL_EPSILON,
    T_SUB_MIN_R_NORM,
    T_SUB_MIN_T_NORM,
)
from certus.core.certus_index_core import (
    TLU_EDGE_DARK_T,
    TLU_EDGE_GAP_MARGIN_EV,
    TLU_EDGE_POINTS,
    TLU_PRIOR_TRANSPARENT_N_MIN_SOFT,
    TLU_SOFT_EDGE_MARGIN,
)
from certus.utils.certus_index_utils import DataType, spectral_rmse_weights
from certus_physics import (
    _compute_index_cost_gradient_kernel,
    _compute_ir_global_cost_gradient_kernel,
    _compute_tlu_derivatives_kernel,
    calculate_bare_substrate_R,
    calculate_bare_substrate_R_absorbing,
    calculate_bare_substrate_RT,
    calculate_bare_substrate_T_absorbing,
    calculate_reflection_array,
    calculate_RT_single_layer_absorbing_substrate_array,
    calculate_RT_single_layer_backside_array,
    calculate_single_interface_R,
    compute_mse_vectorized,
    epsilon1_TL_analytic,
    epsilon2_TLU_array,
    epsilon_to_nk,
)


class TLUObjective:
    """Objective function for TLU optimization - Supports frosted glass"""

    def __init__(
        self,
        wavelengths: np.ndarray,
        target_T: np.ndarray | None,
        target_R: np.ndarray | None,
        n_substrate: np.ndarray,
        data_type: DataType,
        thickness_bounds: tuple,
        use_normalized: bool = True,
        weight_T: float = 1.0,
        weight_R: float = 1.0,
        exclude_range: tuple | None = None,
        is_frosted_glass: bool = False,
        lambda_max_fit: float | None = None,
        has_absorbing_substrate: bool = False,
        k_sub_data: np.ndarray | None = None,
        substrate_thickness_nm: float | None = None,
    ) -> None:

        self.wavelengths = wavelengths.astype(np.float64)

        self.n_substrate = n_substrate.astype(np.float64)

        self.data_type = data_type

        self.thickness_bounds = thickness_bounds

        self.use_normalized = use_normalized

        self.weight_T = weight_T

        self.weight_R = weight_R

        self.is_frosted_glass = is_frosted_glass

        self.E_array = (HC_EV_NM / self.wavelengths).astype(np.float64)

        self.target_T = target_T.astype(np.float64) if target_T is not None else None

        self.target_R = target_R.astype(np.float64) if target_R is not None else None

        self.has_absorbing_substrate = has_absorbing_substrate

        self.k_sub_data = k_sub_data.astype(np.float64) if k_sub_data is not None else None

        self.substrate_thickness_nm = float(substrate_thickness_nm) if substrate_thickness_nm is not None else None

        # References for normalization

        # The bare substrate as it is measured: with its own absorption when it has one.
        _absorbing = self.has_absorbing_substrate and not is_frosted_glass

        if _absorbing:
            self.T_substrate = calculate_bare_substrate_T_absorbing(
                self.wavelengths, self.n_substrate, self.k_sub_data, self.substrate_thickness_nm
            )
        else:
            self.T_substrate = calculate_bare_substrate_RT(self.wavelengths, self.n_substrate)

        self._inv_T_sub = np.where(self.T_substrate > SMALL_EPSILON, 1.0 / self.T_substrate, np.nan)

        if is_frosted_glass:
            self.R_substrate = calculate_single_interface_R(self.wavelengths, self.n_substrate)

        elif _absorbing:
            self.R_substrate = calculate_bare_substrate_R_absorbing(
                self.wavelengths, self.n_substrate, self.k_sub_data, self.substrate_thickness_nm
            )

        else:
            # POLISHED substrate (standard mode): the reference measurement includes the back
            # face, so R_total = 2*R_single/(1+R_single) — this is exactly what
            #calculate_bare_substrate_R computes, whose header comment states
            # "DO NOT REVERT TO SINGLE INTERFACE REFLECTION".
            #
            # This branch previously constructed a TUPLE (function, ndarray) where the
            # frosted branch assigned an array, and its payload was precisely the single-interface
            # reflection forbidden here. Two consequences:
            #  - inconsistent type passed to the kernel alongside T_substrate (Numba signature
            #    uncachable, recompilation on every run);
            #  - wrong normalization reference: paired with T_substrate = calculate_bare_substrate_RT (both faces),
            #    it lost 3.91% energy at n_sub = 1.52, whereas the correct pair yields
            #    R + T = 1.00000000.
            self.R_substrate = calculate_bare_substrate_R(self.wavelengths, self.n_substrate)

        # Use unified Log-Lambda weighting for broadband optimization.

        # This compensates for sampling density and gives equal weights per octave.

        self.weights = spectral_rmse_weights(self.wavelengths, weight_space="log")

        if exclude_range:
            ex_min, ex_max = exclude_range

            mask = (self.wavelengths >= ex_min) & (self.wavelengths <= ex_max)

            self.weights[mask] = 0.0

        if lambda_max_fit is not None:
            mask_fit = self.wavelengths > lambda_max_fit

            self.weights[mask_fit] = 0.0

        # Nothing is known of a film through an opaque substrate: T / T_sub is noise there (thresholds of the IR stage).
        if _absorbing and use_normalized:
            _t_sub_min = T_SUB_MIN_T_NORM if data_type == DataType.TRANSMISSION else T_SUB_MIN_R_NORM
            self.weights[~(self.T_substrate > _t_sub_min)] = 0.0

        # Normalize weights so mean of ACTIVE points is 1

        active_mask = self.weights > 1e-12

        if np.any(active_mask):
            self.weights /= np.mean(self.weights[active_mask])

        self.n_evals = 0

        self.best_value = np.inf

        self.best_params: np.ndarray | None = None

        self._cache: dict[str, Any] | None = None

        # Eg (eV): if Eg << hv over part of the window, the TLU becomes inconsistent (wild n/k).
        # Lower bound = max photon on grid + small margin (sub-gap model usable across the full fit).

        _eg_lo = float(max(0.5, min(9.5, float(np.max(self.E_array)) + 0.05)))

        # Unless the spectrum shows the edge itself: the gap is then inside the window, below its largest photon energy.
        _edge_ev = self._measured_absorption_edge_ev()

        if _edge_ev is not None:
            _eg_lo = float(max(0.5, min(_eg_lo, _edge_ev - TLU_EDGE_GAP_MARGIN_EV)))

        _e0_lo = float(max(1.5, _eg_lo + 0.35))

        self.param_bounds = np.array(
            [
                [_eg_lo, 10.0],  # Eg
                [10.0, 2000.0],  # A
                [_e0_lo, 10.0],  # E0 > Eg in practice
                [0.1, 10.0],  # C
                [0.01, 3.0],  # Eu
                [1.4, 10.0],  # eps_inf
            ],
            dtype=np.float64,
        )

        # If T data shows a highly transparent slab (T/Tsub or normalized T), the scan must not
        # start with giant k: soft ceiling on max(k) well below K_MAX_LIMIT.

        self._k_soft_ceiling = float(K_MAX_LIMIT) - float(TLU_SOFT_EDGE_MARGIN)

        self._prior_transparent_low_k = False

        if (
            target_T is not None
            and self.use_normalized
            and self.data_type in (DataType.TRANSMISSION, DataType.BOTH)
            and not self.is_frosted_glass
        ):
            wm = self.weights > 1e-12

            if np.any(wm):
                tt = np.asarray(target_T)[wm]

                ww = self.weights[wm]

                mask = np.isfinite(tt) & (ww > 1e-15)

                if np.any(mask):
                    w_med = float(np.nanmedian(tt[mask]))

                    if w_med >= 0.58 and _edge_ev is None:
                        self._prior_transparent_low_k = True

                        self._k_soft_ceiling = min(self._k_soft_ceiling, 3e-3)

        # WARNING log budget in __call__ ("why does k explode" analysis) without flooding 20k evals.

        self._tlu_explode_logs_left = 20

    def _measured_absorption_edge_ev(self) -> float | None:
        """Photon energy (eV) where the film stops transmitting inside the fitted window, None when it never does.

        The edge is there when the shortest fitted wavelengths transmit less than ``TLU_EDGE_DARK_T`` of the bare
        substrate, by the median of ``TLU_EDGE_POINTS`` points so that one bad point is not an edge. Its energy is that of
        the first wavelength above half of the bare substrate. Points where the substrate index is unknown are left out,
        and an absorbing substrate is no evidence about the film.
        """
        if (
            self.target_T is None
            or self.data_type not in (DataType.TRANSMISSION, DataType.BOTH)
            or self.is_frosted_glass
            or self.has_absorbing_substrate
        ):
            return None

        relative = self.target_T if self.use_normalized else self.target_T * self._inv_T_sub
        fitted = np.flatnonzero((self.weights > 1e-12) & np.isfinite(relative) & np.isfinite(self.T_substrate))
        if fitted.size <= TLU_EDGE_POINTS:
            return None

        fitted = fitted[np.argsort(self.wavelengths[fitted])]
        if float(np.median(relative[fitted[:TLU_EDGE_POINTS]])) >= TLU_EDGE_DARK_T:
            return None

        clear = fitted[relative[fitted] >= 0.5]
        return float(self.E_array[clear[0]]) if clear.size else None

    def format_diag_line(self, params: np.ndarray) -> str:
        """Human-readable line: n, k_max @lambda, k ceilings, TLU (Eg, Eu, ...), eps2, E>Eg fraction."""

        p = np.asarray(params, dtype=np.float64).ravel()

        if p.size < 7:
            return "diag: incomplete params"

        d = float(p[0])

        Eg, A, E0, C, Eu, eps_inf = [float(p[i]) for i in range(1, 7)]

        eps2 = epsilon2_TLU_array(self.E_array, Eg, A, E0, C, Eu)

        eps1 = epsilon1_TL_analytic(self.E_array, Eg, A, E0, C, eps_inf)

        n_calc, k_calc, _ = epsilon_to_nk(eps1, eps2, N_MIN_LIMIT, N_MAX_LIMIT, K_MAX_LIMIT)

        ik = int(np.argmax(k_calc))

        kmax = float(k_calc[ik])

        wl_k = float(self.wavelengths[ik])

        n_lo = float(np.min(n_calc))

        n_hi = float(np.max(n_calc))

        emax = float(np.max(self.E_array))

        eg_frac = float(np.mean(self.E_array > Eg))

        eps2_max = float(np.max(eps2))

        eps2_at_kmax = float(eps2[ik])

        k_ceil = float(getattr(self, "_k_soft_ceiling", float(K_MAX_LIMIT)))

        _pri = bool(getattr(self, "_prior_transparent_low_k", False))

        return (
            f"n∈[{n_lo:.3f},{n_hi:.3f}] k_max={kmax:.4g} @λ={wl_k:.0f}nm "
            f"k_ceiling={k_ceil:.4g}(prior_T={_pri}) "
            f"d={d:.1f}nm Eg={Eg:.4f} Eu={Eu:.4f} E0={E0:.4f} "
            f"frac(E>Eg)={eg_frac:.2f} eps2_max={eps2_max:.4g} eps2@kmax={eps2_at_kmax:.4g} hν_max={emax:.4f}eV"
        )

    def format_k_line(self, params: np.ndarray) -> str:
        """Short string centered on k(lambda) for Phase 1 PGLOBAL logs."""

        p = np.asarray(params, dtype=np.float64).ravel()

        if p.size < 7:
            return "k: incomplete params"

        Eg, A, E0, C, Eu, eps_inf = [float(p[i]) for i in range(1, 7)]

        eps2 = epsilon2_TLU_array(self.E_array, Eg, A, E0, C, Eu)

        eps1 = epsilon1_TL_analytic(self.E_array, Eg, A, E0, C, eps_inf)

        _n_calc, k_calc, _ = epsilon_to_nk(eps1, eps2, N_MIN_LIMIT, N_MAX_LIMIT, K_MAX_LIMIT)

        ik = int(np.argmax(k_calc))

        k_min = float(np.min(k_calc))

        k_med = float(np.median(k_calc))

        k_max = float(np.max(k_calc))

        wl_k = float(self.wavelengths[ik])

        ik_lo = int(np.argmin(k_calc))

        wl_lo = float(self.wavelengths[ik_lo])

        k_ceil = float(getattr(self, "_k_soft_ceiling", float(K_MAX_LIMIT)))

        return (
            f"k_min={k_min:.4g} k_med={k_med:.4g} k_max={k_max:.4g} | λ(k_max)={wl_k:.0f} nm λ(k_min)={wl_lo:.0f} nm "
            f"| k_ceiling_soft={k_ceil:.4g}"
        )

    def get_bounds(self) -> np.ndarray:

        thickness_bound = np.array([[self.thickness_bounds[0], self.thickness_bounds[1]]], dtype=np.float64)

        return np.vstack([thickness_bound, self.param_bounds])

    def _get_cached(self, params: np.ndarray) -> Any:

        c = self._cache

        if c is None:
            return None

        if c["x"].shape != params.shape:
            return None

        if not np.array_equal(c["x"], params):
            return None

        return c

    def _set_cached(self, params: np.ndarray, cost: float | None = None, grad: np.ndarray | None = None) -> None:

        c = self._cache

        if c is None or c["x"].shape != params.shape or not np.array_equal(c["x"], params):
            c = {"x": params.copy(), "cost": None, "grad": None}

        if cost is not None:
            c["cost"] = float(cost)

        if grad is not None:
            c["grad"] = np.asarray(grad, dtype=np.float64).copy()

        self._cache = c

    def gradient(self, params: np.ndarray) -> np.ndarray:
        """Computes analytic gradient of the objective function."""

        cached = self._get_cached(params)

        if cached is not None and cached["grad"] is not None:
            return cached["grad"]

        # Unpack parameters
        thickness = params[0]
        Eg, A, E0, C, Eu, eps_inf = params[1:7]
        grad = np.zeros(7, dtype=np.float64)

        # --- Penalty Gradients ---
        # Thickness bounds
        if thickness < self.thickness_bounds[0]:
            # P = 1000 * (min - t)^2 -> dP/dt = -2000 * (min - t)
            grad[0] += -2000.0 * (self.thickness_bounds[0] - thickness)
        elif thickness > self.thickness_bounds[1]:
            # P = 1000 * (t - max)^2 -> dP/dt = 2000 * (t - max)
            grad[0] += 2000.0 * (thickness - self.thickness_bounds[1])

        # E0 vs Eg constraint
        # if E0 <= Eg: P = 100 * (Eg - E0 + 0.1)^2
        # dP/dEg = 200 * (Eg - E0 + 0.1)
        # dP/dE0 = -200 * (Eg - E0 + 0.1)
        if E0 <= Eg:
            term = 200.0 * (Eg - E0 + 0.1)
            grad[1] += term  # Eg is params[1]
            grad[3] -= term  # E0 is params[3]
        elif E0 - Eg < 0.3:
            # P = 10 * (0.3 - (E0 - Eg))^2 = 10 * (0.3 - E0 + Eg)^2
            # dP/dEg = 20 * (0.3 - E0 + Eg)
            # dP/dE0 = -20 * (0.3 - E0 + Eg)
            term = 20.0 * (0.3 - E0 + Eg)
            grad[1] += term
            grad[3] -= term

        # Positivity constraints (soft barrier?)

        # TLUObjective returns 1e12 + penalty if invalid.

        # Analytic gradient near 0 might be problematic but we assume valid region for local polish.

        if Eg <= 0 or A <= 0 or C <= 0 or Eu <= 0 or eps_inf < 1:
            # Return zero gradient or steep gradient?

            # Zero is safer to avoid exploding optimizers if they step out

            grad0 = np.zeros(7)

            self._set_cached(params, grad=grad0)

            return grad0

        # --- Cost Gradient ---

        # 1. Compute Material Derivatives (dn/dp, dk/dp)

        # Kernel returns dMSE/[Eg, A, E0, C, Eu, eps_inf]

        n_calc, k_calc, dn_dp, dk_dp = _compute_tlu_derivatives_kernel(self.E_array, Eg, A, E0, C, Eu, eps_inf)

        # --- Physical Penalty Gradients ---

        _m = float(TLU_SOFT_EDGE_MARGIN)

        _n_lo = float(N_MIN_LIMIT) + _m

        _n_hi = float(N_MAX_LIMIT) - _m

        _k_hi = float(K_MAX_LIMIT) - _m

        _k_hi_eff = float(min(_k_hi, getattr(self, "_k_soft_ceiling", _k_hi)))

        _pk = float(3500.0 if getattr(self, "_prior_transparent_low_k", False) else 1000.0)

        _n_lo_eff = float(_n_lo)

        if getattr(self, "_prior_transparent_low_k", False):
            _n_lo_eff = max(_n_lo_eff, float(TLU_PRIOR_TRANSPARENT_N_MIN_SOFT))

        idx_n_min = np.argmin(n_calc)

        n_min = n_calc[idx_n_min]

        if n_min < _n_lo_eff:
            dPd_n = -2000.0 * (_n_lo_eff - n_min)

            grad[1:7] += dPd_n * dn_dp[:, idx_n_min]

        idx_n_max = np.argmax(n_calc)

        n_max = n_calc[idx_n_max]

        if n_max > _n_hi:
            dPd_n = 2000.0 * (n_max - _n_hi)

            grad[1:7] += dPd_n * dn_dp[:, idx_n_max]

        idx_k_max = np.argmax(k_calc)

        k_peak = k_calc[idx_k_max]

        if k_peak > _k_hi_eff:
            dPd_k = 2.0 * _pk * (k_peak - _k_hi_eff)

            grad[1:7] += dPd_k * dk_dp[:, idx_k_max]

        # 2. Compute Total MSE Gradient (dMSE/d_thickness, dMSE/d_params)

        use_T = (
            self.data_type in (DataType.TRANSMISSION, DataType.BOTH)
            and self.target_T is not None
            and not self.is_frosted_glass
        )

        use_R = self.data_type in (DataType.REFLECTION, DataType.BOTH) and self.target_R is not None

        target_T_arr = self.target_T if self.target_T is not None else np.zeros_like(self.wavelengths)

        target_R_arr = self.target_R if self.target_R is not None else np.zeros_like(self.wavelengths)

        # Normalize data type weights to match __call__ scaling

        total_dt_weight = (self.weight_T if use_T else 0.0) + (self.weight_R if use_R else 0.0)

        wT_norm = self.weight_T / total_dt_weight if total_dt_weight > 0 else 0.0

        wR_norm = self.weight_R / total_dt_weight if total_dt_weight > 0 else 0.0

        # Call kernel with full normalization support

        if self.has_absorbing_substrate or self.is_frosted_glass:
            # Use the more general IR global gradient kernel, which supports absorption and the frosted glass (an infinite back face: its gradient
            # is that of the front surface alone, as its cost is, ETAT D75).
            # _compute_ir_global_cost_gradient_kernel returns a vector of size
            # (1 + dn_dp.shape[0] + dk_dp.shape[0]) when compute_thickness_gradient=True.
            # For TLU, dn_dp and dk_dp SHARE the same 6 parameters [Eg, A, E0, C, Eu, eps_inf].
            # mse_grad_raw layout: [thickness, dn0..dn5, dk0..dk5] (size 1 + 6 + 6 = 13)
            # We accumulate into grad[0:7] = [thickness, Eg, A, E0, C, Eu, eps_inf].

            mse_grad_raw = _compute_ir_global_cost_gradient_kernel(
                self.wavelengths,
                n_calc,
                k_calc,
                thickness,
                self.n_substrate,
                target_T_arr,
                target_R_arr,
                self.weights,
                use_T,
                use_R,
                dn_dp,
                dk_dp,
                self.T_substrate,
                self.use_normalized,
                wT_norm,
                wR_norm,
                self.is_frosted_glass,
                self.has_absorbing_substrate,
                self.k_sub_data if self.k_sub_data is not None else np.zeros(0, dtype=np.float64),
                self.substrate_thickness_nm if self.substrate_thickness_nm is not None else 0.0,
                True,  # compute_thickness_gradient
            )

            # Map result back to (7,) TLU gradient vector.
            mse_grad = np.zeros(7, dtype=np.float64)
            mse_grad[0] = mse_grad_raw[0]
            mse_grad[1:7] += mse_grad_raw[1:7]
            mse_grad[1:7] += mse_grad_raw[7:13]

        else:
            # Use specialized fast kernel for transparent substrates

            mse_grad = _compute_index_cost_gradient_kernel(
                self.wavelengths,
                n_calc,
                k_calc,
                thickness,
                self.n_substrate,
                target_T_arr,
                target_R_arr,
                self.weights,
                use_T,
                use_R,
                dn_dp,
                dk_dp,
                self.T_substrate,
                self.R_substrate,
                self.use_normalized,
                wT_norm,
                wR_norm,
            )

        grad += mse_grad

        self._set_cached(params, grad=grad)

        return grad

    def __call__(self, params: np.ndarray) -> float:

        cached = self._get_cached(params)

        if cached is not None and cached["cost"] is not None:
            return cached["cost"]

        self.n_evals += 1

        try:
            thickness = params[0]

            Eg, A, E0, C, Eu, eps_inf = params[1:7]

            penalty = 0.0

            if thickness < self.thickness_bounds[0]:
                penalty += 1000 * (self.thickness_bounds[0] - thickness) ** 2

            elif thickness > self.thickness_bounds[1]:
                penalty += 1000 * (thickness - self.thickness_bounds[1]) ** 2

            if E0 <= Eg:
                penalty += 100 * (Eg - E0 + 0.1) ** 2

            elif E0 - Eg < 0.3:
                penalty += 10 * (0.3 - (E0 - Eg)) ** 2

            if Eg <= 0 or A <= 0 or C <= 0 or Eu <= 0 or eps_inf < 1:
                return 1e12 + penalty

            eps2 = epsilon2_TLU_array(self.E_array, Eg, A, E0, C, Eu)

            eps1 = epsilon1_TL_analytic(self.E_array, Eg, A, E0, C, eps_inf)

            n_calc, k_calc, is_valid = epsilon_to_nk(eps1, eps2, N_MIN_LIMIT, N_MAX_LIMIT, K_MAX_LIMIT)

            if not is_valid:
                return 1e12 + penalty

            # --- Physical Constraints (Soft Penalty) ---

            # Matches the same global bounds as epsilon_to_nk, with a slight inner margin:

            # compatible with all material types within [N_MIN,N_MAX], k up to K_MAX_LIMIT.

            _m = float(TLU_SOFT_EDGE_MARGIN)

            _n_lo = float(N_MIN_LIMIT) + _m

            _n_hi = float(N_MAX_LIMIT) - _m

            _k_hi = float(K_MAX_LIMIT) - _m

            _k_hi_eff = float(min(_k_hi, getattr(self, "_k_soft_ceiling", _k_hi)))

            _pk = float(3500.0 if getattr(self, "_prior_transparent_low_k", False) else 1000.0)

            _n_lo_eff = float(_n_lo)

            if getattr(self, "_prior_transparent_low_k", False):
                _n_lo_eff = max(_n_lo_eff, float(TLU_PRIOR_TRANSPARENT_N_MIN_SOFT))

            n_min = np.min(n_calc)

            n_max = np.max(n_calc)

            k_peak = np.max(k_calc)

            if n_min < _n_lo_eff:
                penalty += 1000.0 * (_n_lo_eff - n_min) ** 2

            if n_max > _n_hi:
                penalty += 1000.0 * (n_max - _n_hi) ** 2

            if k_peak > _k_hi_eff:
                penalty += _pk * (k_peak - _k_hi_eff) ** 2

            _ex_left = int(getattr(self, "_tlu_explode_logs_left", 0))

            if k_peak > _k_hi_eff and _ex_left > 0:
                self._tlu_explode_logs_left = _ex_left - 1

                _ik2 = int(np.argmax(k_calc))

                _egf = float(np.mean(self.E_array > Eg))

                _e2m = float(np.max(eps2))

                _e2k = float(eps2[_ik2])

                logging.getLogger("CERTUS").info(
                    "[INDEX.tlu_k_penalty] eval=%d remaining_logs=%d k_max=%.6g k_limit=%.4g penalty_power=%.0f Eg=%.4f Eu=%.4f E0=%.4f frac_E_gt_Eg=%.2f eps2_max=%.4g eps2_at_kmax=%.4g penalty=%.4g",
                    int(self.n_evals),
                    int(self._tlu_explode_logs_left),
                    float(k_peak),
                    float(_k_hi_eff),
                    _pk,
                    float(Eg),
                    float(Eu),
                    float(E0),
                    _egf,
                    _e2m,
                    _e2k,
                    float(_pk * (k_peak - _k_hi_eff) ** 2) if k_peak > _k_hi_eff else 0.0,
                )

            total_mse = 0.0

            total_weight = 0.0

            if self.is_frosted_glass:
                if self.data_type in (DataType.REFLECTION, DataType.BOTH) and self.target_R is not None:
                    R_calc = calculate_reflection_array(self.wavelengths, n_calc, k_calc, thickness, self.n_substrate)

                    # Frosted = 1 face: R or Rnu only. Never R/Tnu.

                    R_val = R_calc

                    mse_R, n_valid_R = compute_mse_vectorized(R_val, self.target_R, self.weights)

                    if n_valid_R >= 5:
                        total_mse += mse_R * self.weight_R

                        total_weight += self.weight_R

            else:
                if self.has_absorbing_substrate:
                    R_calc, T_calc = calculate_RT_single_layer_absorbing_substrate_array(
                        self.wavelengths,
                        n_calc,
                        k_calc,
                        thickness,
                        self.n_substrate,
                        self.k_sub_data,
                        self.substrate_thickness_nm,
                    )

                else:
                    R_calc, T_calc = calculate_RT_single_layer_backside_array(
                        self.wavelengths, n_calc, k_calc, thickness, self.n_substrate
                    )

                if self.data_type in (DataType.TRANSMISSION, DataType.BOTH) and self.target_T is not None:
                    if self.use_normalized:
                        T_val = T_calc * self._inv_T_sub

                    else:
                        T_val = T_calc

                    mse_T, n_valid_T = compute_mse_vectorized(T_val, self.target_T, self.weights)

                    if n_valid_T >= 5:
                        total_mse += mse_T * self.weight_T

                        total_weight += self.weight_T

                if self.data_type in (DataType.REFLECTION, DataType.BOTH) and self.target_R is not None:
                    if self.use_normalized:
                        R_val = R_calc * self._inv_T_sub

                    else:
                        R_val = R_calc

                    mse_R, n_valid_R = compute_mse_vectorized(R_val, self.target_R, self.weights)

                    if n_valid_R >= 5:
                        total_mse += mse_R * self.weight_R

                        total_weight += self.weight_R

            if total_weight < SMALL_EPSILON:
                return 1e12 + penalty

            mse = total_mse / total_weight

            total = mse + penalty

            if total < self.best_value:
                self.best_value = total

                self.best_params = params.copy()

            self._set_cached(params, cost=total)

            return total

        except NUMERICAL_FAULT_EXCEPTIONS:
            # Critical: objective function errors fall back to large penalty

            return 1e12
