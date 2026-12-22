"""DESIGN says whether its design is a local minimum of the merit, and proves it by the exact Hessian (2026-12-22)."""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_design_certificate import MAX_DISTANCE_NM, certify_local_minimum
from certus.core.certus_design_cost_context import DesignCostContext

WLS = np.linspace(420.0, 900.0, 97)


def _context(indices, *, k: float = 0.0, target: float = 0.5) -> DesignCostContext:
    points = len(WLS)
    return DesignCostContext(
        wls=WLS, mats_nk={}, n_sub=np.full(points, 1.52, dtype=np.complex128),
        n_front=np.ascontiguousarray(np.tile(np.array(indices, dtype=np.complex128) - 1j * k, (points, 1))),
        n_back=np.empty((points, 0), dtype=np.complex128), d_back=np.empty(0), has_back_calc=False,
        target_values=np.full(points, target), target_weights=np.ones(points))


def _cost(context: DesignCostContext, ep) -> float:
    from certus.core.certus_design_lm import lossless_least_squares
    from certus.physics.design_fast_kernels import prepare_normal_fast_context

    fast = prepare_normal_fast_context(wls=WLS, n_layers_T=context.n_front, n_sub=context.n_sub, has_back_calc=False,
                                       n_back_T=context.n_back, d_back=context.d_back)
    f, _c = lossless_least_squares(fast, ep, np.arange(len(ep)), context.target_values, context.target_weights)
    r, _j = f(np.asarray(ep, dtype=np.float64))
    return float(r @ r)


def _optimum(context: DesignCostContext, start, floor: float = 0.0) -> np.ndarray:
    """The minimum found by a solver that knows nothing of the certificate."""
    from scipy.optimize import minimize

    res = minimize(lambda x: 1e4 * _cost(context, x), start, method="L-BFGS-B", bounds=[(floor, 400.0)] * len(start),
                   options={"ftol": 1e-16, "gtol": 1e-10, "maxiter": 5000, "maxfun": 100000})
    return np.asarray(res.x)


HL6 = [2.35, 1.45] * 3
START = np.array([55.0, 95.0, 60.0, 90.0, 50.0, 110.0])


def test_an_optimum_found_by_another_solver_is_certified_and_no_neighbour_beats_it() -> None:
    context = _context(HL6)
    x = _optimum(context, START)
    certificate = certify_local_minimum(context, x, np.arange(6))
    assert certificate.certified is True, certificate
    assert certificate.distance_nm <= MAX_DISTANCE_NM
    rng = np.random.default_rng(0)
    here = _cost(context, x)
    steps = rng.standard_normal((300, 6))
    assert all(_cost(context, x + 0.5 * s / np.linalg.norm(s)) > here for s in steps)
    # the softest direction bounds from below what a move of 1 nm costs
    small = [(_cost(context, x + 0.05 * s / np.linalg.norm(s)) - here) / 0.05**2 for s in steps]
    assert min(small) > 0.5 * certificate.softest_curvature


def test_a_design_moved_by_a_tenth_of_a_nanometre_is_refused_with_its_distance() -> None:
    context = _context(HL6)
    x = _optimum(context, START)
    certificate = certify_local_minimum(context, x + np.array([0.1, 0, 0, 0, 0, 0]), np.arange(6))
    assert certificate.certified is False
    assert certificate.distance_nm == pytest.approx(0.1, rel=0.2)


def test_a_zero_slope_is_not_enough() -> None:
    """Two neighbouring layers of one material: only their sum matters, so the minimum is a line, not a point."""
    context = _context([2.35, 1.45, 1.45, 2.35])
    x = _optimum(context, np.array([55.0, 40.0, 50.0, 60.0]))
    certificate = certify_local_minimum(context, x, np.arange(4))
    assert certificate.certified is False
    assert "flat" in certificate.reason


def test_a_maximum_of_the_merit_is_refused() -> None:
    """One quarter-wave layer over a narrow band: the merit is stationary there, at a maximum when T must be high."""
    from scipy.optimize import minimize_scalar

    context = _context([2.35], target=1.0)
    worst = minimize_scalar(lambda d: -_cost(context, np.array([d])), bounds=(30.0, 90.0), method="bounded",
                            options={"xatol": 1e-10}).x
    certificate = certify_local_minimum(context, np.array([worst]), np.arange(1))
    assert certificate.certified is False


