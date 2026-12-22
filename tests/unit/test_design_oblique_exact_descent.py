"""DESIGN's memetic stage descends with exact derivatives at oblique incidence too, for stacks without absorption (2026-12-22)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from certus.core.certus_design_core import _design_compute_oblique_error_and_grad_analytic_common
from certus.physics.design_fast_oblique import precompute_oblique_optical_terms

EXAMPLE = Path(__file__).resolve().parents[2] / "example" / "example_design" / "JSON-design-oblique-example.json"
LAYERS = 9
WLS = np.linspace(450.0, 700.0, 26)


def _app(*, back: bool = False, k: float = 0.0, idx: np.ndarray | None = None) -> SimpleNamespace:
    """The part of the worker the oblique cost reads: R and T targets, in s and p, at 0, 45 and 60 degrees."""
    n = np.where(np.arange(LAYERS) % 2 == 0, 2.35, 1.45) - 1j * k
    configs = []
    for angle, s_pol, reflect, value, weight in ((45.0, True, False, 0.5, 1.0), (45.0, False, True, 0.4, 2.0),
                                                 (60.0, False, False, 0.7, 0.5), (0.0, True, True, 0.1, 1.0)):
        pre = precompute_oblique_optical_terms(
            wls=WLS, n_layers_T=np.tile(n, (len(WLS), 1)), n_sub=np.full(len(WLS), 1.52 + 0j), angle_deg=angle, is_s_pol=s_pol,
            has_back_calc=back)
        weights = np.linspace(0.5, 1.5, len(WLS)) * weight
        weights[3] = 0.0
        configs.append({"precomputed_targets": [None, {"pre": pre, "tgt_vals": np.full(len(WLS), value), "tgt_w": weights,
                                                       "is_reflectance": reflect}]})
    return SimpleNamespace(_oblique_configs=configs, _has_back_calc=back,
                           _var_idx=np.arange(LAYERS) if idx is None else idx)


@pytest.mark.parametrize("back", [False, True])
def test_residuals_jacobian_and_hessian_are_those_of_the_oblique_cost(back: bool) -> None:
    from certus.core.certus_design_lm import lossless_oblique_least_squares

    idx = np.array([0, 1, 3, 4, 6, 8], dtype=np.int64)
    app = _app(back=back, idx=idx)
    ep = 95.0 * (1.0 + 0.4 * np.sin(1.7 * np.arange(LAYERS)))
    problem = lossless_oblique_least_squares(app._oblique_configs, back, ep, idx)
    assert problem is not None
    res_jac, curvature = problem

    def cost_and_grad(x):
        full = ep.copy()
        full[idx] = x
        return _design_compute_oblique_error_and_grad_analytic_common(app, full)

    x = ep[idx]
    r, jac = res_jac(x)
    cost, grad = cost_and_grad(x)
    assert float(r @ r) == pytest.approx(cost, rel=1e-12)
    assert np.allclose(2.0 * jac.T @ r, grad, rtol=1e-9, atol=1e-12)
    half_hessian = jac.T @ jac + curvature(x, r)
    h = 1e-4
    numeric = np.array([(cost_and_grad(x + h * e)[1] - cost_and_grad(x - h * e)[1]) / (4.0 * h) for e in np.eye(len(idx))])
    assert np.max(np.abs(half_hessian - numeric)) < 1e-6 * np.max(np.abs(half_hessian))


def test_an_absorbing_layer_or_a_missing_precomputation_leaves_it_to_lbfgs() -> None:
    from certus.core.certus_design_lm import lossless_oblique_least_squares

    ep, idx = np.full(LAYERS, 90.0), np.arange(LAYERS)
    assert lossless_oblique_least_squares(_app(k=0.01)._oblique_configs, False, ep, idx) is None
    assert lossless_oblique_least_squares([{"targets": []}], False, ep, idx) is None
    assert lossless_oblique_least_squares([], False, ep, idx) is None


def test_a_worker_run_at_oblique_incidence_uses_the_exact_descent(qapp, monkeypatch) -> None:
    """The path of the window: the oblique example of the repository, a short search."""
    from test_design_memetic_global_stage import _window_global_cfg

    import certus.core.certus_design_adaptive_descent as adaptive
    import certus.workers.certus_design_workers as design_workers

    calls = []
    real = adaptive.adaptive_descent
    monkeypatch.setattr(adaptive, "adaptive_descent", lambda *a, **k: calls.append(1) or real(*a, **k))
    cfg = _window_global_cfg(qapp, monkeypatch, config_path=EXAMPLE, memetic_children=2, memetic_population=2)
    assert cfg["oblique_mode"] is True
    finished = []
    worker = design_workers.OptimWorker(cfg)
    worker.signals.finished.connect(finished.append)
    worker.run()
    assert len(finished) == 1
    assert finished[0]["ok"]
    assert calls
