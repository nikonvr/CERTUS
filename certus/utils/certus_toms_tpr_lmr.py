"""Native support for ``.TPR`` process runsheets and ``.LMR`` monitoring reports.

Supports:
- ``.TPR`` XML runsheets: OMS5100 ``Monochromatic``, WBM-1000 ``Spectral`` /
  ``Merit``, ``Rate`` / ``Rounds`` / ``Crystal``, multi-site, multi-changer,
  ``PackingDensity``, and ``SimulationErrors``.
- ``.LMR`` XML monitoring reports: layer-by-layer comparison against nominal
  design thicknesses.
"""

from __future__ import annotations

import datetime as _dt
import math
import uuid as _uuid
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from certus.utils.certus_atomic_io import atomic_open
from certus.utils.certus_lpr_export import (
    LprDispersionTable,
    LprMachineProfile,
    expand_strategy_wavelengths,
)
from certus.utils.certus_lpr_import import (
    _parse_dispersion_element,
    evaluate_dispersion_k,
    evaluate_dispersion_n,
)
from certus.utils.certus_xml_safe import safe_parse_xml

VALID_TPR_CONTROLS: tuple[str, ...] = ("Monochromatic", "Spectral", "Merit", "Rate", "Rounds", "Crystal")
VALID_TPR_TRIGGER_ALGORITHMS: tuple[str, ...] = ("Forward", "Backward", "Offset", "Absolute")
VALID_TPR_UNITS: tuple[str, ...] = ("None", "OMS5100", "WBM1000_1", "WBM1000_2")
VALID_TPR_CALIBRATION_MODES: tuple[str, ...] = ("None", "Single", "Multi")

_FKT_TO_TPR_ALGO: dict[str, str] = {
    "BACKWARD": "Backward",
    "BACKWARD_2": "Backward",
    "FORWARD": "Forward",
    "FORWARD_2": "Forward",
    "OFFSET": "Offset",
    "SHIFT": "Offset",
    "ABSOLUTE": "Absolute",
}

_TPR_ALGO_TO_FKT: dict[str, str] = {
    "Backward": "BACKWARD_2",
    "Forward": "FORWARD_2",
    "Offset": "OFFSET",
    "Absolute": "ABSOLUTE",
}


def _fmt(value: float) -> str:
    return f"{float(value):.12g}"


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


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


# ---------------------------------------------------------------------------
# .TPR (TomsProcessRunsheet.xsd)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TprStepRecord:
    """Single ``<ProcessStep>`` parsed from a TOMS ``.TPR`` runsheet."""

    step_no: int
    step_type: str  # Deposition | Etching
    control: str  # Monochromatic | Spectral | Merit | Rate | Rounds | Crystal
    unit1: str
    unit2: str | None
    with_unit2: bool
    substrate_drive_rpm: float
    shutter_delay_s: float
    material: str
    physical_thickness_nm: float
    rate_nm_s: float
    wavelength_nm: float
    testslide_id: int
    measuring_site: int
    slit_width_mm: float
    trigger_algorithm: str
    rate_control_layers: int
    rounds: int
    reverse_fit: bool = True
    rate_calculation: bool = False
    spectral_min_nm: float | None = None
    spectral_max_nm: float | None = None
    simulation_errors: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class TprImportData:
    """Structured result of parsing a TOMS ``.TPR`` XML file."""

    name: str
    uuid: str
    tpr_version: str
    program: str
    creation_date: str
    substrate_material: str
    substrate_thickness_mm: float
    testslide_material: str
    testslide_thickness_mm: float
    oms_calibration_mode: str
    rate_control_by: str
    wavelength_min_nm: float
    wavelength_max_nm: float
    wavelength_increment_nm: float
    steps: tuple[TprStepRecord, ...]
    dispersions: dict[str, LprDispersionTable]

    @property
    def deposition_steps(self) -> list[TprStepRecord]:
        return [s for s in self.steps if s.step_type == "Deposition"]

    @property
    def thicknesses_nm(self) -> list[float]:
        return [s.physical_thickness_nm for s in self.deposition_steps]

    @property
    def materials(self) -> list[str]:
        return [s.material for s in self.deposition_steps]

    @property
    def wavelengths_nm(self) -> list[float]:
        return [s.wavelength_nm for s in self.deposition_steps]

    @property
    def rate_layers(self) -> list[int]:
        return [
            idx
            for idx, s in enumerate(self.deposition_steps)
            if s.control in ("Rate", "Rounds", "Crystal")
        ]

    @property
    def witness_reset_layers(self) -> list[int]:
        resets: list[int] = []
        prev_tid: int | None = None
        for idx, s in enumerate(self.deposition_steps):
            if prev_tid is not None and s.testslide_id != prev_tid:
                resets.append(idx)
            prev_tid = s.testslide_id
        return resets

    def to_strategy_dict(self, strategy_id: str = "tpr_input") -> dict[str, Any]:
        deps = self.deposition_steps
        blocks: list[dict[str, Any]] = []
        if deps:
            start = 0
            cur_wl = deps[0].wavelength_nm
            for idx in range(1, len(deps)):
                if not math.isclose(deps[idx].wavelength_nm, cur_wl, abs_tol=1e-6):
                    blocks.append({"start": start, "end": idx, "wavelength": cur_wl, "num_layers": idx - start})
                    start = idx
                    cur_wl = deps[idx].wavelength_nm
            blocks.append({"start": start, "end": len(deps), "wavelength": cur_wl, "num_layers": len(deps) - start})
        fkts = [_TPR_ALGO_TO_FKT.get(s.trigger_algorithm, "BACKWARD_2") for s in deps]
        return {
            "strategy_id": strategy_id,
            "origin": "TPR_IMPORT",
            "blocks": blocks,
            "n_blocks": len(blocks),
            "wl": self.wavelengths_nm,
            "materials": self.materials,
            "rate_layers": self.rate_layers,
            "witness_reset_layers": self.witness_reset_layers,
            "trigger_point_fkt": fkts[0] if fkts else "BACKWARD_2",
            "trigger_point_fkts": fkts,
            "controls": [s.control for s in deps],
            "units": [s.unit1 for s in deps],
        }