def test_a_layer_held_at_its_floor_does_not_prevent_the_certificate() -> None:
    context = _context(HL6)
    floors = np.full(6, 70.0)
    x = _optimum(context, np.maximum(START, 75.0), floor=70.0)
    assert np.any(x <= 70.0 + 1e-9)
    assert certify_local_minimum(context, x, np.arange(6), floors).certified is True
    assert certify_local_minimum(context, x, np.arange(6)).certified is False  # without the floor it would go down


def test_it_does_not_answer_where_it_has_no_exact_derivatives() -> None:
    context = _context(HL6, k=1e-5)  # a weak absorption counts: the fast kernels of the search would neglect it
    assert certify_local_minimum(context, START, np.arange(6)).certified is None
    assert certify_local_minimum(_context(HL6), START, np.empty(0, dtype=np.int64)).certified is None


def _oblique_configs(back: bool) -> list[dict]:
    """T must be 0.5 in s and in p at 45 degrees; the back is bare."""
    from types import SimpleNamespace

    from certus.core.certus_design_oblique_configs import attach_precomputed_targets, build_oblique_configs

    context = _context(HL6)
    targets = [SimpleNamespace(angle=45.0, pol=p, target_type="T", lmin=WLS[0], lmax=WLS[-1], tmin=0.5, tmax=0.5, w=1.0)
               for p in "sp"]
    configs = build_oblique_configs(WLS, targets, context.n_sub, context.n_front)
    attach_precomputed_targets(configs, has_back_calc=back, has_back_stack=False, n_back_T=None, d_back=None,
                               substrate_thickness_nm=1e6)
    return configs


@pytest.mark.parametrize("back", [False, True])
def test_at_oblique_incidence_an_optimum_is_certified_and_a_moved_design_refused(back) -> None:
    """The optimum comes from L-BFGS-B on the oblique cost of the worker, a kernel the certificate does not use."""
    from types import SimpleNamespace

    from scipy.optimize import minimize

    from certus.core.certus_design_certificate import certify_oblique_local_minimum
    from certus.core.certus_design_core import _design_compute_oblique_error_and_grad_analytic_common as cost_and_grad

    configs, idx = _oblique_configs(back), np.arange(6)
    app = SimpleNamespace(_oblique_configs=configs, _has_back_calc=back, _var_idx=idx)

    def scaled(x):
        cost, grad = cost_and_grad(app, np.ascontiguousarray(x))
        return 1e4 * cost, 1e4 * np.asarray(grad)

    x = minimize(scaled, START, jac=True, method="L-BFGS-B", bounds=[(5.0, 400.0)] * 6,
                 options={"ftol": 1e-16, "gtol": 1e-10, "maxiter": 5000}).x
    floors = np.full(6, 5.0)
    certificate = certify_oblique_local_minimum(configs, back, x, idx, floors)
    assert certificate.certified is True, certificate
    here = cost_and_grad(app, x)[0]
    steps = np.random.default_rng(0).standard_normal((200, 6))
    assert all(cost_and_grad(app, np.maximum(x + 0.5 * s / np.linalg.norm(s), 5.0))[0] >= here for s in steps)
    assert certify_oblique_local_minimum(configs, back, x + 0.1 * (x > 6.0), idx, floors).certified is False


def test_the_window_answers_at_oblique_incidence(qapp) -> None:
    from pathlib import Path

    from certus.ui.certus_design_ui import CertusDesignApp

    app = CertusDesignApp()
    app.load_config(str(Path(__file__).parents[2] / "example/example_design/JSON-design-oblique-example.json"))
    ep = np.array([550.0 / (4.0 * app._get_materials()[layer.mat].n4) for layer in app._get_front_stack()])
    certificate = app.optimization_manager.minimum_certificate(ep)
    assert certificate is not None
    assert certificate.certified is False  # the quarter-wave start of the example is no minimum
