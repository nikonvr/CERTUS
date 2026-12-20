# Contributing to CERTUS

Thank you for contributing to CERTUS. This repository contains scientific
optical thin-film code where a silent numerical error can produce a faulty
physical filter without raising an exception.

## Environment Setup

CERTUS currently targets Python 3.15 (`requires-python = ">=3.15.1,<3.16"`)
and runs from source:

```bash
uv sync --no-install-project --extra dev
python scripts/preflight.py
```

## Core Rules

1. **Public repository**: never commit secrets, third-party proprietary schemas,
   or private customer/lab data (including spreadsheet metadata).
2. **English in `certus/`**: comments, docstrings, and logs inside `certus/`
   must be written in ASCII English (enforced by
   `tests/unit/test_certus_is_written_in_english.py`).
3. **Physics conventions**: Macleod complex index `n - ik` with `k >= 0`
   everywhere; `compute_RT_from_matrix` is the single source of truth for R/T
   extraction.
4. **Architecture boundaries**: `certus.domain`, `certus.physics`, `certus.core`,
   `certus.api`, and `certus.cli` must never import `PyQt6` or `certus.ui`.
5. **Bit-identical inactive paths (C1)**: new optional parameters default to
   inactive and preserve baseline behavior bit-for-bit.
6. **Red-then-green bug fixes (C3)**: add a failing test reproducing the bug
   before applying the fix. One logical change per commit.
7. **Lint & debt ratchets**: never run `ruff check --fix`, never grow
   `extend-ignore` in `pyproject.toml`, and lower ceilings in
   `tests/architecture_debt.json` whenever debt shrinks.

## Validation Commands

```bash
python -m mypy
python -m ruff check certus tests scripts tools CERTUS_*.py certus_*.py
python -m pytest tests/oracle/ -q --no-cov
python -m pytest tests/unit/ -q --no-cov
python -m pytest tests/ui/ -q --no-cov
python scripts/coherence_md.py
python scripts/check_claude_md.py
python scripts/check_docs.py
```

## Pull Request Checklist

- [ ] All checks above pass with `0 failed`
- [ ] New physics or interchange behavior has unit/oracle tests
- [ ] No new upward layer edges, import cycles, or untyped core functions
- [ ] Documentation updated when public API or CLI behavior changes
