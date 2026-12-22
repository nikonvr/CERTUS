"""A module opens without pandas, scipy.optimize nor scipy.interpolate: they load at their first use.

Measured on 2026-12-22, import of DESIGN on a calm machine: 4.6 s before, 2.6 s after. Two things undo it silently: a
file that imports one of them without naming it in `__lazy_modules__` (PEP 810), and code that touches it at import time
(a dataclass field annotated `pd.DataFrame` is enough).
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEAVY = ("pandas", "scipy", "openpyxl")
MODULES = (
    "certus.ui.certus_design_ui",
    "certus.ui.certus_strat_ui",
    "certus.ui.certus_re_ui",
    "certus.ui.certus_index_ui",
    "certus.ui.certus_index_spline_ui",
    "certus.ui.certus_field_ui",
    "certus.ui.certus_curve_smoother",
    "certus.ui.certus_substrate_ui",
    "certus.ui.certus_metal_single_gui",
    "certus.ui.certus_metal_bilayer_gui",
)


def test_no_module_of_the_suite_loads_them_at_import():
    code = (
        "import importlib, sys\n"
        f"for name in {MODULES!r}:\n"
        "    importlib.import_module(name)\n"
        "    print(name, [m for m in ('pandas', 'openpyxl', 'scipy.optimize', 'scipy.interpolate', 'scipy.stats')"
        " if m in sys.modules])\n"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300, check=False, cwd=ROOT)

    assert run.returncode == 0, run.stderr[-2000:]
    assert [line for line in run.stdout.splitlines() if line.startswith("certus.")] == [f"{name} []" for name in MODULES]


def test_every_file_that_imports_them_names_them_as_lazy():
    missing = []
    for path in sorted([*(ROOT / "certus").rglob("*.py"), *(ROOT / "certus_physics").rglob("*.py")]):
        body = ast.parse(path.read_text(encoding="utf-8")).body
        lazy = next((ast.literal_eval(n.value) for n in body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "__lazy_modules__"), [])
        for node in body:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            missing += [f"{path.name}:{node.lineno} {n}" for n in names if n.split(".")[0] in HEAVY and n not in lazy]

    assert missing == []
