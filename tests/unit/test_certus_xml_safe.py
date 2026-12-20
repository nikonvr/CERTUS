"""Unit tests for safe XML parsing, clean-room validators, and dispersion guards."""

from __future__ import annotations

import numpy as np
import pytest

from certus.utils.certus_lpr_import import evaluate_dispersion_n, parse_lpr_xml
from certus.utils.certus_toms_tpr_lmr import parse_lmr_xml, parse_tpr_xml
from certus.utils.certus_xml_safe import (
    safe_parse_xml,
    validate_lmr_structure,
    validate_lpr_structure,
    validate_tpr_structure,
)


def test_safe_parse_xml_rejects_doctype_and_entity() -> None:
    xxe_payload = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><process>&xxe;</process>'
    with pytest.raises(ValueError, match="DOCTYPE"):
        safe_parse_xml(xxe_payload)
    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_lpr_xml(xxe_payload)
    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_tpr_xml(xxe_payload)
    with pytest.raises(ValueError, match="DOCTYPE"):
        parse_lmr_xml(xxe_payload)


def test_safe_parse_xml_rejects_oversized_payload() -> None:
    with pytest.raises(ValueError, match="maximum allowed size"):
        safe_parse_xml("<process/>", max_bytes=4)


def test_clean_room_validators_reject_invalid_documents() -> None:
    with pytest.raises(ValueError, match="LPR root element"):
        validate_lpr_structure("<wrong/>")
    with pytest.raises(ValueError, match="TPR root element"):
        validate_tpr_structure("<wrong/>")
    with pytest.raises(ValueError, match="LMR root element"):
        validate_lmr_structure("<wrong/>")


def test_evaluate_dispersion_n_guards_pole_and_negative_radicand() -> None:
    with pytest.raises(ValueError, match="pole singularity"):
        evaluate_dispersion_n("sellmeier1", {"a0": 1.0, "a1": 1.0, "a2": 0.25}, np.array([500.0]))
    with pytest.raises(ValueError, match="negative value"):
        evaluate_dispersion_n("sellmeier1", {"a0": 1.0, "a1": -5.0, "a2": 0.01}, np.array([500.0]))
    with pytest.raises(ValueError, match="pole singularity"):
        evaluate_dispersion_n("hartmann1", {"a0": 1.5, "a1": 0.1, "a2": 0.5}, np.array([500.0]))
    with pytest.raises(ValueError, match="finite"):
        evaluate_dispersion_n("cauchy", {"a0": 1.5, "a1": 0.0, "a2": 0.0}, np.array([np.nan]))
