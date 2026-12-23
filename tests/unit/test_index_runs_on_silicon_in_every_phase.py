"""INDEX runs on silicon.

Silicon has a table, not a dispersion formula: the worker asked for the formula first and refused every silicon run
("Unknown canonical substrate id").
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from test_index_fits_a_film_on_absorbing_silicon import FILM, K_SUB, N_SUB, THICKNESS_NM, WAVELENGTHS, _spectra

import certus.workers.certus_index_workers_opt_strat as strat
from certus.core.certus_index_config import DataType, OptimizationConfig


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
