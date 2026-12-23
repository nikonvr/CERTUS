"""INDEX runs on silicon, and its polish and its three subsets keep the absorption of the substrate.

Silicon has a table, not a dispersion formula: the worker asked for the formula first and refused every silicon run
("Unknown canonical substrate id"). Behind that refusal, phase 3 and phase 4 built their objective without the absorption
(audit 2026-12-23, P0-02).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from test_index_fits_a_film_on_absorbing_silicon import FILM, K_SUB, N_SUB, THICKNESS_NM, WAVELENGTHS, _spectra

import certus.workers.certus_index_workers as index_workers
import certus.workers.certus_index_workers_opt_strat as strat
from certus.core.certus_index_config import DataType, OptimizationConfig
from certus.core.certus_index_objectives import TLUObjective


def _config(**changes) -> OptimizationConfig:
    _, t = _spectra(True)
    settings = dict(
        target_data=pd.DataFrame({"lambda": WAVELENGTHS, "T": t}), data_type=DataType.TRANSMISSION, substrate="Silicon (Si)",
        thickness_min=50.0, thickness_max=1000.0, lambda_min=1000.0, lambda_max=2000.0,
        k_sub_data=K_SUB, substrate_thickness_nm=THICKNESS_NM, n_sub_data=N_SUB,
    )
    return OptimizationConfig(**(settings | changes))


def _worker(config: OptimizationConfig) -> SimpleNamespace:
    return SimpleNamespace(logger=logging.getLogger("test"), thickness_initial=None, config=config, best_params=FILM.copy())


def test_a_tabulated_substrate_needs_no_dispersion_formula() -> None:
    config = _config()
    assert config.substrate_sellmeier_id is None
    _, n_sub, *_ = strat.IndexOptimizationStrategy._prepare_run_inputs(_worker(config), config)
    np.testing.assert_array_equal(n_sub, N_SUB)


def test_a_substrate_without_table_nor_formula_is_still_refused() -> None:
    config = _config(n_sub_data=None)
    with pytest.raises(ValueError, match="Unknown canonical substrate id"):
        strat.IndexOptimizationStrategy._prepare_run_inputs(_worker(config), config)


def test_every_phase_of_the_fit_sees_the_absorption(monkeypatch) -> None:
    """A whole short run: every objective built by the worker carries the k of its own wavelengths."""
    built = []

    class Spy(TLUObjective):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(strat, "TLUObjective", Spy)
    monkeypatch.setattr(index_workers, "TLUObjective", Spy)
    config = _config()
    worker = _worker(config)
    *_, objective = strat.IndexOptimizationStrategy._prepare_run_inputs(worker, config)
    index_workers.OptimizationWorker._polish_objective(worker, objective)
    for offset in range(3):
        strat.IndexOptimizationStrategy._run_subset_optim(
            worker, slice(offset, None, 3), objective.wavelengths, objective.n_substrate, objective.target_T, None, None,
            objective.k_sub_data,
        )

    assert len(built) == 5
    for one in built:
        assert one.has_absorbing_substrate
        np.testing.assert_array_equal(one.k_sub_data, K_SUB[np.isin(WAVELENGTHS, one.wavelengths)])
        assert one(FILM) < 1e-12
