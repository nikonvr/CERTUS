"""`coherence_md.py` compares the depths that the documents quote with those of the code. It must find the ones of the code.

From 2026-09-27 (the `if mode == ...` chain became the table `_MODE_BUDGETS`) to 2026-12-22 it found none, and printed "0 disagreement".
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_check_reads_the_table_that_the_application_uses():
    spec = importlib.util.spec_from_file_location("coherence_md", ROOT / "scripts" / "coherence_md.py")
    assert spec is not None
    assert spec.loader is not None
    coherence = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(coherence)
    from certus.ui.certus_strat_ui_state import _MODE_BUDGETS

    assert coherence._profondeurs_par_mode() == _MODE_BUDGETS
    assert {"fast", "premium", "deep"} <= _MODE_BUDGETS.keys()
