"""The exact Hessian of DESIGN's merit and Newton's method with cubic regularization (2026-12-22).

They serve the adaptive descent of the memetic stage and the certificate of a local minimum. Synthetic stacks only, no
published design in this repository.
"""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_design_cubic import cubic_newton
from certus.core.certus_design_lm import build_memetic_polisher
from certus.physics.design_fast_gauss_newton import _res_jac_lossless_normal_kernel
from certus.physics.design_fast_hessian import lossless_normal_curvature
from certus.physics.design_fast_normal import compute_gradient_lossless_front_fast, prepare_normal_fast_context


def _stack(layers: int, wls: np.ndarray, *, back: bool = False):
    points = len(wls)
    n = np.array([2.35 if i % 2 == 0 else 1.45 for i in range(layers)], dtype=np.complex128)
    n_back = np.full((points, 1 if back else 0), 1.45, dtype=np.complex128)
    return prepare_normal_fast_context(
        wls=wls, n_layers_T=np.ascontiguousarray(np.tile(n, (points, 1))), n_sub=np.full(points, 1.52, dtype=np.complex128),
        has_back_calc=back, n_back_T=n_back, d_back=np.full(1 if back else 0, 90.0))


def _res_jac(ctx, tv, sw, idx, base):
    def f(x):
        ep = base.copy()
        ep[idx] = x
        r, j, _c = _res_jac_lossless_normal_kernel(
            ep, ctx["n_layers_real"], ctx["inv_n_layers_real"], ctx["n_sub_real"], ctx["k0_wls"],
            bool(ctx.get("has_back_calc", False)), ctx["rb_prime"], ctx["tb"], tv, sw, idx)
        return r, j

    def curvature(x, r):
        ep = base.copy()
        ep[idx] = x
        return lossless_normal_curvature(ep, ctx["n_layers_real"], ctx["n_sub_real"], ctx["k0_wls"],
                                         bool(ctx.get("has_back_calc", False)), ctx["rb_prime"], ctx["tb"], r, sw, idx)

    return f, curvature


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("layers", [1, 2, 9, 40])
def test_the_hessian_is_the_derivative_of_the_gradient(layers: int, back: bool) -> None:
    """J^T J + curvature against central differences of the gradient of the existing kernel, some layers held fixed."""
    wls = np.linspace(420.0, 900.0, 60)
    ctx = _stack(layers, wls, back=back)
    d = 85.0 * (1.0 + 0.4 * np.sin(1.7 * np.arange(layers)))
    idx = np.array([i for i in range(layers) if i % 5 != 3], dtype=np.int64)
    sw = np.sqrt(np.linspace(0.5, 1.5, 60) / 60.0)
    sw[7] = 0.0  # a point without weight
    f, curvature = _res_jac(ctx, np.full(60, 0.3), sw, idx, d)
    r, j = f(d[idx])
    hessian = j.T @ j + curvature(d[idx], r)
    h = 1e-4
    numeric = np.empty_like(hessian)
    for k in range(len(idx)):
        step = np.zeros(len(idx))
        step[k] = h
        (rp, jp), (rm, jm) = f(d[idx] + step), f(d[idx] - step)
        numeric[k] = (jp.T @ rp - jm.T @ rm) / (2.0 * h)
    assert np.max(np.abs(hessian - numeric)) < 1e-6 * np.max(np.abs(hessian))
    assert np.array_equal(hessian, hessian.T)


def test_it_reaches_a_minimum_where_levenberg_marquardt_still_crawls() -> None:
    """61 layers in a long flat valley (2026-12-22: 967 evaluations; Levenberg-Marquardt 1.2 % above after 3000)."""
    from certus.core.certus_design_lm import lm_nielsen

    layers, wls = 61, np.arange(400.0, 701.0, 1.5)
    ctx = _stack(layers, wls)
    n = np.where(np.arange(layers) % 2 == 0, 2.35, 1.45)
    ref = 550.0 / (4.0 * n) * (1.0 + 0.25 * np.sin(2.3 * np.arange(layers)))
    idx, sw = np.arange(layers, dtype=np.int64), np.full(len(wls), np.sqrt(1.0 / len(wls)))
    f0, _c = _res_jac(ctx, np.zeros(len(wls)), np.ones(len(wls)), idx, ref)
    target = f0(ref)[0] + 0.01 * np.sin(wls)  # not reachable exactly: the residuals stay, and so does their curvature
    f, curvature = _res_jac(ctx, target, sw, idx, ref)
    x0 = ref * (1.0 + 0.02 * np.cos(5.1 * np.arange(layers)))
    lo, hi = np.full(layers, 5.0), np.full(layers, 400.0)
    x, cost, evaluations = cubic_newton(f, curvature, x0, lo, hi, max_iter=3000)
    _x, cost_lm, _n = lm_nielsen(f, x0, lo, hi, max_iter=3000)
    assert evaluations < 3000
    assert cost < 0.995 * cost_lm
    r, j = f(x)
    assert np.max(np.abs(j.T @ r)[(x > lo) & (x < hi)]) < 1e-8 * np.max(np.abs(f(x0)[1].T @ f(x0)[0]))


