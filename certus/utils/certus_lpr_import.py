"""Native import of Leybold MCalc ``.LPR`` recipes into CERTUS STRAT.

Parses the standard ``.LPR`` XML structure:
- ``<process>``, ``<design>``, ``<Reference>``, ``<Spectrum>``;
- ``<Processspreadsheet>/<ProcessLayer>`` (preserving the legacy ``RateContol`` attribute);
- ``<MachineConstant>`` and ``<GlobalMachineErrors>`` (preserving ``Multply``);
- ``<dispersionsdata>/<dispersion>``: ``(lambda, n, k)`` tables and analytic
  dispersion formulas evaluated with ``lambda`` in micrometres.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from certus.utils.certus_lpr_export import LprDispersionTable, LprMachineProfile
from certus.utils.certus_xml_safe import safe_parse_xml

TGW_CAPACITIES: dict[str, int] = {
    "NOTGW": 1,
    "TGW2": 2,
    "TGW6": 6,
    "TGW12": 12,
    "TGW50": 50,
    "TGW100": 100,
}

_RATE_CONTROL_MODES = frozenset({"RATE", "ROUNDS", "QUARTZ"})


def tgw_capacity(tgw: str) -> int | None:
    """Return maximum number of witness glass chips for a Leybold ``TGW`` code."""
    return TGW_CAPACITIES.get(str(tgw or "").strip().upper())


def _checked_denom(values: np.ndarray, formula: str) -> np.ndarray:
    if np.any(np.abs(values) < 1e-12):
        raise ValueError(f"Dispersion formula {formula!r} hit a pole singularity (denominator too close to zero)")
    return values


def _checked_sqrt(values: np.ndarray, formula: str) -> np.ndarray:
    if not np.all(np.isfinite(values)):
        raise ValueError(f"Dispersion formula {formula!r} produced a non-finite value")
    if np.any(values < 0.0):
        raise ValueError(f"Dispersion formula {formula!r} produced a negative value under the square root")
    return np.sqrt(values)


def evaluate_dispersion_n(
    method: str,
    coeffs: dict[str, float] | list[float] | tuple[float, ...],
    wl_nm: float | np.ndarray,
) -> np.ndarray:
    """Evaluate a Leybold-style ``n(lambda)`` dispersion formula.

    ``wl_nm`` is converted to micrometres internally (``lam = wl_nm / 1000.0``).
    Raises ``ValueError`` on non-finite inputs, pole singularities, or negative
    radicands.
    """
    m = str(method or "").strip().lower()
    wl_arr = np.asarray(wl_nm, dtype=np.float64)
    if not np.all(np.isfinite(wl_arr)):
        raise ValueError("wl_nm must contain only finite values")
    lam = wl_arr / 1000.0
    lam2 = lam * lam

    def _c(idx_0based: int, key: str) -> float:
        if isinstance(coeffs, dict):
            val = float(coeffs.get(key, coeffs.get(key.upper(), coeffs.get(key.lower(), 0.0))))
        elif 0 <= idx_0based < len(coeffs):
            val = float(coeffs[idx_0based])
        else:
            val = 0.0
        if not math.isfinite(val):
            raise ValueError(f"Dispersion coefficient {key!r} must be finite, got {val!r}")
        return val

    if m == "sellmeier1":
        a0, a1, a2 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2")
        d1 = _checked_denom(lam2 - a2, m)
        return _checked_sqrt(a0 + (a1 * lam2) / d1, m)
    if m == "sellmeier2":
        a0, a1, a2, a3, a4 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2"), _c(3, "a3"), _c(4, "a4")
        d1 = _checked_denom(lam2 - a2, m)
        d2 = _checked_denom(lam2 - a4, m)
        return _checked_sqrt(a0 + (a1 * lam2) / d1 + (a3 * lam2) / d2, m)
    if m in ("sellmeier2s", "sellmeier2tickmark"):
        a0, a1, a2, a3 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2"), _c(3, "a3")
        d1 = _checked_denom(lam2 - a2, m)
        return _checked_sqrt(a0 + (a1 * lam2) / d1 + a3 * lam2, m)
    if m == "sellmeier3":
        # 1-based indexing: a1..a6
        a1, a2, a3 = _c(0, "a1"), _c(1, "a2"), _c(2, "a3")
        a4, a5, a6 = _c(3, "a4"), _c(4, "a5"), _c(5, "a6")
        d1 = _checked_denom(lam2 - a2, m)
        d2 = _checked_denom(lam2 - a4, m)
        d3 = _checked_denom(lam2 - a6, m)
        return _checked_sqrt(1.0 + (a1 * lam2) / d1 + (a3 * lam2) / d2 + (a5 * lam2) / d3, m)
    if m == "cauchy":
        a0, a1, a2 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2")
        inv_l2 = 1.0 / _checked_denom(lam2, m)
        result = a0 + a1 * inv_l2 + a2 * (inv_l2 * inv_l2)
        if not np.all(np.isfinite(result)):
            raise ValueError(f"Dispersion formula {m!r} produced a non-finite value")
        return result
    if m == "schottglas":
        a0, a1, a2 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2")
        a3, a4, a5 = _c(3, "a3"), _c(4, "a4"), _c(5, "a5")
        l2 = _checked_denom(lam2, m)
        lam4 = l2 * l2
        return _checked_sqrt(a0 + a1 * l2 + a2 / l2 + a3 / lam4 + a4 / (lam4 * l2) + a5 / (lam4 * lam4), m)
    if m == "hartmann1":
        a0, a1, a2 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2")
        d1 = _checked_denom(lam - a2, m)
        result = a0 + a1 / d1
        if not np.all(np.isfinite(result)):
            raise ValueError(f"Dispersion formula {m!r} produced a non-finite value")
        return result
    if m == "hartmann2":
        a0, a1, a2 = _c(0, "a0"), _c(1, "a1"), _c(2, "a2")
        diff = _checked_denom(lam - a2, m)
        result = a0 + a1 / (diff * diff)
        if not np.all(np.isfinite(result)):
            raise ValueError(f"Dispersion formula {m!r} produced a non-finite value")
        return result
    raise ValueError(f"Unsupported n dispersion formula: {method!r}")


def evaluate_dispersion_k(
    method: str,
    coeffs: dict[str, float] | list[float] | tuple[float, ...],
    wl_nm: float | np.ndarray,
    n_values: float | np.ndarray | None = None,
) -> np.ndarray:
    """Evaluate a Leybold-style ``k(lambda)`` extinction formula.

    Returns **non-negative** ``k >= 0`` (matching ``LprDispersionTable`` / ``.LPR``
    storage convention; Macleod uses ``n - i*k`` internally).
    """
    m = str(method or "zero").strip().lower()
    w = np.asarray(wl_nm, dtype=np.float64)
    lam = w / 1000.0

    def _c(idx_0based: int, key: str) -> float:
        if isinstance(coeffs, dict):
            return float(coeffs.get(key, coeffs.get(key.upper(), coeffs.get(key.lower(), 0.0))))
        if 0 <= idx_0based < len(coeffs):
            return float(coeffs[idx_0based])
        return 0.0

    if m in ("zero", "none", ""):
        return np.zeros_like(lam, dtype=np.float64)
    if m == "sellmeier":
        if n_values is None:
            raise ValueError("n_values is required for K.Sellmeier formula")
        n = np.asarray(n_values, dtype=np.float64)
        b1, b2, b3 = _c(0, "b1"), _c(1, "b2"), _c(2, "b3")
        denom = n * (b1 * lam + b2 / lam + b3 / (lam * lam * lam))
        return np.abs(1.0 / denom)
    if m == "exponential":
        b1, b2 = _c(0, "b1"), _c(1, "b2")
        return np.abs(b1 * np.exp(b2 / lam))
    raise ValueError(f"Unsupported k dispersion formula: {method!r}")


@dataclass(frozen=True)
class LprLayerRecord:
    """Parsed data for a single ``<ProcessLayer>`` entry."""

    number: int
    material: str
    physical_thickness_nm: float
    optical_thickness_qwot: float
    wavelength_nm: float
    chip: int
    thickness_control: str
    trigger_point_fkt: str
    rate_nm_s: float
    rounds: int
    rate_control_index: int
    rate_control_enable: bool
    no_smooth_fkt: bool
    entrance_slit_mm: float
    exit_slit1_mm: float
    exit_slit2_mm: float
    settling_time_s: float
    gain_average: float
    compensation_shutter_delay_s: float


@dataclass(frozen=True)
class LprImportData:
    """Structured result of importing a Leybold ``.LPR`` file."""

    process_name: str
    program: str
    version: str
    date: str
    uuid: str
    angle_deg: float
    match_angle_deg: float
    substrate_name: str
    substrate_thickness_mm: float
    layers: tuple[LprLayerRecord, ...]
    machine_profile: LprMachineProfile
    dispersions: dict[str, LprDispersionTable]
    raw_machine_constants: dict[str, str] = field(default_factory=dict)
    raw_global_errors: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def thicknesses_nm(self) -> list[float]:
        return [layer.physical_thickness_nm for layer in self.layers]

    @property
    def materials(self) -> list[str]:
        return [layer.material for layer in self.layers]

    @property
    def wavelengths_nm(self) -> list[float]:
        return [layer.wavelength_nm for layer in self.layers]

    @property
    def rate_layers(self) -> list[int]:
        """0-based indices of layers NOT optically monitored (RATE / ROUNDS / QUARTZ)."""
        return [
            idx
            for idx, layer in enumerate(self.layers)
            if layer.thickness_control.upper() in _RATE_CONTROL_MODES
        ]

    @property
    def witness_reset_layers(self) -> list[int]:
        """0-based indices where the witness glass ``chip`` changes."""
        resets: list[int] = []
        prev_chip: int | None = None
        for idx, layer in enumerate(self.layers):
            if prev_chip is not None and layer.chip != prev_chip:
                resets.append(idx)
            prev_chip = layer.chip
        return resets

    @property
    def blocks(self) -> list[dict[str, Any]]:
        """Contiguous wavelength monitoring blocks for CERTUS STRAT."""
        if not self.layers:
            return []
        blocks: list[dict[str, Any]] = []
        start = 0
        cur_wl = self.layers[0].wavelength_nm
        for idx in range(1, len(self.layers)):
            wl = self.layers[idx].wavelength_nm
            if not math.isclose(wl, cur_wl, abs_tol=1e-6):
                blocks.append({"start": start, "end": idx, "wavelength": cur_wl, "num_layers": idx - start})
                start = idx
                cur_wl = wl
        blocks.append({"start": start, "end": len(self.layers), "wavelength": cur_wl, "num_layers": len(self.layers) - start})
        return blocks

    def to_strategy_dict(self, strategy_id: str = "lpr_input") -> dict[str, Any]:
        """Build a CERTUS STRAT-compatible strategy dict representing the input ``.LPR``."""
        fkts = [layer.trigger_point_fkt for layer in self.layers]
        primary_fkt = fkts[0] if fkts else self.machine_profile.trigger_point_fkt
        return {
            "strategy_id": strategy_id,
            "origin": "LPR_IMPORT",
            "blocks": self.blocks,
            "n_blocks": len(self.blocks),
            "wl": self.wavelengths_nm,
            "rate_layers": self.rate_layers,
            "witness_reset_layers": self.witness_reset_layers,
            "trigger_point_fkt": primary_fkt,
            "trigger_point_fkts": fkts,
        }


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("true", "yes", "1")


def _parse_float(val: str | None, default: float = 0.0) -> float:
    if val is None or val.strip() == "":
        return default
    return float(val)


def _parse_int(val: str | None, default: int = 0) -> int:
    if val is None or val.strip() == "":
        return default
    return round(float(val))


def _build_dispersion_grid(range_el: ET.Element | None) -> np.ndarray:
    if range_el is None:
        return np.arange(380.0, 1102.0, 2.0, dtype=np.float64)
    w_min = _parse_float(range_el.attrib.get("min"), 380.0)
    w_max = _parse_float(range_el.attrib.get("max"), 1100.0)
    inc = max(0.1, _parse_float(range_el.attrib.get("increment"), 2.0))
    if w_max < w_min:
        w_min, w_max = w_max, w_min
    grid = np.arange(w_min, w_max + 0.5 * inc, inc, dtype=np.float64)
    if grid.size == 0:
        return np.array([w_min], dtype=np.float64)
    if grid[-1] > w_max + 1e-9:
        grid[-1] = w_max
    return grid


def _parse_dispersion_element(disp_el: ET.Element) -> LprDispersionTable:
    name = disp_el.attrib.get("name") or disp_el.attrib.get("material") or ""
    role = disp_el.attrib.get("type", "Layer")
    if role not in ("Layer", "Substrate"):
        role = "Substrate" if role.lower().startswith("sub") else "Layer"

    # Case 1: combined <complex_refractive_index_table>
    table_el = disp_el.find("complex_refractive_index_table")
    if table_el is not None:
        rows = sorted(
            (
                (
                    _parse_float(r.attrib.get("wavelength")),
                    _parse_float(r.attrib.get("n")),
                    abs(_parse_float(r.attrib.get("k"))),
                )
                for r in table_el.findall("row")
            ),
            key=lambda item: item[0],
        )
        return LprDispersionTable(
            name=name,
            role=role,
            wavelengths_nm=tuple(r[0] for r in rows),
            n_values=tuple(r[1] for r in rows),
            k_values=tuple(r[2] for r in rows),
        )

    # Case 2: separate <refractive_index> + <extinction_coefficient>
    range_el = disp_el.find("range")
    n_el = disp_el.find("refractive_index")
    k_el = disp_el.find("extinction_coefficient")
    if n_el is None:
        raise ValueError(f"Dispersion {name!r} has neither complex table nor <refractive_index>")

    n_method = (n_el.attrib.get("method") or "Table").strip()
    if n_method.lower() == "table" or n_el.findall("row"):
        n_rows = sorted(
            ((_parse_float(r.attrib.get("wavelength")), _parse_float(r.attrib.get("n"))) for r in n_el.findall("row")),
            key=lambda item: item[0],
        )
        grid = np.array([r[0] for r in n_rows], dtype=np.float64)
        n_vals = np.array([r[1] for r in n_rows], dtype=np.float64)
    else:
        grid = _build_dispersion_grid(range_el)
        coeff_child = next(iter(n_el), None)
        coeffs = {k: float(v) for k, v in (coeff_child.attrib.items() if coeff_child is not None else [])}
        n_vals = evaluate_dispersion_n(n_method, coeffs, grid)

    k_vals = np.zeros_like(grid, dtype=np.float64)
    if k_el is not None:
        k_method = (k_el.attrib.get("method") or "Zero").strip()
        if k_method.lower() == "table" or k_el.findall("row"):
            k_rows = sorted(
                ((_parse_float(r.attrib.get("wavelength")), abs(_parse_float(r.attrib.get("k")))) for r in k_el.findall("row")),
                key=lambda item: item[0],
            )
            if k_rows:
                kw = np.array([r[0] for r in k_rows], dtype=np.float64)
                kv = np.array([r[1] for r in k_rows], dtype=np.float64)
                k_vals = np.interp(grid, kw, kv)
        elif k_method.lower() not in ("zero", "none", ""):
            coeff_child = next(iter(k_el), None)
            coeffs = {k: float(v) for k, v in (coeff_child.attrib.items() if coeff_child is not None else [])}
            k_vals = evaluate_dispersion_k(k_method, coeffs, grid, n_values=n_vals)

    return LprDispersionTable(
        name=name,
        role=role,
        wavelengths_nm=tuple(float(x) for x in grid),
        n_values=tuple(float(x) for x in n_vals),
        k_values=tuple(float(x) for x in k_vals),
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def parse_lpr_xml(xml_text: str) -> LprImportData:
    """Parse a Leybold MCalc ``.LPR`` XML document into structured ``LprImportData``."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "process":
        raise ValueError(f"Expected <process> root element, got <{root.tag}>")

    design_el = root.find("design")
    angle_deg = _parse_float(design_el.findtext("Angle") if design_el is not None else None, 0.0)
    match_angle_deg = _parse_float(design_el.findtext("match_angle") if design_el is not None else None, 0.0)

    ref_el = root.find("Reference")
    substrate_name = ref_el.attrib.get("Substrate", "") if ref_el is not None else ""
    substrate_thickness_mm = _parse_float(ref_el.attrib.get("Thickness") if ref_el is not None else None, 0.0)

    spec_el = root.find("Spectrum")
    x_axis = spec_el.find("X_Axis") if spec_el is not None else None
    spec_min = _parse_float(x_axis.attrib.get("min") if x_axis is not None else None, 400.0)
    spec_max = _parse_float(x_axis.attrib.get("max") if x_axis is not None else None, 1600.0)
    spec_inc = _parse_float(x_axis.attrib.get("increment") if x_axis is not None else None, 1.0)

    layers: list[LprLayerRecord] = []
    sheet_el = root.find("Processspreadsheet")
    if sheet_el is not None:
        for idx, pl in enumerate(sheet_el.findall("ProcessLayer"), start=1):
            d_el = pl.find("Design")
            o_el = pl.find("OMSParameter")
            if d_el is None or o_el is None:
                continue
            d = d_el.attrib
            o = o_el.attrib
            layers.append(
                LprLayerRecord(
                    number=_parse_int(d.get("number"), idx),
                    material=d.get("material", ""),
                    physical_thickness_nm=_parse_float(d.get("physical_thickness"), 0.0),
                    optical_thickness_qwot=_parse_float(d.get("optical_thickness"), 0.0),
                    wavelength_nm=_parse_float(d.get("wavelength"), 550.0),
                    chip=_parse_int(d.get("chip"), 1),
                    thickness_control=o.get("ThicknessControl", "OMS"),
                    trigger_point_fkt=o.get("TriggerPointFkt", "BACKWARD_2"),
                    rate_nm_s=_parse_float(o.get("Rate"), 0.5),
                    rounds=_parse_int(o.get("Rounds"), 0),
                    # Preserve Leybold XSD typo `RateContol`
                    rate_control_index=_parse_int(o.get("RateContol", o.get("RateControl")), 1),
                    rate_control_enable=_parse_bool(o.get("RateControlEnable"), True),
                    no_smooth_fkt=_parse_bool(o.get("NoSmoothFKT"), True),
                    entrance_slit_mm=_parse_float(o.get("EntranceSlit"), 0.5),
                    exit_slit1_mm=_parse_float(o.get("ExitSlit1"), 0.5),
                    exit_slit2_mm=_parse_float(o.get("ExitSlit2"), 0.5),
                    settling_time_s=_parse_float(o.get("SettlingTime"), 0.0),
                    gain_average=_parse_float(o.get("GainAverage"), 2.0),
                    compensation_shutter_delay_s=_parse_float(o.get("CompensationShutterDelay"), 0.02),
                )
            )
    layers.sort(key=lambda item: item.number)

    mc_el = root.find("MachineConstant")
    mc = dict(mc_el.attrib) if mc_el is not None else {}

    ge_el = root.find("GlobalMachineErrors")
    raw_errors: dict[str, dict[str, str]] = {}
    if ge_el is not None:
        for child in ge_el:
            raw_errors[_strip_ns(child.tag)] = dict(child.attrib)
    oms_noise = raw_errors.get("OMSNoise", {})

    # Infer H/L material names and rates from the layer sequence (first two distinct materials).
    distinct_mats: list[str] = []
    mat_rates: dict[str, float] = {}
    for layer in layers:
        if layer.material and layer.material not in distinct_mats:
            distinct_mats.append(layer.material)
            mat_rates[layer.material] = layer.rate_nm_s
    h_name = distinct_mats[0] if len(distinct_mats) >= 1 else None
    l_name = distinct_mats[1] if len(distinct_mats) >= 2 else None
    first = layers[0] if layers else None

    # Preserve optional XSD attributes from <Reference> and <MachineConstant>
    lin_disp = _parse_float(mc.get("LinearDispersion"), -1.0)
    slitwidth = _parse_float(mc.get("Slitwidth"), -1.0)
    n_pts = _parse_int(mc.get("NumberOfPoints"), -1)
    first_fkt = first.trigger_point_fkt if first else "BACKWARD_2"

    profile = LprMachineProfile(
        program=root.attrib.get("program", "MCalc"),
        version=root.attrib.get("version", "4.0.24"),
        angle_deg=angle_deg,
        match_angle_deg=match_angle_deg,
        spectrum_min_nm=round(spec_min),
        spectrum_max_nm=round(spec_max),
        spectrum_increment_nm=round(spec_inc),
        entrance_slit_mm=first.entrance_slit_mm if first else 0.5,
        exit_slit1_mm=first.exit_slit1_mm if first else 0.5,
        exit_slit2_mm=first.exit_slit2_mm if first else 0.5,
        rate_h_nm_s=mat_rates.get(h_name, 0.5) if h_name else 0.5,
        rate_l_nm_s=mat_rates.get(l_name, 0.5) if l_name else 0.5,
        no_smooth_fkt=first.no_smooth_fkt if first else False,
        trigger_point_fkt=first_fkt,
        rate_control_index=first.rate_control_index if first else 1,
        rate_control_enable=first.rate_control_enable if first else True,
        settling_time_s=first.settling_time_s if first else 0.0,
        gain_average=round(first.gain_average) if first else 2,
        compensation_shutter_delay_s=first.compensation_shutter_delay_s if first else 0.02,
        measurement_config=mc.get("MeasurementConfig", "TRANSMITTANCE"),
        tgw=mc.get("TGW", "TGW12"),
        calibration_start_nm=_parse_int(mc.get("CalibrationStartWavelength"), 400),
        calibration_end_nm=_parse_int(mc.get("CalibrationEndWavelength"), 800),
        calibration_increment_nm=_parse_int(mc.get("CalibrationIncrement"), 10),
        calibration_mode=_parse_int(mc.get("CalibrationMode"), 0),
        chopper_freq_hz=_parse_int(mc.get("ChopperFreq"), 13),
        measurement_mode=_parse_int(mc.get("MeasurementMode"), 3),
        substrate_drive_speed_rpm=_parse_float(mc.get("SubstrateDriveSpeed"), 180.0),
        # Preserve Leybold XSD typo `Multply`
        oms_noise_multiply=_parse_float(oms_noise.get("Multply", oms_noise.get("Multiply")), 0.002),
        oms_noise_additive=_parse_float(oms_noise.get("Additive"), 0.001),
        h_material_name=h_name,
        l_material_name=l_name,
        substrate_name=substrate_name or None,
        substrate_thickness_mm=substrate_thickness_mm if substrate_thickness_mm > 0.0 else None,
        linear_dispersion_nm_mm=lin_disp if lin_disp > 0.0 else None,
        slitwidth_mm=slitwidth if slitwidth > 0.0 else None,
        number_of_points=n_pts if n_pts > 0 else None,
        material_rates_nm_s=mat_rates or None,
        toms_strict=(first_fkt.upper() != "ADMITTANCE"),
    )

    dispersions: dict[str, LprDispersionTable] = {}
    disp_root = root.find("dispersionsdata")
    if disp_root is not None:
        for disp_el in disp_root.findall("dispersion"):
            table = _parse_dispersion_element(disp_el)
            dispersions[table.name] = table

    return LprImportData(
        process_name=root.attrib.get("name", ""),
        program=root.attrib.get("program", "MCalc"),
        version=root.attrib.get("version", "4.0.24"),
        date=root.attrib.get("date", ""),
        uuid=root.attrib.get("uuid", ""),
        angle_deg=angle_deg,
        match_angle_deg=match_angle_deg,
        substrate_name=substrate_name,
        substrate_thickness_mm=substrate_thickness_mm,
        layers=tuple(layers),
        machine_profile=profile,
        dispersions=dispersions,
        raw_machine_constants=mc,
        raw_global_errors=raw_errors,
    )


def import_lpr_file(path: str | Path) -> LprImportData:
    """Read and parse a Leybold ``.LPR`` file from disk."""
    p = Path(path)
    xml_text = p.read_text(encoding="utf-8")
    return parse_lpr_xml(xml_text)
