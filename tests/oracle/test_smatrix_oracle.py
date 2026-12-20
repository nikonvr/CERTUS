"""Oracle verification for the Redheffer S-matrix / Parratt TMM engine."""

from __future__ import annotations

import numpy as np
import pytest

from certus.api import CoatingStack, LayerSpec, MaterialDispersion, simulate
from certus.physics.certus_tmm_matrix import calculate_RT_vectorized_real
from certus.physics.certus_tmm_oblique import (
    calc_spectrum_oblique_backside_vectorized,
    calc_spectrum_oblique_vectorized,
)
from certus.physics.certus_tmm_smatrix import (
    calculate_RT_smatrix,
    calculate_RT_smatrix_oblique,
)
from tests.oracle import tmm_reference as ref


def _random_stack(n_layers: int, n_wls: int, *, k_layer: float = 0.0, k_sub: float = 0.0, seed: int = 42):
    rng = np.random.default_rng(seed)
    wls = np.linspace(400.0, 1100.0, n_wls)
    d = rng.uniform(35.0, 140.0, size=n_layers)
    n_lay = np.empty((n_wls, n_layers), dtype=np.complex128)
    for j in range(n_layers):
        base = 2.30 - 0.15 * (wls - 400.0) / 700.0 if j % 2 == 0 else 1.46 - 0.02 * (wls - 400.0) / 700.0
        n_lay[:, j] = base - 1j * k_layer
    n_sub = np.full(n_wls, 1.52 - 1j * k_sub, dtype=np.complex128)
    return wls, d, n_lay, n_sub


def _ref_spectrum(wls, d, n_lay, n_sub, *, theta_deg=0.0, pol="s", backside=False, n_inc=1.0, sub_thick_nm=1e6):
    r_out = np.empty(len(wls), dtype=np.float64)
    t_out = np.empty(len(wls), dtype=np.float64)
    for i, wl in enumerate(wls):
        if backside:
            ri, ti = ref.rt_plate_incoherent(
                wl, n_lay[i], d, [], [], n_sub[i], theta_deg, pol != "p", sub_thick_nm
            )
        else:
            ri, ti = ref.rt_stack(wl, n_lay[i], d, n_inc=complex(n_inc, 0.0), n_sub=n_sub[i])
        r_out[i] = ri
        t_out[i] = ti
    return r_out, t_out


@pytest.mark.parametrize("n_layers", [0, 1, 12, 50, 100])
@pytest.mark.parametrize("backside", [False, True])
def test_smatrix_normal_matches_abeles_and_oracle(n_layers: int, backside: bool) -> None:
    wls, d, n_lay, n_sub = _random_stack(n_layers, 41, k_layer=0.0, seed=100 + n_layers)
    r_sm, t_sm = calculate_RT_smatrix(d, n_lay, n_sub, wls, with_backside=backside)
    r_ab, t_ab = calculate_RT_vectorized_real(d, n_lay, n_sub, wls, with_backside=backside)

    assert np.allclose(r_sm, r_ab, atol=1e-11, rtol=0.0)
    assert np.allclose(t_sm, t_ab, atol=1e-11, rtol=0.0)
    assert np.allclose(r_sm + t_sm, 1.0, atol=1e-11)

    if n_layers <= 50:
        r_ref, t_ref = _ref_spectrum(wls[::4], d, n_lay[::4], n_sub[::4], backside=backside)
        assert np.allclose(r_sm[::4], r_ref, atol=1e-11, rtol=0.0)
        assert np.allclose(t_sm[::4], t_ref, atol=1e-11, rtol=0.0)


@pytest.mark.parametrize(("k_layer", "k_sub"), [(0.05, 0.0), (0.3, 0.0), (0.02, 1e-6), (0.05, 1e-4)])
@pytest.mark.parametrize("backside", [False, True])
def test_smatrix_normal_absorbing_matches_abeles(k_layer: float, k_sub: float, backside: bool) -> None:
    wls, d, n_lay, n_sub = _random_stack(8, 31, k_layer=k_layer, k_sub=k_sub, seed=7)
    r_sm, t_sm = calculate_RT_smatrix(d, n_lay, n_sub, wls, with_backside=backside)
    r_ab, t_ab = calculate_RT_vectorized_real(d, n_lay, n_sub, wls, with_backside=backside)

    assert np.allclose(r_sm, r_ab, atol=1e-11, rtol=0.0)
    assert np.allclose(t_sm, t_ab, atol=1e-11, rtol=0.0)
    assert np.all(r_sm + t_sm <= 1.0 + 1e-12)


