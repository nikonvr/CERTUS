"""Unit tests for pre-TP theoretical profile diagnostics and post-crash margin masking."""

from __future__ import annotations

import numpy as np
import pytest

from certus.core.certus_strat_objectives import _compute_theoretical_layer_profile
from certus.core.certus_strat_robustness_diagnostics import _critical_layer
from certus.core.certus_strat_robustness_task import _update_margin_profile_excluding_post_crash
from certus_physics import compute_T_front_profile


def test_compute_theoretical_layer_profile_detects_pre_tp_even_with_interior_extremum():
    """A pre-TP stop (~5 nm before a max) with an earlier interior min must not be masked."""
    wl_nm = 841.0
    n_current = 2.28 + 0j
    n_sub = 1.453 + 0j
    M_before = np.eye(2, dtype=np.complex128)

    # Quarter-wave optical thickness at 841 nm -> full half-wave is ~184.43 nm:
    # interior minimum around ~92.2 nm, followed by maximum around ~184.4 nm.
    # Stopping at 179.0 nm puts an interior minimum at ~92 nm inside [0, d_nom]
    # AND a close maximum ~5.4 nm AFTER d_nom.
    d_nom = 179.0
    prof = _compute_theoretical_layer_profile(wl_nm, n_current, n_sub, d_nom, M_before)

    # Exact forward reference scan to cross-check margin_next_T
    d_scan = np.linspace(d_nom, d_nom + 15.0, 1501, dtype=np.float64)
    t_scan = compute_T_front_profile(
        wl_nm,
        n_current,
        n_sub,
        M_before[0, 0],
        M_before[0, 1],
        M_before[1, 0],
        M_before[1, 1],
        d_scan,
    )
    expected_margin_next = float(np.max(t_scan) - prof["Tfinal"])

    assert prof["extrema_count"] == 1
    assert prof["nearest_end_type"] == "max"
    assert prof["stop_side"] == "pre-TP"
    assert prof["nearest_end_dist_nm"] == pytest.approx(5.43, abs=0.35)
    assert prof["margin_next_T"] == pytest.approx(expected_margin_next, abs=1e-4)
    assert prof["margin_next_pct_swing"] is not None
    assert prof["margin_next_pct_swing"] < 5.0
    assert prof["pre_tp_warning"] is True
    assert "pre-TP stop before max" in prof["pre_tp_reason"]
    assert prof["tfinal_class"] in {"near min", "near max", "between"}


def test_compute_theoretical_layer_profile_no_pre_tp_warning_when_far_from_next_extremum():
    """A mid-slope layer far from the next turning point must not emit a pre-TP warning."""
    wl_nm = 550.0
    n_current = 2.365 + 0j
    n_sub = 1.46 + 0j
    M_before = np.eye(2, dtype=np.complex128)

    # Quarter-wave is ~58.14 nm; half-wave ~116.28 nm; 85.0 nm sits mid-slope after min.
    prof = _compute_theoretical_layer_profile(wl_nm, n_current, n_sub, 85.0, M_before)

    assert prof["stop_side"] == "post-TP"
    assert prof["pre_tp_warning"] is False
    assert prof["pre_tp_reason"] == ""
    assert prof["tfinal_class"] in {"near min", "near max", "between"}


def test_update_margin_profile_excluding_post_crash_preserves_initiator_and_masks_cascade():
    """Downstream cascade victims after a crash must not override the initiating layer."""
    n_layers = 5
    sentinel = 1e18
    margin_profile = {
        "level": np.full(n_layers, np.inf, dtype=np.float64),
        "missed": np.full(n_layers, np.inf, dtype=np.float64),
        "fabricated": np.full(n_layers, np.inf, dtype=np.float64),
    }

    # Run 0 crashes at layer 2 (margin -0.005); layers 3 and 4 are cascade victims (-0.99).
    # Run 1 succeeds with healthy margins (0.02) on all layers.
    crashed_cells = np.array(
        [
            [False, False, True, True, True],
            [False, False, False, False, False],
        ],
        dtype=bool,
    )
    m_level = np.array(
        [
            [0.03, 0.03, -0.005, -0.99, -0.99],
            [0.03, 0.03, 0.02, 0.02, 0.02],
        ],
        dtype=np.float64,
    )
    m_missed = np.full((2, n_layers), sentinel, dtype=np.float64)
    m_fab = np.full((2, n_layers), sentinel, dtype=np.float64)

    _update_margin_profile_excluding_post_crash(
        margin_profile, crashed_cells, m_level, m_missed, m_fab
    )

    assert margin_profile["level"][2] == pytest.approx(-0.005)
    assert margin_profile["level"][3] == pytest.approx(0.02)
    assert margin_profile["level"][4] == pytest.approx(0.02)

    crit = _critical_layer(margin_profile, noise_amp=5e-4)
    assert crit["layer"] == 2
    assert crit["verdict"] == "PEUT ECHOUER"


