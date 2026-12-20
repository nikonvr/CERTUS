"""Unit tests for native Leybold `.LPR` importer and TOMS dispersion formulas (Lot P1-2)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from certus.utils.certus_lpr_export import LprDispersionTable, LprMachineProfile, build_lpr_xml
from certus.utils.certus_lpr_import import (
    evaluate_dispersion_k,
    evaluate_dispersion_n,
    import_lpr_file,
    parse_lpr_xml,
    tgw_capacity,
)


def _sample_dispersions() -> tuple[LprDispersionTable, LprDispersionTable, LprDispersionTable]:
    return (
        LprDispersionTable("Nb2O5-H800", "Layer", (400.0, 550.0, 900.0), (2.48, 2.365, 2.26), (0.0001, 0.00003, 0.0)),
        LprDispersionTable("SiO2-H800", "Layer", (400.0, 550.0, 900.0), (1.498, 1.486, 1.477), (0.0, 0.0, 0.0)),
        LprDispersionTable("B270", "Substrate", (400.0, 550.0, 900.0), (1.545, 1.529, 1.518), (0.0, 0.0, 0.0)),
    )


def test_roundtrip_build_and_parse_lpr_xml(tmp_path) -> None:
    h_disp, l_disp, sub_disp = _sample_dispersions()
    thicknesses = [25.25, 52.81, 150.28, 70.10]
    strategy = {
        "blocks": [
            {"start": 0, "end": 2, "wavelength": 441.0},
            {"start": 2, "end": 4, "wavelength": 841.0},
        ],
        "rate_layers": [1, 3],
        "witness_reset_layers": [2],
    }
    xml_text = build_lpr_xml(
        process_name="RoundTrip.LPR",
        thicknesses_nm=thicknesses,
        strategy=strategy,
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        profile=LprMachineProfile(
            tgw="TGW12",
            substrate_drive_speed_rpm=180.0,
            oms_noise_multiply=0.003,
            substrate_thickness_mm=2.0,
            linear_dispersion_nm_mm=4.4,
            slitwidth_mm=0.5,
            number_of_points=7,
        ),
    )
    lpr_path = tmp_path / "RoundTrip.LPR"
    lpr_path.write_text(xml_text, encoding="utf-8")

    data = import_lpr_file(lpr_path)
    assert data.process_name == "RoundTrip.LPR"
    assert data.substrate_name == "B270"
    assert data.substrate_thickness_mm == pytest.approx(2.0)
    assert data.machine_profile.linear_dispersion_nm_mm == pytest.approx(4.4)
    assert data.machine_profile.slitwidth_mm == pytest.approx(0.5)
    assert data.machine_profile.number_of_points == 7
    assert data.thicknesses_nm == pytest.approx(thicknesses, abs=1e-2)
    assert data.wavelengths_nm == [441.0, 441.0, 841.0, 841.0]
    assert data.rate_layers == [1, 3]
    assert data.witness_reset_layers == [2]
    assert data.machine_profile.tgw == "TGW12"
    assert data.machine_profile.substrate_drive_speed_rpm == pytest.approx(180.0)
    assert data.machine_profile.oms_noise_multiply == pytest.approx(0.003)
    assert set(data.dispersions.keys()) == {"B270", "Nb2O5-H800", "SiO2-H800"}

    strat = data.to_strategy_dict()
    assert strat["origin"] == "LPR_IMPORT"
    assert strat["rate_layers"] == [1, 3]
    assert strat["witness_reset_layers"] == [2]
    assert [(b["start"], b["end"], b["wavelength"]) for b in strat["blocks"]] == [
        (0, 2, 441.0),
        (2, 4, 841.0),
    ]


def test_all_eight_n_dispersion_formulas_at_500_and_1000_nm() -> None:
    wls = np.array([500.0, 1000.0], dtype=np.float64)
    lam = wls / 1000.0
    l2 = lam * lam

    # Sellmeier1: sqrt(a0 + a1*l^2/(l^2-a2))
    np.testing.assert_allclose(
        evaluate_dispersion_n("Sellmeier1", {"a0": 1.0, "a1": 1.2, "a2": 0.01}, wls),
        np.sqrt(1.0 + 1.2 * l2 / (l2 - 0.01)),
        rtol=1e-12,
    )
    # Sellmeier2
    np.testing.assert_allclose(
        evaluate_dispersion_n("Sellmeier2", {"a0": 1.0, "a1": 1.1, "a2": 0.01, "a3": 0.5, "a4": 100.0}, wls),
        np.sqrt(1.0 + 1.1 * l2 / (l2 - 0.01) + 0.5 * l2 / (l2 - 100.0)),
        rtol=1e-12,
    )
    # Sellmeier2S / Sellmeier2TickMark
    np.testing.assert_allclose(
        evaluate_dispersion_n("Sellmeier2TickMark", {"a0": 1.2, "a1": 0.9, "a2": 0.02, "a3": -0.01}, wls),
        np.sqrt(1.2 + 0.9 * l2 / (l2 - 0.02) - 0.01 * l2),
        rtol=1e-12,
    )
    # Sellmeier3 (1-based: a1..a6)
    s3_expected = np.sqrt(
        1.0
        + 1.0396 * l2 / (l2 - 0.0060)
        + 0.2317 * l2 / (l2 - 0.0200)
        + 1.0104 * l2 / (l2 - 103.56)
    )
    np.testing.assert_allclose(
        evaluate_dispersion_n(
            "Sellmeier3",
            {"a1": 1.0396, "a2": 0.0060, "a3": 0.2317, "a4": 0.0200, "a5": 1.0104, "a6": 103.56},
            wls,
        ),
        s3_expected,
        rtol=1e-12,
    )
    # Cauchy
    np.testing.assert_allclose(
        evaluate_dispersion_n("Cauchy", {"a0": 1.5, "a1": 0.01, "a2": 0.0002}, wls),
        1.5 + 0.01 / l2 + 0.0002 / (l2 * l2),
        rtol=1e-12,
    )
    # SchottGlas
    np.testing.assert_allclose(
        evaluate_dispersion_n(
            "SchottGlas",
            {"a0": 2.27, "a1": -0.009, "a2": 0.01, "a3": 0.0001, "a4": 1e-6, "a5": 1e-8},
            wls,
        ),
        np.sqrt(2.27 - 0.009 * l2 + 0.01 / l2 + 0.0001 / (l2**2) + 1e-6 / (l2**3) + 1e-8 / (l2**4)),
        rtol=1e-12,
    )
    # Hartmann1 & Hartmann2
    np.testing.assert_allclose(
        evaluate_dispersion_n("Hartmann1", {"a0": 1.4, "a1": 0.05, "a2": 0.1}, wls),
        1.4 + 0.05 / (lam - 0.1),
        rtol=1e-12,
    )
    np.testing.assert_allclose(
        evaluate_dispersion_n("Hartmann2", {"a0": 1.4, "a1": 0.02, "a2": 0.1}, wls),
        1.4 + 0.02 / ((lam - 0.1) ** 2),
        rtol=1e-12,
    )


def test_all_three_k_dispersion_formulas_return_non_negative() -> None:
    wls = np.array([500.0, 1000.0], dtype=np.float64)
    lam = wls / 1000.0
    n_vals = np.array([2.3, 2.2], dtype=np.float64)

    np.testing.assert_allclose(evaluate_dispersion_k("Zero", {}, wls), [0.0, 0.0], atol=1e-15)
    k_sell = evaluate_dispersion_k("Sellmeier", {"b1": 100.0, "b2": 50.0, "b3": 10.0}, wls, n_values=n_vals)
    expected_sell = np.abs(1.0 / (n_vals * (100.0 * lam + 50.0 / lam + 10.0 / (lam**3))))
    np.testing.assert_allclose(k_sell, expected_sell, rtol=1e-12)
    assert np.all(k_sell >= 0.0)

    k_exp = evaluate_dispersion_k("Exponential", {"b1": 1e-5, "b2": 0.5}, wls)
    np.testing.assert_allclose(k_exp, 1e-5 * np.exp(0.5 / lam), rtol=1e-12)
    assert np.all(k_exp >= 0.0)


def test_parse_lpr_xml_with_analytic_dispersion_block() -> None:
    xml_text = """<?xml version="1.0"?>
