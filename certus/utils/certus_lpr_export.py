"""Export CERTUS STRAT strategies to the Leybold MCalc ``.LPR`` XML format.

Generates ``.LPR`` (*Leybold Process Report*, version ``4.0.24``) recipe files
for optical deposition coaters using the OMS 5000/5100 monochromatic controller.

Key conventions preserved by this exporter:
1. ``optical_thickness`` is expressed in QWOT at the layer monitoring
   wavelength: ``OT = 4 * n(wl_mon) * d / wl_mon``, formatted to 3 decimals.
2. ``Rounds = max(1, round((d / Rate) * (SubstrateDriveSpeed / 60)))``.
3. Witness wheel ``chip`` starts at ``1`` and increments at each 0-based index
   (> 0) in ``strategy["witness_reset_layers"]``.
4. Extinction coefficient ``k`` is stored non-negative (``abs(imag(n))``).
5. When ``auto_extend_calibration`` is enabled, calibration wavelength bounds
   expand in multiples of ``CalibrationIncrement`` to cover all monitoring
   wavelengths.
6. Legacy attribute spellings required by MCalc parsers are preserved verbatim:
   ``RateContol``, ``Multply``, and ``Function1="ToBeDefine"``.
7. Valid enumerations:
   - ``ThicknessControl``: ``OMS``, ``RATE``, ``QUARTZ``, ``ROUNDS``, ``WB_OMS``
   - ``TriggerPointFkt``: ``FORWARD``, ``BACKWARD``, ``OFFSET``, ``FORWARD_2``,
     ``BACKWARD_2``, ``ABSOLUTE``, ``ADMITTANCE``
   - ``MeasurementConfig``: ``REFLECTANCE``, ``RETRO_REFLECTANCE``,
     ``TRANSMITTANCE_SINGLE_SIDE``, ``TRANSMITTANCE``
   - ``TGW``: ``NOTGW``, ``TGW2``, ``TGW6``, ``TGW12``, ``TGW50``, ``TGW100``
"""

from __future__ import annotations

import datetime as _dt
import logging
import math
import uuid as _uuid
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from certus.core.certus_strat_utils import get_refractive_clues_vectorized
from certus.utils.certus_atomic_io import atomic_open

_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
_DEFAULT_LAYER_GRID_NM = np.arange(380.0, 1602.0, 2.0, dtype=np.float64)
_DEFAULT_SUBSTRATE_GRID_NM = np.arange(300.0, 1510.0, 10.0, dtype=np.float64)

VALID_THICKNESS_CONTROLS: tuple[str, ...] = ("OMS", "RATE", "QUARTZ", "ROUNDS", "WB_OMS")
VALID_TRIGGER_POINT_FKTS: tuple[str, ...] = (
    "FORWARD",
    "BACKWARD",
    "OFFSET",
    "FORWARD_2",
    "BACKWARD_2",
    "ABSOLUTE",
    "ADMITTANCE",
)
VALID_MEASUREMENT_CONFIGS: tuple[str, ...] = (
    "REFLECTANCE",
    "RETRO_REFLECTANCE",
    "TRANSMITTANCE_SINGLE_SIDE",
    "TRANSMITTANCE",
)
VALID_TGWS: tuple[str, ...] = ("NOTGW", "TGW2", "TGW6", "TGW12", "TGW50", "TGW100")

_TRIGGER_POINT_ALIASES: dict[str, str] = {
    "BACKWARD": "BACKWARD",
    "BACKWARD_2": "BACKWARD_2",
    "FORWARD": "FORWARD",
    "FORWARD_2": "FORWARD_2",
    "OFFSET": "OFFSET",
    "ABSOLUTE": "ABSOLUTE",
    "ADMITTANCE": "ADMITTANCE",
    "SHIFT": "OFFSET",
}


