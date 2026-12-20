"""Unit tests for dynamic RateContol, TriggerPointFkt modes, and TOMS 10%/80% arming (Lots P2-1 & P2-2)."""

from __future__ import annotations

import numpy as np
import pytest

from certus.physics.certus_strat_batch import simulate_stack_robustness_batch
from certus.physics.certus_strat_growth import (
    TPFKT_ABSOLUTE,
    TPFKT_BACKWARD_2,
    TPFKT_FORWARD_2,
    TPFKT_OFFSET,
    _rate_layer_thickness,
    simulate_growth_kernel,
)


def _call_kernel(
    nominal: list[float],
    prev: list[float],
    i_layer: int,
    *,
    wl: float = 550.0,
    affine_scale: float = 1.0,
    affine_offset: float = 0.0,
    arming: int = 0,
    toms_params: np.ndarray | None = None,
):
    return simulate_growth_kernel(
        np.array(nominal, dtype=np.float64),
        i_layer,
        np.array(prev, dtype=np.float64),
        wl,
        2.365 + 0j,
        1.4857 + 0j,
        1.52 + 0j,
        0.5,
        0.0,
        0.0,
        0,
        0,
        0.0,
        0,
        0,
        0.0,
        affine_scale,
        affine_offset,
        0.0,
        True,
        1,
        -1.0,
        -1.0,
        False,
        None,
        0,
        0.0,
        None,
        False,
        False,
        arming,
        toms_params,
    )


def test_c1_bit_identical_when_toms_params_none_or_zero() -> None:
    nom = [120.0, 180.0, 120.0]
    prev = [120.5, 179.2]
    res_none = _call_kernel(nom, prev, 2, toms_params=None)
    res_zero = _call_kernel(nom, prev, 2, toms_params=np.zeros(5, dtype=np.float64))
    assert [float(x).hex() for x in res_none] == [float(x).hex() for x in res_zero]


def test_rate_control_sliding_window_and_dynamic_turn_step() -> None:
    nom = np.array([100.0, 80.0, 100.0, 80.0, 100.0, 80.0, 100.0], dtype=np.float64)
    # Optical H layers at indices 0, 2, 4: layer 0 had 10% drift, layer 2 had 5% drift, layer 4 was exact.
    prev = np.array([110.0, 80.0, 105.0, 80.0, 100.0, 80.0], dtype=np.float64)

    ok_all, th_all = _rate_layer_thickness(6, prev, nom, None, 0.25, 0)
    ok_win1, th_win1 = _rate_layer_thickness(6, prev, nom, None, 0.25, 1)
    assert ok_all
    assert ok_win1
    assert th_win1 == pytest.approx(100.0, abs=1e-12)
    assert th_all > th_win1  # averaging 100/110 and 100/105 lowers a_est -> larger commanded thickness
    assert th_all / 0.25 == pytest.approx(round(th_all / 0.25), abs=1e-12)


def test_trigger_point_fkt_backward_forward_offset_absolute_physics() -> None:
    # Single layer on bare glass crossing 1st minimum (~58.14 nm) so start (T_sub) and last TP (T_min)
    # have strong contrast (~0.34 in T), allowing BACKWARD_2, FORWARD_2, and OFFSET to anchor cleanly.
    nom = [90.0]
    ref = _call_kernel(nom, [], 0, toms_params=np.array([0.0, 0.0, TPFKT_BACKWARD_2, 0.0, 0.0]))[0]
    assert ref == pytest.approx(90.0, abs=0.05)

    # Pure offset shift (+0.04 in T): BACKWARD_2, FORWARD_2, and OFFSET are ALL invariant; ABSOLUTE shifts!
    bw_off = _call_kernel(nom, [], 0, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_BACKWARD_2, 0.0, 0.0]))[0]
    fw_off = _call_kernel(nom, [], 0, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_FORWARD_2, 0.0, 0.0]))[0]
    of_off = _call_kernel(nom, [], 0, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_OFFSET, 0.0, 0.0]))[0]
    ab_off = _call_kernel(nom, [], 0, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_ABSOLUTE, 0.0, 0.0]))[0]

    assert bw_off == pytest.approx(ref, abs=0.05)
    assert fw_off == pytest.approx(ref, abs=0.05)
    assert of_off == pytest.approx(ref, abs=0.05)
    assert abs(ab_off - ref) > 0.5

    # Gain scaling (1.15x) + offset (0.04): BACKWARD_2 & FORWARD_2 stay invariant; OFFSET shifts!
    bw_aff = _call_kernel(nom, [], 0, affine_scale=1.15, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_BACKWARD_2, 0.0, 0.0]))[0]
    fw_aff = _call_kernel(nom, [], 0, affine_scale=1.15, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_FORWARD_2, 0.0, 0.0]))[0]
    of_aff = _call_kernel(nom, [], 0, affine_scale=1.15, affine_offset=0.04, toms_params=np.array([0.0, 0.0, TPFKT_OFFSET, 0.0, 0.0]))[0]

    assert bw_aff == pytest.approx(ref, abs=0.05)
    assert fw_aff == pytest.approx(ref, abs=0.05)
    assert abs(of_aff - ref) > 0.5


