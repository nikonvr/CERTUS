"""The polish of the three-pole Sellmeier fit is given the derivative of the curve it moves.

Found on 2026-12-22 by comparing every derivative handed to scipy with a central difference. Two errors:
- `sellmeier_2poles_const_eval` floors its denominators, so a pole beyond a wavelength no longer moves the curve there;
  the derivative kept the formula of the free denominator, divided by the floor squared (about 1e24 instead of 0);
- with the poles in logarithm (the "ln(Li)" option), the derivative of the curve was the one in L, not in ln L.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from certus.core import certus_substrate_sellmeier as sellmeier
from certus.core.certus_substrate_sellmeier import (
    _sellmeier_2poles_param_bounds,
    _sellmeier_param_reparam_helpers,
    _sellmeier_polish_helpers,
)

WL_UM = np.linspace(0.38, 1.1, 60)
N_DATA = 1.5 + 0.004 / WL_UM**2
UV_POLES = np.array([1.1, 0.7, 0.08, 0.3, 0.14, 0.2, 0.2])
POLE_IN_THE_WINDOW = np.array([1.1, 0.7, 0.08, 0.3, 0.14, 0.0, 0.7])  # floored below 0.7 um, free above
POLE_BEYOND = np.array([1.1, 0.7, 0.08, 0.3, 0.14, 1.0e-16, 8.0])  # floored everywhere
CLOSE_POLES = np.array([1.1, 0.7, 0.08, 0.3, 0.085, 0.2, 0.2])  # the separation penalty is on


def _jacobians(p, log_poles):
    _bq, p_from_q, q_from_p, _lo, _hi = _sellmeier_param_reparam_helpers(_sellmeier_2poles_param_bounds(0.38), log_poles)
    residuals, jacobian = _sellmeier_polish_helpers(p_from_q, WL_UM, N_DATA, np.ones(WL_UM.size), log_poles)
    q = q_from_p(p)
    numeric = np.empty((WL_UM.size + 1, 7))
    for i in range(7):
        h = 1e-20 if i == 5 and p[5] < 1e-10 else 1e-6  # the strength of a floored pole is multiplied by about 1e15
        up, down = q.copy(), q.copy()
        up[i] += h
        down[i] -= 0.0 if p[i] == 0.0 else h
        numeric[:, i] = (residuals(up) - residuals(down)) / (up[i] - down[i])
    return jacobian(q), numeric


@pytest.mark.parametrize("log_poles", [False, True], ids=["poles in L", "poles in ln L"])
@pytest.mark.parametrize("p", [UV_POLES, POLE_BEYOND, CLOSE_POLES], ids=["UV poles", "pole beyond", "close poles"])
def test_the_derivative_is_the_one_of_the_residuals(p, log_poles):
    given, numeric = _jacobians(p, log_poles)

    size = np.linalg.norm(numeric, axis=0)
    assert np.all(np.linalg.norm(given - numeric, axis=0) <= 1e-4 * np.maximum(size, 1.0))


@pytest.mark.parametrize("log_poles", [False, True], ids=["poles in L", "poles in ln L"])
def test_a_floored_denominator_does_not_move_with_its_pole(log_poles):
    p = POLE_IN_THE_WINDOW.copy()
    p[5] = 1.0e-16
    given, _numeric = _jacobians(p, log_poles)

    floored = np.append(WL_UM < 0.7, False)
    assert np.all(given[floored, 6] == 0.0)


def test_a_polish_that_ends_worse_is_not_kept(monkeypatch):
    """The polish first moves the parameters off their bounds; a floored pole then sends the curve far away.

    The band check gives such a polish up when the solution before it was in the band, not when both are out of it:
    3 fits of 150 kept the worse one (2026-12-22, silica between 1 and 5 um: cost 2.3e5 before, 4.6e8 after). Here the
    band refuses both, and the polish raises the constant term.
    """
    curves = []
    wl_nm = 1000.0 * WL_UM
    wl_um = wl_nm / 1000.0  # as the fit computes it: 2 of the 60 values are one rounding away from WL_UM
    real_polish = sellmeier.least_squares

    def worse_polish(fun, x0, **options):
        if "f_scale" not in options:
            return real_polish(fun, x0, **options)
        x = np.asarray(x0, dtype=float).copy()
        x[0] += 0.5
        curves.extend(sellmeier.sellmeier_2poles_const_eval(q, wl_um) for q in (np.asarray(x0), x))
        return SimpleNamespace(x=x, cost=float(np.sum(fun(x) ** 2)) / 2.0)

    monkeypatch.setattr(sellmeier, "least_squares", worse_polish)
    monkeypatch.setattr(sellmeier, "SELLMEIER_N_ACCEPT_LO", 3.0)
    monkeypatch.setattr(sellmeier, "_sellmeier_3term_standard_eval", lambda _p, x: np.full(np.shape(x), np.nan))
    mask = np.ones(N_DATA.size, dtype=bool)
    curve, source, _coeffs, _extra = sellmeier._fit_model_sellmeier3poles(
        N_DATA, wl_nm, mask, N_DATA, wl_nm, WL_UM, None, None, 300, 12, 3000, False, sellmeier_ir_pole=False
    )

    before, after = curves
    assert source == "analytic-sellmeier-3poles-A"
    assert not np.array_equal(before, after)
    assert np.array_equal(curve, before)
