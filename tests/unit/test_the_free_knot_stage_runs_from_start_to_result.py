"""The free-knot stage of INDEX SPLINE, run for real on a synthetic film: SOL3 (n and ln k) and SOL3b (ln k alone).

Until 2026-12-22 no test ran this stage to its result: the neighbours stop it at the first phase or read its source.
The film is known, so what the stage returns can be checked: no worse than its start, and T of the returned n, k and d.
"""

from __future__ import annotations

import logging
import threading

import numpy as np
import pytest

from certus.spline import spline_workers as sw
from certus.spline.certus_index_spline_config import SplineOptConfig
from certus.spline.certus_index_spline_core import _reflectance_absolute_backside_from_nk
from certus.spline.spline_objective import nk_from_x_pwlnk
from certus.utils.certus_index_utils import (
    DataType,
    _ratio_theoretical_from_nk,
    _reflectance_ratio_theoretical_from_nk,
    _transmittance_absolute_from_nk,
)

LAM = np.linspace(420.0, 1600.0, 60)
SUBSTRATE = np.full(LAM.size, 1.52)
D_NM = 430.0


def _film(shift: float = 0.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Knots, n and ln k of a decreasing index, moved by `shift` for a start that is not the solution."""
    sk = np.linspace(1.0 / LAM.max(), 1.0 / LAM.min(), 5)
    n = 1.92 + 0.10 * np.linspace(0.0, 1.0, 5) ** 2 + shift
    return sk, n, np.log(1e-4 + 4e-3 * np.linspace(0.0, 1.0, 5) ** 3) + shift


def config(data_type: DataType = DataType.TRANSMISSION, ratio: bool = False, min_spacing: float = 0.02) -> SplineOptConfig:
    sk, n, lnk = _film()
    n_l, k_l = nk_from_x_pwlnk(np.concatenate(([D_NM], n, lnk)), LAM, sk, 1e-5, 1.0, sig_pre=1.0 / LAM, n_mono_band_nm=None, profile_interp="smooth")
    t_of = _ratio_theoretical_from_nk if ratio else _transmittance_absolute_from_nk
    r_of = _reflectance_ratio_theoretical_from_nk if ratio else _reflectance_absolute_backside_from_nk
    return SplineOptConfig(
        lam_nm=LAM,
        t_exp=t_of(LAM, n_l, k_l, D_NM, SUBSTRATE),
        r_exp=r_of(LAM, n_l, k_l, D_NM, SUBSTRATE) if data_type is DataType.BOTH else None,
        n_sub=SUBSTRATE,
        data_type=data_type,
        n_seg=4,
        d_lo=350.0,
        d_hi=520.0,
        weight_t=1.0,
        weight_r=1.0,
        substrate_name="test",
        t_is_ratio=ratio,
        spline_min_delta_lambda_over_lambda_mean=min_spacing,
    )


def start(shift: float = 0.01, d: float = D_NM + 3.0, packed: bool = True, **more) -> dict:
    sk, n, lnk = _film(shift)
    base = {"sigma_knots": sk, "n_nodes_physical": n, "L_nodes": lnk, "d_nm": d}
    if packed:
        base["x"] = np.concatenate(([d], n, lnk))
    return base | more


def run_stage(monkeypatch, cfg: SplineOptConfig, base: dict, *, optimize_n: bool, stop: bool = False, **more):
    """The stage with short budgets: its result, the messages of its journal, its progress and its live results."""
    monkeypatch.setattr(sw, "_free_knot_phase_budgets", lambda _cfg, both: (150, 200, 250, [150, 200] + ([250] if both else []), 600.0 if both else 350.0))
    messages: list[str] = []
    listener = logging.Handler()
    listener.emit = lambda record: messages.append(record.getMessage())
    logger = logging.getLogger("CERTUS")
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    logger.addHandler(listener)
    event = threading.Event()
    if stop:
        event.set()
    progress: list[tuple] = []
    live: list[dict] = []
    try:
        out = sw._run_free_knot_stage(cfg, base, event, lambda *a: progress.append(a), live.append, optimize_n=optimize_n, **more)
    finally:
        logger.removeHandler(listener)
    return out, messages, progress, live


CASES = {
    "sol3_t": ({}, {}, {"optimize_n": True}),
    "sol3_both_ratio": ({"data_type": DataType.BOTH, "ratio": True}, {}, {"optimize_n": True}),
    "sol3_both_no_spacing": ({"data_type": DataType.BOTH, "min_spacing": 0.0}, {}, {"optimize_n": True}),
    "sol3_legacy_start": ({}, {"packed": False}, {"optimize_n": True, "apply_result_finalize": False}),
    "sol3b_t": ({}, {"rmse": 1.0}, {"optimize_n": False}),
    "sol3b_both": ({"data_type": DataType.BOTH}, {}, {"optimize_n": False}),
}


@pytest.mark.parametrize("case", CASES)
def test_the_result_is_no_worse_than_the_start_and_matches_its_own_curves(monkeypatch, case) -> None:
    of_config, of_start, of_stage = CASES[case]
    cfg, base = config(**of_config), start(**of_start)
    out, messages, progress, live = run_stage(monkeypatch, cfg, base, **of_stage)

    warm = _rmse(cfg, base["sigma_knots"], base["n_nodes_physical"], base["L_nodes"], base["d_nm"])
    assert out["rmse"] < 0.5 * warm, "the stage must get closer to the film, even with short budgets"
    assert out["rmse"] == pytest.approx(np.sqrt(out["mse"]))

    t_of = _ratio_theoretical_from_nk if cfg.t_is_ratio else _transmittance_absolute_from_nk
    shown = np.isfinite(out["t_theo"])
    np.testing.assert_array_equal(out["t_theo"][shown], t_of(LAM, out["n_lam"], out["k_lam"], out["d_nm"], SUBSTRATE)[shown])
    assert (out["r_theo"] is not None) == (cfg.data_type is DataType.BOTH)

    if of_stage["optimize_n"]:
        assert out["x_encoding"] == "split_sigma_free_knots"
        assert sum("phase 3 (ultra-fine)" in m for m in messages) == 1
    else:
        assert out["x_encoding"] == "lnk_spline_free_knots"
        np.testing.assert_array_equal(out["n_nodes_physical"], base["n_nodes_physical"])  # n does not move
        assert not any("phase 3" in m for m in messages)
    # SOL2 and SOL3 measure the same start: the warning fired every time while SOL3 was read with the SOL2 decoder (L3-m1).
    assert not any("initial deviation SOL2 vs SOL3" in m for m in messages)
    aligned = of_stage["optimize_n"] and "x" in base
    assert sum("initial alignment" in m for m in messages) == int(aligned)
    assert progress[-1] == (100, f"{of_stage.get('stage_name', 'SOL 3')}: done.")
    assert len(live) == (1 if of_stage.get("apply_result_finalize", True) else 0)


def _rmse(cfg: SplineOptConfig, sk, n, lnk, d) -> float:
    """RMSE of a start on the grid and with the weights of the objective, SOL2 way."""
    lam_f, sig_f, n_sub, w, inv_npix, t_exp, r_exp = sw.build_spline_objective_masked_grid(cfg)
    n_l, k_l = nk_from_x_pwlnk(np.concatenate(([d], n, lnk)), lam_f, sk, cfg.k_clip_lo, cfg.k_clip_hi, sig_pre=sig_f, n_mono_band_nm=None, profile_interp="smooth")
    mse = sw.spline_objective_mse_on_masked_grid(cfg, lam_f=lam_f, n_sub_f=n_sub, w=w, inv_npix=inv_npix, t_exp_f=t_exp, r_exp_f=r_exp, n_l=n_l, k_l=k_l, d=d)
    return float(np.sqrt(mse))


def test_sol3b_is_skipped_when_its_projected_start_is_worse_than_the_solution_that_comes_in(monkeypatch) -> None:
    out, messages, progress, live = run_stage(monkeypatch, config(), start(rmse=1e-9), optimize_n=False, stage_name="SOL 3b")
    assert out is None
    assert any("sol3b_projection_skip" in m for m in messages)
    assert progress == [(100, "SOL 3b: skipped (warm projection degrades RMSE).")]
    assert live == []


@pytest.mark.parametrize("optimize_n", [True, False])
def test_a_stage_that_is_stopped_at_once_returns_its_start(monkeypatch, optimize_n) -> None:
    base = start()
    out, _, _, _ = run_stage(monkeypatch, config(), base, optimize_n=optimize_n, stop=True)
    assert out["d_nm"] == base["d_nm"]
    assert out["rmse"] < 1.0, "the 1e30 that stops the optimiser is not an RMSE (L3-m2)"
