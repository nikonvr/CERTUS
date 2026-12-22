"""Is this design a local minimum of its merit? A numerical proof, from the exact second derivatives (2026-12-22).

A smooth merit has a strict local minimum at a point when no thickness that is free to move changes it at first order,
when every move against a floor raises it, and when the Hessian of the free thicknesses is positive definite. The
design is first brought to the nearest such point by Newton's method; the certificate then says how far it was, in nm.

It says nothing of the global minimum: another valley may be deeper.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from certus.core.certus_design_cost_context import DesignCostContext

#: The design may lie this far (nm) from the exact minimum: far under what a deposition can hold.
MAX_DISTANCE_NM = 0.01
#: Newton evaluations allowed to reach the exact minimum: a design that needs more was not at one.
MAX_EVALUATIONS = 15
#: A curvature under this fraction of the largest one is not told from zero (the Hessian is exact to about 1e-12).
FLAT_CURVATURE_RTOL = 1e-10


@dataclass(frozen=True)
class MinimumCertificate:
    """``certified`` is None when the question was not asked: absorbing layers, or no thickness to vary."""

    certified: bool | None
    reason: str
    distance_nm: float | None = None
    softest_curvature: float | None = None  # rise of the squared RMSE per nm^2 along the softest direction


def certify_local_minimum(
    context: DesignCostContext, ep: Any, var_idx: Any, floors: Any = None,
) -> MinimumCertificate:
    """The certificate of the design `ep` (nm, layer 1 next to the substrate), its layers `var_idx` free above `floors`."""
    from certus.core.certus_design_lm import lossless_least_squares
    from certus.physics.design_fast_kernels import prepare_normal_fast_context

    ep = np.asarray(ep, dtype=np.float64)
    idx = np.asarray(var_idx, dtype=np.int64)
    if idx.size == 0:
        return MinimumCertificate(None, "no layer is free to vary")
    values, weights = context.normal_targets()
    fast = prepare_normal_fast_context(
        wls=context.wls, n_layers_T=context.n_front, n_sub=context.n_sub, has_back_calc=context.has_back_calc,
        n_back_T=context.n_back, d_back=context.d_back, k_real_threshold=1e-14,  # a weak absorption is not neglected here
        substrate_thickness_nm=context.substrate_thickness_nm)
    problem = None
    if fast is not None and fast.get("use_real_approx"):
        problem = lossless_least_squares(fast, ep, idx, values, weights)
    return _certify(problem, ep, idx, floors)


def certify_oblique_local_minimum(
    oblique_configs: list[dict], has_back: bool, ep: Any, var_idx: Any, floors: Any = None,
) -> MinimumCertificate:
    """The same certificate for the merit of an oblique run (`certus_design_oblique_configs`, optics precomputed)."""
    from certus.core.certus_design_lm import lossless_oblique_least_squares

    ep = np.asarray(ep, dtype=np.float64)
    idx = np.asarray(var_idx, dtype=np.int64)
    if idx.size == 0:
        return MinimumCertificate(None, "no layer is free to vary")
    return _certify(lossless_oblique_least_squares(oblique_configs, has_back, ep, idx), ep, idx, floors)


def _certify(problem: Any, ep: np.ndarray, idx: np.ndarray, floors: Any) -> MinimumCertificate:
    """The certificate itself, from the residuals, their Jacobian and the curvature of the merit."""
    from certus.core.certus_design_cubic import cubic_newton

    if problem is None:
        return MinimumCertificate(None, "exact second derivatives need layers and a substrate without absorption")
    res_jac, curvature = problem

    x0 = ep[idx]
    low = np.zeros(len(idx)) if floors is None else np.minimum(np.asarray(floors, dtype=np.float64)[idx], x0)
    x, _cost, _n = cubic_newton(res_jac, curvature, x0, low, np.full(len(idx), np.inf), max_iter=MAX_EVALUATIONS)
    distance = float(np.max(np.abs(x - x0)))
    if distance > MAX_DISTANCE_NM:
        return MinimumCertificate(False, f"the merit still falls when the layers move by {distance:.3g} nm", distance)
    r, jac = res_jac(x)
    gradient = jac.T @ r
    free = np.flatnonzero(~((x <= low + 1e-12) & (gradient > 0.0)))
    if free.size == 0:
        return MinimumCertificate(True, "every layer is held at its floor", distance)
    eig, basis = np.linalg.eigh((jac.T @ jac + curvature(x, r))[np.ix_(free, free)])
    if eig[0] < -FLAT_CURVATURE_RTOL * np.max(np.abs(eig)):
        return MinimumCertificate(False, "the merit falls along one direction: this is a saddle", distance)
    if eig[0] <= FLAT_CURVATURE_RTOL * eig[-1]:
        return MinimumCertificate(False, "the merit is flat along one direction: the minimum is not isolated", distance)
    remaining = float(np.max(np.abs(basis @ ((basis.T @ gradient[free]) / eig))))
    if remaining > MAX_DISTANCE_NM:
        return MinimumCertificate(False, f"the exact minimum is still {remaining:.3g} nm away", remaining)
    return MinimumCertificate(True, "zero slope and positive curvature in every direction", max(distance, remaining),
                              float(eig[0]))
