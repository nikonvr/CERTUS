"""`pip install` of the wheel must give a library that imports.

Measured 2026-12-22 in a clean environment: the wheel held `certus/` alone, `certus` imports `certus_physics` (a package at the root of the
repository), and 173 of its 393 modules could not be imported. The command `certus info` worked, which is why nobody had seen it.
"""

from __future__ import annotations

import ast
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: Imported by the windows only, and shipped with the desktop release (PyInstaller), not with the library.
DESKTOP_ONLY = {"orchestre_multigraine"}


def _imported_from_the_repository() -> dict[str, str]:
    """Top-level name -> one file that imports it, for the names that are packages or modules of this repository other than `certus`."""
    found: dict[str, str] = {}
    for path in sorted((ROOT / "certus").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                names = [node.module]
            for name in {n.split(".")[0] for n in names} - {"certus"}:
                if (ROOT / name).is_dir() and any((ROOT / name).glob("*.py")):
                    found.setdefault(name, str(path.relative_to(ROOT)))
    return found


def test_every_package_of_the_repository_that_certus_imports_is_in_the_wheel():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    include = config["tool"]["setuptools"]["packages"]["find"]["include"]
    imported = _imported_from_the_repository()
    assert "certus_physics" in imported  # the search finds what it must find
    missing = {n: f for n, f in imported.items() if n not in DESKTOP_ONLY and not any(fnmatch(n, pattern) for pattern in include)}
    assert not missing, f"imported by certus, absent from the wheel: {missing}"
