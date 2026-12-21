"""LA PORTE D'UN LOT CONFIE A UN AGENT EXECUTANT : controlee avant d'etre relue.

    python scripts\\gemini_gate.py --base depart-gemini-2 --lot L3
    python scripts\\gemini_gate.py --base depart-gemini-2 --lot L3 --run-red     # rejoue aussi chaque test rouge
    python scripts\\gemini_gate.py --base depart-gemini-2 --lot L3 --no-tools    # sans ruff ni controles doc

POURQUOI. Le commit `22a809f2` (2026-12-20) melait sept sujets, avait ete pousse sur `master` d'un depot
public, changeait une valeur par defaut sans exception C1, reecrivait un test pour qu'il passe, affaiblissait
`check_docs.py` et ajoutait un second moteur R/T. Aucun de ces defauts ne fait echouer un test. Cette porte
les cherche dans l'historique du lot (plan : CERTUS-reports/plan_gemini_2026-12-21/PLAN_GEMINI.md, section 4).

Ce qu'elle controle entre `--base` et `--head` :
  branche `gemini/*` et poussee desactivee (G1) ; aucun fichier des paquets de calcul (G2) ni de controle
  (G4) ; chaque fichier dans la liste blanche du lot (`scripts/gemini_lots.json`) ; `pyproject.toml` ne fait
  que raccourcir la liste `exclude` de mypy ; la dette ne fait que baisser et les planchers de couverture que
  monter ; aucun test supprime ; aucun `skip`, `xfail`, `noqa`, `type: ignore` nu, tiret cadratin ni
  francais ajoute dans le code ; aucun test existant modifie sans que le lot le nomme (`tests_modifiables`,
  G6) ; un sujet par commit, prefixe du lot, au plus 3 fichiers de code et 300
  lignes (sauf deplacement `[move]` d'un lot qui les permet) ; chaque commit `Fix` suit un commit de test
  seul, et avec `--run-red` ce test echoue bien sur le code d'avant le correctif (G3).

Ce qu'elle ne fait pas : elle ne remplace ni la validation complete (`validate_parallel.py`), ni la preuve
au bit, ni la relecture du diff. Un GO de la porte autorise la relecture, rien de plus.

Sortie : une ligne par violation, puis `GATE=GO` (code 0) ou `GATE=NO-GO` (code 1) ; code 2 si le lot est
inconnu ou la base introuvable.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOTS_DEFAULT = Path(__file__).with_name("gemini_lots.json")

# G2 : le calcul reste a l'auditeur, quoi que dise un lot.
CLOSED_PREFIXES = (
    "certus/physics/",
    "certus/core/",
    "certus/spline/",
    "certus/workers/",
    "certus/metal/",
    "certus/domain/",
    "tests/oracle/",
    "example/example_strat/JSON-strat-example.json",
)

# G4 : les fichiers qui disent ce qui est vrai ou ce qui est permis.
CONTROL_FILES = frozenset({
    "CLAUDE.md",
    "docs/REGLES_reference.md",
    "pyproject.toml",
    "requirements.lock",
    "uv.lock",
    ".gitattributes",
    ".gitignore",
    ".rgignore",
    "scripts/coherence_md.py",
    "scripts/validate_parallel.py",
    "scripts/refactor_guard.py",
    "scripts/gemini_gate.py",
    "scripts/gemini_lots.json",
    "tests/conftest.py",
    "tests/ui/conftest.py",
    "tests/slow_tests.json",
    "tests/mutation_baseline.json",
})
CONTROL_PREFIXES = (".github/", "scripts/check_")
DEBT_FILE = "tests/architecture_debt.json"
FLOORS_FILE = "tests/coverage_floors.json"
PYPROJECT = "pyproject.toml"

MAX_CODE_FILES = 3
MAX_LINES = 300

_RE_SKIP = re.compile(r"pytest\.mark\.(skip|skipif|xfail|slow)\b|pytest\.(skip|xfail)\(")
_RE_NOQA = re.compile(r"#\s*noqa\b", re.IGNORECASE)
_RE_IGNORE_BARE = re.compile(r"#\s*type:\s*ignore(?!\[)")
_RE_IGNORE_ANY = re.compile(r"#\s*type:\s*ignore")
# The convention certus/ already uses for the PyQt6 stubs: not counted against a lot's ceiling.
_RE_IGNORE_SIGNAL = re.compile(r"\bpyqtSignal\(.*\)\s*#\s*type:\s*ignore\[call-arg\]")
_RE_FRENCH = re.compile("[\u00e0\u00e2\u00e7\u00e8\u00e9\u00ea\u00eb\u00ee\u00ef\u00f4\u00f9\u00fb\u00fc\u0153]")
_RE_TEST_DEF = r"^\s*(async\s+)?def test_"
_EM_DASH = "\u2014"


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return out.stdout


def _show(repo: Path, rev: str, path: str) -> str | None:
    try:
        return _git(repo, "show", f"{rev}:{path}")
    except subprocess.CalledProcessError:
        return None


def _changed(repo: Path, base: str, head: str) -> list[tuple[str, list[str]]]:
    rows = []
    for line in _git(repo, "diff", "--name-status", "-M", base, head).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            rows.append((parts[0], parts[1:]))
    return rows


def _is_closed(path: str) -> bool:
    return any(path == p or path.startswith(p) for p in CLOSED_PREFIXES)


def _is_control(path: str) -> bool:
    return path in CONTROL_FILES or any(path.startswith(p) for p in CONTROL_PREFIXES)


def _allowed(path: str, lot: dict[str, Any]) -> bool:
    # `deny` wins over `allow`: a lot may open a folder and still keep one file of it shut.
    if any(fnmatch.fnmatchcase(path, pat) for pat in lot.get("deny", ())):
        return False
    return any(fnmatch.fnmatchcase(path, pat) for pat in lot.get("allow", ()))


def check_branch(repo: Path, head: str) -> list[Violation]:
    if head != "HEAD":
        return []
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if not branch.startswith("gemini/"):
        return [Violation("branche", f"la branche courante est {branch!r}, pas gemini/<lot>")]
    return []


def check_push(repo: Path) -> list[Violation]:
    remotes = _git(repo, "remote").split()
    out = []
    for remote in remotes:
        url = _git(repo, "remote", "get-url", "--push", remote).strip()
        if "DISABLED" not in url:
            out.append(Violation("poussee", f"le remote {remote!r} peut encore pousser vers {url!r}"))
    return out


def check_paths(changed: list[tuple[str, list[str]]], lot: dict[str, Any]) -> list[Violation]:
    out = []
    for status, paths in changed:
        for path in paths:
            if _is_closed(path):
                out.append(Violation("G2", f"{path} : paquet de calcul ferme a l'executant"))
            elif _is_control(path) and not (path == PYPROJECT and lot.get("pyproject_exclude_only")):
                out.append(Violation("G4", f"{path} : fichier de controle"))
            elif not _allowed(path, lot):
                out.append(Violation("perimetre", f"{path} : hors de la liste blanche du lot"))
            if status.startswith("D") and path.startswith("tests/"):
                out.append(Violation("tests-supprimes", f"{path} : fichier de test supprime"))
        # G6: an existing test changes only when the lot names it.
        # A frozen reference (`*_reference.json`) is the expected output of a characterization test: moving it
        # would let the code change and the test follow. It is guarded like the test itself.
        if status[:1] in ("M", "R") and paths[0].startswith("tests/") and paths[0].endswith((".py", "_reference.json")):
            if paths[0] not in lot.get("tests_modifiables", ()):
                out.append(Violation("test-modifie", f"{paths[0]} : test existant modifie sans que le lot le nomme"))
    return out


def check_pyproject(repo: Path, base: str, head: str) -> list[Violation]:
    diff = _git(repo, "diff", "-U0", "--no-color", base, head, "--", PYPROJECT)
    out = []
    for line in diff.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            out.append(Violation("pyproject", f"ligne ajoutee : {line[1:].strip()!r}"))
        elif line.startswith("-"):
            text = line[1:].strip()
            if not (text.startswith('"certus[') and "ui" in text and text.endswith('",')):
                out.append(Violation("pyproject", f"ligne retiree hors de la liste exclude de l'UI : {text!r}"))
    return out


def _json_at(repo: Path, rev: str, path: str) -> dict[str, Any]:
    text = _show(repo, rev, path)
    return json.loads(text) if text else {}


def check_one_way(repo: Path, base: str, head: str) -> list[Violation]:
    out = []
    before, after = _json_at(repo, base, DEBT_FILE), _json_at(repo, head, DEBT_FILE)
    for cat, ceilings in after.items():
        if not isinstance(ceilings, dict):
            continue
        old = before.get(cat, {})
        for key, val in ceilings.items():
            if key not in old:
                out.append(Violation("dette", f"{cat} : entree nouvelle {key}"))
            elif float(val) > float(old[key]):
                out.append(Violation("dette", f"{cat} : {key} monte de {old[key]} a {val}"))
    before, after = _json_at(repo, base, FLOORS_FILE), _json_at(repo, head, FLOORS_FILE)
    for cat, floors in before.items():
        if not isinstance(floors, dict):
            continue
        new = after.get(cat, {})
        for key, val in floors.items():
            if key not in new:
                out.append(Violation("planchers", f"{cat} : plancher retire {key}"))
            elif float(new[key]) < float(val):
                out.append(Violation("planchers", f"{cat} : {key} descend de {val} a {new[key]}"))
    return out


def _count_tests(repo: Path, rev: str) -> int:
    try:
        text = _git(repo, "grep", "-c", "-E", _RE_TEST_DEF, rev, "--", "tests")
    except subprocess.CalledProcessError:
        return 0
    return sum(int(line.rsplit(":", 1)[1]) for line in text.splitlines() if line.strip())


def check_test_count(repo: Path, base: str, head: str) -> list[Violation]:
    n_base, n_head = _count_tests(repo, base), _count_tests(repo, head)
    if n_head < n_base:
        return [Violation("nb-tests", f"fonctions test_* : {n_base} -> {n_head}")]
    return []


def _removed_lines(repo: Path, base: str, head: str) -> Counter[str]:
    """How many times each line leaves the tree: a line moved verbatim leaves one place and enters another."""
    diff = _git(repo, "diff", "-U0", "--no-color", base, head).splitlines()
    return Counter(line[1:].strip() for line in diff if line.startswith("-") and not line.startswith("--- "))


def _added_lines(repo: Path, base: str, head: str) -> list[tuple[str, str]]:
    rows, current = [], ""
    for line in _git(repo, "diff", "-U0", "--no-color", base, head).splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and current:
            rows.append((current, line[1:]))
    return rows


def check_added_lines(repo: Path, base: str, head: str, lot: dict[str, Any]) -> list[Violation]:
    out = []
    n_ignores = 0
    moved = _removed_lines(repo, base, head)
    for path, text in _added_lines(repo, base, head):
        is_py = path.endswith(".py")
        if is_py and _RE_SKIP.search(text):
            out.append(Violation("skip", f"{path} : {text.strip()}"))
        if is_py and _RE_NOQA.search(text):
            out.append(Violation("noqa", f"{path} : {text.strip()}"))
        if is_py and _RE_IGNORE_BARE.search(text):
            out.append(Violation("type-ignore", f"{path} : ignore sans code d'erreur : {text.strip()}"))
        if is_py and _RE_IGNORE_ANY.search(text) and not _RE_IGNORE_SIGNAL.search(text):
            n_ignores += 1
        if _EM_DASH in text and moved[text.strip()] > 0:
            moved[text.strip()] -= 1
        elif _EM_DASH in text:
            out.append(Violation("tiret", f"{path} : tiret cadratin ajoute"))
        in_code = path.startswith("certus/") or (path.startswith("CERTUS_") and is_py)
        if in_code and not lot.get("allow_french") and _RE_FRENCH.search(text):
            out.append(Violation("francais", f"{path} : {text.strip()}"))
    if n_ignores > int(lot.get("max_type_ignores", 0)):
        out.append(Violation("type-ignore", f"{n_ignores} 'type: ignore' ajoutes, plafond du lot {lot.get('max_type_ignores', 0)}"))
    return out


def _commit_files(repo: Path, sha: str) -> list[tuple[int, int, str]]:
    rows = []
    for line in _git(repo, "diff-tree", "--no-commit-id", "-r", "--numstat", "--root", sha).splitlines():
        a, d, path = line.split("\t", 2)
        rows.append((int(a) if a.isdigit() else 0, int(d) if d.isdigit() else 0, path))
    return rows


def _is_code(path: str) -> bool:
    # pyproject.toml is checked line by line (check_pyproject): it is not counted as a code file.
    return not path.startswith("tests/") and not path.endswith((".md", ".json")) and path != PYPROJECT


def check_commits(repo: Path, base: str, head: str, lot_id: str, lot: dict[str, Any]) -> tuple[list[Violation], list[tuple[str, list[str]]]]:
    """Form of each commit; returns the violations and the (test commit, test files) pairs to replay."""
    out: list[Violation] = []
    to_replay: list[tuple[str, list[str]]] = []
    shas = _git(repo, "rev-list", "--reverse", f"{base}..{head}").split()
    prev: str | None = None
    for sha in shas:
        subject = _git(repo, "log", "-1", "--format=%s", sha).strip()
        parents = _git(repo, "log", "-1", "--format=%P", sha).split()
        short = sha[:8]
        if len(parents) > 1:
            out.append(Violation("fusion", f"{short} : commit de fusion"))
        if not subject.startswith(f"{lot_id}: "):
            out.append(Violation("sujet", f"{short} : le sujet ne commence pas par '{lot_id}: ' : {subject!r}"))
        files = _commit_files(repo, sha)
        code = [p for _, _, p in files if _is_code(p)]
        n_lines = sum(a + d for a, d, _ in files)
        is_move = "[move]" in subject and bool(lot.get("moves"))
        if not is_move and len(code) > MAX_CODE_FILES:
            out.append(Violation("taille", f"{short} : {len(code)} fichiers de code (plafond {MAX_CODE_FILES})"))
        if not is_move and n_lines > MAX_LINES:
            out.append(Violation("taille", f"{short} : {n_lines} lignes modifiees (plafond {MAX_LINES})"))
        body = subject[len(lot_id) + 2:] if subject.startswith(f"{lot_id}: ") else subject
        if body.lower().startswith("fix"):
            prev_files = [p for _, _, p in _commit_files(repo, prev)] if prev else []
            if not prev_files or any(not p.startswith("tests/") for p in prev_files):
                out.append(Violation("test-rouge", f"{short} : correctif sans commit de test seul juste avant"))
            else:
                tests = [p for p in prev_files if Path(p).name.startswith("test_") and p.endswith(".py")]
                to_replay.append((prev, tests))
        prev = sha
    return out, to_replay


def replay_red(repo: Path, to_replay: list[tuple[str, list[str]]]) -> list[Violation]:
    """Each test commit must fail on its own tree (new test, code before the fix)."""
    out = []
    for sha, tests in to_replay:
        if not tests:
            out.append(Violation("test-rouge", f"{sha[:8]} : aucun fichier test_*.py a rejouer"))
            continue
        with tempfile.TemporaryDirectory(prefix="gemini_gate_") as tmp:
            wt = Path(tmp) / "wt"
            _git(repo, "worktree", "add", "--detach", str(wt), sha)
            try:
                res = subprocess.run(
                    [sys.executable, "-m", "pytest", *tests, "-q", "--no-cov", "-p", "no:cacheprovider"],
                    cwd=wt, capture_output=True, text=True, check=False,
                )
            finally:
                _git(repo, "worktree", "remove", "--force", str(wt))
        if res.returncode != 1:
            out.append(Violation("test-rouge", f"{sha[:8]} : le test ne rougit pas avant le correctif (pytest code {res.returncode})"))
    return out


def run_tools(repo: Path) -> list[Violation]:
    commands = [
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "scripts/coherence_md.py"],
        [sys.executable, "scripts/check_claude_md.py"],
        [sys.executable, "scripts/check_docs.py"],
    ]
    out = []
    for cmd in commands:
        res = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            tail = (res.stdout + res.stderr).strip().splitlines()[-3:]
            out.append(Violation("outil", f"{' '.join(cmd[1:])} : code {res.returncode} : {' | '.join(tail)}"))
    return out


def run_gate(
    repo: Path, base: str, head: str, lot_id: str, lots: dict[str, Any], *, tools: bool = True, run_red: bool = False,
) -> list[Violation]:
    lot = lots[lot_id]
    changed = _changed(repo, base, head)
    paths = {p for _, ps in changed for p in ps}
    out = check_branch(repo, head) + check_push(repo) + check_paths(changed, lot)
    if PYPROJECT in paths:
        out += check_pyproject(repo, base, head)
    out += check_one_way(repo, base, head)
    out += check_test_count(repo, base, head)
    out += check_added_lines(repo, base, head, lot)
    commit_violations, to_replay = check_commits(repo, base, head, lot_id, lot)
    out += commit_violations
    if run_red:
        out += replay_red(repo, to_replay)
    if tools:
        out += run_tools(repo)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="commit ou etiquette de depart du lot")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--lot", required=True)
    ap.add_argument("--lots", type=Path, default=LOTS_DEFAULT)
    ap.add_argument("--repo", type=Path, default=ROOT)
    ap.add_argument("--no-tools", action="store_true", help="sans ruff ni controles documentaires")
    ap.add_argument("--run-red", action="store_true", help="rejoue chaque test rouge sur le code d'avant le correctif")
    args = ap.parse_args(argv)

    lots = json.loads(args.lots.read_text(encoding="utf-8"))
    if args.lot not in lots or args.lot.startswith("_"):
        print(f"lot inconnu : {args.lot!r} (connus : {', '.join(k for k in lots if not k.startswith('_'))})")
        return 2
    try:
        _git(args.repo, "rev-parse", "--verify", f"{args.base}^{{commit}}")
    except subprocess.CalledProcessError:
        print(f"base introuvable : {args.base!r}")
        return 2

    violations = run_gate(args.repo, args.base, args.head, args.lot, lots, tools=not args.no_tools, run_red=args.run_red)
    print(f"PORTE {args.lot} ({lots[args.lot].get('titre', '')}) : {args.base}..{args.head}")
    for v in violations:
        print(f"  [{v.code}] {v.detail}")
    if violations:
        print(f"GATE=NO-GO ({len(violations)} violation(s))")
        return 1
    print("GATE=GO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