def normalize_trigger_point_fkt(value: str, *, toms_strict: bool = True) -> str:
    """Validate and normalize a Leybold/TOMS ``TriggerPointFkt`` value.

    - Maps TOMS ``Shift`` / ``SHIFT`` to ``OFFSET`` with a warning (``.LPR`` rejects ``SHIFT``).
    - Maps TOMS ``.TPR`` names (``Backward``, ``Forward``, ``Offset``, ``Absolute``) to MCalc enums.
    - Rejects ``ADMITTANCE`` when ``toms_strict=True`` (unsupported in TOMS strict mode).
    """
    raw = str(value or "BACKWARD_2").strip()
    upper = raw.upper()
    if raw in ("Backward", "Forward", "Offset", "Absolute"):
        mapped = f"{upper}_2" if upper in ("BACKWARD", "FORWARD") else upper
    else:
        mapped = _TRIGGER_POINT_ALIASES.get(upper, upper)
    if upper == "SHIFT":
        logging.getLogger(__name__).warning(
            "[LPR] TriggerPointFkt='SHIFT' is not valid in LeyboldProcess.xsd; exporting as 'OFFSET'."
        )
    if mapped not in VALID_TRIGGER_POINT_FKTS:
        raise ValueError(f"Invalid trigger_point_fkt={value!r}; expected one of {VALID_TRIGGER_POINT_FKTS}")
    if toms_strict and mapped == "ADMITTANCE":
        raise ValueError(
            "TriggerPointFkt='ADMITTANCE' is rejected in TOMS strict mode "
            "(pass toms_strict=False only for legacy MCalc files)."
        )
    return mapped


@dataclass(frozen=True)
class LprDispersionTable:
    """Complex dispersion table ``(lambda, n, k)`` for a ``<dispersion>`` element.

    Attributes:
        name: Exact material or substrate name written in the ``.LPR`` file.
        role: ``"Substrate"`` for the witness substrate or ``"Layer"`` for a film material.
        wavelengths_nm: Ascending wavelength grid in nm.
        n_values: Real refractive index on the wavelength grid.
        k_values: Non-negative extinction coefficient (``k >= 0``) on the wavelength grid.
    """

    name: str
    role: str
    wavelengths_nm: tuple[float, ...]
    n_values: tuple[float, ...]
    k_values: tuple[float, ...]

    def __post_init__(self) -> None:
        if self.role not in ("Substrate", "Layer"):
            raise ValueError(f"role must be 'Substrate' or 'Layer', got {self.role!r}")
        if not (len(self.wavelengths_nm) == len(self.n_values) == len(self.k_values)):
            raise ValueError("wavelengths_nm, n_values, and k_values must have equal length")
        if not self.wavelengths_nm:
            raise ValueError("dispersion table must contain at least one wavelength point")

    def n_at(self, wl_nm: float) -> float:
        """Linearly interpolate the real refractive index ``n`` at ``wl_nm`` (nm)."""
        return float(np.interp(float(wl_nm), self.wavelengths_nm, self.n_values))


