"""INDEX fits a film whose absorption edge lies inside the measured window.

The gap Eg was bounded below by the largest photon energy of the window, and a spectrum transparent on the whole got a
ceiling of 3e-3 on k: a film that absorbs at the UV end had no admissible solution. Measured on 2026-12-22 on
`example/example_index/CSV-index-example.csv` (280-2000 nm, silica): 72.7 nm at 22.7 % of RMSE, against 524.0 nm at
0.26 % when the same fit starts at 400 nm. The bounds now give way when the spectrum shows the edge, and only then.
"""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_index_config import DataType
from certus.core.certus_index_objectives import TLUObjective
from certus.physics.certus_optical_models import epsilon1_TL_analytic, epsilon2_TLU_array, epsilon_to_nk
from certus.physics.certus_tmm_single_layer import calculate_transmission_single
from certus.physics.certus_tmm_substrate import calculate_bare_substrate_RT
from certus.utils.certus_index_utils import _get_substrate_n_array_index

HC_EV_NM = 1239.84193
#: d (nm), Eg, A, E0, C, Eu (eV), eps_inf: close to the fit of the example file from 400 nm up.
FILM = np.array([523.9, 3.35, 180.0, 4.95, 2.2, 0.1, 1.55])


def _spectrum(wavelengths: np.ndarray, film: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(n_substrate, T of the film on silica divided by T of the bare silica)."""
    d, eg, a, e0, c, eu, eps_inf = film
    energy = HC_EV_NM / wavelengths
    n, k, _ = epsilon_to_nk(
        epsilon1_TL_analytic(energy, eg, a, e0, c, eps_inf), epsilon2_TLU_array(energy, eg, a, e0, c, eu), 1.0, 10.0, 10.0
    )
    ns = _get_substrate_n_array_index(0, wavelengths)
    t = np.array([calculate_transmission_single(w, ni, ki, d, complex(s))[1] for w, ni, ki, s in zip(wavelengths, n, k, ns, strict=True)])
    return ns, t / calculate_bare_substrate_RT(wavelengths, ns)


def _objective(wavelengths: np.ndarray, target: np.ndarray, ns: np.ndarray) -> TLUObjective:
    return TLUObjective(wavelengths, target, None, ns, DataType.TRANSMISSION, (50.0, 1500.0), use_normalized=True)


def test_the_true_film_is_admissible_when_its_edge_is_measured() -> None:
    wavelengths = np.arange(280.0, 2001.0, 4.0)
    ns, target = _spectrum(wavelengths, FILM)
    assert target[:3].max() < 0.05  # the edge is in the window

    objective = _objective(wavelengths, target, ns)
    bounds = objective.get_bounds()

    assert np.all(bounds[:, 0] <= FILM)
    assert np.all(bounds[:, 1] >= FILM)
    assert objective(FILM) < 1e-6  # no penalty on the k the edge requires


@pytest.mark.parametrize("first_nm", [400.0, 450.0])
def test_a_transparent_window_keeps_the_bounds_of_before(first_nm: float) -> None:
    wavelengths = np.arange(first_nm, 2001.0, 4.0)
    ns, target = _spectrum(wavelengths, FILM)

    objective = _objective(wavelengths, target, ns)

    gap = HC_EV_NM / first_nm + 0.05
    assert objective.param_bounds[0, 0] == pytest.approx(gap, abs=1e-3)
    assert objective.param_bounds[2, 0] == pytest.approx(gap + 0.35, abs=1e-3)
    assert objective._k_soft_ceiling == 3e-3


def test_one_dark_point_is_not_an_edge() -> None:
    wavelengths = np.arange(450.0, 2001.0, 4.0)
    ns, target = _spectrum(wavelengths, FILM)
    target[0] = 0.0

    assert _objective(wavelengths, target, ns)._k_soft_ceiling == 3e-3


def test_the_deep_fringes_of_a_transparent_high_index_film_are_not_an_edge() -> None:
    wavelengths = np.arange(2000.0, 5001.0, 10.0)
    ns = np.full(wavelengths.size, 1.5)
    quarter_wave_nm = 2000.0 / (4.0 * 4.0)  # n = 4, minimum of T at the first wavelength
    t = np.array([calculate_transmission_single(w, 4.0, 0.0, quarter_wave_nm, 1.5 + 0j)[1] for w in wavelengths])
    target = t / calculate_bare_substrate_RT(wavelengths, ns)
    assert target[0] < 0.35

    assert _objective(wavelengths, target, ns)._measured_absorption_edge_ev() is None
