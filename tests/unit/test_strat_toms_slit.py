"""Unit tests for TOMS `BandwidthHelper` triangular slit model and OMS5100 profile (Lot P1-1)."""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_strat_robustness_noise import _resolution_noise_factor
from certus.core.certus_strat_robustness_slit import (
    _slit_bias_profiles,
    oms5100_band_switch_info,
    oms5100_linear_dispersion_nm_per_mm,
    resolve_slit_fwhm_nm,
    toms_bandwidth_kernel,
)


def test_toms_bandwidth_kernel_matches_exact_weights_and_spacing() -> None:
    offsets, weights = toms_bandwidth_kernel(1.85, n_points=7)

    np.testing.assert_allclose(weights, [0.25, 0.5, 0.75, 1.0, 0.75, 0.5, 0.25], atol=1e-12)
    assert float(np.sum(weights)) == pytest.approx(4.0, abs=1e-12)
    assert float(offsets[1] - offsets[0]) == pytest.approx(0.4625, abs=1e-12)
    assert float(offsets[0]) == pytest.approx(-1.3875, abs=1e-12)
    assert float(offsets[-1]) == pytest.approx(1.3875, abs=1e-12)


def test_triangular_bias_is_twice_boxcar_on_parabola_and_cosine(monkeypatch: pytest.MonkeyPatch) -> None:
    # Quadratic spectrum: T(wl) = 0.5 + a * (wl - 550)^2 => T'' = 2a
    # Boxcar bias = T'' * FWHM^2 / 24 ; triangular bias = T'' * FWHM^2 / 12 (ratio = 2.0)
    # Wait: discrete 7-point triangular gives exact continuum ratio? Let's check exact discrete ratio:
    # sum(w_j * offset_j^2) / sum(w_j) = (2 * (0.75*1 + 0.5*4 + 0.25*9) / 4) * (2*FWHM/8)^2
    # = (2 * 5.0 / 4) * (FWHM^2 / 16) = 2.5 / 16 * FWHM^2 = 5/32 FWHM^2
    # Wait: continuous triangle E[x^2] = FWHM^2 / 6 ; discrete 7-pt gives 5/32 ≈ 0.15625 vs 1/6 ≈ 0.1667.
    # For boxcar E[x^2] = FWHM^2 / 12 ≈ 0.08333. Ratio ≈ 1.875 at N=7 and approaches 2.0 as N increases.
    import certus.utils.certus_strat_service as svc

    def _fake_rt(wls, nH, nL, nSub, stack, db_instance=None):
        w = np.asarray(wls, dtype=np.float64)
        T = 0.5 + 0.002 * (w - 550.0) ** 2
        return np.column_stack([1.0 - T, T])

    monkeypatch.setattr(svc, "calculate_RT_normal_real", _fake_rt)

    strat = {"blocks": [{"start": 0, "end": 1, "wavelength": 550.0}]}
    base_params = {"nH_id": "H", "nL_id": "L", "nSub_id": "S"}
    box = _slit_bias_profiles(strat, [50.0], base_params, 2.0, cache={})
    tri7 = _slit_bias_profiles(strat, [50.0], base_params, 2.0, cache={}, slit_shape="triangular", slit_points=7)
    tri33 = _slit_bias_profiles(strat, [50.0], base_params, 2.0, cache={}, slit_shape="triangular", slit_points=33)

    ratio7 = float(tri7[0, 0] / box[0, 0])
    ratio33 = float(tri33[0, 0] / box[0, 0])
    assert ratio7 == pytest.approx(1.875, rel=1e-6)
    assert ratio33 == pytest.approx(2.0, rel=0.01)