@dataclass(frozen=True)
class LprMachineProfile:
    """Machine profile for generating a Leybold MCalc ``.LPR`` recipe.

    Defaults reflect typical OMS 5100 / HELIOS coater settings (MCalc v4.0.24).

    Attributes:
        program: Source program written on ``<process program="...">``.
        version: MCalc format version written on ``<process version="...">``.
        schema_location: Schema filename written in ``xsi:noNamespaceSchemaLocation``.
        angle_deg: Monitoring incidence angle on the witness glass (deg).
        match_angle_deg: Reference matching angle in ``<design><match_angle>`` (deg).
        spectrum_min_nm: Lower display wavelength bound in MCalc (nm).
        spectrum_max_nm: Upper display wavelength bound in MCalc (nm).
        spectrum_increment_nm: Display wavelength step in MCalc (nm).
        entrance_slit_mm: OMS monochromator entrance slit width (mm).
        exit_slit1_mm: OMS monochromator exit slit 1 width (mm).
        exit_slit2_mm: OMS monochromator exit slit 2 width (mm).
        rate_h_nm_s: Nominal deposition rate for high-index material H (nm/s).
        rate_l_nm_s: Nominal deposition rate for low-index material L (nm/s).
        no_smooth_fkt: When ``True``, disables real-time smoothing (``NoSmoothFKT="True"``).
        trigger_point_fkt: Trigger/stop algorithm (for example ``"BACKWARD_2"``).
        oms_thickness_control: ``ThicknessControl`` value for optical layers.
        rate_thickness_control: ``ThicknessControl`` value for ``strategy["rate_layers"]``.
        rate_control_index: Number of preceding optical layers averaged in ``RATE`` mode
            (exported under legacy attribute ``RateContol``).
        rate_control_enable: Enables rate control (``True`` -> ``"Yes"``).
        settling_time_s: Settling time after mechanical action before measurement (s).
        gain_average: OMS detector gain averaging factor.
        compensation_shutter_delay_s: Shutter closing delay compensation (s).
        measurement_config: Photometric mode (``"TRANSMITTANCE"`` or reflectance).
        tgw: Test glass wheel reference (for example ``"TGW12"``).
        calibration_start_nm: Start of OMS calibration range (nm).
        calibration_end_nm: End of OMS calibration range (nm).
        calibration_increment_nm: OMS calibration step (nm).
        calibration_mode: Integer MCalc calibration mode code.
        auto_extend_calibration: When ``True``, expands calibration bounds to cover
            all monitoring wavelengths of the strategy.
        chopper_freq_hz: Optical chopper frequency (Hz).
        measurement_mode: Integer OMS acquisition mode code.
        substrate_drive_speed_rpm: Turntable rotation speed (rpm).
        oms_noise_multiply: Multiplicative OMS noise (exported under legacy ``Multply``).
        oms_noise_additive: Additive OMS noise in T units.
        h_material_name: Optional override name exported for material H.
        l_material_name: Optional override name exported for material L.
        substrate_name: Optional override name exported for the witness substrate.
    """

    program: str = "MCalc"
    version: str = "4.0.24"
    schema_location: str = "LeyboldProcess.xsd"
    angle_deg: float = 0.0
    match_angle_deg: float = 0.0
    spectrum_min_nm: int = 400
    spectrum_max_nm: int = 1600
    spectrum_increment_nm: int = 1
    entrance_slit_mm: float = 0.5
    exit_slit1_mm: float = 0.5
    exit_slit2_mm: float = 0.5
    rate_h_nm_s: float = 0.5
    rate_l_nm_s: float = 0.5
    no_smooth_fkt: bool = False
    trigger_point_fkt: str = "BACKWARD_2"
    oms_thickness_control: str = "OMS"
    rate_thickness_control: str = "RATE"
    rate_control_index: int = 1
    rate_control_enable: bool = True
    settling_time_s: float = 0.0
    gain_average: int = 2
    compensation_shutter_delay_s: float = 0.02
    measurement_config: str = "TRANSMITTANCE"
    tgw: str = "TGW12"
    calibration_start_nm: int = 400
    calibration_end_nm: int = 800
    calibration_increment_nm: int = 10
    calibration_mode: int = 0
    auto_extend_calibration: bool = True
    chopper_freq_hz: int = 13
    measurement_mode: int = 3
    substrate_drive_speed_rpm: float = 180.0
    oms_noise_multiply: float = 0.002
    oms_noise_additive: float = 0.001
    h_material_name: str | None = None
    l_material_name: str | None = None
    substrate_name: str | None = None
    substrate_thickness_mm: float | None = None
    linear_dispersion_nm_mm: float | None = None
    slitwidth_mm: float | None = None
    number_of_points: int | None = None
    material_rates_nm_s: dict[str, float] | None = None
    toms_strict: bool = True

    def __post_init__(self) -> None:
        checks = (
            ("oms_thickness_control", self.oms_thickness_control, VALID_THICKNESS_CONTROLS),
            ("rate_thickness_control", self.rate_thickness_control, VALID_THICKNESS_CONTROLS),
            ("measurement_config", self.measurement_config, VALID_MEASUREMENT_CONFIGS),
            ("tgw", self.tgw, VALID_TGWS),
        )
        for field_name, val, allowed in checks:
            if val not in allowed:
                raise ValueError(
                    f"Invalid {field_name}={val!r}; expected one of {allowed}"
                )
        normalized_fkt = normalize_trigger_point_fkt(self.trigger_point_fkt, toms_strict=self.toms_strict)
        object.__setattr__(self, "trigger_point_fkt", normalized_fkt)


