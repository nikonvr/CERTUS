"""DESIGN's descent chooses its own step, Levenberg-Marquardt or Newton with the exact Hessian (2026-12-22)."""

from __future__ import annotations

import numpy as np
import pytest
from test_design_cubic_newton_polisher import _res_jac, _stack

from certus.core.certus_design_adaptive_descent import adaptive_descent
from certus.core.certus_design_cubic import cubic_newton
from certus.core.certus_design_lm import lm_nielsen

WLS = np.linspace(420.0, 900.0, 97)


def _filter(layers: int = 24):
    """A long-pass filter that its layers cannot reach: the residuals stay."""
    ctx = _stack(layers, WLS)
    idx = np.arange(layers, dtype=np.int64)
    weights = np.full(len(WLS), np.sqrt(1.0 / len(WLS)))
    return _res_jac(ctx, np.where(WLS > 650.0, 1.0, 0.0), weights, idx, np.full(layers, 80.0))


def test_it_uses_both_steps_and_ends_at_most_a_little_above_the_better_one() -> None:
    f, curvature = _filter()
    lo, hi = np.zeros(24), np.full(24, 400.0)
    logs = {"adaptive": [], "lm": [], "cubic": []}
    kinds: set[str] = set()
    for seed in range(12):
        x0 = np.random.default_rng(seed).uniform(20.0, 110.0, 24)
        _x, cost, work = adaptive_descent(f, curvature, x0, lo, hi, on_block=lambda k, _r: kinds.add(k))
        assert work < 300.0 + 2 * 13.0  # the last block and its rival may end past the limit
        logs["adaptive"].append(np.log(cost))
        logs["lm"].append(np.log(lm_nielsen(f, x0, lo, hi, max_iter=300)[1]))
        logs["cubic"].append(np.log(cubic_newton(f, curvature, x0, lo, hi, max_iter=100)[1]))  # the same work
    assert kinds == {"lm", "cubic"}
    mean = {k: float(np.mean(v)) for k, v in logs.items()}
    assert mean["adaptive"] < min(mean["lm"], mean["cubic"]) + 0.1, mean


def test_the_same_start_gives_the_same_bits_and_never_a_worse_design() -> None:
    f, curvature = _filter()
    lo, hi = np.full(24, 30.0), np.full(24, 120.0)
    x0 = np.random.default_rng(3).uniform(0.0, 150.0, 24)
    a, b = (adaptive_descent(f, curvature, x0, lo, hi) for _ in range(2))
    assert np.array_equal(a[0], b[0])
    assert a[1:] == b[1:]
    assert np.all((a[0] >= lo) & (a[0] <= hi))
    start = f(np.clip(x0, lo, hi))[0]
    assert a[1] <= float(start @ start)


def test_it_leaves_a_saddle_and_stops_at_a_minimum() -> None:
    def f(x):
        return np.array([x[0] ** 2 - 1.0, x[1]]), np.array([[2.0 * x[0], 0.0], [0.0, 1.0]])

    box = np.full(2, 5.0)
    x, cost, work = adaptive_descent(f, lambda _x, r: np.diag([2.0 * r[0], 0.0]), np.array([0.0, 0.3]), -box, box)
    assert cost < 1e-20
    assert abs(x[0]) == pytest.approx(1.0)
    assert work < 100.0


def test_a_corner_that_holds_every_layer_ends_at_once() -> None:
    def f(x):
        return x + 1.0, np.eye(2)

    x, _cost, work = adaptive_descent(f, lambda _x, _r: np.zeros((2, 2)), np.zeros(2), np.zeros(2), np.ones(2))
    assert np.array_equal(x, np.zeros(2))
    assert work == 1.0


def test_a_layer_without_effect_or_a_hessian_out_of_range_does_not_stop_the_descent() -> None:
    """Seen on 2026-12-22 in the study: a layer near zero can make the damped matrix singular."""
    def f(x):  # the second unknown has no effect: J^T J is singular, and its damping is almost nothing
        return np.array([x[0] - 2.0]), np.array([[1.0, 0.0]])

    box = np.full(2, 5.0)
    x, cost, _w = adaptive_descent(f, lambda _x, _r: np.zeros((2, 2)), np.zeros(2), -box, box)
    assert cost < 1e-20
    assert x[0] == pytest.approx(2.0)
    x, cost, _w = adaptive_descent(f, lambda _x, _r: np.full((2, 2), np.nan), np.zeros(2), -box, box)
    assert cost < 1e-20
