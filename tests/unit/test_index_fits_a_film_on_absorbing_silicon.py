"""INDEX judges a film on absorbing silicon against the absorbing substrate.

The normalised fit divided by the transmittance of a TRANSPARENT substrate: with the exact film, the cost was not zero
(audit 2026-12-23, P0-01). Where the substrate is opaque, T / T_sub says nothing: those points are left out, with the
thresholds of the infrared stage.
"""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_index_config import DataType
from certus.core.certus_index_objectives import TLUObjective
from certus.physics.certus_optical_models import epsilon1_TL_analytic, epsilon2_TLU_array, epsilon_to_nk
from certus_physics import (
    calculate_bare_substrate_T_absorbing,
    calculate_RT_single_layer_absorbing_substrate_array,
)

HC_EV_NM = 1239.84193
THICKNESS_NM = 5.0e5
#: d (nm), Eg, A, E0, C, Eu (eV), eps_inf.
FILM = np.array([400.0, 3.3, 100.0, 5.0, 2.0, 0.1, 2.0])
WAVELENGTHS = np.arange(1000.0, 2001.0, 5.0)
#: Close to silicon: opaque at 1000 nm, transparent from 1150 nm.
N_SUB = np.full(WAVELENGTHS.size, 3.5)
K_SUB = 2.7e-3 * np.exp(-(WAVELENGTHS - 1000.0) / 14.0)


def _spectra(normalised: bool) -> tuple[np.ndarray, np.ndarray]:
    d, eg, a, e0, c, eu, eps_inf = FILM
    energy = HC_EV_NM / WAVELENGTHS
    n, k, _ = epsilon_to_nk(
        epsilon1_TL_analytic(energy, eg, a, e0, c, eps_inf), epsilon2_TLU_array(energy, eg, a, e0, c, eu), 1.0, 10.0, 10.0
    )
    r, t = calculate_RT_single_layer_absorbing_substrate_array(WAVELENGTHS, n, k, d, N_SUB, K_SUB, THICKNESS_NM)
    if not normalised:
        return r, t
    t_sub = calculate_bare_substrate_T_absorbing(WAVELENGTHS, N_SUB, K_SUB, THICKNESS_NM)
    return r / t_sub, t / t_sub


def _objective(data_type: DataType, normalised: bool) -> TLUObjective:
    r, t = _spectra(normalised)
    return TLUObjective(
        WAVELENGTHS, t, r, N_SUB, data_type, (50.0, 1000.0), use_normalized=normalised,
        has_absorbing_substrate=True, k_sub_data=K_SUB, substrate_thickness_nm=THICKNESS_NM,
    )


@pytest.mark.parametrize("normalised", [False, True], ids=["absolute", "normalised"])
@pytest.mark.parametrize("data_type", [DataType.TRANSMISSION, DataType.REFLECTION, DataType.BOTH], ids=lambda d: d.name.lower())
def test_the_exact_film_costs_nothing(data_type, normalised) -> None:
    assert _objective(data_type, normalised)(FILM) < 1e-12


@pytest.mark.parametrize("data_type", [DataType.TRANSMISSION, DataType.REFLECTION, DataType.BOTH], ids=lambda d: d.name.lower())
def test_the_normalised_gradient_is_the_slope_of_its_cost(data_type) -> None:
    objective = _objective(data_type, True)
    p = FILM * np.array([1.03, 1.0, 1.02, 1.0, 1.0, 1.0, 1.01])
    analytic = np.array(objective.gradient(p), copy=True)
    numeric = np.zeros(7)
    for i in range(7):
        step = 1e-5 * max(1.0, abs(p[i]))
        up, down = p.copy(), p.copy()
        up[i] += step
        down[i] -= step
        numeric[i] = (objective(up) - objective(down)) / (2.0 * step)
    assert np.max(np.abs(analytic - numeric)) < 1e-5 * np.max(np.abs(numeric))


def test_the_points_where_the_substrate_is_opaque_are_left_out() -> None:
    weights = _objective(DataType.TRANSMISSION, True).weights
    assert weights[0] == 0.0
    assert np.all(weights[WAVELENGTHS >= 1100.0] > 0.0)
    assert np.all(_objective(DataType.TRANSMISSION, False).weights > 0.0)  # an absolute T is measured there too