def _fmt_num(value: float) -> str:
    """Format a float without unnecessary trailing zeros."""
    return f"{float(value):.12g}"


def expand_strategy_wavelengths(strategy: dict[str, Any], num_layers: int) -> list[float]:
    """Expand a STRAT strategy into a list of ``num_layers`` monitoring wavelengths.

    Supports ``strategy["blocks"]`` as well as flat ``strategy["wavelengths"]``
    or ``strategy["wl"]``.
    """
    if num_layers <= 0:
        raise ValueError(f"num_layers must be positive, got {num_layers}")

    blocks = strategy.get("blocks")
    if blocks:
        wavelengths: list[float | None] = [None] * num_layers
        for block in blocks:
            start = int(block["start"])
            end = int(block["end"])
            wl = float(block["wavelength"])
            if start < 0 or end > num_layers or start >= end:
                raise ValueError(
                    f"Invalid block range [{start}, {end}) for {num_layers} layers"
                )
            for idx in range(start, end):
                wavelengths[idx] = wl
        missing = [i for i, wl in enumerate(wavelengths) if wl is None]
        if missing:
            raise ValueError(f"Strategy blocks do not cover layer indices: {missing}")
        return [float(wl) for wl in wavelengths if wl is not None]

    for key in ("wavelengths", "wl"):
        flat = strategy.get(key)
        if flat is not None:
            if len(flat) != num_layers:
                raise ValueError(
                    f"strategy[{key!r}] has {len(flat)} entries, expected {num_layers}"
                )
            return [float(w) for w in flat]

    raise ValueError("Strategy must define 'blocks', 'wavelengths', or 'wl'")


def _resolve_material_grid(
    material_id: Any,
    role: str,
    db_instance: Any,
    wavelengths_nm: np.ndarray | None,
) -> np.ndarray:
    """Choose an export wavelength grid matching the range available in ``db_instance``."""
    if wavelengths_nm is not None:
        return np.asarray(wavelengths_nm, dtype=np.float64)

    base = _DEFAULT_SUBSTRATE_GRID_NM if role == "Substrate" else _DEFAULT_LAYER_GRID_NM
    if db_instance is not None and isinstance(material_id, str):
        wl_bounds: tuple[float, float] | None = None
        if hasattr(db_instance, "get_wavelength_range"):
            try:
                wl_bounds = db_instance.get_wavelength_range(material_id)
            except (KeyError, ValueError, AttributeError):
                wl_bounds = None
        elif hasattr(db_instance, "materials") and material_id in db_instance.materials:
            arr = np.asarray(db_instance.materials[material_id]["wl"], dtype=np.float64)
            if arr.size:
                wl_bounds = (float(arr[0]), float(arr[-1]))
        if wl_bounds is not None:
            lo, hi = float(wl_bounds[0]), float(wl_bounds[1])
            clipped = base[(base >= lo - 1e-9) & (base <= hi + 1e-9)]
            if clipped.size >= 2:
                return clipped
            return np.linspace(lo, hi, 21, dtype=np.float64)
    return base


def _query_complex_indices(
    material_id: Any,
    wl_grid: np.ndarray,
    db_instance: Any,
) -> np.ndarray:
    """Query the CERTUS material database while preserving ``k`` when available."""
    if db_instance is not None and isinstance(material_id, str):
        if hasattr(db_instance, "get_refractive_clues_vectorized"):
            try:
                return np.asarray(
                    db_instance.get_refractive_clues_vectorized(material_id, wl_grid),
                    dtype=np.complex128,
                )
            except (KeyError, ValueError, AttributeError):
                pass
        inner_db = getattr(db_instance, "_db", None)
        if inner_db is not None and hasattr(inner_db, "get_refractive_clues_vectorized"):
            try:
                return np.asarray(
                    inner_db.get_refractive_clues_vectorized(material_id, wl_grid),
                    dtype=np.complex128,
                )
            except (KeyError, ValueError, AttributeError):
                pass
    return np.asarray(
        get_refractive_clues_vectorized(material_id, wl_grid, db_instance=db_instance),
        dtype=np.complex128,
    )