def test_update_margin_profile_excluding_post_crash_identical_when_no_crashes():
    """With zero crashes, output must match the unconstrained per-layer minimum."""
    n_layers = 3
    sentinel = 1e18
    margin_profile = {
        "level": np.full(n_layers, np.inf, dtype=np.float64),
        "missed": np.full(n_layers, np.inf, dtype=np.float64),
        "fabricated": np.full(n_layers, np.inf, dtype=np.float64),
    }
    crashed_cells = np.zeros((2, n_layers), dtype=bool)
    m_level = np.array([[0.015, 0.020, 0.010], [0.012, 0.025, 0.030]], dtype=np.float64)
    m_missed = np.full((2, n_layers), sentinel, dtype=np.float64)
    m_fab = np.full((2, n_layers), sentinel, dtype=np.float64)

    _update_margin_profile_excluding_post_crash(
        margin_profile, crashed_cells, m_level, m_missed, m_fab
    )
    np.testing.assert_allclose(margin_profile["level"], [0.012, 0.020, 0.010])


def test_toms_strategy_limits_flags_pre_tp_above_80_pct_for_single_tp():
    """Single-TP pre-TP stop above TOMS SwingOutMax_OneTP=80% must fail toms_strategy_ok."""
    M_before = np.eye(2, dtype=np.complex128)
    prof = _compute_theoretical_layer_profile(841.0, 2.28 + 0j, 1.453 + 0j, 179.0, M_before)

    assert prof["extrema_count"] == 1
    assert prof["swing_out_pct"] > 80.0
    assert prof["toms_strategy_ok"] is False
    assert any("> 80%" in reason for reason in prof["toms_strategy_reasons"])


def test_toms_strategy_limits_passes_healthy_mid_slope_layer():
    """Mid-slope stop with sufficient swing and amplitude must pass TOMS MonitoringStrategyLimits."""
    M_before = np.eye(2, dtype=np.complex128)
    prof = _compute_theoretical_layer_profile(550.0, 2.365 + 0j, 1.46 + 0j, 85.0, M_before)

    assert prof["amplitude_pct"] >= 1.0
    assert 1.0 <= prof["swing_out_pct"] <= 80.0
    assert prof["swing_in_pct"] >= 1.0
    assert prof["toms_strategy_ok"] is True
    assert prof["toms_strategy_reasons"] == []


def test_toms_tp_qwot_flag_triggers_within_0_005_qwot():
    """Stopping within 0.005 QWOT of the next TP must trigger toms_tp_qwot_flag."""
    M_before = np.eye(2, dtype=np.complex128)
    d_nom = 550.0 / (4.0 * 2.365) - 0.2
    prof = _compute_theoretical_layer_profile(550.0, 2.365 + 0j, 1.46 + 0j, d_nom, M_before)

    assert prof["toms_next_tp_qwot"] is not None
    assert prof["toms_next_tp_qwot"] <= 0.005
    assert prof["toms_tp_qwot_flag"] is True


def test_toms_strategy_limits_flags_ultra_low_amplitude_layer():
    """An ultra-thin 1 nm layer (< 1% amplitude) must fail TOMS MinimumAmplitude."""
    M_before = np.eye(2, dtype=np.complex128)
    prof = _compute_theoretical_layer_profile(550.0, 2.365 + 0j, 1.46 + 0j, 1.0, M_before)

    assert prof["amplitude_pct"] < 1.0
    assert prof["toms_strategy_ok"] is False
    assert any("amplitude" in reason for reason in prof["toms_strategy_reasons"])

