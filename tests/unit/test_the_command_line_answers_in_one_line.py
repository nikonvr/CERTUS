"""The command line: the grid stops where it is told to, a wrong entry gets one line, and the help does not load the compiler.

Measured 2026-12-22: `--wl-max 410.7 --wl-step 1` computed 411 nm; a missing file or a zero step ended on a Python traceback; `--help`
took 3 s, the time of importing numba and scipy to print a text.
"""

from __future__ import annotations

import csv
import subprocess
import sys

import pytest

from certus.cli import main


@pytest.fixture
def stack(tmp_path):
    from certus.api import CoatingStack, LayerSpec, MaterialDispersion, export_json_stack

    layer = LayerSpec("H", 100.0)
    demo = CoatingStack(name="one layer", layers=(layer,), substrate="SiO2", dispersions={"H": MaterialDispersion.constant("H", 2.3)})
    return str(export_json_stack(tmp_path / "stack.json", demo))


def _grid(stack, tmp_path, start, stop, step) -> list[float]:
    out = tmp_path / "out.csv"
    assert main(["simulate", stack, "--wl-min", start, "--wl-max", stop, "--wl-step", step, "--out", str(out)]) == 0
    with out.open(encoding="utf-8") as handle:
        return [float(row["wavelength_nm"]) for row in csv.DictReader(handle)]


@pytest.mark.parametrize(("stop", "last", "count"), [("410.7", 410.0, 11), ("410", 410.0, 11), ("410.2", 410.0, 11)])
def test_the_grid_never_passes_the_bound(stack, tmp_path, stop, last, count):
    grid = _grid(stack, tmp_path, "400", stop, "1")
    assert (grid[-1], len(grid)) == (last, count)


def test_a_decimal_step_still_reaches_the_bound(stack, tmp_path):
    grid = _grid(stack, tmp_path, "400", "401", "0.1")
    assert (grid[-1], len(grid)) == (401.0, 11)


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["nofile.json", "--wl-min", "400", "--wl-max", "500", "--wl-step", "1"], "nofile.json"),
        (["{stack}", "--wl-min", "400", "--wl-max", "500", "--wl-step", "0"], "--wl-step"),
        (["{stack}", "--wl-min", "500", "--wl-max", "400", "--wl-step", "1"], "--wl-max"),
    ],
)
def test_a_wrong_entry_gets_one_line_and_exit_code_2(stack, capsys, arguments, said):
    assert main(["simulate", *(a.format(stack=stack) for a in arguments)]) == 2
    error = capsys.readouterr().err
    assert error.startswith("ERROR: ")
    assert said in error
    assert len(error.strip().splitlines()) == 1


def test_the_help_does_not_load_the_compiler():
    code = "import sys\nfrom certus.cli import main\ntry:\n    main(['--help'])\nexcept SystemExit:\n    pass\nprint(sorted({'numba', 'scipy'} & set(sys.modules)))"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=120, check=True)
    assert done.stdout.strip().endswith("[]"), done.stdout[-200:]
