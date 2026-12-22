"""A setting of a configuration file that cannot be read is named in the journal, with its value (audit 2026-12-22, lot B1).

The three cases were written at the debug level only, as "Silenced exception": the file opened, and the run took another value.
"""

from __future__ import annotations

import logging

import pytest

from certus.utils.certus_index_utils import normalize_index_config


@pytest.mark.parametrize(("key", "value"), [("stack_string", "1, 2, x"), ("l0", "15OO"), ("robustness_noise_factors", "[0.5; 1]")])
def test_the_journal_names_the_setting_and_its_value(caplog, key, value):
    caplog.set_level(logging.WARNING, logger="CERTUS")
    normalize_index_config({key: value})
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(said) == 1
    assert key in said[0]
    assert value in said[0]


def test_readable_settings_are_read_without_a_word(caplog):
    caplog.set_level(logging.WARNING, logger="CERTUS")
    out = normalize_index_config({"stack_string": "1, 2, 0.5", "l0": "1500,5", "robustness_noise_factors": "[0.5, 1]"})
    assert (out["stack_multipliers"], out["l0"], out["robustness_noise_factors"]) == ([1.0, 2.0, 0.5], 1500.5, [0.5, 1])
    assert not caplog.records
