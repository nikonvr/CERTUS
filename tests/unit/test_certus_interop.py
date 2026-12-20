"""Unit tests for thin-film interchange formats (certus.utils.certus_interop)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from certus.utils.certus_interop import (
    InterchangeLayer,
    InterchangeStack,
    MaterialDispersion,
    export_json_stack,
    export_macleod_design,
    export_openfilters_project,
    export_optilayer_design,
    export_zemax_coating,
    format_zemax_coating,
    load_json_stack,
    load_macleod_design,
    load_openfilters_project,
    load_optilayer_design,
    parse_macleod_material,
    parse_refractiveindex_yaml,
)


def _sample_stack() -> InterchangeStack:
    h_disp = MaterialDispersion("TiO2", (400.0, 550.0, 800.0), (2.45, 2.35, 2.28), (1e-4, 2e-5, 0.0))
    l_disp = MaterialDispersion("SiO2", (400.0, 550.0, 800.0), (1.47, 1.46, 1.45), (0.0, 0.0, 0.0))
    return InterchangeStack(
        name="AR_Demo",
        layers=(
            InterchangeLayer("TiO2", 18.5),
            InterchangeLayer("SiO2", 95.0),
        ),
        substrate="SiO2",
        incident_medium="Air",
        dispersions={"TiO2": h_disp, "SiO2": l_disp},
    )


def test_refractiveindex_yaml_tabulated_and_formulas() -> None:
    yaml_tab = """
REFERENCES: "Synthetic test"
DATA:
  - type: tabulated nk
    data: |
        0.400 2.500 0.010
        0.600 2.350 0.002
        0.800 2.280 0.000
"""
    disp_tab = parse_refractiveindex_yaml(yaml_tab, name="TestMat")
    assert disp_tab.wavelengths_nm == pytest.approx((400.0, 600.0, 800.0))
    nk = disp_tab.nk_at(np.array([500.0]))
    assert nk[0].real == pytest.approx(2.425)
    assert nk[0].imag == pytest.approx(-0.006)

    # Fused silica Malitson Sellmeier (formula 1)
    yaml_s1 = """
DATA:
  - type: formula 1
    wavelength_range: 0.21 3.71
    coefficients: 0 0.6961663 0.0684043 0.4079426 0.1162414 0.8974794 9.896161
"""
    disp_s1 = parse_refractiveindex_yaml(yaml_s1, name="SiO2", wl_grid_nm=np.array([587.6]))
    assert disp_s1.nk_at(np.array([587.6]))[0].real == pytest.approx(1.45846, abs=1e-4)

    # Cauchy (formula 5)
    yaml_c = """
DATA:
  - type: formula 5
    wavelength_range: 0.4 1.0
    coefficients: 1.50 0.004 -2
"""
    disp_c = parse_refractiveindex_yaml(yaml_c, name="Glass", wl_grid_nm=np.array([500.0]))
    assert disp_c.nk_at(np.array([500.0]))[0].real == pytest.approx(1.50 + 0.004 / 0.25)

    with pytest.raises(ValueError, match="no DATA section"):
        parse_refractiveindex_yaml("REFERENCES: empty\n")
    with pytest.raises(ValueError, match="pole singularity"):
        parse_refractiveindex_yaml(
            "DATA:\n  - type: formula 1\n    wavelength_range: 0.4 0.6\n    coefficients: 0 1.0 0.5\n",
            wl_grid_nm=np.array([500.0]),
        )


def test_macleod_optilayer_openfilters_json_roundtrips(tmp_path: Path) -> None:
    stack = _sample_stack()

    mac_path = export_macleod_design(tmp_path / "design.dds", stack)
    mac_loaded = load_macleod_design(mac_path)
    assert mac_loaded.substrate == "SiO2"
    assert mac_loaded.materials == stack.materials
    assert np.allclose(mac_loaded.thicknesses_nm, stack.thicknesses_nm)

    mat_tab = parse_macleod_material("# wl n k\n400 2.4 0.001\n600 2.3 0.0\n", name="H")
    assert mat_tab.nk_at(np.array([500.0]))[0] == pytest.approx(2.35 - 0.0005j)

    opt_path = export_optilayer_design(tmp_path / "design.opx", stack)
    opt_loaded = load_optilayer_design(opt_path)
    assert opt_loaded.name == "AR_Demo"
    assert opt_loaded.materials == stack.materials
    assert np.allclose(opt_loaded.thicknesses_nm, stack.thicknesses_nm)

    of_path = export_openfilters_project(tmp_path / "design.ofp", stack)
    of_loaded = load_openfilters_project(of_path)
    assert of_loaded.materials == stack.materials
    assert np.allclose(of_loaded.thicknesses_nm, stack.thicknesses_nm)

    js_path = export_json_stack(tmp_path / "design.json", stack)
    js_loaded = load_json_stack(js_path)
    assert js_loaded.materials == stack.materials
    assert np.allclose(js_loaded.thicknesses_nm, stack.thicknesses_nm)
    assert "TiO2" in js_loaded.dispersions


def test_zemax_coating_reverses_layer_order_and_uses_microns(tmp_path: Path) -> None:
    stack = _sample_stack()
    text = format_zemax_coating(stack)
    lines = text.splitlines()
    coat_idx = lines.index("COAT AR_Demo")
    # Incident-to-substrate: SiO2 (95 nm = 0.095 um) comes before TiO2 (18.5 nm = 0.0185 um).
    assert lines[coat_idx + 1].strip() == "SiO2 0.095000 1"
    assert lines[coat_idx + 2].strip() == "TiO2 0.018500 1"
    assert "MATE TiO2" in text
    assert "  0.400000 2.450000 -0.000100" in text

    out = export_zemax_coating(tmp_path / "COATING.DAT", stack)
    assert out.is_file()
