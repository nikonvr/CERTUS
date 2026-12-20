"""Unit tests for the headless CERTUS CLI (certus.cli)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from certus.api import CoatingStack, LayerSpec, MaterialDispersion, export_json_stack
from certus.cli import main
from certus.utils.certus_lpr_export import LprDispersionTable, build_lpr_xml


def _write_demo_stack(path: Path) -> Path:
    stack = CoatingStack(
        name="CLI_Demo",
        layers=(LayerSpec("H", 55.0), LayerSpec("L", 90.0)),
        substrate="SiO2",
        dispersions={
            "H": MaterialDispersion.constant("H", 2.3),
            "L": MaterialDispersion.constant("L", 1.46),
        },
    )
    return export_json_stack(path, stack)


def test_cli_info_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["info", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "certus_version" in payload
    assert "python" in payload


def test_cli_simulate_and_convert(tmp_path: Path) -> None:
    stack_path = _write_demo_stack(tmp_path / "stack.json")
    csv_out = tmp_path / "spectrum.csv"
    rc = main(
        [
            "simulate",
            str(stack_path),
            "--wl-min",
            "450",
            "--wl-max",
            "650",
            "--wl-step",
            "50",
            "--pol",
            "avg",
            "--out",
            str(csv_out),
        ]
    )
    assert rc == 0
    lines = csv_out.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "wavelength_nm,R,T,A"
    assert len(lines) == 6

    zemax_out = tmp_path / "COATING.DAT"
    rc_conv = main(["convert", str(stack_path), str(zemax_out), "--to", "zemax"])
    assert rc_conv == 0
    assert "COAT CLI_Demo" in zemax_out.read_text(encoding="utf-8")


def test_cli_validate_xml_valid_and_invalid(tmp_path: Path) -> None:
    h_disp = LprDispersionTable("H", "Layer", (400.0, 600.0), (2.3, 2.2), (0.0, 0.0))
    l_disp = LprDispersionTable("L", "Layer", (400.0, 600.0), (1.46, 1.45), (0.0, 0.0))
    sub_disp = LprDispersionTable("SiO2", "Substrate", (400.0, 600.0), (1.47, 1.46), (0.0, 0.0))
    valid_lpr = tmp_path / "valid.lpr"
    valid_lpr.write_text(
        build_lpr_xml(
            "valid.lpr",
            [50.0, 80.0],
            {"blocks": [{"start": 0, "end": 2, "wavelength": 500.0}]},
            h_disp,
            l_disp,
            sub_disp,
        ),
        encoding="utf-8",
    )
    assert main(["validate-xml", str(valid_lpr)]) == 0

    bad_lpr = tmp_path / "bad.lpr"
    bad_lpr.write_text('<!DOCTYPE foo [<!ENTITY x "y">]><process/>', encoding="utf-8")
    assert main(["validate-xml", str(bad_lpr)]) == 2


def test_cli_simulate_smatrix_matches_abeles(tmp_path: Path) -> None:
    stack_path = _write_demo_stack(tmp_path / "stack.json")
    out_ab = tmp_path / "ab.json"
    out_sm = tmp_path / "sm.json"
    base = ["simulate", str(stack_path), "--wl-min", "450", "--wl-max", "650", "--wl-step", "50", "--pol", "avg"]
    assert main([*base, "--method", "abeles", "--out", str(out_ab)]) == 0
    assert main([*base, "--method", "smatrix", "--out", str(out_sm)]) == 0
    ab = json.loads(out_ab.read_text(encoding="utf-8"))
    sm = json.loads(out_sm.read_text(encoding="utf-8"))
    assert ab["R"] == pytest.approx(sm["R"], abs=1e-11)
    assert ab["T"] == pytest.approx(sm["T"], abs=1e-11)
