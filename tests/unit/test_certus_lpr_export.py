"""Unit and UI non-regression tests for Leybold MCalc `.LPR` strategy export."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from certus.utils.certus_lpr_export import (
    LprDispersionTable,
    LprMachineProfile,
    build_lpr_xml,
    expand_strategy_wavelengths,
    export_strategy_to_lpr,
    extract_dispersion_table,
)


def _sample_dispersions() -> tuple[LprDispersionTable, LprDispersionTable, LprDispersionTable]:
    h_disp = LprDispersionTable(
        name="Nb2O5-HELIOS800-PVD3-IF",
        role="Layer",
        wavelengths_nm=(441.0, 543.0, 841.0),
        n_values=(2.45975, 2.36217, 2.27197),
        k_values=(0.0, 0.0, 0.0),
    )
    l_disp = LprDispersionTable(
        name="SiO2-HELIOS800-PVD2-IF",
        role="Layer",
        wavelengths_nm=(441.0, 543.0, 841.0),
        n_values=(1.49503, 1.48720, 1.47852),
        k_values=(0.000055, 0.000038, 0.000024),
    )
    sub_disp = LprDispersionTable(
        name="B270",
        role="Substrate",
        wavelengths_nm=(441.0, 543.0, 841.0),
        n_values=(1.54070, 1.52944, 1.51906),
        k_values=(0.0, 0.0, 0.0),
    )
    return h_disp, l_disp, sub_disp


def test_build_lpr_xml_matches_mcalc_schema_and_formulas():
    h_disp, l_disp, sub_disp = _sample_dispersions()
    # Couches 1 (Nb2O5 @ 441nm) et 2 (SiO2 @ 441nm) et 3 (Nb2O5 @ 841nm, épaisseur L35)
    thicknesses = [25.2503939973298, 52.8057943955405, 150.277749032607]
    strategy = {
        "strategy_id": 42,
        "blocks": [
            {"start": 0, "end": 2, "wavelength": 441.0},
            {"start": 2, "end": 3, "wavelength": 841.0},
        ],
    }
    xml_text = build_lpr_xml(
        process_name="Dichro_Test.LPR",
        thicknesses_nm=thicknesses,
        strategy=strategy,
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        process_date="2026/12/17",
        process_uuid="951a9d94-b4d8-4c02-b378-b6ff98ac2af1",
    )

    assert xml_text.startswith('<?xml version="1.0"?>\n')
    root = ET.fromstring(xml_text)
    assert root.tag == "process"
    assert root.attrib["name"] == "Dichro_Test.LPR"
    assert root.attrib["version"] == "4.0.24"
    assert root.attrib["program"] == "MCalc"
    assert root.attrib["date"] == "2026/12/17"
    assert root.attrib["{http://www.w3.org/2001/XMLSchema-instance}noNamespaceSchemaLocation"] == "LeyboldProcess.xsd"

    assert root.findtext("./design/Angle") == "0"
    assert root.findtext("./design/match_angle") == "0"
    assert root.find("./Reference").attrib["Substrate"] == "B270"

    pls = root.findall("./Processspreadsheet/ProcessLayer")
    assert len(pls) == 3

    # Vérification exacte des valeurs observées dans Dichro Adrien.LPR (L1 et L35)
    d1 = pls[0].find("Design").attrib
    oms1 = pls[0].find("OMSParameter").attrib
    assert d1["number"] == "1"
    assert d1["material"] == "Nb2O5-HELIOS800-PVD3-IF"
    assert d1["optical_thickness"] == "0.563"
    assert d1["wavelength"] == "441.00"
    assert d1["chip"] == "1"
    assert oms1["Rounds"] == "152"
    assert oms1["TriggerPointFkt"] == "BACKWARD_2"
    assert oms1["ThicknessControl"] == "OMS"
    assert oms1["RateContol"] == "1"  # coquille XSD Leybold préservée
    assert oms1["RateControlEnable"] == "Yes"

    d2 = pls[1].find("Design").attrib
    oms2 = pls[1].find("OMSParameter").attrib
    assert d2["optical_thickness"] == "0.716"
    assert oms2["Rounds"] == "317"

    d3 = pls[2].find("Design").attrib
    oms3 = pls[2].find("OMSParameter").attrib
    assert d3["optical_thickness"] == "1.624"
    assert d3["wavelength"] == "841.00"
    assert oms3["Rounds"] == "902"

    # CalibrationEndWavelength étendue automatiquement de 800 à 850 pour couvrir 841 nm
    mc = root.find("./MachineConstant").attrib
    assert mc["TGW"] == "TGW12"
    assert mc["CalibrationStartWavelength"] == "400"
    assert mc["CalibrationEndWavelength"] == "850"
    assert mc["SubstrateDriveSpeed"] == "180"

    oms_noise = root.find("./GlobalMachineErrors/OMSNoise").attrib
    assert oms_noise["Multply"] == "0.002"  # coquille XSD Leybold préservée
    assert oms_noise["Additive"] == "0.001"
    assert oms_noise["Function1"] == "ToBeDefine"

    disps = root.findall("./dispersionsdata/dispersion")
    assert [(d.attrib["name"], d.attrib["type"]) for d in disps] == [
        ("B270", "Substrate"),
        ("Nb2O5-HELIOS800-PVD3-IF", "Layer"),
        ("SiO2-HELIOS800-PVD2-IF", "Layer"),
    ]


def test_rate_layers_witness_resets_and_no_auto_extend_calibration():
    h_disp, l_disp, sub_disp = _sample_dispersions()
    strategy = {
        "blocks": [{"start": 0, "end": 4, "wavelength": 841.0}],
        "rate_layers": [1, 3],
        "witness_reset_layers": [0, 2, 3],
    }
    prof = LprMachineProfile(auto_extend_calibration=False)
    xml_text = build_lpr_xml(
        process_name="ResetRate.LPR",
        thicknesses_nm=[25.0, 50.0, 75.0, 100.0],
        strategy=strategy,
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        profile=prof,
    )
    root = ET.fromstring(xml_text)
    pls = root.findall("./Processspreadsheet/ProcessLayer")

    chips = [pl.find("Design").attrib["chip"] for pl in pls]
    ctrls = [pl.find("OMSParameter").attrib["ThicknessControl"] for pl in pls]
    assert chips == ["1", "1", "2", "3"]
    assert ctrls == ["OMS", "RATE", "OMS", "RATE"]
    assert root.find("./MachineConstant").attrib["CalibrationEndWavelength"] == "800"

    with pytest.raises(ValueError, match="rate_thickness_control"):
        LprMachineProfile(rate_thickness_control="TIME")


def _optional_xsd_schema(filename: str):
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    candidates = [
        root / ".local_private" / "toms" / "schemas" / filename,
        Path(r"C:\Program Files (x86)\Buhler\Buhler.Toms\Common\Schemas") / filename,
    ]
    xsd_path = next((p for p in candidates if p.is_file()), None)
    if xsd_path is None:
        return None
    try:
        lxml_etree = pytest.importorskip("lxml.etree")
    except pytest.skip.Exception:
        return None
    return lxml_etree.XMLSchema(lxml_etree.parse(str(xsd_path))), lxml_etree


def test_generated_lpr_validates_against_official_leybold_xsd():
    from certus.utils.certus_xml_safe import validate_lpr_structure

    xsd_bundle = _optional_xsd_schema("LeyboldProcess.xsd")
    h_disp, l_disp, sub_disp = _sample_dispersions()
    for label, strat in [
        (
            "all_oms",
            {"blocks": [{"start": 0, "end": 2, "wavelength": 441.0}, {"start": 2, "end": 4, "wavelength": 841.0}]},
        ),
        (
            "oms_rate_reset",
            {
                "blocks": [{"start": 0, "end": 4, "wavelength": 841.0}],
                "rate_layers": [1, 3],
                "witness_reset_layers": [2],
            },
        ),
    ]:
        xml_text = build_lpr_xml(
            process_name=f"{label}.LPR",
            thicknesses_nm=[25.0, 50.0, 75.0, 100.0],
            strategy=strat,
            h_dispersion=h_disp,
            l_dispersion=l_disp,
            substrate_dispersion=sub_disp,
        )
        validate_lpr_structure(xml_text)
        if xsd_bundle is not None:
            schema, lxml_etree = xsd_bundle
            doc = lxml_etree.fromstring(xml_text.encode("utf-8"))
            assert schema.validate(doc), f"{label} failed XSD: {schema.error_log}"


def test_extract_dispersion_table_keeps_positive_k_and_respects_db_range():
    class _FakeDb:
        def get_wavelength_range(self, name: str) -> tuple[float, float]:
            assert name == "H800-Nb2O5"
            return (420.0, 910.0)

        def get_refractive_clues_vectorized(self, name: str, wls: np.ndarray) -> np.ndarray:
            assert np.all((wls >= 420.0) & (wls <= 910.0))
            # CERTUS convention n - i*k
            return np.full(len(wls), 2.365 - 0.000035j, dtype=np.complex128)

    table = extract_dispersion_table(
        "H800-Nb2O5",
        role="Layer",
        db_instance=_FakeDb(),
        name_override="Nb2O5-HELIOS800-PVD3-IF",
    )
    assert table.name == "Nb2O5-HELIOS800-PVD3-IF"
    assert table.wavelengths_nm[0] >= 420.0
    assert table.wavelengths_nm[-1] <= 910.0
    assert all(k > 0.0 for k in table.k_values)
    assert pytest.approx(table.n_at(550.0), abs=1e-6) == 2.365


def test_expand_strategy_wavelengths_errors_and_flat_fallback():
    assert expand_strategy_wavelengths({"wl": [441, 543]}, 2) == [441.0, 543.0]
    with pytest.raises(ValueError, match="do not cover"):
        expand_strategy_wavelengths(
            {"blocks": [{"start": 0, "end": 1, "wavelength": 441}]}, 2
        )


def test_export_strategy_to_lpr_writes_file_and_ui_button(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication, QFileDialog, QPushButton

    from certus.ui.certus_strat_table_ui import StrategiesTableWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None

    out_path = tmp_path / "ui_exported.lpr"
    strat = {
        "strategy_id": "s99",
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
            {
                "noise_level": lvl,
                "rmse_mean": 0.1,
                "rmse_p95": 0.12,
                "thicknesses_all": [[25.0, 50.0]],
                "rmse_all": [0.1],
            }
            for lvl in (0.5, 1.0, 2.0)
        ],
    }

    fake_parent = SimpleNamespace(
        collect_params=lambda: {"nH_id": "2.365", "nL_id": "1.4857", "nSub_id": "1.46"},
        materials_db=None,
    )
    win = StrategiesTableWindow(fake_parent, [res_obj], [25.0, 50.0])
    try:
        buttons = [b.text() for b in win.findChildren(QPushButton)]
        assert "Export Selected Strategy (LPR)" in buttons

        win.table.selectRow(0)
        monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            lambda *args, **kwargs: (str(out_path), "Leybold Process Files (*.lpr)"),
        )
        win.export_current_strategy_lpr()
    finally:
        win.close()

    assert out_path.is_file()
    parsed = ET.parse(out_path).getroot()
    assert len(parsed.findall("./Processspreadsheet/ProcessLayer")) == 2

    # Direct helper smoke test with atomic write
    direct_path = tmp_path / "direct.lpr"
    written = export_strategy_to_lpr(
        direct_path,
        [25.0, 50.0],
        strat,
        params={"nH_id": "2.365", "nL_id": "1.4857", "nSub_id": "1.46"},
    )
    assert written == direct_path
    assert direct_path.is_file()


def test_arbitrary_three_material_stack_and_optional_xsd_attrs_validate(tmp_path):
    from certus.utils.certus_xml_safe import validate_lpr_structure

    xsd_bundle = _optional_xsd_schema("LeyboldProcess.xsd")
    h_disp, l_disp, sub_disp = _sample_dispersions()
    m_disp = LprDispersionTable(
        name="Al2O3-ALD",
        role="Layer",
        wavelengths_nm=(441.0, 543.0, 841.0),
        n_values=(1.68, 1.66, 1.64),
        k_values=(0.0, 0.0, 0.0),
    )
    prof = LprMachineProfile(
        substrate_thickness_mm=2.0,
        linear_dispersion_nm_mm=4.4,
        slitwidth_mm=0.5,
        number_of_points=7,
        material_rates_nm_s={"Al2O3-ALD": 0.25},
    )
    xml_text = build_lpr_xml(
        process_name="ThreeMat.LPR",
        thicknesses_nm=[40.0, 30.0, 60.0, 80.0],
        strategy={
            "blocks": [{"start": 0, "end": 4, "wavelength": 543.0}],
            "trigger_point_fkts": ["BACKWARD_2", "FORWARD_2", "OFFSET", "ABSOLUTE"],
        },
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        profile=prof,
        layer_materials=[l_disp.name, "Al2O3-ALD", h_disp.name, l_disp.name],
        extra_dispersions={"Al2O3-ALD": m_disp},
    )
    validate_lpr_structure(xml_text)
    if xsd_bundle is not None:
        schema, lxml_etree = xsd_bundle
        doc = lxml_etree.fromstring(xml_text.encode("utf-8"))
        assert schema.validate(doc), f"3-material LPR failed XSD: {schema.error_log}"

    root = ET.fromstring(xml_text)
    assert root.find("./Reference").attrib["Thickness"] == "2"
    mc = root.find("./MachineConstant").attrib
    assert mc["LinearDispersion"] == "4.4"
    assert mc["Slitwidth"] == "0.5"
    assert mc["NumberOfPoints"] == "7"
    pls = root.findall("./Processspreadsheet/ProcessLayer")
    assert [pl.find("Design").attrib["material"] for pl in pls] == [
        l_disp.name,
        "Al2O3-ALD",
        h_disp.name,
        l_disp.name,
    ]
    assert [pl.find("OMSParameter").attrib["TriggerPointFkt"] for pl in pls] == [
        "BACKWARD_2",
        "FORWARD_2",
        "OFFSET",
        "ABSOLUTE",
    ]
    assert pls[1].find("OMSParameter").attrib["Rate"] == "0.25"
    assert len(root.findall("./dispersionsdata/dispersion")) == 4


def test_trigger_point_fkt_toms_strict_rejects_admittance_and_maps_shift(caplog):
    from certus.utils.certus_lpr_export import normalize_trigger_point_fkt

    assert normalize_trigger_point_fkt("Backward") == "BACKWARD_2"
    assert normalize_trigger_point_fkt("Forward") == "FORWARD_2"
    with caplog.at_level("WARNING"):
        assert normalize_trigger_point_fkt("SHIFT") == "OFFSET"
    assert "OFFSET" in caplog.text

    with pytest.raises(ValueError, match="ADMITTANCE"):
        LprMachineProfile(trigger_point_fkt="ADMITTANCE")
    assert LprMachineProfile(trigger_point_fkt="ADMITTANCE", toms_strict=False).trigger_point_fkt == "ADMITTANCE"

