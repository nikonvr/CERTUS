"""Unconditionally stable Redheffer S-matrix and Parratt TMM kernels.

Uses the Macleod complex index convention ``n_hat = n - i*k`` with ``k >= 0``
(``imag(n) <= 0``), where the forward propagation factor
``P = exp(-i * k0 * n * cos(theta) * d)`` always satisfies ``|P| <= 1``.
Unlike characteristic transfer matrices, these kernels never overflow on thick
absorbing metals or deep total-internal-reflection (TIR) evanescent barriers.

Every Fresnel interface amplitude is delegated to
:func:`certus.physics.certus_opt_tmm.reflection_amplitudes` (single source of
truth, CLAUDE.md Rule 7).

Layer convention (identical to ``certus_tmm_matrix``):
- index ``0`` is adjacent to the substrate (exit side).
- index ``N - 1`` is adjacent to the incident medium (entry side).
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from numba import njit, prange

from certus.domain.constants import TWO_PI
from certus.physics.certus_inputs import (
    check_incidence_angle,
    require_finite,
    require_non_negative_extinction,
    require_non_negative_thickness,
    require_positive_substrate,
)
from certus.physics.certus_opt_tmm import reflection_amplitudes
from certus.physics.certus_substrate_absorption import (
    DEFAULT_SUBSTRATE_THICKNESS_NM,
    substrate_internal_transmittance,
)

__all__ = [
    "calculate_RT_smatrix",
    "calculate_RT_smatrix_no_backside",
    "calculate_RT_smatrix_oblique",
    "calculate_RT_smatrix_with_backside",
    "compute_parratt_single_point_k0",
    "compute_smatrix_oblique_single_point_k0",
    "compute_smatrix_single_point_k0",
]


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _macleod_index(n_c: complex) -> complex:
    if n_c.imag > 0.0:
        return complex(n_c.real, -n_c.imag)
    return n_c


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _oblique_cos_and_eta(
    n_c: complex,
    n_inc_sin_inc: float,
    is_p: bool,
) -> tuple[complex, complex]:
    """Return ``(cos_theta, eta)`` under Macleod ``n - ik`` with decaying evanescent branch."""
    n_m = _macleod_index(n_c)
    if abs(n_m) < 1e-12:
        return 1.0 + 0.0j, 0.0 + 0.0j
    sin_t = n_inc_sin_inc / n_m
    cos_t = np.sqrt(1.0 - sin_t * sin_t)
    # Enforce decaying wave along +z: Im(n * cos_t) <= 0 so |exp(-i k0 n cos_t d)| <= 1.
    if (n_m * cos_t).imag > 0.0:
        cos_t = -cos_t
    if is_p:
        if abs(cos_t) < 1e-14:
            eta = complex(1e14, 0.0)
        else:
            eta = n_m / cos_t
    else:
        eta = n_m * cos_t
    return cos_t, eta


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _power_transmittance_factor(eta_inc: complex, eta_sub: complex) -> float:
    re_inc = eta_inc.real
    re_sub = eta_sub.real
    if re_inc <= 1e-14 or re_sub <= 0.0:
        return 0.0
    return re_sub / re_inc


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _redheffer_star_interface(
    s11: complex,
    s12: complex,
    s21: complex,
    s22: complex,
    eta_left: complex,
    eta_right: complex,
) -> tuple[complex, complex, complex, complex]:
    """Compose accumulated S-matrix with a single Fresnel interface ``eta_left -> eta_right``."""
    y_val, r_i, t_lr = reflection_amplitudes(eta_left, 1.0 + 0.0j, eta_right)
    if abs(y_val) < 1e-14:
        return s11, 0.0 + 0.0j, 0.0 + 0.0j, 0.0 + 0.0j
    t_rl = 2.0 - t_lr
    denom = 1.0 - s22 * r_i
    if abs(denom) < 1e-15:
        denom = complex(1e-15, 0.0)
    inv_d = 1.0 / denom
    n11 = s11 + s12 * r_i * inv_d * s21
    n21 = t_lr * inv_d * s21
    n12 = s12 * inv_d * t_rl
    n22 = -r_i + t_lr * s22 * inv_d * t_rl
    return n11, n12, n21, n22


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy")
def compute_parratt_single_point_k0(
    k0: float,
    thicknesses: np.ndarray,
    n_layers_complex: np.ndarray,
    n_inc: complex,
    n_sub: complex,
) -> tuple[float, float]:
    """Front-only normal-incidence ``(Rf, Tf)`` via bottom-up Airy/Parratt recursion."""
    n_len = len(thicknesses)
    n_inc_m = _macleod_index(n_inc)
    n_sub_m = _macleod_index(n_sub)
    if n_len == 0:
        _, r0, t0 = reflection_amplitudes(n_inc_m, 1.0 + 0.0j, n_sub_m)
        rf = r0.real * r0.real + r0.imag * r0.imag
        tf = _power_transmittance_factor(n_inc_m, n_sub_m) * (t0.real * t0.real + t0.imag * t0.imag)
        return rf, tf

    n_below = n_sub_m
    r_eff = 0.0 + 0.0j
    t_eff = 1.0 + 0.0j
    for idx in range(n_len):
        n_cur = _macleod_index(n_layers_complex[idx])
        y_val, r_if, t_if = reflection_amplitudes(n_cur, 1.0 + 0.0j, n_below)
        if abs(y_val) >= 1e-14:
            denom = 1.0 + r_if * r_eff
            if abs(denom) < 1e-15:
                denom = complex(1e-15, 0.0)
            inv_d = 1.0 / denom
            r_eff = (r_if + r_eff) * inv_d
            t_eff = (t_if * t_eff) * inv_d
        else:
            r_eff = 0.0 + 0.0j
            t_eff = 0.0 + 0.0j
        prop = np.exp(-1j * (k0 * n_cur * thicknesses[idx]))
        r_eff = r_eff * prop * prop
        t_eff = t_eff * prop
        n_below = n_cur

    _, r_top, t_top = reflection_amplitudes(n_inc_m, 1.0 + 0.0j, n_below)
    denom = 1.0 + r_top * r_eff
    if abs(denom) < 1e-15:
        denom = complex(1e-15, 0.0)
    inv_d = 1.0 / denom
    r_tot = (r_top + r_eff) * inv_d
    t_tot = (t_top * t_eff) * inv_d
    rf = r_tot.real * r_tot.real + r_tot.imag * r_tot.imag
    tf = _power_transmittance_factor(n_inc_m, n_sub_m) * (t_tot.real * t_tot.real + t_tot.imag * t_tot.imag)
    return rf, tf


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy")
def compute_smatrix_single_point_k0(
    k0: float,
    thicknesses: np.ndarray,
    n_layers_complex: np.ndarray,
    n_inc: complex,
    n_sub: complex,
) -> tuple[float, float, float]:
    """Normal-incidence ``(Rf, Tf, Rb)`` in one pass via Redheffer S-matrix."""
    n_len = len(thicknesses)
    n_inc_m = _macleod_index(n_inc)
    n_sub_m = _macleod_index(n_sub)
    if n_len == 0:
        _, r0, t0 = reflection_amplitudes(n_inc_m, 1.0 + 0.0j, n_sub_m)
        rf = r0.real * r0.real + r0.imag * r0.imag
        tf = _power_transmittance_factor(n_inc_m, n_sub_m) * (t0.real * t0.real + t0.imag * t0.imag)
        return rf, tf, rf

    s11 = 0.0 + 0.0j
    s12 = 1.0 + 0.0j
    s21 = 1.0 + 0.0j
    s22 = 0.0 + 0.0j
    eta_prev = n_inc_m
    for idx in range(n_len - 1, -1, -1):
        n_cur = _macleod_index(n_layers_complex[idx])
        s11, s12, s21, s22 = _redheffer_star_interface(s11, s12, s21, s22, eta_prev, n_cur)
        prop = np.exp(-1j * (k0 * n_cur * thicknesses[idx]))
        s21 = prop * s21
        s12 = s12 * prop
        s22 = prop * s22 * prop
        eta_prev = n_cur

    s11, s12, s21, s22 = _redheffer_star_interface(s11, s12, s21, s22, eta_prev, n_sub_m)
    rf = s11.real * s11.real + s11.imag * s11.imag
    tf = _power_transmittance_factor(n_inc_m, n_sub_m) * (s21.real * s21.real + s21.imag * s21.imag)
    rb = s22.real * s22.real + s22.imag * s22.imag
    return rf, tf, rb


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy")
def compute_smatrix_oblique_single_point_k0(
    k0: float,
    thicknesses: np.ndarray,
    n_layers_complex: np.ndarray,
    n_inc: complex,
    n_sub: complex,
    sin_inc: float,
    is_p: bool,
) -> tuple[float, float, float]:
    """Oblique-incidence ``(Rf, Tf, Rb)`` in one pass via Redheffer S-matrix."""
    n_inc_m = _macleod_index(n_inc)
    n_sub_m = _macleod_index(n_sub)
    n_inc_sin = n_inc_m.real * sin_inc
    _, eta_inc = _oblique_cos_and_eta(n_inc_m, n_inc_sin, is_p)
    _, eta_sub = _oblique_cos_and_eta(n_sub_m, n_inc_sin, is_p)

    n_len = len(thicknesses)
    if n_len == 0:
        _, r0, t0 = reflection_amplitudes(eta_inc, 1.0 + 0.0j, eta_sub)
        rf = r0.real * r0.real + r0.imag * r0.imag
        tf = _power_transmittance_factor(eta_inc, eta_sub) * (t0.real * t0.real + t0.imag * t0.imag)
        return rf, tf, rf

    s11 = 0.0 + 0.0j
    s12 = 1.0 + 0.0j
    s21 = 1.0 + 0.0j
    s22 = 0.0 + 0.0j
    eta_prev = eta_inc
    for idx in range(n_len - 1, -1, -1):
        n_cur = _macleod_index(n_layers_complex[idx])
        cos_t, eta_cur = _oblique_cos_and_eta(n_cur, n_inc_sin, is_p)
        s11, s12, s21, s22 = _redheffer_star_interface(s11, s12, s21, s22, eta_prev, eta_cur)
        prop = np.exp(-1j * (k0 * n_cur * cos_t * thicknesses[idx]))
        s21 = prop * s21
        s12 = s12 * prop
        s22 = prop * s22 * prop
        eta_prev = eta_cur

    s11, s12, s21, s22 = _redheffer_star_interface(s11, s12, s21, s22, eta_prev, eta_sub)
    rf = s11.real * s11.real + s11.imag * s11.imag
    tf = _power_transmittance_factor(eta_inc, eta_sub) * (s21.real * s21.real + s21.imag * s21.imag)
    rb = s22.real * s22.real + s22.imag * s22.imag
    return rf, tf, rb


@njit(cache=True, fastmath=True, parallel=True, nogil=True, error_model="numpy")
def calculate_RT_smatrix_no_backside(
    thicknesses: np.ndarray,
    n_layers_all_wls: np.ndarray,
    n_substrate_all_wls: np.ndarray,
    wls: np.ndarray,
    n_inc: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Parallel front-only normal-incidence ``(R, T)`` via Parratt S-matrix recursion."""
    n_wls = len(wls)
    k0_arr = TWO_PI / wls
    r_arr = np.empty(n_wls, dtype=np.float64)
    t_arr = np.empty(n_wls, dtype=np.float64)
    n_inc_c = complex(n_inc, 0.0)
    for i in prange(n_wls):
        rf, tf = compute_parratt_single_point_k0(
            k0_arr[i], thicknesses, n_layers_all_wls[i], n_inc_c, n_substrate_all_wls[i]
        )
        r_arr[i] = rf
        t_arr[i] = tf
    return r_arr, t_arr


