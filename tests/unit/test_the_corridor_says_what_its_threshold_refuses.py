"""Thickness corridor of INDEX SPLINE: the interval that is shown can hold thicknesses that the threshold refuses.

The walks keep their first three steps on each side whatever the threshold says. On a film whose thickness is well
determined, the interval shown is then +/- 1.5 nm (three steps of 0.5 nm) when the threshold accepts about 0.5 nm at most.
Since 2026-12-22 the corridor gives the accepted interval too, and warns.
"""

from __future__ import annotations

import logging

import numpy as np
import pytest
from scipy.optimize import minimize
from test_the_likelihood_ratio_refit_follows_the_chi2 import BOUNDS, KNOTS, LAM, LNK_TRUE, N_TRUE, _config

from certus.spline.certus_corridor_config import ProfileCorridorConfig
from certus.spline.spline_objective import SplinePWLObjective, nk_from_x_pwlnk, spectral_mse_rmse_masked_from_nk
from certus.spline.spline_profile_corridors import compute_profiled_corridors_by_d


@pytest.fixture(scope="module")
def film() -> tuple:
    cfg = _config()
    objective = SplinePWLObjective(cfg.replace(spline_pure_spectral_objective=True), KNOTS)
    best = minimize(
        objective.cost_and_grad,
        np.concatenate(([430.0], N_TRUE, LNK_TRUE)),
        jac=True,
        method="L-BFGS-B",
        bounds=[(350.0, 520.0), *(tuple(b) for b in BOUNDS)],
        options={"maxfun": 9000, "maxiter": 9000, "ftol": 1e-15, "gtol": 1e-13},
    ).x
    n, k = nk_from_x_pwlnk(best, LAM, KNOTS, cfg.k_clip_lo, cfg.k_clip_hi, sig_pre=1.0 / LAM, n_mono_band_nm=None, profile_interp="smooth")
    mse, rmse = spectral_mse_rmse_masked_from_nk(cfg, {}, LAM, n, k, best[0])
    base = {"x": best, "sigma_knots": KNOTS, "n_nodes_physical": best[1:6], "L_nodes": best[6:], "n_lam": n, "k_lam": k}
    return cfg, base | {"d_nm": float(best[0]), "rmse": float(rmse), "mse": float(mse)}


@pytest.mark.parametrize("mode", ["alpha", "lr"])
def test_the_accepted_interval_is_given_next_to_the_one_shown(film, monkeypatch, mode) -> None:
    cfg, base = film
    messages: list[str] = []
    listener = logging.Handler(logging.WARNING)
    listener.emit = lambda record: messages.append(record.getMessage())
    logger = logging.getLogger("CERTUS")
    monkeypatch.setattr(logger, "level", logging.WARNING)
    logger.addHandler(listener)
    try:
        settings = {"mode": "lr", "sigma_t": 0.001, "refine_tol_nm": 0.01} if mode == "lr" else {"rmse_threshold_mode": "abs_delta_adaptive"}
        out = compute_profiled_corridors_by_d(cfg, base, pconf=ProfileCorridorConfig(**settings), log_coaching=False)
    finally:
        logger.removeHandler(listener)

    d, accepted = out["profile_d_values_nm"], out["profile_d_accepted"]
    if mode == "lr":
        chi2 = out["profile_d_chi2_values"]
        meets = chi2 <= np.nanmin(chi2) + out["profile_d_lr_delta_chi2"]
    else:
        meets = out["profile_d_rmse_values"] <= out["profile_d_rmse_thresh"]
    np.testing.assert_array_equal(accepted, meets)
    assert not accepted.all(), "the film is well determined: some of the kept steps are refused"

    low, high = out["profile_d_interval_accepted_nm"]
    shown = out["profile_d_interval_nm"]
    assert shown[0] < low <= base["d_nm"] <= high < shown[1]
    assert (low, high) == (d[accepted].min(), d[accepted].max())
    warning = next(m for m in messages if "that the threshold refuses" in m)
    assert f"[{low:.3f}, {high:.3f}] nm" in warning