def _parse_tpr_dispersion(disp_el: ET.Element) -> LprDispersionTable:
    name = disp_el.attrib.get("Name", "")
    role = disp_el.attrib.get("Type", "Layer")
    tbl_el = disp_el.find("DispersionTable")
    ref_el = disp_el.find("RefractionFormula")
    ext_el = disp_el.find("ExtinctionFormula")

    if tbl_el is not None:
        rows = sorted(
            (
                (
                    _parse_float(r.attrib.get("Wavelength")),
                    _parse_float(r.attrib.get("n"), 1.0),
                    abs(_parse_float(r.attrib.get("k"), 0.0)),
                )
                for r in tbl_el.findall("Row")
            ),
            key=lambda item: item[0],
        )
        grid = np.array([r[0] for r in rows], dtype=np.float64)
        n_vals = np.array([r[1] for r in rows], dtype=np.float64)
        k_vals = np.array([r[2] for r in rows], dtype=np.float64)
    elif ref_el is not None:
        w_min = _parse_float(ref_el.attrib.get("WavelengthMin"), 350.0)
        w_max = _parse_float(ref_el.attrib.get("WavelengthMax"), 1100.0)
        grid = np.arange(w_min, w_max + 0.5, 2.0, dtype=np.float64)
        if grid[-1] > w_max + 1e-9:
            grid[-1] = w_max
        c_el = ref_el.find("Coefficients")
        coeffs = {k.lower(): float(v) for k, v in (c_el.attrib.items() if c_el is not None else [])}
        n_vals = evaluate_dispersion_n(ref_el.attrib.get("Type", "Cauchy"), coeffs, grid)
        k_vals = np.zeros_like(grid, dtype=np.float64)
    else:
        raise ValueError(f"TPR Dispersion {name!r} has neither <DispersionTable> nor <RefractionFormula>")

    if ext_el is not None and disp_el.attrib.get("ExtinctionDefinition", "Zero") == "Formula":
        ext_type = ext_el.attrib.get("Type", "Zero")
        if ext_type.lower() not in ("zero", ""):
            kc_el = ext_el.find("Coefficients")
            k_coeffs = {k.lower(): float(v) for k, v in (kc_el.attrib.items() if kc_el is not None else [])}
            k_vals = evaluate_dispersion_k(ext_type, k_coeffs, grid, n_values=n_vals)

    return LprDispersionTable(
        name=name,
        role=role,
        wavelengths_nm=tuple(float(x) for x in grid),
        n_values=tuple(float(x) for x in n_vals),
        k_values=tuple(float(x) for x in k_vals),
    )


