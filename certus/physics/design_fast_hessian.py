"""Exact derivatives of DESIGN's merit for stacks without absorption, at any incidence (2026-12-22).

A line is one wavelength, one angle and one polarization. There a layer has a real admittance eta and a phase beta d;
at normal incidence eta = n and beta = 2 pi n / lambda. With M = L_1 ... L_N the characteristic matrix of the stack
(layer 1 next to the substrate), T depends on M only through z = (eta_s, 1) M (1, eta_0)^T: T = 4 eta_0 eta_s / |z|^2. A layer is a one-parameter group, dL_i/dd_i = L_i G_i, so
dM/dd_i = X_i M with X_i = P_i G_i P_i^-1 (P_i: product of the layers up to i), an element of the Lie algebra. For
i <= j, d2M/dd_i dd_j = X_i X_j M, hence d2z/dd_i dd_j = [(eta_s, 1) X_i] . [X_j M (1, eta_0)^T]: a product of two vectors of
two components. The whole matrix is then one matrix product, for 2 to 3 times the cost of a gradient at 101 layers.
"""

from __future__ import annotations

import numpy as np
from numba import njit


@njit(cache=True, fastmath=False, nogil=True, error_model="numpy")
def lossless_lines_res_jac(
    ep: np.ndarray,
    beta: np.ndarray,
    eta: np.ndarray,
    eta_inc: np.ndarray,
    eta_sub: np.ndarray,
    has_back: bool,
    rb_prime: np.ndarray,
    tb: np.ndarray,
    tgt_vals: np.ndarray,
    sqrt_norm_weights: np.ndarray,
    var_idx: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Residuals `r_m = sqrt(w_m) (T_m - target_m)` and their Jacobian, one row per line.

    `beta`, `eta`: (lines, layers). `rb_prime`, `tb`: the back face seen from the substrate, combined incoherently.
    """
    n_lines, n_layers, n_vars = len(eta_sub), len(ep), len(var_idx)
    res = np.zeros(n_lines)
    jac = np.zeros((n_lines, n_vars))
    after = np.empty((n_layers + 1, 2), dtype=np.complex128)
    for m in range(n_lines):
        if sqrt_norm_weights[m] <= 0.0:
            continue
        after[n_layers, 0] = 1.0
        after[n_layers, 1] = eta_inc[m]
        for k in range(n_layers - 1, -1, -1):
            c = np.cos(beta[m, k] * ep[k])
            s = np.sin(beta[m, k] * ep[k])
            after[k, 0] = c * after[k + 1, 0] - 1j * s / eta[m, k] * after[k + 1, 1]
            after[k, 1] = -1j * eta[m, k] * s * after[k + 1, 0] + c * after[k + 1, 1]
        z = eta_sub[m] * after[0, 0] + after[0, 1]
        q = z.real * z.real + z.imag * z.imag
        t_front = 4.0 * eta_inc[m] * eta_sub[m] / q
        value, slope = t_front, 1.0
        if has_back:
            d_inc = max(1.0 - (1.0 - t_front) * rb_prime[m], 1e-12)
            value = t_front * tb[m] / d_inc
            slope = tb[m] * (1.0 - rb_prime[m]) / (d_inc * d_inc)
        res[m] = sqrt_norm_weights[m] * (value - tgt_vals[m])
        pull = -2.0 * sqrt_norm_weights[m] * slope * t_front / q
        row0, row1 = eta_sub[m] + 0.0j, 1.0 + 0.0j  # (eta_s, 1) times the layers before
        i_var = 0
        for k in range(n_layers):
            if i_var < n_vars and var_idx[i_var] == k:
                z_i = -1j * beta[m, k] * (row1 * eta[m, k] * after[k, 0] + row0 / eta[m, k] * after[k, 1])
                jac[m, i_var] = pull * (z.real * z_i.real + z.imag * z_i.imag)
                i_var += 1
            c = np.cos(beta[m, k] * ep[k])
            s = np.sin(beta[m, k] * ep[k])
            row0, row1 = row0 * c - 1j * eta[m, k] * s * row1, -1j * s / eta[m, k] * row0 + row1 * c
    return res, jac


def lossless_normal_curvature(
    ep: np.ndarray, n_layers_real: np.ndarray, n_sub_real: np.ndarray, k0_wls: np.ndarray, has_back: bool,
    rb_prime: np.ndarray, tb: np.ndarray, residuals: np.ndarray, sqrt_norm_weights: np.ndarray, var_idx: np.ndarray,
) -> np.ndarray:
    """`lossless_lines_curvature` at normal incidence, with the arguments of `_res_jac_lossless_normal_kernel`."""
    return lossless_lines_curvature(
        ep, k0_wls[:, None] * n_layers_real, n_layers_real, np.ones(len(k0_wls)), n_sub_real, has_back, rb_prime, tb,
        residuals, sqrt_norm_weights, var_idx)


@njit(cache=True, fastmath=False, nogil=True, error_model="numpy")
def lossless_lines_curvature(
    ep: np.ndarray,
    beta: np.ndarray,
    eta: np.ndarray,
    eta_inc: np.ndarray,
    eta_sub: np.ndarray,
    has_back: bool,
    rb_prime: np.ndarray,
    tb: np.ndarray,
    residuals: np.ndarray,
    sqrt_norm_weights: np.ndarray,
    var_idx: np.ndarray,
) -> np.ndarray:
    """`sum_m r_m d2r_m/dd_i dd_j`, what J^T J leaves out of half the Hessian of `r @ r`.

    Arguments are those of `lossless_lines_res_jac`, which gives r and J.
    """
    n_wls = len(eta_sub)  # the lines
    n_layers = len(ep)
    n_vars = len(var_idx)
    left_re = np.zeros((2 * n_wls, n_vars))
    left_im = np.zeros((2 * n_wls, n_vars))
    right_re = np.zeros((2 * n_wls, n_vars))
    right_im = np.zeros((2 * n_wls, n_vars))
    first_re = np.zeros((n_wls, n_vars))
    first_im = np.zeros((n_wls, n_vars))
    slope = np.zeros((n_wls, n_vars))
    weight_first = np.zeros(n_wls)
    weight_slope = np.zeros(n_wls)
    after = np.empty((n_layers + 1, 2), dtype=np.complex128)

    for m in range(n_wls):
        if sqrt_norm_weights[m] <= 0.0:
            continue
        ns = eta_sub[m]
        # M (1, eta_0)^T cut after each layer
        after[n_layers, 0] = 1.0
        after[n_layers, 1] = eta_inc[m]
        for k in range(n_layers - 1, -1, -1):
            nr = eta[m, k]
            c = np.cos(beta[m, k] * ep[k])
            s = np.sin(beta[m, k] * ep[k])
            after[k, 0] = c * after[k + 1, 0] - 1j * s / nr * after[k + 1, 1]
            after[k, 1] = -1j * nr * s * after[k + 1, 0] + c * after[k + 1, 1]
        z = ns * after[0, 0] + after[0, 1]
        q = z.real * z.real + z.imag * z.imag
        t_front = 4.0 * eta_inc[m] * ns / q
        # value = f(t_front): the incoherent back side, or the front face alone
        f1, f2 = 1.0, 0.0
        if has_back:
            d_inc = max(1.0 - (1.0 - t_front) * rb_prime[m], 1e-12)
            f1 = tb[m] * (1.0 - rb_prime[m]) / (d_inc * d_inc)
            f2 = -2.0 * rb_prime[m] * f1 / d_inc
        c_r = residuals[m] * sqrt_norm_weights[m]
        # t_ij = 2 t/q^2 q_i q_j - t/q q_ij, with q_i = 2 Re(z* z_i) and q_ij = 2 Re(z_i* z_j) + 2 Re(z* z_ij)
        pull = -2.0 * c_r * f1 * t_front / q
        weight_first[m] = pull
        weight_slope[m] = c_r * (2.0 * f1 * t_front + f2 * t_front * t_front) / (q * q)

        p00, p01, p10, p11 = 1.0 + 0.0j, 0.0j, 0.0j, 1.0 + 0.0j
        i_var = 0
        for k in range(n_layers):
            nr = eta[m, k]
            c = np.cos(beta[m, k] * ep[k])
            s = np.sin(beta[m, k] * ep[k])
            l01, l10 = -1j * s / nr, -1j * nr * s
            p00, p01 = p00 * c + p01 * l10, p00 * l01 + p01 * c
            p10, p11 = p10 * c + p11 * l10, p10 * l01 + p11 * c
            if i_var >= n_vars or var_idx[i_var] != k:
                continue
            g01, g10 = -1j * beta[m, k] / nr, -1j * beta[m, k] * nr
            row0 = ns * p00 + p10
            row1 = ns * p01 + p11
            y0, y1 = row1 * g10, row0 * g01  # (eta_s, 1) P G
            v0, v1 = g01 * after[k + 1, 1], g10 * after[k + 1, 0]  # G (rest of the stack)
            z_i = y0 * after[k + 1, 0] + y1 * after[k + 1, 1]
            first_re[m, i_var] = z_i.real
            first_im[m, i_var] = z_i.imag
            slope[m, i_var] = 2.0 * (z.real * z_i.real + z.imag * z_i.imag)
            # det P = 1: the inverse is ((p11, -p01), (-p10, p00)); conj(z) and its weight go with the left vector
            w = pull * (z.real - 1j * z.imag)
            a0 = w * (y0 * p11 - y1 * p10)
            a1 = w * (-y0 * p01 + y1 * p00)
            b0 = p00 * v0 + p01 * v1
            b1 = p10 * v0 + p11 * v1
            left_re[2 * m, i_var], left_im[2 * m, i_var] = a0.real, a0.imag
            left_re[2 * m + 1, i_var], left_im[2 * m + 1, i_var] = a1.real, a1.imag
            right_re[2 * m, i_var], right_im[2 * m, i_var] = b0.real, b0.imag
            right_re[2 * m + 1, i_var], right_im[2 * m + 1, i_var] = b1.real, b1.imag
            i_var += 1

    ordered = left_re.T @ right_re - left_im.T @ right_im  # valid for i <= j
    column = weight_first.reshape(n_wls, 1)
    symmetric = first_re.T @ (column * first_re) + first_im.T @ (column * first_im)
    symmetric += slope.T @ (weight_slope.reshape(n_wls, 1) * slope)
    out = np.empty((n_vars, n_vars))
    for i in range(n_vars):
        for j in range(i, n_vars):
            out[i, j] = ordered[i, j] + symmetric[i, j]
            out[j, i] = out[i, j]
    return out
