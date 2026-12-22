"""Importing a calculation module does not redirect the journal of the program that imports it.

`certus_substrate_index_tools` set the common "CERTUS" logger up at import: from then on the messages of the program went
to `certus_certus_substrate_index.log`, and the handlers it had installed, its window included, were gone (2026-12-22).
Only a program sets the journal up, when it starts.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CODE = """
import importlib, logging, pathlib, sys
handler = logging.NullHandler()
logger = logging.getLogger("CERTUS")
logger.addHandler(handler)
for path in sorted(p for part in {parts!r} for p in pathlib.Path("certus", part).rglob("*.py")):
    if path.name == "__init__.py":
        continue
    name = ".".join(path.with_suffix("").parts)
    importlib.import_module(name)
    if handler not in logger.handlers:
        print("REDIRECTED", name)
        logger.addHandler(handler)
print("DONE")
"""


def test_no_calculation_module_sets_the_journal_up_at_import():
    code = CODE.format(parts=("core", "physics", "domain", "spline", "utils", "workers"))
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300, check=False, cwd=ROOT)

    assert run.stdout.splitlines()[-1:] == ["DONE"], run.stderr[-2000:]
    assert [line for line in run.stdout.splitlines() if line.startswith("REDIRECTED")] == []
