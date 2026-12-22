"""The adaptive cubic B-spline of the substrate index: few knot sites, moved then merged as long as the fit holds."""

from __future__ import annotations

__lazy_modules__ = ["scipy", "scipy.interpolate", "scipy.optimize"]  # loaded at their first use, not when a window opens (PEP 810)

from typing import Any

import numpy as np
from scipy.interpolate import make_lsq_spline
from scipy.optimize import minimize

from certus.core.certus_substrate_index_tools import (
    _index_spline_ensure_strictly_increasing,
    _index_spline_merge_closest_knot_pair,
    logger,
)

BSPLINE_K = 3
MIN_KNOT_DIST_UM = 0.05
_MARGIN_UM = max(0.5 * MIN_KNOT_DIST_UM, 1.0e-9)
_REFUSED = 1e6  # cost of a knot set that gives no spline


class AdaptiveBspline:
    """Weighted least squares on (wl_um, y, w), wavelengths strictly increasing, with the two ends as fixed knots."""

    def __init__(self, wl_um: np.ndarray, y: np.ndarray, w: np.ndarray) -> None:
        self.wl_um, self.y, self.w = wl_um, y, w
        self.lo = float(wl_um[0])
        self.hi = float(wl_um[-1])

    def fit(self, interior_um: np.ndarray) -> tuple[Any, float]:
        """The spline of these interior knots and its RMSE, or (None, nan)."""
        inter = np.asarray(interior_um, dtype=np.float64).ravel()
        inter = np.sort(inter[(inter > self.lo) & (inter < self.hi)])
        if inter.size > 0:
            inter = np.clip(inter, self.lo + _MARGIN_UM, self.hi - _MARGIN_UM)
            inter = _index_spline_ensure_strictly_increasing(inter, min_gap=max(1e-9, 0.25 * MIN_KNOT_DIST_UM))
            inter = inter[(inter > self.lo) & (inter < self.hi)]
        ends = BSPLINE_K + 1
        t_full = np.concatenate(([self.lo] * ends, inter, [self.hi] * ends), dtype=np.float64)
        try:
            spl = make_lsq_spline(self.wl_um, self.y, t_full, k=BSPLINE_K, w=self.w, check_finite=True)
        except (ValueError, TypeError):
            return None, float("nan")
        return spl, float(np.sqrt(np.mean((spl(self.wl_um) - self.y) ** 2)))

    def pinned(self, knots: np.ndarray, min_gap: float) -> np.ndarray:
        """These knots strictly increasing, their two ends on those of the data."""
        knots = _index_spline_ensure_strictly_increasing(knots, min_gap=min_gap)
        knots[0] = self.lo
        knots[-1] = self.hi
        return knots

    def _knots_from_interior(self, interior: np.ndarray) -> np.ndarray | None:
        """The whole knot set, or None when two knots are too close."""
        inter = np.sort(np.clip(np.asarray(interior, dtype=np.float64), self.lo + _MARGIN_UM, self.hi - _MARGIN_UM))
        knots = self.pinned(np.concatenate(([self.lo], inter, [self.hi])), max(1e-9, 0.1 * MIN_KNOT_DIST_UM))
        return None if np.any(np.diff(knots) < 0.5 * MIN_KNOT_DIST_UM) else knots

    def _cost(self, interior: np.ndarray) -> float:
        knots = self._knots_from_interior(interior)
        if knots is None:
            return _REFUSED
        spl, rmse = self.fit(knots[1:-1])
        return float(rmse) if spl is not None and np.isfinite(rmse) else _REFUSED

    def move_knots(self, knots: np.ndarray, rmse: float) -> tuple[np.ndarray, float]:
        """The interior knots moved to the smallest RMSE, their number fixed; as they were when nothing is gained."""
        lo_b, hi_b = self.lo + _MARGIN_UM, self.hi - _MARGIN_UM
        if knots.size <= 2 or hi_b <= lo_b + 1.0e-12:
            return knots.copy(), rmse
        try:
            res = minimize(
                self._cost,
                np.clip(knots[1:-1].copy(), lo_b, hi_b),
                method="L-BFGS-B",
                bounds=[(lo_b, hi_b)] * (int(knots.size) - 2),
                options={"maxiter": 120, "ftol": 1e-14},
            )
            moved = self._knots_from_interior(res.x) if np.isfinite(res.fun) else None
            if moved is not None:
                spl, rmse_moved = self.fit(moved[1:-1])
                if spl is not None and np.isfinite(rmse_moved) and rmse_moved < rmse - 1.0e-15:
                    logger.info("B-spline spline: knot optimization \u2192 rmse_fit=%.6g (was %.6g).", rmse_moved, rmse)
                    return moved, rmse_moved
        except (ValueError, TypeError, RuntimeError, AttributeError, KeyError, IndexError, FileNotFoundError):
            logger.debug("B-spline spline: knot optimization failed, knots kept.", exc_info=True)
        return knots.copy(), rmse

    def merge_knots(
        self, knots: np.ndarray, values: np.ndarray, rmse: float, min_sites: int, max_ratio: float
    ) -> tuple[np.ndarray, float]:
        """The two closest sites merged again and again, as long as no merge raises the RMSE by more than `max_ratio`."""
        while len(knots) > min_sites:
            lam_try, n_try = _index_spline_merge_closest_knot_pair(knots, values)
            lam_try = self.pinned(lam_try, 1e-9)
            if np.any(np.diff(lam_try) < 0.5 * MIN_KNOT_DIST_UM):
                logger.info("B-spline spline: reduction stop (knot spacing < %.3f m).", 0.5 * MIN_KNOT_DIST_UM)
                break
            spl_new, rmse_new = self.fit(lam_try[1:-1])
            if spl_new is None or not np.isfinite(rmse_new):
                logger.info("B-spline spline: merge impossible (LSQ).")
                break
            if (rmse_new**2) > (max_ratio**2) * float(rmse**2):
                logger.info(
                    "B-spline spline: merge rejected (RMSE %.6g, ref %.6g, max ratio %.2f). Keeping K=%d.",
                    rmse_new,
                    float(np.sqrt(float(rmse**2))),
                    max_ratio,
                    len(knots),
                )
                break
            knots, values, rmse = lam_try, n_try, rmse_new
            logger.info("B-spline spline: reduction accepted \u2192 K=%d sites | rmse_fit=%.6g.", len(knots), rmse)
        return knots, rmse


def sorted_unique_samples(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The samples by increasing x; those at the same x become their weighted mean, with the sum of their weights."""
    xf, yf, wf = (np.asarray(a, dtype=np.float64).copy() for a in (x, y, w))
    o = np.argsort(xf)
    xf, yf, wf = xf[o], yf[o], wf[o]
    if np.any(np.diff(xf) <= 0.0):
        ux, inv = np.unique(xf, return_inverse=True)
        sum_w = np.bincount(inv, weights=wf)
        sum_yw = np.bincount(inv, weights=yf * wf)
        return ux, sum_yw / np.maximum(sum_w, 1.0e-30), sum_w
    return xf, yf, wf
