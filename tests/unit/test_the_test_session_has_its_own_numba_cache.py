"""The test session compiles the kernels in a Numba cache of its own (chantier 8, owner decision 2026-11-20).

Measured on 2026-11-20 (reports/chantier08_2026-11-20/bilan.md): STRAT is bit-identical from run to run for a given
Numba cache, but the 36c bench gave 1 436 strategies on the cache the 16 processes of the validation had filled and
1 446 on a virgin one: the fastmath kernels change their last bits with the context each specialization was compiled
in. The applications and the benches therefore keep `CERTUS_Numba_Cache/<key>`, and the tests compile in
`CERTUS_Numba_Cache/<key>-tests`, so a validation never hands its specializations to a bench.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HEAD = (
    "import json, os, sys; sys.path.insert(0, sys.argv[1]);"
    "from certus.core.certus_core import TEST_NUMBA_CACHE_SUFFIX, ensure_numba_cache_dir, numba_cache_dir, numba_cache_key;"
)


def _fresh(code: str, tmp_path: Path, **environment: str) -> dict:
    env = {**os.environ, "TMP": str(tmp_path), "TEMP": str(tmp_path), "TMPDIR": str(tmp_path)}
    env.pop("NUMBA_CACHE_DIR", None)
    env.update(environment)
    out = subprocess.run([sys.executable, "-c", code, str(ROOT)], env=env, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_the_test_directory_is_the_keyed_one_with_its_suffix(tmp_path) -> None:
    got = _fresh(HEAD + "returned = ensure_numba_cache_dir(TEST_NUMBA_CACHE_SUFFIX);"
                 "print(json.dumps({'returned': returned, 'app': numba_cache_dir(), 'key': numba_cache_key(),"
                 " 'suffix': TEST_NUMBA_CACHE_SUFFIX}))", tmp_path)

    assert got["suffix"] == "-tests"
    assert Path(got["returned"]) == tmp_path / "CERTUS_Numba_Cache" / (got["key"] + "-tests")
    assert Path(got["returned"]).is_dir()
    assert Path(got["app"]) == tmp_path / "CERTUS_Numba_Cache" / got["key"]
    assert got["returned"] != got["app"]


def test_the_applications_keep_the_directory_of_before(tmp_path) -> None:
    got = _fresh(HEAD + "print(json.dumps({'returned': ensure_numba_cache_dir(), 'key': numba_cache_key()}))", tmp_path)

    assert Path(got["returned"]) == tmp_path / "CERTUS_Numba_Cache" / got["key"]


def test_a_directory_chosen_by_the_caller_still_wins(tmp_path) -> None:
    chosen = str(tmp_path / "mine")
    got = _fresh(HEAD + "print(json.dumps({'returned': ensure_numba_cache_dir(TEST_NUMBA_CACHE_SUFFIX)}))", tmp_path,
                 NUMBA_CACHE_DIR=chosen)

    assert got["returned"] == chosen


def test_the_test_session_asks_for_its_own_directory() -> None:
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "ensure_numba_cache_dir(TEST_NUMBA_CACHE_SUFFIX)" in source
