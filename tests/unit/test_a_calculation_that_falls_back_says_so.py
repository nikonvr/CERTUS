"""A calculation that cannot use what it was given, and goes on with something else, says so in the journal (audit 2026-12-22, lot B1).

Each case below returned a plausible number with no trace: the noise factors of the owner replaced by 0.5, 1, 2; the slit criterion of a
plan replaced by 999 nm; a filter that failed replaced by the raw spectrum. The VALUES are unchanged (rule C1), only the silence goes.
"""

from __future__ import annotations

import logging

import numpy as np
import pytest


def _warnings(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING)


@pytest.fixture(autouse=True)
def _heard(caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger("CERTUS"), "propagate", True)
    caplog.set_level(logging.WARNING, logger="CERTUS")


@pytest.mark.parametrize("raw", ["0.5; 1; 2", "abc", {"a": 1}])
def test_unreadable_noise_factors(caplog, raw):
    from certus.core.certus_strat_robustness_noise import _parse_noise_factors

    assert _parse_noise_factors(raw) == [0.5, 1.0, 2.0]
    assert repr(raw) in _warnings(caplog)


@pytest.mark.parametrize(("raw", "read"), [("[0.5, 1, 2]", [0.5, 1.0, 2.0]), ([0.25], [0.25]), ((0.25, 3), [0.25, 3.0]), (None, [0.5, 1.0, 2.0])])
def test_readable_noise_factors_are_read_without_a_word(caplog, raw, read):
    from certus.core.certus_strat_robustness_noise import _parse_noise_factors

    assert _parse_noise_factors(raw) == read
    assert not _warnings(caplog)


def test_a_slit_criterion_that_cannot_be_computed(caplog, monkeypatch):
    from certus.core import certus_strat_robustness as robustness

    def fails(*_args):
        raise ValueError("no index at 512 nm")

    monkeypatch.setattr(robustness, "_calculate_strategy_spectral_resolution", fails)
    assert robustness._limiting_slit({"strategy_id": 7}, np.ones(3), {}, logging.getLogger("CERTUS")) == (999.0, -1)
    assert "7" in _warnings(caplog)
    assert "no index at 512 nm" in _warnings(caplog)


@pytest.mark.parametrize("function", ["_remove_spikes", "_estimate_noise_level", "smooth_spectrum_auto", "dynamic_savgol_blend"])
def test_a_filter_that_fails(caplog, monkeypatch, function):
    from certus.utils import certus_spectral_preproc as preproc

    def fails(*_args, **_kwargs):
        raise ValueError("filter failed")

    x = np.linspace(400.0, 800.0, 101)
    y = 50.0 + 10.0 * np.sin(x / 20.0)
    arguments = {"_remove_spikes": (y,), "_estimate_noise_level": (y,), "smooth_spectrum_auto": (x, y), "dynamic_savgol_blend": (x, y, 9, 2, 15)}
    monkeypatch.setattr(preproc, "savgol_filter", fails)
    getattr(preproc, function)(*arguments[function])
    assert "filter failed" in _warnings(caplog)


def test_an_unknown_validation_status(caplog):
    from certus.core.certus_metrology import ValidationStatus
    from certus.utils.certus_design_services import DesignStrategyService

    request = DesignStrategyService._normalize_request({"config": {}, "status": "refused"})
    assert request.status is ValidationStatus.OK
    assert any("refused" in w for w in request.warnings)


def test_an_unreadable_robustness_result(caplog):
    from certus.utils.certus_strat_context import _extract_rmse_p95_for_noise

    assert _extract_rmse_p95_for_noise({"results_per_noise": [{"noise_level": 0.05, "rmse_p95": "n/a"}]}, 0.05) == float("inf")
    assert "n/a" in _warnings(caplog)
