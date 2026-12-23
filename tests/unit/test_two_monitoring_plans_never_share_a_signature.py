"""Two strategies with the same blocks are two plans when their Rate layers, slit or test glasses differ.

The signature keyed the consensus scores and dropped the duplicates among the survivors on the blocks alone: a plan could be
thrown away as the copy of another one, or receive the score computed for it.
"""

from __future__ import annotations

import pytest

from certus.core.certus_strat_consensus import _consensus_strategy_identity
from certus.utils.certus_strat_context import _blocks_signature, _strategy_signature

BLOCKS = [{"start": 0, "end": 3, "wavelength": 500.0}, {"start": 4, "end": 7, "wavelength": 620.0}]


def _plan(**extra) -> dict:
    return {"strategy_id": "s", "n_blocks": 2, "blocks": BLOCKS, **extra}


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ({}, {"rate_layers": [7]}),
        ({"rate_layers": [6, 7]}, {"rate_layers": [7]}),
        ({}, {"monochromator_resolution_nm": 1.0}),
        ({"monochromator_resolution_nm": 1.0}, {"monochromator_resolution_nm": 5.0}),
        ({}, {"witness_reset_layers": [4]}),
        ({"rate_layers": [4]}, {"witness_reset_layers": [4]}),
    ],
)
def test_what_changes_the_simulation_changes_the_signature(one, other) -> None:
    assert _strategy_signature(_plan(**one)) != _strategy_signature(_plan(**other))
    assert _consensus_strategy_identity(_plan(**one))[1] != _consensus_strategy_identity(_plan(**other))[1]


@pytest.mark.parametrize("key", ["rate_layers", "monochromator_resolution_nm", "witness_reset_layers"])
def test_an_absent_setting_keeps_the_signature_it_always_had(key) -> None:
    former = (2, _blocks_signature(BLOCKS))
    assert _strategy_signature(_plan()) == former
    assert _strategy_signature(_plan(**{key: None})) == former


def test_the_order_of_the_layers_does_not_make_another_plan() -> None:
    assert _strategy_signature(_plan(rate_layers=[7, 6])) == _strategy_signature(_plan(rate_layers=[6, 7]))


def test_the_test_glasses_read_the_same_as_a_list_or_as_text() -> None:
    assert _strategy_signature(_plan(witness_reset_layers=[4, 6])) == _strategy_signature(_plan(witness_reset_layers="6;4"))
    assert _strategy_signature(_plan(witness_reset_layers="")) == _strategy_signature(_plan())
