"""`scripts/gemini_gate.py` stops each fault seen in the executor's commit `22a809f2`, and lets a clean lot through.

Each case builds a throw-away repository on a `gemini/L1` branch, seeds ONE fault and checks the code the gate
reports. The clean case is the negative control of the others: without it, a gate that refuses everything
would pass them all.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "gemini_gate.py"

LOTS = {
    "L1": {
        "titre": "test",
        "allow": ["certus/ui/*.py", "pyproject.toml", "tests/ui/*.py", "tests/unit/test_*.py"],
        "pyproject_exclude_only": True,
        "max_type_ignores": 1,
    },
    "L9": {"titre": "moves", "allow": ["certus/ui/*.py", "tests/architecture_debt.json"], "moves": True},
}

PYPROJECT = '[tool.mypy]\nexclude = [\n  "certus[/\\\\\\\\]ui[/\\\\\\\\]a\\\\.py$",\n  "certus[/\\\\\\\\]ui[/\\\\\\\\]b\\\\.py$",\n]\n\n[tool.ruff.lint]\nextend-ignore = ["E402"]\n'


def _load():
    spec = importlib.util.spec_from_file_location("certus_scripts_gemini_gate", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate = _load()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _commit(repo: Path, subject: str, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        if text is None:
            _git(repo, "rm", "-q", rel)
        else:
            _write(repo, rel, text)
            _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", subject)


@pytest.fixture(scope="module")
def _template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("gate") / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.name", "CERTUS")
    _git(repo, "config", "user.email", "certus@example.invalid")
    _git(repo, "config", "core.autocrlf", "false")
    _git(repo, "config", "core.hooksPath", "")
    _commit(repo, "base", {
        "pyproject.toml": PYPROJECT,
        "certus/ui/w.py": "def f(x):\n    return x\n",
        "certus/physics/k.py": "K = 1\n",
        "tests/architecture_debt.json": json.dumps({"fonctions_longues": {"certus/ui/w.py::f": 400}}),
        "tests/coverage_floors.json": json.dumps({"lignes": {"certus/": 50.0}}),
        "tests/unit/test_a.py": "def test_one():\n    assert True\n",
    })
    _git(repo, "tag", "base")
    _git(repo, "checkout", "-q", "-b", "gemini/L1")
    _git(repo, "remote", "add", "origin", "https://github.com/example/repo.git")
    _git(repo, "remote", "set-url", "--push", "origin", "DISABLED-no-push")
    return repo


@pytest.fixture
def repo(_template: Path, tmp_path: Path) -> Path:
    """A fresh copy of the template: building a repository costs about ten git calls."""
    return Path(shutil.copytree(_template, tmp_path / "repo"))


def _codes(repo: Path, lot: str = "L1", **kw) -> list[str]:
    return sorted({v.code for v in gate.run_gate(repo, "base", "HEAD", lot, LOTS, tools=False, **kw)})


def test_a_clean_lot_goes_through(repo: Path) -> None:
    _commit(repo, "L1: annotate f", {"certus/ui/w.py": "def f(x: int) -> int:\n    return x\n"})
    assert _codes(repo) == []


def test_a_lot_off_its_gemini_branch_is_refused(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, "L1: annotate f", {"certus/ui/w.py": "def f(x: int) -> int:\n    return x\n"})
    assert _codes(repo) == ["branche"]


def test_a_remote_that_can_still_push_is_refused(repo: Path) -> None:
    _git(repo, "remote", "set-url", "--push", "origin", "https://github.com/example/repo.git")
    _commit(repo, "L1: annotate f", {"certus/ui/w.py": "def f(x: int) -> int:\n    return x\n"})
    assert _codes(repo) == ["poussee"]


def test_a_calculation_package_is_closed_whatever_the_lot_says(repo: Path) -> None:
    lots = {"L1": dict(LOTS["L1"], allow=["*"])}
    _commit(repo, "L1: tweak", {"certus/physics/k.py": "K = 2\n"})
    assert {v.code for v in gate.run_gate(repo, "base", "HEAD", "L1", lots, tools=False)} == {"G2"}


def test_a_file_outside_the_lot_is_refused(repo: Path) -> None:
    _commit(repo, "L1: add a page", {"pages/x.html": "<p>x</p>\n"})
    assert _codes(repo) == ["perimetre"]


def test_a_file_the_lot_denies_is_refused_even_inside_its_allow_list(repo: Path) -> None:
    lots = {"L1": dict(LOTS["L1"], deny=["certus/ui/w.py"])}
    _commit(repo, "L1: edit the denied file", {"certus/ui/w.py": "def f(x):\n    return x + 0\n"})
    assert {v.code for v in gate.run_gate(repo, "base", "HEAD", "L1", lots, tools=False)} == {"perimetre"}


def test_a_frozen_test_reference_changes_only_when_the_lot_names_it(repo: Path) -> None:
    lots = {"L1": dict(LOTS["L1"], allow=[*LOTS["L1"]["allow"], "tests/ui/*_reference.json"])}
    _commit(repo, "L1: freeze a reference", {"tests/ui/w_reference.json": "[1]\n"})
    _git(repo, "tag", "-f", "base")
    _commit(repo, "L1: move the reference", {"tests/ui/w_reference.json": "[2]\n"})
    assert {v.code for v in gate.run_gate(repo, "base", "HEAD", "L1", lots, tools=False)} == {"test-modifie"}


def test_pyproject_may_only_lose_ui_exclude_lines(repo: Path) -> None:
    shorter = PYPROJECT.replace('  "certus[/\\\\\\\\]ui[/\\\\\\\\]b\\\\.py$",\n', "")
    _commit(repo, "L1: type b", {"pyproject.toml": shorter})
    assert _codes(repo) == []
    _commit(repo, "L1: relax ruff", {"pyproject.toml": shorter.replace('["E402"]', '["E402", "F821"]')})
    assert _codes(repo) == ["pyproject"]


def test_a_debt_ceiling_that_rises_is_refused(repo: Path) -> None:
    raised = json.dumps({"fonctions_longues": {"certus/ui/w.py::f": 401}})
    _commit(repo, "L9: move [move]", {"tests/architecture_debt.json": raised})
    assert _codes(repo, "L9") == ["dette"]


def test_a_coverage_floor_that_drops_is_refused(repo: Path) -> None:
    lots = {"L1": dict(LOTS["L1"], allow=["tests/coverage_floors.json"])}
    _commit(repo, "L1: floors", {"tests/coverage_floors.json": json.dumps({"lignes": {"certus/": 49.0}})})
    codes = {v.code for v in gate.run_gate(repo, "base", "HEAD", "L1", lots, tools=False)}
    assert "planchers" in codes


def test_a_deleted_test_is_refused(repo: Path) -> None:
    _commit(repo, "L1: drop a test", {"tests/unit/test_a.py": "def helper():\n    return 1\n"})
    assert _codes(repo) == ["nb-tests", "test-modifie"]


def test_an_existing_test_changes_only_when_the_lot_names_it(repo: Path) -> None:
    _commit(repo, "L1: loosen a test", {"tests/unit/test_a.py": "def test_one():\n    assert 1\n"})
    assert _codes(repo) == ["test-modifie"]
    lots = {"L1": dict(LOTS["L1"], tests_modifiables=["tests/unit/test_a.py"])}
    assert gate.run_gate(repo, "base", "HEAD", "L1", lots, tools=False) == []


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("@pytest.mark.skip\ndef test_two():\n    pass\n", "skip"),
        ("x = 1  # noqa: F841\n", "noqa"),
        ("y: int = 'a'  # type: ignore\n", "type-ignore"),
        ("# a comment \u2014 with an em dash\n", "tiret"),
        ("LABEL = 'R\u00e9glage'\n", "francais"),
    ],
)
def test_each_weakening_line_is_refused(repo: Path, line: str, code: str) -> None:
    _commit(repo, "L1: add", {"certus/ui/w.py": "def f(x):\n    return x\n" + line})
    assert code in _codes(repo)


def test_a_line_moved_as_it_stands_does_not_add_its_em_dash(repo: Path) -> None:
    """A split copies its blocks verbatim: the dash was there before, and asking for its removal would ask for a change."""
    line = "# an old comment \u2014 with its dash\n"
    _commit(repo, "L1: Fix nothing", {"certus/ui/a.py": "x = 1\n" + line})
    _git(repo, "tag", "-f", "base")
    _commit(repo, "L1: Split the comment out", {"certus/ui/a.py": "x = 1\n", "certus/ui/b.py": line})
    assert "tiret" not in _codes(repo)
    _commit(repo, "L1: Split it twice", {"certus/ui/c.py": line})
    assert "tiret" in _codes(repo)


def test_type_ignores_above_the_lot_ceiling_are_refused(repo: Path) -> None:
    body = "a: int = 'a'  # type: ignore[assignment]\nb: int = 'b'  # type: ignore[assignment]\n"
    _commit(repo, "L1: add", {"certus/ui/w.py": body})
    assert _codes(repo) == ["type-ignore"]


def test_the_pyqt_signal_convention_is_not_counted_against_the_ceiling(repo: Path) -> None:
    """`pyqtSignal(...)  # type: ignore[call-arg]` is how certus/ already silences the PyQt6 stubs (63 sites)."""
    body = "".join(f"s{i} = pyqtSignal(int)  # type: ignore[call-arg]\n" for i in range(4))
    _commit(repo, "L1: signals", {"certus/ui/w.py": body})
    assert _codes(repo) == []
    _commit(repo, "L1: two more", {"certus/ui/v.py": "a: int = 'a'  # type: ignore[assignment]\nb: int = 'b'  # type: ignore[assignment]\n"})
    assert _codes(repo) == ["type-ignore"]


def test_a_subject_without_the_lot_prefix_is_refused(repo: Path) -> None:
    _commit(repo, "chore(top5): many things", {"certus/ui/w.py": "def f(x: int) -> int:\n    return x\n"})
    assert _codes(repo) == ["sujet"]


def test_a_commit_over_three_code_files_is_refused(repo: Path) -> None:
    files = {f"certus/ui/m{i}.py": f"V = {i}\n" for i in range(4)}
    _commit(repo, "L1: four files", files)
    assert _codes(repo) == ["taille"]


def test_three_ui_files_with_their_exclude_lines_make_one_commit(repo: Path) -> None:
    """The L1 unit of work: pyproject.toml loses lines, it is not a fourth code file."""
    files = {f"certus/ui/m{i}.py": f"V: int = {i}\n" for i in range(3)}
    files["pyproject.toml"] = PYPROJECT.replace('  "certus[/\\\\\\\\]ui[/\\\\\\\\]b\\\\.py$",\n', "")
    _commit(repo, "L1: type three files", files)
    assert _codes(repo) == []


def test_a_fix_without_a_test_commit_before_it_is_refused(repo: Path) -> None:
    _commit(repo, "L1: Fix f", {"certus/ui/w.py": "def f(x):\n    return x + 1\n"})
    assert _codes(repo) == ["test-rouge"]


def test_the_red_test_is_replayed_on_the_code_before_the_fix(repo: Path) -> None:
    test = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parents[2] / 'certus' / 'ui'))\nimport w\n\ndef test_f():\n    assert w.f(1) == 2\n"
    _commit(repo, "L1: Test f adds one", {"tests/unit/test_f.py": test})
    _commit(repo, "L1: Fix f", {"certus/ui/w.py": "def f(x):\n    return x + 1\n"})
    assert _codes(repo, run_red=True) == []


def test_a_test_that_was_already_green_is_not_a_red_test(repo: Path) -> None:
    test = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parents[2] / 'certus' / 'ui'))\nimport w\n\ndef test_f():\n    assert w.f(1) == 1\n"
    _commit(repo, "L1: Test f", {"tests/unit/test_f.py": test})
    _commit(repo, "L1: Fix f", {"certus/ui/w.py": "def f(x):\n    return x * 1\n"})
    assert _codes(repo, run_red=True) == ["test-rouge"]


def test_the_command_line_says_go_or_no_go(repo: Path, tmp_path: Path) -> None:
    lots_file = tmp_path / "lots.json"
    lots_file.write_text(json.dumps(LOTS), encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--repo", str(repo), "--base", "base", "--lot", "L1", "--lots", str(lots_file), "--no-tools"]
    _commit(repo, "L1: annotate f", {"certus/ui/w.py": "def f(x: int) -> int:\n    return x\n"})
    ok = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert ok.returncode == 0
    assert "GATE=GO" in ok.stdout
    _commit(repo, "L1: tweak", {"certus/physics/k.py": "K = 2\n"})
    bad = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert bad.returncode == 1
    assert "GATE=NO-GO" in bad.stdout
    assert "[G2]" in bad.stdout
    unknown = subprocess.run([*cmd[:7], "L99", *cmd[8:]], capture_output=True, text=True, check=False)
    assert unknown.returncode == 2


def test_no_real_lot_opens_a_closed_or_control_path() -> None:
    lots = json.loads((ROOT / "scripts" / "gemini_lots.json").read_text(encoding="utf-8"))
    probes = [*gate.CLOSED_PREFIXES, *(p + "x.py" for p in gate.CLOSED_PREFIXES if p.endswith("/"))]
    probes += [*sorted(gate.CONTROL_FILES - {"pyproject.toml"}), ".github/workflows/x.yml", "scripts/check_docs.py"]
    assert {f"L{i}" for i in range(1, 13)} <= set(lots)
    for lot_id, lot in lots.items():
        if lot_id.startswith("_"):
            continue
        for probe in probes:
            assert not gate._allowed(probe, lot), (lot_id, probe)