def parse_tpr_xml(xml_text: str) -> TprImportData:
    """Parse a ``.TPR`` XML process runsheet."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "Process":
        raise ValueError(f"Expected <Process> root element, got <{root.tag}>")

    wr_el = root.find("WavelengthRange")
    w_min = _parse_float(wr_el.attrib.get("WavelengthMin") if wr_el is not None else None, 350.0)
    w_max = _parse_float(wr_el.attrib.get("WavelengthMax") if wr_el is not None else None, 1100.0)
    w_inc = _parse_float(wr_el.attrib.get("WavelengthIncrement") if wr_el is not None else None, 1.0)

    sub_el = root.find("Substrate")
    sub_mat = sub_el.attrib.get("Material", "") if sub_el is not None else ""
    sub_th = _parse_float(sub_el.attrib.get("Thickness") if sub_el is not None else None, 1.0)

    ts_group = root.find("./Testslides/TestslideGroup")
    ts_mat = ts_group.attrib.get("Material", sub_mat) if ts_group is not None else sub_mat
    ts_th = _parse_float(ts_group.attrib.get("Thickness") if ts_group is not None else None, 1.0)

    pd_el = root.find("ProcessDesign")
    oms_cal_mode = pd_el.attrib.get("OMSCalibrationMode", "Single") if pd_el is not None else "Single"
    rate_ctrl_by = pd_el.attrib.get("RateControlBy", "PLC") if pd_el is not None else "PLC"

    steps: list[TprStepRecord] = []
    last_testslide_id = 1
    if pd_el is not None:
        for idx, ps in enumerate(pd_el.findall("ProcessStep"), start=1):
            dep = ps.find("DepositionStep")
            etch = ps.find("EtchingStep")
            oms = ps.find("OMSParameters")
            wbm = ps.find("WBMParameters")
            mono = ps.find("MonochromaticControlParameters")
            rcp = ps.find("RateControlParameters")
            rnd = ps.find("RoundsControlParameters")
            scp = ps.find("SpectralControlParameters")
            mcp = ps.find("MeritControlParameters")

            sim_errs: dict[str, tuple[float, float]] = {}
            for se in ps.findall("./SimulationErrors/SimulationError"):
                p_name = se.attrib.get("SimulationParameter", "")
                if p_name:
                    sim_errs[p_name] = (
                        _parse_float(se.attrib.get("Mean")),
                        _parse_float(se.attrib.get("StandardDeviation")),
                    )

            dev_el = oms if oms is not None else wbm
            if dev_el is not None and "TestslideID" in dev_el.attrib:
                step_testslide_id = _parse_int(dev_el.attrib.get("TestslideID"), last_testslide_id)
                last_testslide_id = step_testslide_id
            else:
                step_testslide_id = last_testslide_id
            wl = (
                _parse_float(dep.attrib.get("Wavelength"))
                if dep is not None
                else _parse_float(etch.attrib.get("Wavelength") if etch is not None else None, 550.0)
            )
            steps.append(
                TprStepRecord(
                    step_no=_parse_int(ps.attrib.get("StepNo"), idx),
                    step_type=ps.attrib.get("Type", "Deposition"),
                    control=ps.attrib.get("Control", "Monochromatic"),
                    unit1=ps.attrib.get("Unit1", "OMS5100"),
                    unit2=ps.attrib.get("Unit2"),
                    with_unit2=_parse_bool(ps.attrib.get("WithUnit2"), False),
                    substrate_drive_rpm=_parse_float(ps.attrib.get("SubstrateDriveRpm"), 180.0),
                    shutter_delay_s=_parse_float(ps.attrib.get("ShutterDelay"), 0.02),
                    material=dep.attrib.get("Material", "") if dep is not None else "",
                    physical_thickness_nm=_parse_float(dep.attrib.get("PhysicalThickness") if dep is not None else None, 0.0),
                    rate_nm_s=_parse_float(dep.attrib.get("Rate") if dep is not None else None, 0.5),
                    wavelength_nm=wl,
                    testslide_id=step_testslide_id,
                    measuring_site=_parse_int(dev_el.attrib.get("MeasuringSite") if dev_el is not None else None, 1),
                    slit_width_mm=_parse_float(oms.attrib.get("SlitWidth") if oms is not None else None, 0.5),
                    trigger_algorithm=(
                        mono.attrib.get("TriggerPointAlgorithm", "Backward") if mono is not None else "Backward"
                    ),
                    rate_control_layers=_parse_int(rcp.attrib.get("NumberOfLayers") if rcp is not None else None, 1),
                    rounds=_parse_int(rnd.attrib.get("NumberOfRounds") if rnd is not None else None, 0),
                    reverse_fit=_parse_bool(dep.attrib.get("ReverseFit") if dep is not None else None, True),
                    rate_calculation=_parse_bool(dep.attrib.get("RateCalculation") if dep is not None else None, False),
                    spectral_min_nm=(
                        _parse_float(scp.attrib.get("WavelengthMin"))
                        if scp is not None and "WavelengthMin" in scp.attrib
                        else (_parse_float(mcp.attrib.get("WavelengthMin")) if mcp is not None and "WavelengthMin" in mcp.attrib else None)
                    ),
                    spectral_max_nm=(
                        _parse_float(scp.attrib.get("WavelengthMax"))
                        if scp is not None and "WavelengthMax" in scp.attrib
                        else (_parse_float(mcp.attrib.get("WavelengthMax")) if mcp is not None and "WavelengthMax" in mcp.attrib else None)
                    ),
                    simulation_errors=sim_errs,
                )
            )
    steps.sort(key=lambda s: s.step_no)

    dispersions: dict[str, LprDispersionTable] = {}
    for disp_el in root.findall("./DispersionData/Dispersion"):
        tbl = _parse_tpr_dispersion(disp_el)
        dispersions[tbl.name] = tbl

    return TprImportData(
        name=root.attrib.get("Name", ""),
        uuid=root.attrib.get("UUID", ""),
        tpr_version=root.attrib.get("TprVersion", "1.0"),
        program=root.attrib.get("Program", "CERTUS"),
        creation_date=root.attrib.get("CreationDate", ""),
        substrate_material=sub_mat,
        substrate_thickness_mm=sub_th,
        testslide_material=ts_mat,
        testslide_thickness_mm=ts_th,
        oms_calibration_mode=oms_cal_mode,
        rate_control_by=rate_ctrl_by,
        wavelength_min_nm=w_min,
        wavelength_max_nm=w_max,
        wavelength_increment_nm=w_inc,
        steps=tuple(steps),
        dispersions=dispersions,
    )


def import_tpr_file(path: str | Path) -> TprImportData:
    """Read and parse a TOMS ``.TPR`` file from disk."""
    return parse_tpr_xml(Path(path).read_text(encoding="utf-8"))


def build_tpr_xml(
    process_name: str,
    thicknesses_nm: Sequence[float],
    strategy: dict[str, Any],
    h_dispersion: LprDispersionTable,
    l_dispersion: LprDispersionTable,
    substrate_dispersion: LprDispersionTable,
    *,
    profile: LprMachineProfile | None = None,
    layer_materials: Sequence[str] | None = None,
    extra_dispersions: dict[str, LprDispersionTable] | None = None,
    control_mode: str = "Monochromatic",
    unit1: str = "OMS5100",
    oms_calibration_mode: str = "Multi",
    rate_control_by: str = "PLC",
    spectral_range_nm: tuple[float, float] = (380.0, 1000.0),
    simulation_errors: dict[str, tuple[float, float]] | None = None,
    process_uuid: str | None = None,
) -> str:
    """Build a schema-valid TOMS ``.TPR`` XML document (``TomsProcessRunsheet.xsd``)."""
    if control_mode not in VALID_TPR_CONTROLS:
        raise ValueError(f"Invalid control_mode={control_mode!r}; expected one of {VALID_TPR_CONTROLS}")
    if unit1 not in VALID_TPR_UNITS:
        raise ValueError(f"Invalid unit1={unit1!r}; expected one of {VALID_TPR_UNITS}")
    if oms_calibration_mode not in VALID_TPR_CALIBRATION_MODES:
        raise ValueError(f"Invalid oms_calibration_mode={oms_calibration_mode!r}")

    prof = profile or LprMachineProfile()
    n_layers = len(thicknesses_nm)
    wavelengths = expand_strategy_wavelengths(strategy, n_layers)
    rate_layers = {int(i) for i in (strategy.get("rate_layers") or ())}
    reset_layers = {int(i) for i in (strategy.get("witness_reset_layers") or ()) if int(i) > 0}
    raw_materials = layer_materials if layer_materials is not None else strategy.get("materials")
    raw_fkts = strategy.get("trigger_point_fkts")
    raw_ctrls = strategy.get("controls")

    disp_map: dict[str, LprDispersionTable] = {
        h_dispersion.name: h_dispersion,
        l_dispersion.name: l_dispersion,
    }
    if extra_dispersions:
        for k, v in extra_dispersions.items():
            disp_map[k] = v
            disp_map[v.name] = v

    root = ET.Element(
        "Process",
        {
            "Name": process_name,
            "UUID": process_uuid or str(_uuid.uuid4()),
            "TprVersion": "1.0",
            "Program": "CERTUS",
            "CreationDate": _dt.date.today().strftime("%Y-%m-%d"),
        },
    )
    ET.SubElement(
        root,
        "WavelengthRange",
        {
            "WavelengthMax": _fmt(prof.spectrum_max_nm),
            "WavelengthMin": _fmt(prof.spectrum_min_nm),
            "WavelengthIncrement": _fmt(prof.spectrum_increment_nm),
        },
    )
    sub_thick = prof.substrate_thickness_mm if (prof.substrate_thickness_mm and prof.substrate_thickness_mm > 0.0) else 1.0
    ET.SubElement(
        root,
        "Substrate",
        {"Material": substrate_dispersion.name, "Thickness": _fmt(sub_thick), "AntireflectiveBackside": "False"},
    )

    total_chips = 1 + len([idx for idx in reset_layers if 0 < idx < n_layers])
    ts_el = ET.SubElement(root, "Testslides")
    ET.SubElement(
        ts_el,
        "TestslideGroup",
        {
            "MeasuringSite": "1",
            "FirstID": "1",
            "LastID": str(max(1, total_chips)),
            "Material": substrate_dispersion.name,
            "Thickness": _fmt(sub_thick),
            "AntireflectiveBackside": "False",
        },
    )

    pd_el = ET.SubElement(
        root,
        "ProcessDesign",
        {
            "OMSCalibrationMode": oms_calibration_mode,
            "RateControlBy": rate_control_by,
            "UseRateFromPreviousProcess": "False",
        },
    )

    chip = 1
    used_disps: list[LprDispersionTable] = [h_dispersion, l_dispersion]
    seen_names = {h_dispersion.name, l_dispersion.name}

    for i, d_val in enumerate(thicknesses_nm):
        if i in reset_layers:
            chip += 1
        d_nm = float(d_val)
        wl_mon = float(wavelengths[i])
        is_h = (i % 2) == 0
        if raw_materials is not None:
            mat_key = str(raw_materials[i])
            disp = disp_map[mat_key]
        else:
            disp = h_dispersion if is_h else l_dispersion
        if disp.name not in seen_names:
            seen_names.add(disp.name)
            used_disps.append(disp)

        if prof.material_rates_nm_s and disp.name in prof.material_rates_nm_s:
            rate_nm_s = float(prof.material_rates_nm_s[disp.name])
        else:
            rate_nm_s = prof.rate_h_nm_s if (disp is h_dispersion or (raw_materials is None and is_h)) else prof.rate_l_nm_s

        step_ctrl = (
            str(raw_ctrls[i])
            if raw_ctrls is not None and i < len(raw_ctrls)
            else ("Rate" if i in rate_layers else control_mode)
        )
        if step_ctrl not in VALID_TPR_CONTROLS:
            raise ValueError(f"Invalid step Control={step_ctrl!r} at layer {i}")

        ps_el = ET.SubElement(
            pd_el,
            "ProcessStep",
            {
                "StepNo": str(i + 1),
                "Type": "Deposition",
                "Control": step_ctrl,
                "Unit1": unit1,
                "WithUnit2": "False",
                "SubstrateDriveRpm": _fmt(prof.substrate_drive_speed_rpm),
                "ShutterDelay": _fmt(prof.compensation_shutter_delay_s),
            },
        )
        ET.SubElement(
            ps_el,
            "DepositionStep",
            {
                "Material": disp.name,
                "PhysicalThickness": _fmt(d_nm),
                "Rate": _fmt(rate_nm_s),
                "RateCalculation": "False" if step_ctrl == "Rate" else "True",
                "ReverseFit": "True",
                "Wavelength": _fmt(wl_mon),
            },
        )
        fkt_str = str(raw_fkts[i]) if (raw_fkts is not None and i < len(raw_fkts)) else prof.trigger_point_fkt
        tpr_algo = _FKT_TO_TPR_ALGO.get(fkt_str.upper(), "Backward")
        if step_ctrl == "Monochromatic":
            ET.SubElement(
                ps_el,
                "MonochromaticControlParameters",
                {"SettlingTimeFactor": _fmt(prof.settling_time_s), "TriggerPointAlgorithm": tpr_algo},
            )
            ET.SubElement(
                ps_el,
                "OMSParameters",
                {
                    "MeasuringSite": "1",
                    "TestslideID": str(chip),
                    "EncoderDataset": "0",
                    "SlitWidth": _fmt(prof.entrance_slit_mm),
                    "ChopperFrequency": _fmt(prof.chopper_freq_hz),
                },
            )
        elif step_ctrl in ("Spectral", "Merit"):
            ET.SubElement(
                ps_el,
                "WBMParameters",
                {"MeasuringSite": "1", "TestslideID": str(chip), "EncoderDataset": "0"},
            )
            if step_ctrl == "Spectral":
                ET.SubElement(
                    ps_el,
                    "SpectralControlParameters",
                    {"WavelengthMin": _fmt(spectral_range_nm[0]), "WavelengthMax": _fmt(spectral_range_nm[1])},
                )
            else:
                ET.SubElement(
                    ps_el,
                    "MeritControlParameters",
                    {
                        "ReleaseLevel": "0.01",
                        "SettlingTime": _fmt(prof.settling_time_s),
                        "WavelengthMin": _fmt(spectral_range_nm[0]),
                        "WavelengthMax": _fmt(spectral_range_nm[1]),
                    },
                )
        elif step_ctrl == "Rate":
            ET.SubElement(ps_el, "RateControlParameters", {"NumberOfLayers": str(int(prof.rate_control_index))})
        elif step_ctrl == "Rounds":
            rounds = max(1, round((d_nm / rate_nm_s) * (prof.substrate_drive_speed_rpm / 60.0)))
            ET.SubElement(ps_el, "RoundsControlParameters", {"NumberOfRounds": str(rounds)})

        if simulation_errors:
            se_root = ET.SubElement(ps_el, "SimulationErrors")
            for param_name, (mean_val, sd_val) in simulation_errors.items():
                ET.SubElement(
                    se_root,
                    "SimulationError",
                    {
                        "SimulationParameter": param_name,
                        "Mean": _fmt(mean_val),
                        "StandardDeviation": _fmt(sd_val),
                    },
                )

    dd_el = ET.SubElement(root, "DispersionData")
    for tbl in (substrate_dispersion, *used_disps):
        d_el = ET.SubElement(
            dd_el,
            "Dispersion",
            {
                "Name": tbl.name,
                "Type": tbl.role,
                "RefractionDefinition": "Table",
                "ExtinctionDefinition": "Table" if any(k > 0.0 for k in tbl.k_values) else "Zero",
            },
        )
        t_el = ET.SubElement(d_el, "DispersionTable", {"Type": "n_k"})
        for wl_val, n_val, k_val in zip(tbl.wavelengths_nm, tbl.n_values, tbl.k_values, strict=True):
            ET.SubElement(t_el, "Row", {"Wavelength": _fmt(wl_val), "n": _fmt(n_val), "k": _fmt(k_val)})

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def export_strategy_to_tpr(
    filepath: str | Path,
    thicknesses_nm: Sequence[float],
    strategy: dict[str, Any],
    h_dispersion: LprDispersionTable,
    l_dispersion: LprDispersionTable,
    substrate_dispersion: LprDispersionTable,
    **kwargs: Any,
) -> Path:
    """Write a schema-valid TOMS ``.TPR`` file atomically."""
    target = Path(filepath)
    xml_text = build_tpr_xml(
        target.name,
        thicknesses_nm,
        strategy,
        h_dispersion,
        l_dispersion,
        substrate_dispersion,
        **kwargs,
    )
    with atomic_open(target, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(xml_text)
    return target


# ---------------------------------------------------------------------------
# .LMR (LeyboldMonitoringReport.xsd)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LmrLayerRecord:
    """Single ``<layer>`` entry from a ``.LMR`` monitoring report."""

    number: int
    material: str
    wavelength_nm: float
    physical_thickness_nm: float
    optical_thickness_qwot: float
    refractive_index: float
    chip: int


@dataclass(frozen=True)
class LmrImportData:
    """Structured result of parsing a Leybold ``.LMR`` monitoring report."""

    name: str
    program: str
    version: str
    date: str
    uuid: str
    match_angle_deg: float
    layers: tuple[LmrLayerRecord, ...]
    dispersions: dict[str, LprDispersionTable]

    @property
    def physical_thicknesses_nm(self) -> list[float]:
        return [layer.physical_thickness_nm for layer in self.layers]


def parse_lmr_xml(xml_text: str) -> LmrImportData:
    """Parse a Leybold ``.LMR`` monitoring report."""
    root = safe_parse_xml(xml_text)
    if _strip_ns(root.tag) != "monitoringreport":
        raise ValueError(f"Expected <monitoringreport> root element, got <{root.tag}>")

    dispersions: dict[str, LprDispersionTable] = {}
    disp_root = root.find("dispersionsdata")
    if disp_root is not None:
        for disp_el in disp_root.findall("dispersion"):
            tbl = _parse_dispersion_element(disp_el)
            dispersions[tbl.name] = tbl

    match_el = root.find("./design/match_angle")
    match_angle = _parse_float(match_el.text if match_el is not None else None, 0.0)

    layers: list[LmrLayerRecord] = []
    sheet = root.find("monitoringspreadsheet")
    if sheet is not None:
        for idx, el in enumerate(sheet.findall("layer"), start=1):
            a = el.attrib
            layers.append(
                LmrLayerRecord(
                    number=_parse_int(a.get("number"), idx),
                    material=a.get("material", ""),
                    wavelength_nm=_parse_float(a.get("wavelength"), 550.0),
                    physical_thickness_nm=_parse_float(a.get("physical_thickness"), 0.0),
                    optical_thickness_qwot=_parse_float(a.get("optical_thickness"), 0.0),
                    refractive_index=_parse_float(a.get("refractive_index", a.get("refactive_index")), 1.5),
                    chip=_parse_int(a.get("chip"), 1),
                )
            )
    layers.sort(key=lambda item: item.number)

    return LmrImportData(
        name=root.attrib.get("name", ""),
        program=root.attrib.get("program", "TOMS"),
        version=root.attrib.get("version", "1.9.10"),
        date=root.attrib.get("date", ""),
        uuid=root.attrib.get("uuid", ""),
        match_angle_deg=match_angle,
        layers=tuple(layers),
        dispersions=dispersions,
    )


def import_lmr_file(path: str | Path) -> LmrImportData:
    """Read and parse a Leybold ``.LMR`` monitoring report from disk."""
    return parse_lmr_xml(Path(path).read_text(encoding="utf-8"))


def build_lmr_xml(
    report_name: str,
    thicknesses_nm: Sequence[float],
    strategy: dict[str, Any],
    h_dispersion: LprDispersionTable,
    l_dispersion: LprDispersionTable,
    substrate_dispersion: LprDispersionTable,
    *,
    layer_materials: Sequence[str] | None = None,
    extra_dispersions: dict[str, LprDispersionTable] | None = None,
    match_angle_deg: float = 0.0,
    report_date: str | None = None,
    report_uuid: str | None = None,
) -> str:
    """Build a schema-valid ``.LMR`` monitoring report (``LeyboldMonitoringReport.xsd``)."""
    n_layers = len(thicknesses_nm)
    wavelengths = expand_strategy_wavelengths(strategy, n_layers)
    reset_layers = {int(i) for i in (strategy.get("witness_reset_layers") or ()) if int(i) > 0}
    raw_materials = layer_materials if layer_materials is not None else strategy.get("materials")
    disp_map = {h_dispersion.name: h_dispersion, l_dispersion.name: l_dispersion}
    if extra_dispersions:
        for k, v in extra_dispersions.items():
            disp_map[k] = v
            disp_map[v.name] = v

    root = ET.Element(
        "monitoringreport",
        {
            "name": report_name,
            "program": "CERTUS",
            "version": "1.0",
            "date": report_date or _dt.date.today().strftime("%Y-%m-%d"),
            "uuid": report_uuid or str(_uuid.uuid4()),
        },
    )

    disp_root = ET.SubElement(root, "dispersionsdata")
    used_disps: list[LprDispersionTable] = [substrate_dispersion, h_dispersion, l_dispersion]
    seen_names = {substrate_dispersion.name, h_dispersion.name, l_dispersion.name}

    design_el = ET.SubElement(root, "design")
    ma_el = ET.SubElement(design_el, "match_angle", {"unit": "deg"})
    ma_el.text = _fmt(match_angle_deg)

    sheet_el = ET.SubElement(root, "monitoringspreadsheet")
    chip = 1
    for i, d_val in enumerate(thicknesses_nm):
        if i in reset_layers:
            chip += 1
        d_nm = float(d_val)
        wl_mon = float(wavelengths[i])
        disp = disp_map[str(raw_materials[i])] if raw_materials is not None else (h_dispersion if (i % 2) == 0 else l_dispersion)
        if disp.name not in seen_names:
            seen_names.add(disp.name)
            used_disps.append(disp)
        n_val = disp.n_at(wl_mon)
        ot_qwot = (4.0 * n_val * d_nm / wl_mon) if wl_mon > 0.0 else 0.0
        ET.SubElement(
            sheet_el,
            "layer",
            {
                "number": str(i + 1),
                "material": disp.name,
                "wavelength": f"{wl_mon:.2f}",
                "physical_thickness": _fmt(d_nm),
                "optical_thickness": f"{ot_qwot:.3f}",
                "refractive_index": f"{n_val:.6f}",
                "chip": str(chip),
            },
        )

    for tbl in used_disps:
        d_el = ET.SubElement(
            disp_root,
            "dispersion",
            {"name": tbl.name, "material": tbl.name, "type": tbl.role},
        )
        ET.SubElement(d_el, "range", {"min": _fmt(tbl.wavelengths_nm[0]), "max": _fmt(tbl.wavelengths_nm[-1])})
        t_el = ET.SubElement(d_el, "complex_refractive_index_table")
        for wl_val, n_val, k_val in zip(tbl.wavelengths_nm, tbl.n_values, tbl.k_values, strict=True):
            ET.SubElement(t_el, "row", {"wavelength": _fmt(wl_val), "n": _fmt(n_val), "k": _fmt(k_val)})

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def compare_lmr_to_nominal(
    lmr_data: LmrImportData,
    nominal_thicknesses_nm: Sequence[float],
) -> dict[str, Any]:
    """Compare measured ``.LMR`` layer thicknesses against nominal CERTUS design values."""
    if len(lmr_data.layers) != len(nominal_thicknesses_nm):
        raise ValueError(
            f"Layer count mismatch: LMR has {len(lmr_data.layers)}, nominal has {len(nominal_thicknesses_nm)}"
        )
    per_layer: list[dict[str, Any]] = []
    errors_nm: list[float] = []
    for layer, d_nom in zip(lmr_data.layers, nominal_thicknesses_nm, strict=True):
        d_nom_f = float(d_nom)
        err_nm = layer.physical_thickness_nm - d_nom_f
        err_pct = (100.0 * err_nm / d_nom_f) if d_nom_f > 0.0 else 0.0
        errors_nm.append(err_nm)
        per_layer.append(
            {
                "layer": layer.number,
                "material": layer.material,
                "d_nom_nm": d_nom_f,
                "d_meas_nm": layer.physical_thickness_nm,
                "error_nm": err_nm,
                "error_pct": err_pct,
                "chip": layer.chip,
            }
        )
    arr = np.asarray(errors_nm, dtype=np.float64)
    return {
        "rmse_thickness_nm": float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0,
        "max_abs_error_nm": float(np.max(np.abs(arr))) if arr.size else 0.0,
        "per_layer": per_layer,
    }