def extract_dispersion_table(
    material_id: Any,
    role: str,
    db_instance: Any = None,
    wavelengths_nm: np.ndarray | None = None,
    name_override: str | None = None,
) -> LprDispersionTable:
    """Build an :class:`LprDispersionTable` from a CERTUS material id or constant index."""
    wl_grid = _resolve_material_grid(material_id, role, db_instance, wavelengths_nm)
    order = np.argsort(wl_grid)
    wl_sorted = wl_grid[order]
    nk = _query_complex_indices(material_id, wl_sorted, db_instance)
    n_vals = tuple(round(float(z.real), 6) for z in nk)
    # The .LPR format stores k >= 0; CERTUS uses n - ik internally.
    k_vals = tuple(round(abs(float(z.imag)), 8) for z in nk)
    export_name = name_override or str(material_id)
    return LprDispersionTable(
        name=export_name,
        role=role,
        wavelengths_nm=tuple(round(float(w), 4) for w in wl_sorted),
        n_values=n_vals,
        k_values=k_vals,
    )


def _compute_calibration_bounds(
    wavelengths: Sequence[float],
    profile: LprMachineProfile,
) -> tuple[int, int]:
    """Compute ``(CalibrationStartWavelength, CalibrationEndWavelength)``."""
    start = int(profile.calibration_start_nm)
    end = int(profile.calibration_end_nm)
    if not profile.auto_extend_calibration:
        return start, end
    step = max(1, int(profile.calibration_increment_nm))
    valid_wls = [w for w in wavelengths if w > 0.1]
    if not valid_wls:
        return start, end
    min_wl = min(valid_wls)
    max_wl = max(valid_wls)
    if min_wl < start:
        start = int(math.floor(min_wl / step) * step)
    if max_wl > end:
        end = int(math.ceil(max_wl / step) * step)
    return start, end


def _append_dispersion_element(parent: ET.Element, table: LprDispersionTable) -> None:
    """Append a ``<dispersion>`` element under ``<dispersionsdata>``."""
    disp_el = ET.SubElement(
        parent,
        "dispersion",
        {
            "name": table.name,
            "material": table.name,
            "type": table.role,
        },
    )
    ET.SubElement(
        disp_el,
        "range",
        {
            "min": _fmt_num(table.wavelengths_nm[0]),
            "max": _fmt_num(table.wavelengths_nm[-1]),
        },
    )
    table_el = ET.SubElement(disp_el, "complex_refractive_index_table")
    for wl, n_val, k_val in zip(table.wavelengths_nm, table.n_values, table.k_values, strict=True):
        ET.SubElement(
            table_el,
            "row",
            {
                "wavelength": _fmt_num(wl),
                "n": _fmt_num(n_val),
                "k": "0" if k_val == 0.0 else _fmt_num(k_val),
            },
        )