@pytest.mark.parametrize("theta_deg", [0.0, 30.0, 45.0, 60.0])
@pytest.mark.parametrize("pol", ["s", "p", "avg"])
@pytest.mark.parametrize("backside", [False, True])
def test_smatrix_oblique_matches_abeles(theta_deg: float, pol: str, backside: bool) -> None:
    wls, d, n_lay, n_sub = _random_stack(10, 25, k_layer=0.01, seed=21)
    r_sm, t_sm = calculate_RT_smatrix_oblique(d, n_lay, n_sub, wls, theta_deg, polarization=pol, with_backside=backside)

    if pol == "avg":
        rs, ts = (
            calc_spectrum_oblique_backside_vectorized(wls, n_lay, d, n_sub, theta_deg, "s")
            if backside
            else calc_spectrum_oblique_vectorized(wls, n_lay, d, n_sub, theta_deg, "s")
        )
        rp, tp = (
            calc_spectrum_oblique_backside_vectorized(wls, n_lay, d, n_sub, theta_deg, "p")
            if backside
            else calc_spectrum_oblique_vectorized(wls, n_lay, d, n_sub, theta_deg, "p")
        )
        r_ab = 0.5 * (np.asarray(rs) + np.asarray(rp))
        t_ab = 0.5 * (np.asarray(ts) + np.asarray(tp))
    elif backside:
        r_ab, t_ab = calc_spectrum_oblique_backside_vectorized(wls, n_lay, d, n_sub, theta_deg, pol)
    else:
        r_ab, t_ab = calc_spectrum_oblique_vectorized(wls, n_lay, d, n_sub, theta_deg, pol)

    assert np.allclose(r_sm, np.asarray(r_ab), atol=1e-11, rtol=0.0)
    assert np.allclose(t_sm, np.asarray(t_ab), atol=1e-11, rtol=0.0)
    assert np.all(r_sm + t_sm <= 1.0 + 1e-12)


def test_smatrix_thick_opaque_metal_never_overflows() -> None:
    """15000 nm metal with k=5 gives |Im(phi)| > 1170 > 700; Abeles raises ValueError while S-matrix is exact."""
    wls = np.linspace(400.0, 800.0, 21)
    d = np.array([15000.0], dtype=np.float64)
    n_metal = complex(0.2, -5.0)
    n_lay = np.full((len(wls), 1), n_metal, dtype=np.complex128)
    n_sub = np.full(len(wls), 1.52 + 0.0j, dtype=np.complex128)

    with pytest.raises(ValueError, match="opaque"):
        calculate_RT_vectorized_real(d, n_lay, n_sub, wls, with_backside=False)

    r_sm, t_sm = calculate_RT_smatrix(d, n_lay, n_sub, wls, with_backside=True)
    r_expected = abs((1.0 - n_metal) / (1.0 + n_metal)) ** 2
    assert np.all(np.isfinite(r_sm))
    assert np.all(np.isfinite(t_sm))
    assert np.allclose(r_sm, r_expected, atol=1e-12)
    assert np.allclose(t_sm, 0.0, atol=1e-15)


@pytest.mark.parametrize("pol", ["s", "p"])
def test_smatrix_deep_tir_evanescent_barrier_is_stable(pol: str) -> None:
    """Glass -> 3000 nm air gap -> glass at 60 deg: deep TIR yields R=1, T=0 without overflow."""
    wls = np.linspace(450.0, 750.0, 11)
    d = np.array([3000.0], dtype=np.float64)
    n_lay = np.full((len(wls), 1), 1.0 + 0.0j, dtype=np.complex128)
    n_sub = np.full(len(wls), 1.52 + 0.0j, dtype=np.complex128)

    r_sm, t_sm = calculate_RT_smatrix_oblique(
        d, n_lay, n_sub, wls, 60.0, polarization=pol, with_backside=False, n_inc=1.52
    )
    assert np.all(np.isfinite(r_sm))
    assert np.all(np.isfinite(t_sm))
    assert np.allclose(r_sm, 1.0, atol=1e-12)
    assert np.allclose(t_sm, 0.0, atol=1e-12)


@pytest.mark.parametrize("angle_deg", [0.0, 45.0])
@pytest.mark.parametrize("pol", ["s", "p", "avg"])
@pytest.mark.parametrize("backside", [False, True])
def test_api_simulate_smatrix_matches_abeles(angle_deg: float, pol: str, backside: bool) -> None:
    wls = np.linspace(450.0, 900.0, 19)
    h_disp = MaterialDispersion("H", (400.0, 1000.0), (2.30, 2.15), (0.0, 0.0))
    l_disp = MaterialDispersion("L", (400.0, 1000.0), (1.46, 1.44), (0.0, 0.0))
    stack = CoatingStack(
        name="test_smatrix",
        substrate="BK7",
        layers=(LayerSpec("H", 60.0), LayerSpec("L", 95.0), LayerSpec("H", 55.0)),
        dispersions={"H": h_disp, "L": l_disp},
    )
    res_ab = simulate(stack, wls, angle_deg=angle_deg, polarization=pol, backside=backside, method="abeles")
    res_sm = simulate(stack, wls, angle_deg=angle_deg, polarization=pol, backside=backside, method="smatrix")

    assert np.allclose(res_sm.R, res_ab.R, atol=1e-11, rtol=0.0)
    assert np.allclose(res_sm.T, res_ab.T, atol=1e-11, rtol=0.0)
    assert np.allclose(res_sm.A, res_ab.A, atol=1e-11, rtol=0.0)