def test_it_leaves_a_saddle_and_never_ends_worse_than_it_started() -> None:
    """At a saddle the gradient is zero and Gauss-Newton stays: the negative curvature shows the way down."""
    def f(x):  # cost (x^2 - 1)^2 + y^2, a saddle at (0, 0)
        return np.array([x[0] ** 2 - 1.0, x[1]]), np.array([[2.0 * x[0], 0.0], [0.0, 1.0]])

    def curvature(_x, r):
        return np.array([[2.0 * r[0], 0.0], [0.0, 0.0]])

    box = np.full(2, 5.0)
    x, cost, _n = cubic_newton(f, curvature, np.array([0.0, 0.3]), -box, box, max_iter=100)
    assert cost < 1e-20
    assert abs(x[0]) == pytest.approx(1.0)
    x, cost, _n = cubic_newton(f, curvature, np.array([0.2, 0.3]), np.array([-5.0, 0.1]), np.array([0.5, 5.0]), max_iter=100)
    assert x == pytest.approx([0.5, 0.1])


def test_the_polisher_of_the_memetic_stage_minimizes_the_merit_with_its_qwot_ceiling() -> None:
    wls = np.linspace(400.0, 1200.0, 161)
    layers = 12
    ctx = _stack(layers, wls)
    tv, tw, var = np.full(161, 0.5), np.ones(161), np.arange(layers, dtype=np.int64)

    def cost_and_grad(x):
        c, g = compute_gradient_lossless_front_fast(np.ascontiguousarray(x, dtype=np.float64), ctx["n_layers_real"],
                                                    ctx["inv_n_layers_real"], ctx["n_sub_real"], ctx["k0_wls"], tv, tw, var)
        return float(c), np.asarray(g, dtype=np.float64)

    x0 = 550.0 / (4.0 * np.where(var % 2 == 0, 2.35, 1.45)) * (1.0 + 0.3 * np.sin(var))
    q = 4.0 * np.where(var % 2 == 0, 2.35, 1.45) / 500.0
    bounds = np.column_stack((np.full(layers, 5.0), np.full(layers, 400.0)))

    def with_ceiling(x):
        c, g = cost_and_grad(x)
        excess = max(float(q @ x) - 9.0, 0.0)
        return c + 0.01 * excess**2, g + 0.02 * excess * q

    for fun, kw in ((cost_and_grad, {}), (with_ceiling, {"qwot_max": 9.0, "q_per_nm": q, "qwot_penalty": 0.01})):
        polisher, why = build_memetic_polisher(
            fun, fast_ctx=ctx, ep_full=x0, var_idx=var, tgt_vals=tv, tgt_weights=tw, bounds=bounds, min_d=5.0, probe=x0,
            **kw)
        assert polisher is not None, why
        x, cost = polisher(x0, 3000)
        assert cost == pytest.approx(fun(x)[0])
        assert cost < 0.1 * fun(x0)[0]
        assert np.all((x >= 5.0) & (x <= 400.0))


@pytest.mark.parametrize("absorbing", [False, True])
def test_a_worker_run_polishes_by_the_adaptive_descent_where_it_applies(qapp, monkeypatch, absorbing) -> None:
    """The whole path, from the configuration to the result; without the fast context, L-BFGS-B polishes."""
    from test_design_memetic_global_stage import _window_global_cfg

    import certus.core.certus_design_adaptive_descent as adaptive
    import certus.core.certus_design_lm as builder
    import certus.workers.certus_design_workers as design_workers

    calls = []
    real, real_build = adaptive.adaptive_descent, builder.build_memetic_polisher
    monkeypatch.setattr(adaptive, "adaptive_descent", lambda *a, **k: calls.append(1) or real(*a, **k))
    if absorbing:
        monkeypatch.setattr(builder, "build_memetic_polisher", lambda *a, **k: real_build(*a, **{**k, "fast_ctx": None}))
    finished = []
    worker = design_workers.OptimWorker(_window_global_cfg(qapp, monkeypatch, memetic_children=2, memetic_population=2))
    worker.signals.finished.connect(finished.append)
    worker.run()
    assert len(finished) == 1
    assert finished[0]["ok"]
    assert bool(calls) != absorbing
