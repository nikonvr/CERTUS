"""Unit tests for ``.TPR`` and ``.LMR`` support with clean-room structural validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from certus.utils.certus_lpr_export import LprDispersionTable, LprMachineProfile
from certus.utils.certus_toms_tpr_lmr import (
    build_lmr_xml,
    build_tpr_xml,
    compare_lmr_to_nominal,
    export_strategy_to_tpr,
    import_tpr_file,
    parse_lmr_xml,
    parse_tpr_xml,
)
from certus.utils.certus_xml_safe import validate_lmr_structure, validate_tpr_structure


def _optional_xsd_schema(filename: str):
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


def _sample_dispersions() -> tuple[LprDispersionTable, LprDispersionTable, LprDispersionTable]:
    return (
        LprDispersionTable("H800-Nb2O5", "Layer", (400.0, 550.0, 900.0), (2.48, 2.365, 2.26), (0.0001, 0.00003, 0.0)),
        LprDispersionTable("H800-SiO2", "Layer", (400.0, 550.0, 900.0), (1.498, 1.486, 1.477), (0.0, 0.0, 0.0)),
        LprDispersionTable("B270i", "Substrate", (400.0, 550.0, 900.0), (1.545, 1.529, 1.518), (0.0, 0.0, 0.0)),
    )


def test_build_tpr_validates_against_official_xsd_and_roundtrips(tmp_path: Path) -> None:
    xsd_bundle = _optional_xsd_schema("TomsProcessRunsheet.xsd")
    h, l_disp, s = _sample_dispersions()
    strategy = {
        "blocks": [{"start": 0, "end": 2, "wavelength": 550.0}, {"start": 2, "end": 4, "wavelength": 841.0}],
        "rate_layers": [3],
        "witness_reset_layers": [2],
        "trigger_point_fkts": ["FORWARD_2", "BACKWARD_2", "OFFSET", "BACKWARD_2"],
    }
    tpr_path = export_strategy_to_tpr(
        tmp_path / "md498.tpr",
        [25.25, 52.81, 150.28, 70.10],
        strategy,
        h,
        l_disp,
        s,
        profile=LprMachineProfile(rate_control_index=2),
        oms_calibration_mode="Multi",
        simulation_errors={"PackingDensity": (100.0, 0.5), "IntensityInPercentAdd": (0.0, 0.1)},
    )
    validate_tpr_structure(tpr_path.read_bytes())
    if xsd_bundle is not None:
        schema, lxml_etree = xsd_bundle
        doc = lxml_etree.fromstring(tpr_path.read_bytes())
        assert schema.validate(doc), f"TPR failed XSD: {schema.error_log}"

    parsed = import_tpr_file(tpr_path)
    assert parsed.oms_calibration_mode == "Multi"
    assert parsed.rate_layers == [3]
    assert parsed.witness_reset_layers == [2]
    assert parsed.steps[3].rate_control_layers == 2
    assert parsed.steps[0].simulation_errors["PackingDensity"] == pytest.approx((100.0, 0.5))

    strat = parsed.to_strategy_dict()
    assert strat["origin"] == "TPR_IMPORT"
    assert strat["trigger_point_fkts"][:3] == ["FORWARD_2", "BACKWARD_2", "OFFSET"]


def test_build_wbm1000_spectral_and_merit_tpr_validates_against_xsd() -> None:
    xsd_bundle = _optional_xsd_schema("TomsProcessRunsheet.xsd")
    h, l_disp, s = _sample_dispersions()
    xml_text = build_tpr_xml(
        "WBM_Test.tpr",
        [40.0, 80.0],
        {"blocks": [{"start": 0, "end": 2, "wavelength": 550.0}], "controls": ["Spectral", "Merit"]},
        h,
        l_disp,
        s,
        unit1="WBM1000_1",
        spectral_range_nm=(400.0, 950.0),
    )
    validate_tpr_structure(xml_text)
    if xsd_bundle is not None:
        schema, lxml_etree = xsd_bundle
        doc = lxml_etree.fromstring(xml_text.encode("utf-8"))
        assert schema.validate(doc), f"WBM TPR failed XSD: {schema.error_log}"

    parsed = parse_tpr_xml(xml_text)
    assert [step.control for step in parsed.steps] == ["Spectral", "Merit"]
    assert parsed.steps[0].spectral_min_nm == pytest.approx(400.0)
    assert parsed.steps[1].spectral_max_nm == pytest.approx(950.0)


def test_parse_tpr_analytic_refraction_and_extinction_formulas() -> None:
    xml_text = """<?xml version="1.0" encoding="utf-8"?>
<Process Name="Analytic.tpr" UUID="u1" TprVersion="1.0">
  <Testslides><TestslideGroup MeasuringSite="1" FirstID="1" LastID="1" Material="BK7" Thickness="1.0"/></Testslides>
  <ProcessDesign OMSCalibrationMode="Single">
    <ProcessStep StepNo="1" Type="Deposition" Control="Monochromatic" Unit1="OMS5100" WithUnit2="False" SubstrateDriveRpm="180" ShutterDelay="0.02">
      <DepositionStep Material="BK7" PhysicalThickness="100" Rate="0.5" Wavelength="550"/>
      <OMSParameters MeasuringSite="1" TestslideID="1" EncoderDataset="0" SlitWidth="0.5"/>
    </ProcessStep>
  </ProcessDesign>
  <DispersionData>
    <Dispersion Name="BK7" Type="Substrate" RefractionDefinition="Formula" ExtinctionDefinition="Formula">
      <RefractionFormula Type="Sellmeier3" WavelengthMin="400" WavelengthMax="1000">
        <Coefficients A1="1.03961212" A2="0.00600069867" A3="0.231792344" A4="0.0200179144" A5="1.01046945" A6="103.560653"/>
      </RefractionFormula>
      <ExtinctionFormula Type="Exponential" WavelengthMin="400" WavelengthMax="1000">
        <Coefficients B1="1e-6" B2="0.2"/>
      </ExtinctionFormula>
    </Dispersion>
  </DispersionData>
</Process>
"""
    parsed = parse_tpr_xml(xml_text)
    bk7 = parsed.dispersions["BK7"]
    assert bk7.n_at(500.0) == pytest.approx(1.521414, abs=1e-4)
    assert all(k > 0.0 for k in bk7.k_values)


def test_build_lmr_validates_against_official_xsd_and_compares_to_nominal() -> None:
    xsd_bundle = _optional_xsd_schema("LeyboldMonitoringReport.xsd")
    h, l_disp, s = _sample_dispersions()
    xml_text = build_lmr_xml(
        "Run01.lmr",
        [25.4, 52.3, 151.0],
        {"blocks": [{"start": 0, "end": 2, "wavelength": 441.0}, {"start": 2, "end": 3, "wavelength": 841.0}], "witness_reset_layers": [2]},
        h,
        l_disp,
        s,
    )
    validate_lmr_structure(xml_text)
    if xsd_bundle is not None:
        schema, lxml_etree = xsd_bundle
        doc = lxml_etree.fromstring(xml_text.encode("utf-8"))
        assert schema.validate(doc), f"LMR failed XSD: {schema.error_log}"

    lmr = parse_lmr_xml(xml_text)
    assert lmr.physical_thicknesses_nm == pytest.approx([25.4, 52.3, 151.0])
    assert lmr.layers[2].chip == 2

    cmp = compare_lmr_to_nominal(lmr, [25.0, 52.8, 150.0])
    assert cmp["max_abs_error_nm"] == pytest.approx(1.0, abs=1e-9)
    assert cmp["rmse_thickness_nm"] > 0.0
