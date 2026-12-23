"""Phase A picks its wavelengths on the mean stack deposited so far; a crashed run has no thickness to average.

A run that crashes returns `nominal + cause * 1e6` nm. One such run out of a hundred moved the mean of its layer by 10000 nm, and
the matrices handed to the choice of the next wavelengths were those of that absurd stack.
"""

from __future__ import annotations

import logging

import numpy as np
import pytest

import certus.core.certus_strat_objectives as objectives

NOMINAL = [100.0, 150.0, 80.0]
RUNS = 4


def _mean_stacks(monkeypatch, updates: list[list[float]]) -> list[list[float]]:
    """Run the Phase A loop on imposed thicknesses and return the mean stack each layer was given."""
    seen: list[list[float]] = []
    kernel_seen: list[list[float]] = []

    def matrices(_wls, _n_h, _n_l, stack, _i_layer):
        kernel_seen.append(list(stack))
        return np.zeros((1, 2, 2), dtype=np.complex128)

    def select(*_args, current_avg_stack=None, **_kwargs):
        seen.append(list(current_avg_stack))
        return [{"wl": 500.0}], {500.0: 1.0}

    def layer_outcome(_candidates, i_layer, *_args, **_kwargs):
        return [{"wl": 500.0, "cost": 1.0, "std_dev": 1.0}], updates[i_layer]

    monkeypatch.setattr(objectives, "precompute_matrix_cache_kernel", matrices)
    monkeypatch.setattr(objectives, "_select_candidates_phase_a", select)
    monkeypatch.setattr(objectives, "_service_validate_candidates_phase_a", layer_outcome)
    clues = {500.0: {"H": 2.35 + 0j, "L": 1.46 + 0j, "substrate": 1.52 + 0j}}
    objectives._run_phase_a_hybrid_loop(
        {"mc_runs_block": RUNS}, NOMINAL, clues, np.array([500.0]), len(NOMINAL), logging.getLogger("test"), None, 500.0
    )
    assert seen == kernel_seen
    return seen


@pytest.mark.parametrize("cause", [1, 2, 3, 4])
def test_a_crashed_run_leaves_the_mean_of_the_others(monkeypatch, cause) -> None:
    updates = [[101.0, 99.0, 102.0, NOMINAL[0] + cause * 1e6], [150.0] * RUNS, [80.0] * RUNS]

    stacks = _mean_stacks(monkeypatch, updates)

    assert stacks[1] == [np.mean([101.0, 99.0, 102.0])]
    assert stacks[2] == [np.mean([101.0, 99.0, 102.0]), 150.0]


def test_a_layer_where_every_run_crashed_counts_for_its_nominal_thickness(monkeypatch) -> None:
    updates = [[NOMINAL[0] + 1e6] * RUNS, [150.0] * RUNS, [80.0] * RUNS]

    assert _mean_stacks(monkeypatch, updates)[1] == [NOMINAL[0]]


def test_without_a_crash_the_mean_keeps_its_bits(monkeypatch) -> None:
    rng = np.random.default_rng(3)
    updates = [list(d + rng.normal(0.0, 0.7, RUNS)) for d in NOMINAL]

    stacks = _mean_stacks(monkeypatch, updates)

    assert [float(v).hex() for v in stacks[2]] == [float(np.mean(updates[j])).hex() for j in range(2)]
