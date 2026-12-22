"""Newton's method with adaptive cubic regularization, box bounds and the exact Hessian, for DESIGN's merit.

Nesterov and Polyak, Math. Program. 108, 177 (2006); Cartis, Gould and Toint, Math. Program. 130, 295 (2011). Each step
minimizes the second-order model plus sigma/3 |p|^3. Levenberg-Marquardt keeps J^T J only: where the residuals stay, as
on a filter that cannot reach its target, it crawls along the valley, while the exact Hessian gives the last digits in
a few steps and shows the way down from a saddle.

Measured on 2026-12-22 against `lbfgs_then_lm` and `lm` as DESIGN ships them, one thread each. On the 101-layer
three-line filter of Trubetskov (2020) moved 3 % away: merit 0.01279 % in 1.0 s, against 0.01283 % in 2.3 s. In a full
memetic search of equal CPU time, the median error was lower than with `lbfgs_then_lm` by 34 % and 20 % on two filters;
`lm` was better on a 50/50 beamsplitter; no significant difference on a 51-layer three-line filter. It improves the
descent, not the choice of the valley.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

ResJac = Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]
#: `curvature(x, r)`: the sum of the residuals times their second derivatives (n, n).
Curvature = Callable[[np.ndarray, np.ndarray], np.ndarray]
#: Steps refused in a row, at one point, that end the descent.
MAX_REFUSALS = 25


def _cubic_step(eig: np.ndarray, c: np.ndarray, sigma: float) -> np.ndarray:
    """Global minimizer, in the eigenbasis, of c.p + p.diag(eig).p/2 + sigma/3 |p|^3: (eig + s) p = -c with s = sigma |p|."""
    scale = max(float(np.max(np.abs(eig))), 1e-300)
    floor = max(0.0, -float(eig[0])) + 1e-14 * scale
    low, high = floor, floor + float(np.sqrt(sigma * np.linalg.norm(c))) + 1e-300
    if sigma * float(np.linalg.norm(c / (eig + low))) <= low:
        p = -c / (eig + low)
        if eig[0] < 0.0:  # hard case: the gradient ignores the direction of negative curvature, which completes the step
            p[0] += np.sqrt(max((low / sigma) ** 2 - float(p @ p), 0.0)) * (-1.0 if c[0] > 0.0 else 1.0)
        return p
    for _ in range(80):
        middle = 0.5 * (low + high)
        if sigma * float(np.linalg.norm(c / (eig + middle))) > middle:
            low = middle
        else:
            high = middle
        if high - low <= 1e-10 * high:
            break
    return -c / (eig + high)


def cubic_newton(
    res_jac: ResJac,
    curvature: Curvature,
    x0: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    *,
    max_iter: int = 300,
    ftol: float = 1e-13,
) -> tuple[np.ndarray, float, int]:
    """Polish `x0` inside [lower, upper]; return (x, cost = r @ r, number of residual evaluations).

    Same contract as `lm_nielsen`: a step is taken only when it lowers the cost, so the end is never worse than the
    start; a variable on a bound whose gradient pushes it out is held for the iteration.
    """
    lo = np.asarray(lower, dtype=np.float64)
    hi = np.asarray(upper, dtype=np.float64)
    x = np.clip(np.asarray(x0, dtype=np.float64), lo, hi)
    r, jac = res_jac(x)
    f = float(r @ r)
    n_eval, small = 1, 0
    sigma = -1.0
    if not np.isfinite(f):
        return x, f, n_eval
    while n_eval < int(max_iter) and f > 0.0:
        g = jac.T @ r  # half the gradient of r @ r, with half its Hessian below
        free = np.flatnonzero(~(((x <= lo + 1e-12) & (g > 0.0)) | ((x >= hi - 1e-12) & (g < 0.0))))
        if free.size == 0:
            break
        h = (jac.T @ jac + curvature(x, r))[np.ix_(free, free)]
        if not np.all(np.isfinite(h)):
            break
        eig, basis = np.linalg.eigh(h)
        c = basis.T @ g[free]
        if sigma < 0.0:
            sigma = max(float(np.max(np.abs(eig))), 1e-300) / 30.0
        moved = False
        for _ in range(MAX_REFUSALS):
            xn = x.copy()
            xn[free] = np.clip(x[free] + basis @ _cubic_step(eig, c, sigma), lo[free], hi[free])
            p = xn[free] - x[free]
            if float(np.max(np.abs(p))) < 1e-11:
                break
            rn, jn = res_jac(xn)
            n_eval += 1
            fn = float(rn @ rn)
            if np.isfinite(fn) and fn < f:
                predicted = -(2.0 * float(p @ g[free]) + float(p @ h @ p))
                rho = (f - fn) / predicted if predicted > 0.0 else 0.0
                sigma *= 0.3 if rho > 0.75 else (2.0 if rho < 0.25 else 1.0)
                moved = True
                break
            sigma *= 4.0
        if not moved:
            break
        small = small + 1 if (f - fn) < ftol * f else 0
        x, r, jac, f = xn, rn, jn, fn
        if small >= 3:
            break
    return x, f, n_eval
