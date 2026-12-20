"""Public headless Python SDK for CERTUS optical thin-film calculations.

This module provides a stable, UI-free entry point (never imports PyQt6) that
delegates all optical calculations directly to CERTUS's canonical transfer-matrix
and colorimetry kernels under ``certus.physics``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from certus.core.certus_substrate_db import SELLMEIER_COEFFS_BY_ID, SUBSTRATE_MIN_LAMBDA, substrate_sellmeier_id
from certus.physics.certus_colorimetry import lab_to_rgb, xyz_from_spectrum, xyz_to_lab
from certus.physics.certus_inputs import (
    check_incidence_angle,
    require_finite,
    require_non_negative_extinction,
    require_non_negative_thickness,
    require_positive_substrate,
)
from certus.physics.certus_optical_models import sellmeier_n_array
from certus.physics.certus_substrate_absorption import DEFAULT_SUBSTRATE_THICKNESS_NM
from certus.physics.certus_tmm_matrix import calculate_RT_no_backside
from certus.physics.certus_tmm_oblique import (
    calc_spectrum_oblique_backside_vectorized,
    calc_spectrum_oblique_vectorized,
)
from certus.physics.certus_tmm_smatrix import calculate_RT_smatrix, calculate_RT_smatrix_oblique
from certus.utils.certus_interop import (
    InterchangeLayer,
    InterchangeStack,
    MaterialDispersion,
    export_json_stack,
    export_macleod_design,
    export_openfilters_project,
    export_optilayer_design,
    export_zemax_coating,
    load_json_stack,
    load_macleod_design,
    load_openfilters_project,
    load_optilayer_design,
    load_refractiveindex_yaml,
    parse_macleod_design,
    parse_macleod_material,
    parse_openfilters_project,
    parse_optilayer_design,
    parse_refractiveindex_yaml,
)
from certus.utils.certus_xml_safe import (
    validate_lmr_structure,
    validate_lpr_structure,
    validate_tpr_structure,
)

LayerSpec = InterchangeLayer
CoatingStack = InterchangeStack

__all__ = [
    "CoatingStack",
    "InterchangeLayer",
    "InterchangeStack",
    "LayerSpec",
    "MaterialDispersion",
    "SimulationResult",
    "color_from_spectrum",
    "export_json_stack",
    "export_macleod_design",
    "export_openfilters_project",
    "export_optilayer_design",
    "export_zemax_coating",
    "load_json_stack",
    "load_macleod_design",
    "load_openfilters_project",
    "load_optilayer_design",
    "load_refractiveindex_yaml",
    "parse_macleod_design",
    "parse_macleod_material",
    "parse_openfilters_project",
    "parse_optilayer_design",
    "parse_refractiveindex_yaml",
    "simulate",
    "substrate_dispersion",
    "validate_lmr_structure",
    "validate_lpr_structure",
    "validate_tpr_structure",
]


@dataclass(frozen=True)
class SimulationResult:
    """Spectral reflectance, transmittance, and absorptance returned by :func:`simulate`."""

    wavelengths_nm: np.ndarray
    R: np.ndarray
    T: np.ndarray
    A: np.ndarray
    angle_deg: float
    polarization: str
    backside: bool


def substrate_dispersion(name: str, wavelengths_nm: np.ndarray) -> MaterialDispersion:
    """Resolve a built-in substrate label to a tabulated :class:`MaterialDispersion`."""
    wls = np.ascontiguousarray(wavelengths_nm, dtype=np.float64).ravel()
    if wls.size == 0:
        raise ValueError("wavelengths_nm must be non-empty")
    require_finite(wavelengths_nm=wls)
    if np.any(wls <= 0.0):
        raise ValueError("wavelengths_nm must be strictly positive")

    cleaned = name.strip()
    if cleaned.casefold() in ("air", "void", "vacuum"):
        ones = tuple(1.0 for _ in wls)
        zeros = tuple(0.0 for _ in wls)
        return MaterialDispersion(name="Air", wavelengths_nm=tuple(float(x) for x in wls), n_values=ones, k_values=zeros)

    sid = substrate_sellmeier_id(cleaned)
    if sid is None or sid not in SELLMEIER_COEFFS_BY_ID:
        raise ValueError(f"Unknown built-in substrate {name!r}")
    b1, c1, b2, c2, b3, c3 = SELLMEIER_COEFFS_BY_ID[sid]
    min_wl = float(SUBSTRATE_MIN_LAMBDA.get(sid, 200.0))
    n_arr = sellmeier_n_array(wls, b1, c1, b2, c2, b3, c3, min_wl)
    return MaterialDispersion(
        name=cleaned,
        wavelengths_nm=tuple(float(x) for x in wls),
        n_values=tuple(float(x) for x in n_arr),
        k_values=tuple(0.0 for _ in wls),
    )


def _resolve_material_nk(
    material_name: str,
    stack: CoatingStack,
    wls: np.ndarray,
    *,
    allow_substrate_db: bool,
) -> np.ndarray:
    disp = stack.dispersions.get(material_name)
    if disp is not None:
        return disp.nk_at(wls)
    if allow_substrate_db:
        return substrate_dispersion(material_name, wls).nk_at(wls)
    try:
        n_const = float(material_name)
    except ValueError as exc:
        raise ValueError(f"Missing dispersion table for material {material_name!r}") from exc
    return np.full(wls.shape, complex(n_const, 0.0), dtype=np.complex128)


def simulate(
    stack: CoatingStack,
    wavelengths_nm: np.ndarray,
    *,
    angle_deg: float = 0.0,
    polarization: str = "s",
    backside: bool = False,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
    method: Literal["abeles", "smatrix"] = "abeles",
) -> SimulationResult:
    """Simulate R, T, and A of ``stack`` using CERTUS's canonical TMM kernels.

    Supports ``polarization`` values ``"s"`` (``"te"``), ``"p"`` (``"tm"``),
    and ``"avg"`` (``"unpolarized"``), and ``method`` values ``"abeles"``
    (default, preserves bit-for-bit behaviour) or ``"smatrix"`` (overflow-free
    Redheffer S-matrix / Parratt engine).
    """
    if method not in ("abeles", "smatrix"):
        raise ValueError(f"method must be 'abeles' or 'smatrix', got {method!r}")
    wls = np.ascontiguousarray(wavelengths_nm, dtype=np.float64).ravel()
    if wls.size == 0:
        raise ValueError("wavelengths_nm must be non-empty")
    angle = check_incidence_angle(angle_deg)
    pol_key = str(polarization).strip().lower()
    if pol_key in ("s", "te"):
        pol_modes: tuple[str, ...] = ("s",)
        canonical_pol = "s"
    elif pol_key in ("p", "tm"):
        pol_modes = ("p",)
        canonical_pol = "p"
    elif pol_key in ("avg", "unpolarized"):
        pol_modes = ("s", "p")
        canonical_pol = "avg"
    else:
        raise ValueError(f"polarization must be 's', 'p', or 'avg', got {polarization!r}")

    d_layers = np.ascontiguousarray(stack.thicknesses_nm, dtype=np.float64)
    n_sub = _resolve_material_nk(stack.substrate, stack, wls, allow_substrate_db=True)
    n_layers_cols = [
        _resolve_material_nk(layer.material, stack, wls, allow_substrate_db=False)
        for layer in stack.layers
    ]
    n_layers = (
        np.ascontiguousarray(np.column_stack(n_layers_cols), dtype=np.complex128)
        if n_layers_cols
        else np.empty((wls.size, 0), dtype=np.complex128)
    )

    require_finite(wavelengths_nm=wls, thicknesses_nm=d_layers, n_layers=n_layers, n_sub=n_sub)
    require_non_negative_thickness(thicknesses_nm=d_layers)
    require_positive_substrate(n_sub=n_sub)
    require_non_negative_extinction(n_layers=n_layers, n_sub=n_sub)

    if method == "smatrix":
        if abs(angle) < 1e-12:
            r_arr, t_arr = calculate_RT_smatrix(
                d_layers, n_layers, n_sub, wls, with_backside=backside, substrate_thickness_nm=substrate_thickness_nm
            )
        else:
            r_arr, t_arr = calculate_RT_smatrix_oblique(
                d_layers,
                n_layers,
                n_sub,
                wls,
                angle,
                polarization=canonical_pol,
                with_backside=backside,
                substrate_thickness_nm=substrate_thickness_nm,
            )
    elif abs(angle) < 1e-12 and not backside:
        r_arr, t_arr = calculate_RT_no_backside(d_layers, n_layers, n_sub, wls)
    elif backside:
        r_parts: list[np.ndarray] = []
        t_parts: list[np.ndarray] = []
        for pol in pol_modes:
            r_p, t_p = calc_spectrum_oblique_backside_vectorized(
                wls, n_layers, d_layers, n_sub, angle, pol, substrate_thickness_nm=substrate_thickness_nm
            )
            r_parts.append(np.asarray(r_p, dtype=np.float64))
            t_parts.append(np.asarray(t_p, dtype=np.float64))
        r_arr = np.mean(r_parts, axis=0)
        t_arr = np.mean(t_parts, axis=0)
    else:
        r_parts = []
        t_parts = []
        for pol in pol_modes:
            r_p, t_p = calc_spectrum_oblique_vectorized(wls, n_layers, d_layers, n_sub, angle, pol)
            r_parts.append(np.asarray(r_p, dtype=np.float64))
            t_parts.append(np.asarray(t_p, dtype=np.float64))
        r_arr = np.mean(r_parts, axis=0)
        t_arr = np.mean(t_parts, axis=0)

    r_out = np.ascontiguousarray(r_arr, dtype=np.float64)
    t_out = np.ascontiguousarray(t_arr, dtype=np.float64)
    a_out = np.maximum(0.0, 1.0 - r_out - t_out)
    return SimulationResult(
        wavelengths_nm=wls,
        R=r_out,
        T=t_out,
        A=a_out,
        angle_deg=angle,
        polarization=canonical_pol,
        backside=backside,
    )


def color_from_spectrum(wavelengths_nm: np.ndarray, spectrum: np.ndarray) -> dict[str, float]:
    """Compute CIE 1931 XYZ, CIE Lab (D65), and sRGB from a reflectance or transmittance spectrum."""
    wls = np.ascontiguousarray(wavelengths_nm, dtype=np.float64).ravel()
    spec = np.ascontiguousarray(spectrum, dtype=np.float64).ravel()
    xyz = xyz_from_spectrum(wls, spec)
    lab = xyz_to_lab(xyz)
    rgb = lab_to_rgb(lab)
    return {
        "X": float(xyz[0]),
        "Y": float(xyz[1]),
        "Z": float(xyz[2]),
        "L": float(lab[0]),
        "a": float(lab[1]),
        "b": float(lab[2]),
        "r": float(rgb[0]),
        "g": float(rgb[1]),
        "b_rgb": float(rgb[2]),
    }
