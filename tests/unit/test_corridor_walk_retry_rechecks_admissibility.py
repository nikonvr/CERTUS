"""A point rescued by the spike retry is judged on the retry, not on the spike.

`_corridor_profile_walk_side` decided `ok` (RMSE under the corridor threshold) from the first
fit, then retried a spike and kept the better retry fit: a point whose retry fell back under
the threshold still counted as inadmissible, and the walk stopped there, cutting the corridor
short. Scripted fits: every step past 4.5 nm comes back 30 % too high on the first try and
exact on the retry, always under the threshold once retried.
"""

from __future__ import annotations

import numpy as np

import certus.spline.certus_corridor_config as corridor_config
import certus.spline.certus_corridor_exploration as exploration
from certus.spline.certus_corridor_config import ProfileCorridorConfig
from certus.spline.certus_index_spline_core import DataType, SplineOptConfig, canonical_spline_sigma_knots

LAM = np.linspace(400.0, 920.0, 18)
SK = canonical_spline_sigma_knots(float(LAM.min()), float(LAM.max()))
KK = int(SK.size)
D0 = 3040.0
THRESH = 1.2e-4


def _rmse(d: float) -> float:
    return 1e-4 + 2e-8 * (d - D0) ** 2


def _fake_fit(cfg, *, sk, d_nm, x_seed_primary, x_seed_secondary, x_seed_default, bounds_nodes, maxfun, use_lr,
              sig_t, sig_r, chi2_min_ref, delta_chi2, pconf, stage_label, sigma_t_f=None, sigma_r_f=None):
    d = float(d_nm)
    rm = _rmse(d)
    if stage_label.startswith("Step") and abs(d - D0) > 4.5:
        rm *= 1.3
    xb = np.clip(np.asarray(x_seed_primary, dtype=np.float64).ravel(), bounds_nodes[:, 0], bounds_nodes[:, 1])
    fit = {
        "rmse": float(rm), "nit": 1, "nfev": 2, "n_try": 1, "n_failed_fit": 0, "x_nodes_best": xb,
        "n_lam": np.full(LAM.size, 2.1), "k_lam": np.full(LAM.size, 5e-4),
    }
    return fit, bool(rm <= THRESH), float(rm)


def _walk(monkeypatch, sign: float) -> dict:
    monkeypatch.setattr(exploration, "_best_fit_at_d", _fake_fit)
    monkeypatch.setattr(corridor_config, "_best_fit_at_d", _fake_fit)
    cfg = SplineOptConfig(
        lam_nm=LAM, t_exp=np.full_like(LAM, 0.55), r_exp=None, n_sub=np.full_like(LAM, 1.52),
        data_type=DataType.TRANSMISSION, n_seg=max(8, KK - 1), d_lo=D0 - 200.0, d_hi=D0 + 200.0,
        weight_t=1.0, weight_r=0.0, substrate_name="Test", t_is_ratio=False,
    )
    pconf = ProfileCorridorConfig(step_nm=0.5, step_nm_initial=0.5, step_nm_max=0.5, step_growth=1.0,
                                  max_span_nm=9.0, max_steps_each_side=60)
    x_nodes = np.concatenate([np.full(KK, 2.1), np.full(KK, np.log(5e-4))])
    bounds = np.column_stack([x_nodes - 1.0, x_nodes + 1.0])
    return exploration._corridor_profile_walk_side(
        sign, pconf, cfg, SK, D0, x_nodes, x_nodes.copy(), bounds, 50, False, float("nan"), float("nan"),
        THRESH, 1e-4, 0.01, 0.01, None, None, None, target_min_span=0.0,
    )


def test_a_rescued_point_keeps_the_walk_going(monkeypatch) -> None:
    for sign in (1.0, -1.0):
        out = _walk(monkeypatch, sign)
        span = max(abs(d - D0) for d in out["d_vals"])
        assert span > 6.0, f"walk {sign:+.0f} stopped at {span:.2f} nm on a point its retry had rescued"


def test_every_recorded_point_is_the_rescued_fit(monkeypatch) -> None:
    out = _walk(monkeypatch, 1.0)
    for d, rm in zip(out["d_vals"], out["rmse_vals"], strict=True):
        assert rm == _rmse(d), f"d={d}: recorded {rm}, the retry gave {_rmse(d)}"
        assert rm <= THRESH