@njit(cache=True, fastmath=True, parallel=True, nogil=True, error_model="numpy")
def calculate_RT_smatrix_with_backside(
    thicknesses: np.ndarray,
    n_layers_all_wls: np.ndarray,
    n_substrate_all_wls: np.ndarray,
    wls: np.ndarray,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
    n_inc: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Parallel normal-incidence ``(R, T)`` with exact incoherent backside via Redheffer S-matrix."""
    n_wls = len(wls)
    k0_arr = TWO_PI / wls
    r_total = np.empty(n_wls, dtype=np.float64)
    t_total = np.empty(n_wls, dtype=np.float64)
    n_inc_c = complex(n_inc, 0.0)
    d_rev = thicknesses[::-1].copy()

    for i in prange(n_wls):
        k0 = k0_arr[i]
        n_s = n_substrate_all_wls[i]
        rf, tf, rb = compute_smatrix_single_point_k0(k0, thicknesses, n_layers_all_wls[i], n_inc_c, n_s)

        n_s_real = complex(n_s.real, 0.0)
        _, r_back, _ = reflection_amplitudes(n_s_real, 1.0 + 0.0j, n_inc_c)
        r_sub = r_back.real * r_back.real + r_back.imag * r_back.imag
        t_sub = 1.0 - r_sub

        if n_s.imag != 0.0:
            n_rev_abs = n_layers_all_wls[i, ::-1].copy() if n_layers_all_wls.ndim > 1 else n_layers_all_wls[i : i + 1]
            r_prime, t_prime, _ = compute_smatrix_single_point_k0(k0, d_rev, n_rev_abs, n_s_real, n_inc_c)
            tau = substrate_internal_transmittance(n_s.imag, wls[i], substrate_thickness_nm, 1.0)
            tau2 = tau * tau
            denom = 1.0 - r_prime * r_sub * tau2
            if denom < 1e-12:
                denom = 1e-12
            t_tot = (tf * t_sub * tau) / denom
            r_tot = rf + (tf * t_prime * r_sub * tau2) / denom
        else:
            denom = 1.0 - rb * r_sub
            if denom < 1e-12:
                denom = 1e-12
            t_tot = (tf * t_sub) / denom
            r_tot = rf + (tf * tf * r_sub) / denom

        t_total[i] = min(1.0, max(0.0, t_tot))
        r_total[i] = min(1.0, max(0.0, r_tot))

    return r_total, t_total


@njit(cache=True, fastmath=True, parallel=True, nogil=True, error_model="numpy")
def _calculate_RT_smatrix_oblique_single_pol(
    thicknesses: np.ndarray,
    n_layers_all_wls: np.ndarray,
    n_substrate_all_wls: np.ndarray,
    wls: np.ndarray,
    sin_inc: float,
    is_p: bool,
    with_backside: bool,
    n_inc: float,
    substrate_thickness_nm: float,
) -> tuple[np.ndarray, np.ndarray]:
    n_wls = len(wls)
    k0_arr = TWO_PI / wls
    r_total = np.empty(n_wls, dtype=np.float64)
    t_total = np.empty(n_wls, dtype=np.float64)
    n_inc_c = complex(n_inc, 0.0)
    n_inc_sin = n_inc * sin_inc
    _, eta_inc = _oblique_cos_and_eta(n_inc_c, n_inc_sin, is_p)
    d_rev = thicknesses[::-1].copy()

    for i in prange(n_wls):
        k0 = k0_arr[i]
        n_s = n_substrate_all_wls[i]
        rf, tf, rb = compute_smatrix_oblique_single_point_k0(
            k0, thicknesses, n_layers_all_wls[i], n_inc_c, n_s, sin_inc, is_p
        )
        if not with_backside:
            r_total[i] = rf
            t_total[i] = tf
            continue

        n_s_real = complex(n_s.real, 0.0)
        cos_s_r, eta_s_r = _oblique_cos_and_eta(n_s_real, n_inc_sin, is_p)
        _, r_back, _ = reflection_amplitudes(eta_s_r, 1.0 + 0.0j, eta_inc)
        r_sub = r_back.real * r_back.real + r_back.imag * r_back.imag
        t_sub = 0.0 if eta_inc.real <= 1e-14 else max(0.0, 1.0 - r_sub)

        if n_s.imag != 0.0:
            n_rev_abs = n_layers_all_wls[i, ::-1].copy() if n_layers_all_wls.ndim > 1 else n_layers_all_wls[i : i + 1]
            sin_s_eff = n_inc_sin / n_s_real.real
            if abs(sin_s_eff) >= 1.0:
                r_total[i] = rf
                t_total[i] = 0.0
                continue
            r_prime, t_prime, _ = compute_smatrix_oblique_single_point_k0(
                k0, d_rev, n_rev_abs, n_s_real, n_inc_c, sin_s_eff, is_p
            )
            tau = substrate_internal_transmittance(n_s.imag, wls[i], substrate_thickness_nm, cos_s_r.real)
            tau2 = tau * tau
            denom = 1.0 - r_prime * r_sub * tau2
            if denom < 1e-12:
                denom = 1e-12
            t_tot = (tf * t_sub * tau) / denom
            r_tot = rf + (tf * t_prime * r_sub * tau2) / denom
        else:
            denom = 1.0 - rb * r_sub
            if denom < 1e-12:
                denom = 1e-12
            t_tot = (tf * t_sub) / denom
            r_tot = rf + (tf * tf * r_sub) / denom

        t_total[i] = min(1.0, max(0.0, t_tot))
        r_total[i] = min(1.0, max(0.0, r_tot))

    return r_total, t_total


def calculate_RT_smatrix(
    thicknesses: np.ndarray,
    n_layers_all_wls: np.ndarray,
    n_substrate_all_wls: np.ndarray,
    wls: np.ndarray,
    with_backside: bool = True,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
    n_inc: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Validate inputs and compute normal-incidence ``(R, T)`` via S-matrix (no overflow limit)."""
    d_arr = np.ascontiguousarray(thicknesses, dtype=np.float64)
    n_lay = np.ascontiguousarray(n_layers_all_wls, dtype=np.complex128)
    n_sub = np.ascontiguousarray(n_substrate_all_wls, dtype=np.complex128)
    w_arr = np.ascontiguousarray(wls, dtype=np.float64)

    require_finite(thicknesses=d_arr, n_layers_all_wls=n_lay, n_substrate_all_wls=n_sub, wls=w_arr)
    require_non_negative_thickness(thicknesses=d_arr)
    require_non_negative_extinction(n_layers_all_wls=n_lay, n_substrate_all_wls=n_sub)
    require_positive_substrate(n_substrate_all_wls=n_sub)

    if with_backside:
        return calculate_RT_smatrix_with_backside(d_arr, n_lay, n_sub, w_arr, substrate_thickness_nm, float(n_inc))
    return calculate_RT_smatrix_no_backside(d_arr, n_lay, n_sub, w_arr, float(n_inc))


def calculate_RT_smatrix_oblique(
    thicknesses: np.ndarray,
    n_layers_all_wls: np.ndarray,
    n_substrate_all_wls: np.ndarray,
    wls: np.ndarray,
    theta_deg: float,
    polarization: Literal["s", "p", "avg", "unpolarized", "te", "tm"] | str = "avg",
    with_backside: bool = True,
    n_inc: float = 1.0,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> tuple[np.ndarray, np.ndarray]:
    """Validate inputs and compute oblique-incidence ``(R, T)`` via Redheffer S-matrix."""
    d_arr = np.ascontiguousarray(thicknesses, dtype=np.float64)
    n_lay = np.ascontiguousarray(n_layers_all_wls, dtype=np.complex128)
    n_sub = np.ascontiguousarray(n_substrate_all_wls, dtype=np.complex128)
    w_arr = np.ascontiguousarray(wls, dtype=np.float64)
    angle = check_incidence_angle(theta_deg)

    require_finite(thicknesses=d_arr, n_layers_all_wls=n_lay, n_substrate_all_wls=n_sub, wls=w_arr)
    require_non_negative_thickness(thicknesses=d_arr)
    require_non_negative_extinction(n_layers_all_wls=n_lay, n_substrate_all_wls=n_sub)
    require_positive_substrate(n_substrate_all_wls=n_sub)

    pol_key = str(polarization).strip().lower()
    if pol_key in ("s", "te"):
        modes: tuple[bool, ...] = (False,)
    elif pol_key in ("p", "tm"):
        modes = (True,)
    elif pol_key in ("avg", "unpolarized"):
        modes = (False, True)
    else:
        raise ValueError(f"polarization must be 's', 'p', or 'avg', got {polarization!r}")

    sin_inc = float(np.sin(np.deg2rad(angle)))
    r_parts: list[np.ndarray] = []
    t_parts: list[np.ndarray] = []
    for is_p in modes:
        r_p, t_p = _calculate_RT_smatrix_oblique_single_pol(
            d_arr, n_lay, n_sub, w_arr, sin_inc, is_p, bool(with_backside), float(n_inc), float(substrate_thickness_nm)
        )
        r_parts.append(r_p)
        t_parts.append(t_p)
    if len(r_parts) == 1:
        return r_parts[0], t_parts[0]
    return np.mean(r_parts, axis=0), np.mean(t_parts, axis=0)
