"""Unit tests for the LPR -> STRAT -> optimized LPR round-trip workflow (Lot P1-3)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from certus.utils.certus_lpr_export import LprDispersionTable, LprMachineProfile, build_lpr_xml
from certus.utils.certus_lpr_import import import_lpr_file
from certus.utils.certus_lpr_roundtrip import (
    build_roundtrip_config,
    compare_lpr_strategies,
    export_roundtrip_lpr,
)


def _sample_dispersions() -> tuple[LprDispersionTable, LprDispersionTable, LprDispersionTable]:
    return (
        LprDispersionTable("Nb2O5", "Layer", (400.0, 550.0, 900.0), (2.48, 2.365, 2.26), (0.0, 0.0, 0.0)),
        LprDispersionTable("SiO2", "Layer", (400.0, 550.0, 900.0), (1.498, 1.486, 1.477), (0.0, 0.0, 0.0)),
        LprDispersionTable("B270", "Substrate", (400.0, 550.0, 900.0), (1.545, 1.529, 1.518), (0.0, 0.0, 0.0)),
    )


def _write_sample_lpr(path: Path) -> Path:
    h, l_disp, s = _sample_dispersions()
    xml_text = build_lpr_xml(
        process_name="Input.LPR",
        thicknesses_nm=[25.0, 50.0, 150.0, 70.0],
        strategy={
            "blocks": [
                {"start": 0, "end": 2, "wavelength": 441.0},
                {"start": 2, "end": 4, "wavelength": 841.0},
            ],
            "rate_layers": [3],
            "witness_reset_layers": [2],
        },
        h_dispersion=h,
        l_dispersion=l_disp,
        substrate_dispersion=s,
        profile=LprMachineProfile(tgw="TGW12", calibration_start_nm=400.0, calibration_end_nm=850.0, auto_extend_calibration=False),
    )
    path.write_text(xml_text, encoding="utf-8")
    return path


def test_build_roundtrip_config_lpr_and_certus_modes(tmp_path: Path) -> None:
    lpr_path = _write_sample_lpr(tmp_path / "in.lpr")

    cfg_lpr = build_roundtrip_config(lpr_path, dispersion_mode="lpr")
    assert cfg_lpr.dispersion_mode == "lpr"
    assert cfg_lpr.max_witnesses == 12
    assert cfg_lpr.calibration_min_nm == 400.0
    assert cfg_lpr.calibration_max_nm == 850.0
    assert cfg_lpr.strat_params_overrides["rate_require_preceding_optical"] is True
    assert cfg_lpr.strat_params_overrides["slit_shape"] == "triangular"
    assert cfg_lpr.h_dispersion is not None
    assert cfg_lpr.h_dispersion.name == "Nb2O5"

    h_certus, l_certus, s_certus = _sample_dispersions()
    cfg_certus = build_roundtrip_config(
        lpr_path,
        dispersion_mode="certus",
        certus_material_prefix="H800-",
        certus_h_dispersion=h_certus,
        certus_l_dispersion=l_certus,
        certus_substrate_dispersion=s_certus,
    )
    assert cfg_certus.machine_profile.h_material_name == "H800-Nb2O5"
    assert cfg_certus.machine_profile.l_material_name == "H800-SiO2"
    assert cfg_certus.h_dispersion is not None
    assert cfg_certus.h_dispersion.name == "H800-Nb2O5"
    assert cfg_certus.l_dispersion is not None
    assert cfg_certus.l_dispersion.name == "H800-SiO2"


def test_compare_lpr_strategies_reports_deltas() -> None:
    before = {
        "crash_rate": 0.12,
        "rmse_p95": 0.45,
        "strategy": {
            "blocks": [{"start": 0, "end": 2, "wavelength": 441.0}, {"start": 2, "end": 4, "wavelength": 841.0}],
            "witness_reset_layers": [2],
            "rate_layers": [],
            "theoretical_layer_profile": [
                {"pre_tp_warning": False, "toms_strategy_ok": True},
                {"pre_tp_warning": True, "toms_strategy_ok": False},
            ],
        },
    }
    after = {
        "crash_rate": 0.01,
        "rmse_p95": 0.18,
        "strategy": {
            "blocks": [{"start": 0, "end": 4, "wavelength": 550.0}],
            "witness_reset_layers": [],
            "rate_layers": [3],
            "theoretical_layer_profile": [
                {"pre_tp_warning": False, "toms_strategy_ok": True},
                {"pre_tp_warning": False, "toms_strategy_ok": True},
            ],
        },
    }
    diff = compare_lpr_strategies(before, after, n_layers=4)
    assert diff["before"]["total_switches"] == 1
    assert diff["after"]["total_switches"] == 0
    assert diff["delta"]["crash_rate"] == pytest.approx(-0.11)
    assert diff["delta"]["rmse_p95"] == pytest.approx(-0.27)
    assert diff["delta"]["pre_tp_warnings"] == -1
    assert diff["delta"]["toms_strategy_violations"] == -1
    assert diff["delta"]["num_witnesses"] == -1


def test_export_roundtrip_lpr_validates_against_vendored_xsd(tmp_path: Path) -> None:
    from certus.utils.certus_xml_safe import validate_lpr_structure

    lpr_in = _write_sample_lpr(tmp_path / "in.lpr")
    h_certus, l_certus, s_certus = _sample_dispersions()
    cfg = build_roundtrip_config(
        lpr_in,
        dispersion_mode="certus",
        certus_material_prefix="H800-",
        certus_h_dispersion=h_certus,
        certus_l_dispersion=l_certus,
        certus_substrate_dispersion=s_certus,
    )
    out_path = export_roundtrip_lpr(
        tmp_path / "out_opt.lpr",
        cfg,
        {"blocks": [{"start": 0, "end": 4, "wavelength": 550.0}], "rate_layers": [3], "witness_reset_layers": []},
    )
    validate_lpr_structure(out_path.read_bytes())

    root = Path(__file__).resolve().parents[2]
    candidates = [
        root / ".local_private" / "toms" / "schemas" / "LeyboldProcess.xsd",
        Path(r"C:\Program Files (x86)\Buhler\Buhler.Toms\Common\Schemas\LeyboldProcess.xsd"),
    ]
    xsd_path = next((p for p in candidates if p.is_file()), None)
    if xsd_path is not None:
        lxml_etree = pytest.importorskip("lxml.etree")
        schema = lxml_etree.XMLSchema(lxml_etree.parse(str(xsd_path)))
        doc = lxml_etree.fromstring(out_path.read_bytes())
        assert schema.validate(doc), f"Round-trip LPR failed XSD: {schema.error_log}"

    reimported = import_lpr_file(out_path)
    assert reimported.materials == ["H800-Nb2O5", "H800-SiO2", "H800-Nb2O5", "H800-SiO2"]
    assert reimported.wavelengths_nm == [550.0, 550.0, 550.0, 550.0]


def test_table_ui_import_lpr_button(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from PyQt6.QtWidgets import QApplication, QFileDialog, QPushButton

    from certus.ui.certus_strat_table_ui import StrategiesTableWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None
    lpr_in = _write_sample_lpr(tmp_path / "ui_in.lpr")

    strat = {
        "strategy_id": "s1",
        "n_blocks": 1,
        "origin": "SMART",
        "symmetry_score_pct": 80.0,
        "rate_layers": [],
        "blocks": [{"start": 0, "end": 2, "wavelength": 543.0, "num_layers": 2}],
        "theoretical_layer_profile": [{"extrema_count": 2}, {"extrema_count": 2}],
    }
    res_obj = {
        "strategy": strat,
        "robustness_score": 0.1,
        "num_unique_wavelengths": 1,
        "min_resolution": 1.0,
        "limiting_layer": 1,
        "crash_rate": 0.0,
        "monochromator_resolution_nm": 2.0,
        "critical_layer": {"layer": 0, "margin_in_A": 5.0, "cause": "level_unreachable"},
        "ablation": [{"source": "noise", "contribution": 0.1}],
        "results_per_noise": [
            {"noise_level": lvl, "rmse_mean": 0.1, "rmse_p95": 0.12, "thicknesses_all": [[25.0, 50.0]], "rmse_all": [0.1]}
            for lvl in (0.5, 1.0, 2.0)
        ],
    }
    fake_parent = SimpleNamespace(collect_params=lambda: {}, materials_db=None)
    win = StrategiesTableWindow(fake_parent, [res_obj], [25.0, 50.0])
    try:
        buttons = [b.text() for b in win.findChildren(QPushButton)]
        assert "Import .LPR for Re-optimization" in buttons
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(lpr_in), "LPR (*.lpr)"))
        cfg = win.import_lpr_for_reoptimization()
        assert cfg is not None
        assert win.last_imported_lpr_config is cfg
        assert len(cfg.thicknesses_nm) == 4
    finally:
        win.close()