def test_oms5100_ir_grating_doubles_fwhm_and_quadruples_bias(monkeypatch: pytest.MonkeyPatch) -> None:
    import certus.utils.certus_strat_service as svc

    assert oms5100_linear_dispersion_nm_per_mm(550.0, "lpr_mcalc") == 3.7
    assert oms5100_linear_dispersion_nm_per_mm(550.0, "oms5100") == 4.4
    assert oms5100_linear_dispersion_nm_per_mm(1200.0, "oms5100") == 8.8

    params_oms = {"nH_id": "H", "nL_id": "L", "nSub_id": "S", "toms_machine_profile": "oms5100", "slit_width_mm": 0.5}
    assert resolve_slit_fwhm_nm(550.0, 2.0, params_oms) == pytest.approx(2.2, abs=1e-12)
    assert resolve_slit_fwhm_nm(1200.0, 2.0, params_oms) == pytest.approx(4.4, abs=1e-12)

    def _fake_rt_vis_ir(wls, nH, nL, nSub, stack, db_instance=None):
        w = np.asarray(wls, dtype=np.float64)
        # Same curvature around 550 and 1200
        center = 1200.0 if float(w[-1]) > 900.0 else 550.0
        T = 0.5 + 0.001 * (w - center) ** 2
        return np.column_stack([1.0 - T, T])

    monkeypatch.setattr(svc, "calculate_RT_normal_real", _fake_rt_vis_ir)
    cache: dict[tuple, np.ndarray] = {}
    vis = _slit_bias_profiles(
        {"blocks": [{"start": 0, "end": 1, "wavelength": 550.0}]},
        [50.0],
        params_oms,
        2.0,
        cache=cache,
        slit_shape="triangular",
    )
    ir = _slit_bias_profiles(
        {"blocks": [{"start": 0, "end": 1, "wavelength": 1200.0}]},
        [50.0],
        params_oms,
        2.0,
        cache=cache,
        slit_shape="triangular",
    )
    assert float(ir[0, 0] / vis[0, 0]) == pytest.approx(4.0, rel=1e-6)


def test_oms5100_band_switch_info() -> None:
    assert oms5100_band_switch_info(500.0, 600.0)["any_switch"] is False
    assert oms5100_band_switch_info(450.0, 500.0)["filter_switch"] is True
    assert oms5100_band_switch_info(600.0, 700.0)["filter_switch"] is True
    assert oms5100_band_switch_info(1050.0, 1120.0) == {
        "filter_switch": True,
        "grating_switch": True,
        "detector_switch": False,
        "any_switch": True,
    }
    assert oms5100_band_switch_info(1120.0, 1200.0)["detector_switch"] is True


def test_slit_bias_cache_separates_boxcar_and_triangular(monkeypatch: pytest.MonkeyPatch) -> None:
    import certus.utils.certus_strat_service as svc

    def _fake_rt(wls, nH, nL, nSub, stack, db_instance=None):
        w = np.asarray(wls, dtype=np.float64)
        T = 0.5 + 0.002 * (w - 550.0) ** 2
        return np.column_stack([1.0 - T, T])

    monkeypatch.setattr(svc, "calculate_RT_normal_real", _fake_rt)
    cache: dict[tuple, np.ndarray] = {}
    strat = {"blocks": [{"start": 0, "end": 1, "wavelength": 550.0}]}
    params = {"nH_id": "H", "nL_id": "L", "nSub_id": "S"}
    box = _slit_bias_profiles(strat, [50.0], params, 2.0, cache=cache)
    tri = _slit_bias_profiles(strat, [50.0], {**params, "slit_shape": "triangular"}, 2.0, cache=cache)

    assert len(cache) == 2
    assert not np.allclose(box, tri)


def test_resolution_noise_factor_c1_strict_for_boxcar_and_flexible_for_toms() -> None:
    with pytest.raises(ValueError, match="not one of"):
        _resolution_noise_factor({"monochromator_resolution_nm": 1.85})

    assert _resolution_noise_factor({"slit_shape": "triangular", "slit_width_mm": 0.5}) == pytest.approx(2.0)
    assert _resolution_noise_factor({"slit_shape": "triangular", "slit_width_mm": 1.0}) == pytest.approx(1.0)
    assert _resolution_noise_factor({"slit_shape": "triangular", "monochromator_resolution_nm": 1.85}) == pytest.approx(2.0)
    assert _resolution_noise_factor({"toms_machine_profile": "oms5100", "slit_width_mm": 0.25}) == pytest.approx(5.0)
