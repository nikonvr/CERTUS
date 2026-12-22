"""A comment that cites a line number is wrong at the next edit: cite the function or the file.

On 2026-12-22 nine comments of `certus/` cited lines ("cf. line 860", "line 2514" in a file of 989
lines) and none of them still led to the right place. The strings shown to the user are not read here.
"""

from __future__ import annotations

import io
import re
import subprocess
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: `file.py:123`, "line 123", "lines 12, 34", "L+320".
LINE_NUMBER = re.compile(r"\.py:\d+|\blines? \d{2,}|\bL\+\d+")
#: Never edited without need (Numba kernels, see CLAUDE.md §3): one old comment remains there.
LEFT_ALONE = {"certus/core/_certus_physics_impl.py"}


def _cited_lines(source: str) -> list[str]:
    comments = (t for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT)
    return [f"{t.start[0]}: {t.string}" for t in comments if LINE_NUMBER.search(t.string)]


def test_the_search_finds_a_cited_line() -> None:
    assert _cited_lines("x = 1  # see foo.py:12\n# cf. line 860\ny = 'line 860'\n") == ["1: # see foo.py:12", "2: # cf. line 860"]


def test_no_comment_cites_a_line_number() -> None:
    files = subprocess.run(
        ["git", "ls-files", "certus/*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split("\n")
    found = [
        f"{name}:{hit}"
        for name in filter(None, files)
        if name not in LEFT_ALONE and (ROOT / name).exists()
        for hit in _cited_lines((ROOT / name).read_text(encoding="utf-8"))
    ]
    assert not found, "name the function instead of its line:\n" + "\n".join(found)
