"""The final local search tries every wavelength of the control grid and accepts a small rate of stopped draws.

An optical layer moved by +-60 nm at most while a Rate layer was tried on the whole grid: the result depended on the Rate
layers of the start. And one stop more in thousands of draws was enough to refuse a plan twice as accurate.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from certus.core.certus_strat_local_search import (
    MAX_STOP_RATE,
    STOP_PENALTY,
    LocalSearchConfig,
    accepts_stops,
    candidates,
    joint_local_search,
    span_setting,
    stop_factor,
    wavelength_of,
)


@pytest.fixture(autouse=True)
def _window_ends_with_the_test(qapp, monkeypatch):
    from qt_lifecycle import qt_lifecycle

    yield from qt_lifecycle(qapp, monkeypatch, "STRAT local search settings", main_windows_only=True)


GRID = tuple(float(w) for w in range(450, 701))
START = {"blocks": [{"start": 0, "end": 2, "wavelength": 470.0}], "rate_layers": []}


def _cfg(**kw) -> LocalSearchConfig:
    return LocalSearchConfig(grid=GRID, search_runs=1000, check_runs=2000, allow_rate=False, **{"span_nm": 0.0, **kw})


def _evaluator(rate: float, gain: float):
    """Layer 1 at 650 nm, 180 nm away from the start, divides the error by `gain` and stops at `rate`; nothing else changes it."""

    def evaluate(plan, seed, runs):
        noise = np.random.default_rng(seed).normal(0.0, 0.02, size=(3, runs))
        there = wavelength_of(plan, 1) == 650.0
        stopped = np.zeros(runs, dtype=bool)
        stopped[: round(rate * runs) if there else 0] = True
        return [((1.0 / gain if there else 1.0) * (1.0 + n), stopped.copy()) for n in noise]

    return evaluate


def _moves(rate: float, gain: float, **kw) -> bool:
    plan, report = joint_local_search(START, _evaluator(rate, gain), 2, _cfg(**kw), 11, (101, 102))
    assert report["accepted"] is (wavelength_of(plan, 1) == 650.0)
    return report["accepted"]


def test_an_optical_layer_reaches_both_ends_of_the_grid() -> None:
    reached = {wavelength_of(plan, 1) for _label, plan in candidates(START, 1, _cfg())}
    assert {450.0, 480.0, 650.0, 700.0} <= reached
    assert max(wavelength_of(plan, 1) for _label, plan in candidates(START, 1, _cfg(span_nm=60.0))) == 530.0


def test_a_better_wavelength_far_from_the_start_is_found() -> None:
    assert _moves(rate=0.0, gain=2.0)
    assert not _moves(rate=0.0, gain=2.0, span_nm=60.0)


@pytest.mark.parametrize(
    ("rate", "gain", "accepted"),
    [(0.005, 1.05, True), (0.03, 1.05, False), (0.03, 1.5, True), (0.06, 10.0, False)],
    ids=["free below 1 %", "3 % for a small gain", "3 % for a large gain", "forbidden beyond 5 %"],
)
def test_rare_stops_are_weighed_against_the_accuracy(rate, gain, accepted) -> None:
    assert _moves(rate, gain, accept_stops=True) is accepted
    assert not _moves(rate, gain)  # the former rule: not one stop more


def test_the_penalty_grows_from_one_to_five_percent() -> None:
    def factor(rate: float) -> float:
        ev = [(np.ones(1000), np.arange(1000) < round(rate * 1000))]
        return stop_factor(ev, _cfg(accept_stops=True))

    assert [factor(r) for r in (0.0, 0.01, 0.03, MAX_STOP_RATE)] == pytest.approx([1.0, 1.0, 1.0 + STOP_PENALTY / 2, 1.0 + STOP_PENALTY])


def test_both_are_on_by_default_and_a_setting_gives_the_former_search_back() -> None:
    assert (span_setting({}), accepts_stops({})) == (0.0, True)
    assert (span_setting({"strat_local_search_span_nm": "60"}), accepts_stops({"strat_local_search_accept_stops": False})) == (60.0, False)
    assert span_setting({"strat_local_search_span_nm": "invalid"}) == 0.0


def test_the_two_settings_come_from_the_component_file(qapp, tmp_path) -> None:
    from CERTUS_STRAT import CertusStratApp

    source = Path(__file__).resolve().parents[2] / "example/example_strat/JSON-strat-example-fast.json"
    config = {**json.loads(source.read_text(encoding="utf-8")), "strat_local_search_span_nm": 60, "strat_local_search_accept_stops": False}
    path = tmp_path / "former_search.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    window = CertusStratApp()
    assert window.load_configuration(str(path))
    for collected in (window.collect_params(), window._collect_config()):
        assert (collected["strat_local_search_span_nm"], collected["strat_local_search_accept_stops"]) == (60, False)