<process name="Analytic.LPR" version="4.0.24" program="MCalc" date="2026/12/18">
  <design><Angle>0</Angle><match_angle>0</match_angle></design>
  <Reference Substrate="BK7"/>
  <Spectrum>
    <X_Axis min="400" max="1000" increment="10"/>
    <Y_Axis min="0" max="100" increment="1"/>
  </Spectrum>
  <Processspreadsheet>
    <ProcessLayer>
      <Design number="1" material="Glass" physical_thickness="100" optical_thickness="0.5" wavelength="550" chip="1"/>
      <OMSParameter EntranceSlit="0.5" ExitSlit1="0.5" ExitSlit2="0.5" Rate="0.5" Rounds="60"
                    NoSmoothFKT="False" TriggerPointFkt="BACKWARD_2" ThicknessControl="OMS"
                    RateContol="2" RateControlEnable="Yes" SettlingTime="0" GainAverage="2"/>
      <RefractiveIndexModulation Mean="0" Random="0"/>
      <ShutterDelayModulation Mean="0" Random="0"/>
      <RateFluctuation Mean="0" Random="0" CorrelationTime="0"/>
    </ProcessLayer>
  </Processspreadsheet>
  <MachineConstant MeasurementConfig="TRANSMITTANCE" TGW="TGW6" CalibrationStartWavelength="400"
                   CalibrationEndWavelength="900" CalibrationIncrement="10" CalibrationMode="0"
                   ChopperFreq="13.5" SubstrateDriveSpeed="180"/>
  <GlobalMachineErrors>
    <OMSNoise Multply="0.002" Additive="0.001" Function1="ToBeDefine"/>
    <Signaldrift PercentPerHour="0"/>
    <CalibrationError Mean="0" Random="0"/>
    <Linearity Parameter1="0" Parameter2="0" Parameter3="0"/>
    <Incidence AOI="0"/>
  </GlobalMachineErrors>
  <dispersionsdata>
    <dispersion name="BK7" material="BK7" type="Substrate">
      <range min="400" max="1000" increment="100"/>
      <refractive_index method="Sellmeier3">
        <coefficientsNSellmeier3 a1="1.03961212" a2="0.00600069867" a3="0.231792344" a4="0.0200179144" a5="1.01046945" a6="103.560653"/>
      </refractive_index>
      <extinction_coefficient method="Exponential">
        <coefficientsKExponential b1="1e-6" b2="0.2"/>
      </extinction_coefficient>
    </dispersion>
  </dispersionsdata>
</process>
"""
    data = parse_lpr_xml(xml_text)
    bk7 = data.dispersions["BK7"]
    assert bk7.role == "Substrate"
    assert math.isclose(bk7.n_at(500.0), 1.521414, abs_tol=1e-4)
    assert all(k > 0.0 for k in bk7.k_values)
    assert tgw_capacity(data.machine_profile.tgw) == 6
    assert tgw_capacity("NOTGW") == 1