def test_batch_per_layer_trigger_point_fkt_dispatch() -> None:
    th = np.array([90.0, 210.0, 140.0], dtype=np.float64)
    wls = np.array([550.0, 550.0, 550.0], dtype=np.float64)
    nH = np.full(3, 2.365 + 0j, dtype=np.complex128)
    nL = np.full(3, 1.4857 + 0j, dtype=np.complex128)
    nS = np.full(3, 1.52 + 0j, dtype=np.complex128)
    noise = np.zeros((4, 3), dtype=np.float64)

    # Layer 0 = FORWARD_2 (1), Layer 1 = BACKWARD_2 (0), Layer 2 = ABSOLUTE (3) under affine drift
    toms_per_layer = np.array([0.0, 0.0, 0.0, 0.0, 0.0, TPFKT_FORWARD_2, TPFKT_BACKWARD_2, TPFKT_ABSOLUTE], dtype=np.float64)
    res = simulate_stack_robustness_batch(
        th, wls, nH, nL, nS, noise, 0.5, 0.0, 0, None, 0, 0.0,
        0.10, 0.02, 0.0, 42, True, 1, 0.0, 0, 400.0, 900.0,
        None, None, None, False, False, 0, 0.0, toms_per_layer,
    )[0]
    # Layer 2 (ABSOLUTE) is strongly perturbed by the affine drift while Layer 0/1 stay near nominal
    assert np.all(np.abs(res[:, 0] - 90.0) < 0.2)
    assert np.all(np.abs(res[:, 1] - 210.0) < 0.2)
    assert np.max(np.abs(res[:, 2] - 140.0)) > 0.5


def test_toms_10_80_arming_holds_stop_past_80_pct_release_level() -> None:
    # Stop just after a turning point (barely 5% past the extremum):
    # With arming=1 and trig_tp_rel_pct=80.0 (20% release from TP), the stop waits for the 20% pullback.
    # At 550 nm, n=2.365 -> 1st min @ ~58.14 nm; stopping at 64 nm (~10% of full swing past min)
    nom = [64.0]
    th_no_arm = _call_kernel(nom, [], 0, arming=0, toms_params=np.array([0.0, 0.0, 0.0, 10.0, 80.0]))[0]
    th_arm_80 = _call_kernel(nom, [], 0, arming=1, toms_params=np.array([0.0, 0.0, 0.0, 10.0, 80.0]))[0]
    assert th_no_arm == pytest.approx(64.0, abs=0.2)
    assert th_arm_80 > th_no_arm + 3.0


def test_build_toms_kernel_params_c1_none_and_per_layer_mapping() -> None:
    from certus.core.certus_strat_robustness_task import build_toms_kernel_params

    assert build_toms_kernel_params({"blocks": []}, {}, 3) is None
    assert build_toms_kernel_params({"trigger_point_fkt": "BACKWARD_2"}, {}, 3) is None

    arr = build_toms_kernel_params(
        {"trigger_point_fkts": ["FORWARD_2", "OFFSET", "ABSOLUTE"]},
        {
            "toms_rate_turn_nm": 0.2,
            "toms_rate_control_window": 2,
            "toms_tp_detection_release_pct": 10.0,
            "toms_trigger_tp_release_pct": 80.0,
        },
        3,
    )
    assert arr is not None
    np.testing.assert_allclose(arr, [0.2, 2.0, 0.0, 10.0, 80.0, 1.0, 2.0, 3.0])

