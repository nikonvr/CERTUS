## Summary

Describe the change and the motivation behind it.

## Type of Change

- [ ] Bug fix (includes a red-then-green regression test)
- [ ] Physics / numerical kernel change (oracle verified + `c1_diff.py` checked)
- [ ] New feature / SDK / interoperability
- [ ] Refactoring / architecture debt reduction
- [ ] Documentation / CI / governance

## Verification

- [ ] `python -m mypy`
- [ ] `python -m ruff check certus tests scripts tools CERTUS_*.py certus_*.py`
- [ ] `python -m pytest tests/oracle/ -q --no-cov`
- [ ] Relevant `tests/unit/` and `tests/ui/` suites
- [ ] `python scripts/coherence_md.py`, `python scripts/check_claude_md.py`, `python scripts/check_docs.py`

## Checklist

- [ ] No secrets, proprietary files, or third-party private data added
- [ ] All code, comments, and logs under `certus/` are in ASCII English
- [ ] No upward layer import or new import cycle introduced
- [ ] Inactive default parameters remain bit-identical (C1)
