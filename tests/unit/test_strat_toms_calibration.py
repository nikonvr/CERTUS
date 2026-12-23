"""Unit tests for TOMS inter-wavelength calibration error (`OmsCalibrationMode=Multi`, Lot P1-1b)."""

from __future__ import annotations

import numpy as np
import pytest

from certus.physics.certus_strat_batch import simulate_stack_robustness_batch


def _run_batch(wls: list[float], thicknesses: list[float], cal_amp: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    n_runs = 24
    n_layers = len(thicknesses)
    return simulate_stack_robustness_batch(
        np.array(thicknesses, dtype=np.float64),
        np.array(wls, dtype=np.float64),
        np.full(n_layers, 2.365 + 0j, dtype=np.complex128),
        np.full(n_layers, 1.4857 + 0j, dtype=np.complex128),
        np.full(n_layers, 1.52 + 0j, dtype=np.complex128),
        np.zeros((n_runs, n_layers), dtype=np.float64),
        0.5,
        0.0,
        0,
        None,
        0,
        0.0,
        0.0,
        0.0,
        0.0,
        42,
        True,
        1,
        0.0,
        0,
        400.0,
        900.0,
        None,
        None,
        None,
        False,
        False,
        0,
        cal_amp,
    )[:2]


def test_a_zero_oms_calibration_error_amp_changes_nothing() -> None:
    """Within 1e-6 nm: the short and the long call are two Numba compilations, whose last bits may differ (ETAT section 3)."""
    th = [120.0, 180.0, 120.0]
    wls = [550.0, 550.0, 550.0]
    r0, d0 = _run_batch(wls, th, 0.0)
    r_default, d_default = simulate_stack_robustness_batch(
        np.array(th, dtype=np.float64),
        np.array(wls, dtype=np.float64),
        np.full(3, 2.365 + 0j, dtype=np.complex128),
        np.full(3, 1.4857 + 0j, dtype=np.complex128),
        np.full(3, 1.52 + 0j, dtype=np.complex128),
        np.zeros((24, 3), dtype=np.float64),
        0.5,
        0.0,
        0,
        None,
        0,
        0.0,
        0.0,
        0.0,
        0.0,
        42,
        True,
        1,
        0.0,
        0,
        400.0,
        900.0,
    )[:2]
    np.testing.assert_allclose(r0, r_default, rtol=0.0, atol=1e-6)
    np.testing.assert_allclose(d0, d_default, rtol=0.0, atol=1e-9)


def test_oms_calibration_error_leaves_poem_invariant_and_penalizes_fragmented_absolute_blocks() -> None:
    # Thick layers (>= 2 TP on bare glass / continuous block): POEM is active and affinely invariant.
    th_poem = [140.0, 210.0, 140.0]
    r_poem_0, _ = _run_batch([550.0, 550.0, 550.0], th_poem, 0.0)
    r_poem_2pct, _ = _run_batch([550.0, 550.0, 550.0], th_poem, 0.02)
    np.testing.assert_allclose(r_poem_2pct, r_poem_0, atol=1e-9)

    # Fragmented plan (different lambda on every layer, < 2 TP per layer -> ABSOLUTE fallback):
    # Calibration error (2%) directly perturbs the stopping thickness / triggers unreachable crashes.
    th_frag = [45.0, 75.0, 45.0]
    wls_frag = [520.0, 570.0, 620.0]
    r_frag_0, _ = _run_batch(wls_frag, th_frag, 0.0)
    r_frag_2pct, _ = _run_batch(wls_frag, th_frag, 0.02)
    max_abs_diff = float(np.max(np.abs(r_frag_2pct - r_frag_0)))
    assert max_abs_diff > 0.5
