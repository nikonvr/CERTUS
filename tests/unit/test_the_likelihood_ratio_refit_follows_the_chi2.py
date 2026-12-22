"""Refit of n and ln k at a fixed thickness, behind the thickness corridors of INDEX SPLINE (`_fit_nodes_at_fixed_d`).

In likelihood ratio mode the refit minimises chi2, but until 2026-12-22 L-BFGS-B received the derivative of the mean
square error, about 1e5 times too small for sigma = 0.002: it stopped after 2 to 5 iterations. From a start away
from the optimum, chi2 came out several times too large (28.8 for 9.6, 867 for 280). A corridor walks from neighbour to
neighbour, so it suffered less: on the film below, its 95 % limits moved from 0.523 and 0.527 nm to 0.544 and 0.541 nm.

Two neighbours are checked here too: the refit crashed when the seed gate was off, and dropped a channel from chi2
without a word when the noise given for it had another size than the measurement.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.optimize import approx_fprime

from certus.spline import certus_corridor_fitter as fitter
from certus.spline.certus_corridor_utils import _chi2_masked_constant_sigma
from certus.spline.certus_index_spline_config import SplineOptConfig
from certus.spline.certus_index_spline_core import _reflectance_absolute_backside_from_nk
from certus.spline.spline_objective import nk_from_x_pwlnk
from certus.utils.certus_index_utils import (
    DataType,
    _ratio_theoretical_from_nk,
    _reflectance_ratio_theoretical_from_nk,
    _transmittance_absolute_from_nk,
)

LAM = np.linspace(420.0, 1600.0, 60)
SUBSTRATE = np.full(LAM.size, 1.52)
KNOTS = np.linspace(1.0 / LAM.max(), 1.0 / LAM.min(), 5)
N_TRUE = 1.92 + 0.10 * np.linspace(0.0, 1.0, 5) ** 2
LNK_TRUE = np.log(1e-4 + 4e-3 * np.linspace(0.0, 1.0, 5) ** 3)
BOUNDS = np.array([[1.5, 2.5]] * 5 + [[-12.0, 0.0]] * 5)
START = np.concatenate((N_TRUE + 0.02, LNK_TRUE + 0.02))
SIGMA = 0.002


def _config(data_type: DataType = DataType.TRANSMISSION, ratio: bool = False, reg: float = 1e-3, weights=(1.0, 1.0)) -> SplineOptConfig:
    n, k = nk_from_x_pwlnk(np.concatenate(([430.0], N_TRUE, LNK_TRUE)), LAM, KNOTS, 1e-5, 1.0, sig_pre=1.0 / LAM, n_mono_band_nm=None, profile_interp="smooth")
    noise = np.random.default_rng(1).normal(0.0, 0.001, (2, LAM.size))
    t_of = _ratio_theoretical_from_nk if ratio else _transmittance_absolute_from_nk
    r_of = _reflectance_ratio_theoretical_from_nk if ratio else _reflectance_absolute_backside_from_nk
    return SplineOptConfig(
        lam_nm=LAM,
        t_exp=t_of(LAM, n, k, 430.0, SUBSTRATE) + noise[0],
        r_exp=None if data_type is DataType.TRANSMISSION else r_of(LAM, n, k, 430.0, SUBSTRATE) + noise[1],
        n_sub=SUBSTRATE,
        data_type=data_type,
        n_seg=4,
        d_lo=350.0,
        d_hi=520.0,
        weight_t=weights[0],
        weight_r=weights[1],
        substrate_name="test",
        t_is_ratio=ratio,
        lnk_spline_reg_weight=reg,
    )


def _refit(cfg: SplineOptConfig, d: float = 440.0, **more) -> dict:
    more = {"use_lr": True, "sig_t": SIGMA, "sig_r": SIGMA, "maxfun": 4000} | more
    return fitter._fit_nodes_at_fixed_d(cfg, KNOTS, d, START, BOUNDS, **more)


VARYING = SIGMA * (1.0 + np.linspace(0.0, 1.0, LAM.size))
DERIVATIVES = {
    "t": ({}, {}),
    "t_varying_noise": ({}, {"sigma_t_f": VARYING}),
    "t_ratio_no_reg": ({"ratio": True, "reg": 0.0}, {}),
    "r": ({"data_type": DataType.REFLECTION}, {}),
    "both_two_noises_two_weights": ({"data_type": DataType.BOTH, "weights": (0.7, 1.6)}, {"sig_r": 3.0 * SIGMA}),
    "both_ratio_varying_noise": ({"data_type": DataType.BOTH, "ratio": True}, {"sigma_t_f": VARYING, "sigma_r_f": VARYING[::-1]}),
}


@pytest.mark.parametrize("case", DERIVATIVES)
def test_the_optimiser_receives_the_derivative_of_the_chi2_it_minimises(monkeypatch, case) -> None:
    seen: dict = {}

    def spy(fun, x0, **options):
        seen.update(fun=fun, jac=options["jac"])
        return real(fun, x0, **options)

    real = fitter.minimize
    monkeypatch.setattr(fitter, "minimize", spy)
    of_config, of_refit = DERIVATIVES[case]
    _refit(_config(**of_config), maxfun=300, **of_refit)
    given = seen["jac"](START)
    measured = approx_fprime(START, seen["fun"], 1e-7)
    np.testing.assert_allclose(given, measured, rtol=2e-3, atol=2e-4 * np.abs(measured).max())


@pytest.mark.parametrize("d", [430.0, 440.0])
def test_the_refit_reaches_the_chi2_that_a_search_without_derivative_finds(monkeypatch, d) -> None:
    cfg = _config()
    found = _refit(cfg, d)

    real = fitter.minimize
    monkeypatch.setattr(fitter, "minimize", lambda fun, x0, **options: real(fun, x0, **(options | {"jac": None})))
    reference = _refit(cfg, d)
    assert found["mse_objective"] <= 1.02 * reference["mse_objective"]


def test_the_chi2_of_the_refit_is_the_one_the_corridor_reads() -> None:
    cfg = _config(DataType.BOTH, reg=0.0)
    found = _refit(cfg, sigma_t_f=VARYING, sig_r=2.0 * SIGMA)
    read = _chi2_masked_constant_sigma(cfg, sigma_t=SIGMA, sigma_r=2.0 * SIGMA, n_lam_full=found["n_lam"], k_lam_full=found["k_lam"], d_nm=440.0, sigma_t_f=VARYING)
    assert found["mse_objective"] == read


def test_a_noise_of_another_size_gives_no_refit_rather_than_a_chi2_without_its_channel() -> None:
    assert _refit(_config(), sigma_t_f=np.full(3, SIGMA)) is None
    assert _refit(_config(DataType.BOTH), sigma_r_f=np.full(3, SIGMA)) is None


@pytest.mark.parametrize("use_lr", [False, True])
def test_the_refit_runs_with_the_seed_gate_off(use_lr) -> None:
    found = _refit(_config(), use_lr=use_lr, keep_nominal_seed_if_refit_worse=False)
    assert found["seed_keep_rule"] == "disabled"
    assert not found["seed_kept_over_refit"]
