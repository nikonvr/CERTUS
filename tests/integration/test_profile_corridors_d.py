"""Contract of the live payload of the n/k corridors by d-profiling (no UI, no fit).

The d-profiling scenarios that once lived here are gone; their budget fixture patched
``corridor_profile_refit_maxfun`` in modules that only re-export it, and nothing used it.
"""

from __future__ import annotations

import numpy as np

from certus.spline.certus_index_spline_corridor_contract import (
    CORRIDOR_LIVE_STATUS,
    normalize_corridor_live_payload,
)


def test_corridor_payload_contract_roundtrip() -> None:
    payload = normalize_corridor_live_payload(
        {
            "profile_d_values_nm": np.array([2.0, 1.0, 3.0]),
            "profile_d_rmse_values": np.array([0.2, 0.1, 0.3]),
            "profile_d_status": CORRIDOR_LIVE_STATUS,
            "profile_d_manual_grid_current_d_nm": 2.0,
        }
    )

    assert payload["profile_d_status"] == CORRIDOR_LIVE_STATUS
    np.testing.assert_allclose(payload["profile_d_values_nm"], [2.0, 1.0, 3.0])
    np.testing.assert_allclose(payload["profile_d_rmse_values"], [0.2, 0.1, 0.3])
    np.testing.assert_allclose(payload["corridor_d_plot"], [2.0, 1.0, 3.0])
    np.testing.assert_allclose(payload["corridor_rmse_plot"], [0.2, 0.1, 0.3])



def test_corridor_payload_contract_legacy_keys_are_supported() -> None:
    payload = normalize_corridor_live_payload(
        {
            "d_plot": np.array([5.0, 4.0, 6.0]),
            "r_plot": np.array([0.5, 0.4, 0.6]),
        }
    )

    assert payload["profile_d_status"] == CORRIDOR_LIVE_STATUS
    np.testing.assert_allclose(payload["profile_d_values_nm"], [5.0, 4.0, 6.0])
    np.testing.assert_allclose(payload["profile_d_rmse_values"], [0.5, 0.4, 0.6])
    np.testing.assert_allclose(payload["corridor_d_vis"], [5.0, 4.0, 6.0])
    np.testing.assert_allclose(payload["corridor_rmse_vis"], [0.5, 0.4, 0.6])


def test_corridor_payload_contract_trims_mismatched_series() -> None:
    payload = normalize_corridor_live_payload(
        {
            "profile_d_values_nm": np.array([1.0, 2.0, 3.0, 4.0]),
            "profile_d_rmse_values": np.array([0.1, 0.2]),
        }
    )

    assert payload["profile_d_values_nm"].shape == payload["profile_d_rmse_values"].shape
    np.testing.assert_allclose(payload["profile_d_values_nm"], [1.0, 2.0])
    np.testing.assert_allclose(payload["profile_d_rmse_values"], [0.1, 0.2])