def build_lpr_xml(
    process_name: str,
    thicknesses_nm: Sequence[float],
    strategy: dict[str, Any],
    h_dispersion: LprDispersionTable,
    l_dispersion: LprDispersionTable,
    substrate_dispersion: LprDispersionTable,
    profile: LprMachineProfile | None = None,
    process_date: str | None = None,
    process_uuid: str | None = None,
    *,
    layer_materials: Sequence[str] | None = None,
    extra_dispersions: dict[str, LprDispersionTable] | None = None,
    layer_rates_nm_s: Sequence[float] | None = None,
    layer_thickness_controls: Sequence[str] | None = None,
) -> str:
    """Build the full XML text of a Leybold MCalc ``.LPR`` recipe.

    By default (when ``layer_materials`` and ``strategy["materials"]`` are omitted),
    layers alternate H/L from the substrate upward (even = ``h_dispersion``,
    odd = ``l_dispersion``). When explicit material names are provided, arbitrary
    multi-material stacks are resolved through ``extra_dispersions``.
    """
    prof = profile or LprMachineProfile()
    n_layers = len(thicknesses_nm)
    wavelengths = expand_strategy_wavelengths(strategy, n_layers)
    rate_layers = {int(idx) for idx in (strategy.get("rate_layers") or ())}
    reset_layers = {int(idx) for idx in (strategy.get("witness_reset_layers") or ()) if int(idx) > 0}
    raw_materials = layer_materials if layer_materials is not None else strategy.get("materials")
    if raw_materials is not None and len(raw_materials) != n_layers:
        raise ValueError(f"layer_materials length ({len(raw_materials)}) != thicknesses_nm ({n_layers})")
    raw_fkts = strategy.get("trigger_point_fkts")
    if raw_fkts is not None and len(raw_fkts) != n_layers:
        raise ValueError(f"trigger_point_fkts length ({len(raw_fkts)}) != thicknesses_nm ({n_layers})")
    raw_rates = layer_rates_nm_s if layer_rates_nm_s is not None else strategy.get("layer_rates_nm_s")
    if raw_rates is not None and len(raw_rates) != n_layers:
        raise ValueError(f"layer_rates_nm_s length ({len(raw_rates)}) != thicknesses_nm ({n_layers})")
    raw_ctrls = layer_thickness_controls if layer_thickness_controls is not None else strategy.get("thickness_controls")
    if raw_ctrls is not None and len(raw_ctrls) != n_layers:
        raise ValueError(f"layer_thickness_controls length ({len(raw_ctrls)}) != thicknesses_nm ({n_layers})")

    disp_by_name: dict[str, LprDispersionTable] = {
        h_dispersion.name: h_dispersion,
        l_dispersion.name: l_dispersion,
    }
    if extra_dispersions:
        for k_name, table in extra_dispersions.items():
            disp_by_name[k_name] = table
            disp_by_name[table.name] = table

    date_str = process_date or _dt.date.today().strftime("%Y/%m/%d")
    uuid_str = process_uuid or str(_uuid.uuid4())

    root = ET.Element(
        "process",
        {
            "name": process_name,
            "version": prof.version,
            "program": prof.program,
            "date": date_str,
            "uuid": uuid_str,
            "xmlns:xsi": _XSI_NS,
            "xsi:noNamespaceSchemaLocation": prof.schema_location,
        },
    )

    design_el = ET.SubElement(root, "design")
    ET.SubElement(design_el, "Angle").text = _fmt_num(prof.angle_deg)
    ET.SubElement(design_el, "match_angle").text = _fmt_num(prof.match_angle_deg)

    ref_attrs: dict[str, str] = {"Substrate": substrate_dispersion.name}
    if prof.substrate_thickness_mm is not None and prof.substrate_thickness_mm > 0.0:
        ref_attrs["Thickness"] = _fmt_num(prof.substrate_thickness_mm)
    ET.SubElement(root, "Reference", ref_attrs)

    spectrum_el = ET.SubElement(root, "Spectrum")
    ET.SubElement(
        spectrum_el,
        "X_Axis",
        {
            "min": str(int(prof.spectrum_min_nm)),
            "max": str(int(prof.spectrum_max_nm)),
            "increment": str(int(prof.spectrum_increment_nm)),
        },
    )
    ET.SubElement(
        spectrum_el,
        "Y_Axis",
        {"min": "0", "max": "100", "increment": "1"},
    )

    spreadsheet_el = ET.SubElement(root, "Processspreadsheet")
    chip = 1
    used_layer_dispersions: list[LprDispersionTable] = []
    seen_disp_names: set[str] = set()
    for base_disp in (h_dispersion, l_dispersion):
        if base_disp.name not in seen_disp_names:
            seen_disp_names.add(base_disp.name)
            used_layer_dispersions.append(base_disp)

    for i, d_val in enumerate(thicknesses_nm):
        if i in reset_layers:
            chip += 1
        d_nm = float(d_val)
        wl_mon = float(wavelengths[i])
        is_h = (i % 2) == 0
        if raw_materials is not None:
            mat_key = str(raw_materials[i])
            if mat_key in disp_by_name:
                disp = disp_by_name[mat_key]
            elif mat_key in ("H", "high"):
                disp = h_dispersion
            elif mat_key in ("L", "low"):
                disp = l_dispersion
            else:
                raise ValueError(
                    f"Missing dispersion table for layer {i} material {mat_key!r}; "
                    f"available: {sorted(disp_by_name)}"
                )
        else:
            disp = h_dispersion if is_h else l_dispersion

        if disp.name not in seen_disp_names:
            seen_disp_names.add(disp.name)
            used_layer_dispersions.append(disp)

        if raw_rates is not None:
            rate_nm_s = float(raw_rates[i])
        elif prof.material_rates_nm_s and disp.name in prof.material_rates_nm_s:
            rate_nm_s = float(prof.material_rates_nm_s[disp.name])
        else:
            rate_nm_s = prof.rate_h_nm_s if (disp is h_dispersion or (raw_materials is None and is_h)) else prof.rate_l_nm_s
        if rate_nm_s <= 0.0:
            raise ValueError(f"Deposition rate must be positive, got {rate_nm_s}")

        # QWOT evaluated at the layer monitoring wavelength.
        ot_qwot = (4.0 * disp.n_at(wl_mon) * d_nm / wl_mon) if wl_mon > 0.0 else 0.0
        rounds = max(1, round((d_nm / rate_nm_s) * (prof.substrate_drive_speed_rpm / 60.0)))
        if raw_ctrls is not None:
            thickness_ctrl = str(raw_ctrls[i]).strip().upper()
            if thickness_ctrl not in VALID_THICKNESS_CONTROLS:
                raise ValueError(
                    f"Invalid ThicknessControl={thickness_ctrl!r} at layer {i}; expected one of {VALID_THICKNESS_CONTROLS}"
                )
        else:
            thickness_ctrl = (
                prof.rate_thickness_control if i in rate_layers else prof.oms_thickness_control
            )
        layer_fkt = (
            normalize_trigger_point_fkt(str(raw_fkts[i]), toms_strict=prof.toms_strict)
            if raw_fkts is not None
            else prof.trigger_point_fkt
        )

        pl_el = ET.SubElement(spreadsheet_el, "ProcessLayer")
        ET.SubElement(
            pl_el,
            "Design",
            {
                "number": str(i + 1),
                "material": disp.name,
                "physical_thickness": repr(d_nm),
                "optical_thickness": f"{ot_qwot:.3f}",
                "wavelength": f"{wl_mon:.2f}",
                "chip": str(chip),
            },
        )
        ET.SubElement(
            pl_el,
            "OMSParameter",
            {
                "EntranceSlit": _fmt_num(prof.entrance_slit_mm),
                "ExitSlit1": _fmt_num(prof.exit_slit1_mm),
                "ExitSlit2": _fmt_num(prof.exit_slit2_mm),
                "Rate": _fmt_num(rate_nm_s),
                "Rounds": str(rounds),
                "NoSmoothFKT": "True" if prof.no_smooth_fkt else "False",
                "TriggerPointFkt": layer_fkt,
                "ThicknessControl": thickness_ctrl,
                # Orthographe exacte du XSD Leybold (sans le 2e 'r') : ne pas corriger.
                "RateContol": str(int(prof.rate_control_index)),
                "RateControlEnable": "Yes" if prof.rate_control_enable else "No",
                "SettlingTime": _fmt_num(prof.settling_time_s),
                "GainAverage": str(int(prof.gain_average)),
                "CompensationShutterDelay": _fmt_num(prof.compensation_shutter_delay_s),
            },
        )
        ET.SubElement(pl_el, "RefractiveIndexModulation", {"Mean": "0", "Random": "0"})
        ET.SubElement(pl_el, "ShutterDelayModulation", {"Mean": "0", "Random": "0"})
        ET.SubElement(
            pl_el, "RateFluctuation", {"Mean": "0", "Random": "0", "CorrelationTime": "0"}
        )
        ET.SubElement(pl_el, "ExtinctionModulation", {"Mean": "0"})

    cal_start, cal_end = _compute_calibration_bounds(wavelengths, prof)
    mc_attrs: dict[str, str] = {
        "MeasurementConfig": prof.measurement_config,
        "TGW": prof.tgw,
        "CalibrationStartWavelength": str(cal_start),
        "CalibrationEndWavelength": str(cal_end),
        "CalibrationIncrement": str(int(prof.calibration_increment_nm)),
        "CalibrationMode": str(int(prof.calibration_mode)),
        "ChopperFreq": str(int(prof.chopper_freq_hz)),
        "MeasurementMode": str(int(prof.measurement_mode)),
        "SubstrateDriveSpeed": _fmt_num(prof.substrate_drive_speed_rpm),
    }
    if prof.linear_dispersion_nm_mm is not None:
        mc_attrs["LinearDispersion"] = _fmt_num(prof.linear_dispersion_nm_mm)
    if prof.number_of_points is not None:
        mc_attrs["NumberOfPoints"] = str(int(prof.number_of_points))
    if prof.slitwidth_mm is not None:
        mc_attrs["Slitwidth"] = _fmt_num(prof.slitwidth_mm)
    ET.SubElement(root, "MachineConstant", mc_attrs)

    gme_el = ET.SubElement(root, "GlobalMachineErrors")
    ET.SubElement(
        gme_el,
        "OMSNoise",
        {
            # Orthographe exacte du XSD Leybold ('Multply', 'ToBeDefine') : ne pas corriger.
            "Multply": _fmt_num(prof.oms_noise_multiply),
            "Additive": _fmt_num(prof.oms_noise_additive),
            "Function1": "ToBeDefine",
            "Function1Parameter1": "1",
            "Function1Parameter2": "1",
        },
    )
    ET.SubElement(gme_el, "Signaldrift", {"PercentPerHour": "0"})
    ET.SubElement(gme_el, "CalibrationError", {"Mean": "0", "Random": "0"})
    ET.SubElement(gme_el, "Linearity", {"Parameter1": "0", "Parameter2": "0", "Parameter3": "0"})
    ET.SubElement(gme_el, "Incidence", {"AOI": "0"})

    disp_data_el = ET.SubElement(root, "dispersionsdata")
    _append_dispersion_element(disp_data_el, substrate_dispersion)
    for layer_disp in used_layer_dispersions:
        _append_dispersion_element(disp_data_el, layer_disp)

    ET.indent(root, space="\t")
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def export_strategy_to_lpr(
    filepath: str | Path,
    thicknesses_nm: Sequence[float],
    strategy: dict[str, Any],
    params: dict[str, Any] | None = None,
    db_instance: Any = None,
    profile: LprMachineProfile | None = None,
) -> Path:
    """Export a STRAT strategy to a ``.LPR`` file atomically."""
    prof = profile or LprMachineProfile()
    prm = params or {}
    h_id = prm.get("nH_id", "H")
    l_id = prm.get("nL_id", "L")
    sub_id = prm.get("nSub_id", "SiO2")

    h_disp = extract_dispersion_table(
        h_id, "Layer", db_instance=db_instance, name_override=prof.h_material_name
    )
    l_disp = extract_dispersion_table(
        l_id, "Layer", db_instance=db_instance, name_override=prof.l_material_name
    )
    sub_disp = extract_dispersion_table(
        sub_id, "Substrate", db_instance=db_instance, name_override=prof.substrate_name
    )
    raw_materials = strategy.get("materials")
    extra_dispersions: dict[str, LprDispersionTable] | None = None
    if raw_materials:
        extra_dispersions = {}
        known = {str(h_id), str(l_id), h_disp.name, l_disp.name, "H", "L", "high", "low"}
        for mat_id in raw_materials:
            mat_str = str(mat_id)
            if mat_str not in known and mat_str not in extra_dispersions:
                extra_dispersions[mat_str] = extract_dispersion_table(
                    mat_str, "Layer", db_instance=db_instance
                )

    target = Path(filepath)
    xml_text = build_lpr_xml(
        process_name=target.name,
        thicknesses_nm=thicknesses_nm,
        strategy=strategy,
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        profile=prof,
        extra_dispersions=extra_dispersions,
    )
    with atomic_open(target, "w", encoding="utf-8") as handle:
        handle.write(xml_text)
    return target
