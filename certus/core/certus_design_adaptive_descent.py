"""A descent that chooses its own step, for DESIGN's merit: Levenberg-Marquardt or Newton with the exact Hessian.

Neither is the best everywhere. Levenberg-Marquardt is cheap and quick where the residuals vanish; Newton with cubic
regularization costs about three times more per step but keeps going along the flat valleys of a filter. Both work here on
one point: each is tried for a short block, the one that lowers log(cost) most per unit of work goes on, and when its
rate halves the other is tried again. NL2SOL chose between two models in the same spirit (Dennis, Gay and Welsch, ACM
Trans. Math. Softw. 7, 348, 1981), with an estimated second-order term; here it is exact.

Work is counted in residual evaluations, never in seconds, so that the same start always gives the same design.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from certus.core.certus_design_cubic import Curvature, ResJac, _cubic_step

#: Work of a new Hessian and its eigenvectors, in evaluations of residuals and Jacobian.
HESSIAN_WORK = 2.0
#: Work given to a step before it is judged.
BLOCK_WORK = 10.0
#: The other step is tried again when the rate falls under this fraction of the rate that made the choice.
RETRY_FRACTION = 0.5
#: The descent ends when neither step lowers log(cost) by more than this per unit of work.
MIN_RATE = 1e-7


class _Point:
    """The current design and what each kind of step remembers from one trial to the next."""

    def __init__(self, res_jac: ResJac, curvature: Curvature, x: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> None:
        self.res_jac, self.curvature, self.lo, self.hi = res_jac, curvature, lo, hi
        self.x = np.clip(x, lo, hi)
        self.r, self.jac = res_jac(self.x)
        self.f = float(self.r @ self.r)
        self.work = 1.0
        self.mu, self.nu, self.sigma = 1e-3, 2.0, -1.0
        self.spectrum: tuple | None = None
        self.exhausted: set[str] = set()

    def _free(self, g: np.ndarray) -> np.ndarray:
        held = ((self.x <= self.lo + 1e-12) & (g > 0.0)) | ((self.x >= self.hi - 1e-12) & (g < 0.0))
        free = np.flatnonzero(~held)
        if free.size == 0:
            self.exhausted |= {"lm", "cubic"}
        return free

    def _moved(self, free: np.ndarray, step: np.ndarray) -> np.ndarray:
        xn = self.x.copy()
        xn[free] = np.clip(self.x[free] + step, self.lo[free], self.hi[free])
        return xn

    def _lower(self, xn: np.ndarray, *, allowed: bool = True) -> float | None:
        """Evaluate `xn` and go there if it lowers the cost: the decrease, or None when it is refused."""
        r, jac = self.res_jac(xn)
        self.work += 1.0
        f = float(r @ r)
        if not (allowed and f < self.f):
            return None
        gain = self.f - f
        self.x, self.r, self.jac, self.f, self.spectrum = xn, r, jac, f, None
        return gain

    def lm(self) -> None:
        """One trial of Levenberg-Marquardt, with Nielsen's damping as in `lm_nielsen`."""
        g = self.jac.T @ self.r
        a = self.jac.T @ self.jac
        free = self._free(g)
        if free.size == 0:
            return
        da = np.diag(a)
        b = a[np.ix_(free, free)].copy()
        b[np.diag_indices_from(b)] += self.mu * (da[free] + 1e-12 * max(float(da.max()), 1e-300))
        try:
            step = np.linalg.solve(b, -g[free])
        except np.linalg.LinAlgError:
            step = None
        gain, predicted = None, 0.0
        if step is not None:
            xn = self._moved(free, step)
            p = xn - self.x
            if not p.any():
                self.exhausted.add("lm")
                return
            predicted = -(2.0 * float(p @ g) + float(p @ a @ p))
            gain = self._lower(xn, allowed=predicted > 0.0)
        if gain is not None:
            self.mu *= max(1.0 / 3.0, 1.0 - (2.0 * gain / predicted - 1.0) ** 3)
            self.nu = 2.0
            return
        self.mu *= self.nu
        self.nu *= 2.0
        if self.mu > 1e16:
            self.exhausted.add("lm")

    def cubic(self) -> None:
        """One trial of Newton's method with cubic regularization, as in `cubic_newton`."""
        g = self.jac.T @ self.r
        if self.spectrum is None:
            free = self._free(g)
            if free.size == 0:
                return
            h = (self.jac.T @ self.jac + self.curvature(self.x, self.r))[np.ix_(free, free)]
            try:
                eig, basis = np.linalg.eigh(h)
            except np.linalg.LinAlgError:
                eig = np.full(1, np.nan)
            if not np.all(np.isfinite(eig)):  # Levenberg-Marquardt goes on alone
                self.exhausted.add("cubic")
                return
            self.spectrum = (free, h, eig, basis, basis.T @ g[free])
            self.work += HESSIAN_WORK
        free, h, eig, basis, c = self.spectrum
        if self.sigma < 0.0:
            self.sigma = max(float(np.max(np.abs(eig))), 1e-300) / 30.0
        xn = self._moved(free, basis @ _cubic_step(eig, c, self.sigma))
        p = xn[free] - self.x[free]
        if float(np.max(np.abs(p))) < 1e-11:
            self.exhausted.add("cubic")
            return
        predicted = -(2.0 * float(p @ g[free]) + float(p @ h @ p))
        gain = self._lower(xn)
        if gain is None:
            self.sigma *= 4.0
            return
        rho = gain / predicted if predicted > 0.0 else 0.0
        self.sigma *= 0.3 if rho > 0.75 else (2.0 if rho < 0.25 else 1.0)

    def block(self, kind: str) -> float:
        """A block of steps of one kind; the decrease of log(cost) per unit of work."""
        work, f = self.work, self.f
        trial = self.lm if kind == "lm" else self.cubic
        while self.work < work + BLOCK_WORK and kind not in self.exhausted and self.f > 0.0:
            trial()
        return float(np.log(f / max(self.f, 1e-300))) / max(self.work - work, 1e-9) if f > 0.0 else 0.0


def adaptive_descent(
    res_jac: ResJac,
    curvature: Curvature,
    x0: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    *,
    max_work: float = 300.0,
    on_block: Callable[[str, float], None] | None = None,
) -> tuple[np.ndarray, float, float]:
    """Polish `x0` inside [lower, upper]; return (x, cost = r @ r, work in residual evaluations).

    Never worse than the start. `on_block(kind, rate)` reports each block, for tests and studies.
    """
    at = _Point(res_jac, curvature, np.asarray(x0, dtype=np.float64), np.asarray(lower, dtype=np.float64),
                np.asarray(upper, dtype=np.float64))
    if not np.isfinite(at.f):
        return at.x, at.f, at.work

    def block(kind: str) -> float:
        rate = at.block(kind)
        if on_block is not None:
            on_block(kind, rate)
        return rate

    rates = {"lm": block("lm"), "cubic": block("cubic")}
    kind = max(rates, key=lambda k: rates[k])
    reference = rates[kind]
    while at.work < max_work and len(at.exhausted) < 2 and at.f > 0.0:
        if kind in at.exhausted:
            kind = "cubic" if kind == "lm" else "lm"
        rate = block(kind)
        if rate < RETRY_FRACTION * reference:
            other = "cubic" if kind == "lm" else "lm"
            other_rate = block(other) if other not in at.exhausted else 0.0
            if max(rate, other_rate) < MIN_RATE:
                break
            if other_rate > rate:
                kind, rate = other, other_rate
            reference = rate
    return at.x, at.f, at.work
