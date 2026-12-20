"""Round-trip workflow ``Input .LPR -> CERTUS STRAT -> Optimized output .LPR``.

Guarantees:
- Explicit dispersion mode selection (``"lpr"`` vs ``"certus"``) with optional
  material name prefixing (for example ``"H800-"``) to avoid colliding with
  existing material files in external software libraries.
- Automatic extraction of machine constraints from the input ``.LPR``: test
  glass wheel capacity (``TGW``), OMS calibration bounds, and
  ``rate_require_preceding_optical=True``.
- Structured Before/After comparison (crash rate, P95 RMSE, ``pre_tp`` warnings,
  ``toms_strategy_ok`` compliance, unique wavelengths, witnesses, and hardware
  switches).
- Atomic export of the optimized ``.LPR`` preserving the input machine profile.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from certus.core.certus_strat_robustness_slit import oms5100_band_switch_info
from certus.utils.certus_atomic_io import atomic_open
from certus.utils.certus_lpr_export import (
    LprDispersionTable,
    LprMachineProfile,
    build_lpr_xml,
    expand_strategy_wavelengths,
)
from certus.utils.certus_lpr_import import LprImportData, import_lpr_file, tgw_capacity


def _resolve_prefixed_name(name: str, prefix: str | None) -> str:
    if not prefix:
        return name
    if name.startswith(prefix):
        return name
    return f"{prefix}{name}"


def _count_hardware_switches(wavelengths_nm: list[float]) -> dict[str, int]:
    counts = {"filter_switches": 0, "grating_switches": 0, "detector_switches": 0, "total_switches": 0}
    for i in range(1, len(wavelengths_nm)):
        info = oms5100_band_switch_info(wavelengths_nm[i - 1], wavelengths_nm[i])
        if info["filter_switch"]:
            counts["filter_switches"] += 1
        if info["grating_switch"]:
            counts["grating_switches"] += 1
        if info["detector_switch"]:
            counts["detector_switches"] += 1
        if info["any_switch"]:
            counts["total_switches"] += 1
    return counts


@dataclass(frozen=True)
class LprRoundtripConfig:
    """STRAT-ready configuration derived from an input ``.LPR`` file."""

    lpr_data: LprImportData
    dispersion_mode: str
    thicknesses_nm: list[float]
    input_strategy: dict[str, Any]
    machine_profile: LprMachineProfile
    strat_params_overrides: dict[str, Any]
    h_dispersion: LprDispersionTable | None
    l_dispersion: LprDispersionTable | None
    substrate_dispersion: LprDispersionTable | None
    max_witnesses: int | None
    calibration_min_nm: float
    calibration_max_nm: float
    layer_materials: tuple[str, ...] = ()
    extra_dispersions: dict[str, LprDispersionTable] = None  # type: ignore[assignment]
    layer_rates_nm_s: tuple[float, ...] = ()


def build_roundtrip_config(
    source: LprImportData | str | Path,
    *,
    dispersion_mode: str = "lpr",
    certus_material_prefix: str = "H800-",
    certus_h_dispersion: LprDispersionTable | None = None,
    certus_l_dispersion: LprDispersionTable | None = None,
    certus_substrate_dispersion: LprDispersionTable | None = None,
) -> LprRoundtripConfig:
    """Build a STRAT round-trip configuration from an imported ``.LPR``."""
    mode = str(dispersion_mode or "lpr").strip().lower()
    if mode not in ("lpr", "certus"):
        raise ValueError(f"dispersion_mode must be 'lpr' or 'certus', got {dispersion_mode!r}")

    data = source if isinstance(source, LprImportData) else import_lpr_file(source)
    prof = data.machine_profile
    cap = tgw_capacity(prof.tgw)

    if mode == "lpr":
        h_name = prof.h_material_name or ""
        l_name = prof.l_material_name or ""
        sub_name = data.substrate_name
        h_disp = data.dispersions.get(h_name)
        l_disp = data.dispersions.get(l_name)
        sub_disp = data.dispersions.get(sub_name)
        layer_mats = tuple(data.materials)
        extra_disps = {
            k: v for k, v in data.dispersions.items() if v.role == "Layer"
        }
        out_prof = prof
    else:
        h_disp = certus_h_dispersion
        l_disp = certus_l_dispersion
        sub_disp = certus_substrate_dispersion
        h_name = _resolve_prefixed_name(
            h_disp.name if h_disp is not None else (prof.h_material_name or "Nb2O5"),
            certus_material_prefix,
        )
        l_name = _resolve_prefixed_name(
            l_disp.name if l_disp is not None else (prof.l_material_name or "SiO2"),
            certus_material_prefix,
        )
        sub_name = sub_disp.name if sub_disp is not None else (data.substrate_name or "B270")
        if h_disp is not None and h_disp.name != h_name:
            h_disp = replace(h_disp, name=h_name)
        if l_disp is not None and l_disp.name != l_name:
            l_disp = replace(l_disp, name=l_name)
        orig_h = prof.h_material_name or ""
        orig_l = prof.l_material_name or ""
        mapped_mats: list[str] = []
        extra_disps = {}
        for m in data.materials:
            if m == orig_h:
                mapped_mats.append(h_name)
            elif m == orig_l:
                mapped_mats.append(l_name)
            else:
                mapped_mats.append(m)
                if m in data.dispersions:
                    extra_disps[m] = data.dispersions[m]
        layer_mats = tuple(mapped_mats)
        out_prof = replace(
            prof,
            h_material_name=h_name,
            l_material_name=l_name,
            substrate_name=sub_name,
        )

    strat_overrides: dict[str, Any] = {
        "scan_min_nm": float(prof.calibration_start_nm),
        "scan_max_nm": float(prof.calibration_end_nm),
        "max_witnesses": cap,
        "rate_require_preceding_optical": True,
        "toms_machine_profile": "lpr_mcalc",
        "slit_width_mm": float(prof.entrance_slit_mm),
        "slit_shape": "triangular",
    }

    return LprRoundtripConfig(
        lpr_data=data,
        dispersion_mode=mode,
        thicknesses_nm=data.thicknesses_nm,
        input_strategy=data.to_strategy_dict(),
        machine_profile=out_prof,
        strat_params_overrides=strat_overrides,
        h_dispersion=h_disp,
        l_dispersion=l_disp,
        substrate_dispersion=sub_disp,
        max_witnesses=cap,
        calibration_min_nm=float(prof.calibration_start_nm),
        calibration_max_nm=float(prof.calibration_end_nm),
        layer_materials=layer_mats,
        extra_dispersions=extra_disps,
        layer_rates_nm_s=tuple(layer.rate_nm_s for layer in data.layers),
    )


def _extract_result_metrics(result: dict[str, Any], n_layers: int) -> dict[str, Any]:
    strat = result.get("strategy", result)
    profile = strat.get("theoretical_layer_profile") or []
    pre_tp_warnings = sum(1 for row in profile if row.get("pre_tp_warning"))
    toms_bad = sum(1 for row in profile if row.get("toms_strategy_ok") is False)
    wls: list[float] = []
    if n_layers > 0:
        try:
            wls = expand_strategy_wavelengths(strat, n_layers)
        except ValueError:
            wls = [float(x) for x in (strat.get("wl") or [])]
    switches = _count_hardware_switches(wls)
    resets = strat.get("witness_reset_layers") or []
    rmse_p95 = result.get("rmse_p95")
    if rmse_p95 is None:
        rpn = result.get("results_per_noise") or []
        if rpn:
            rmse_p95 = max(float(entry.get("rmse_p95", 0.0)) for entry in rpn)
    return {
        "crash_rate": float(result.get("crash_rate", 0.0)),
        "rmse_p95": float(rmse_p95) if rmse_p95 is not None else None,
        "num_unique_wavelengths": len({round(w, 3) for w in wls}) if wls else int(result.get("num_unique_wavelengths", 0)),
        "num_witnesses": 1 + len(resets),
        "num_rate_layers": len(strat.get("rate_layers") or []),
        "pre_tp_warnings": pre_tp_warnings,
        "toms_strategy_violations": toms_bad,
        **switches,
    }


def compare_lpr_strategies(
    before_result: dict[str, Any],
    after_result: dict[str, Any],
    n_layers: int,
) -> dict[str, Any]:
    """Compare baseline (input ``.LPR``) vs optimized STRAT strategy metrics."""
    before = _extract_result_metrics(before_result, n_layers)
    after = _extract_result_metrics(after_result, n_layers)
    delta_rmse = (
        after["rmse_p95"] - before["rmse_p95"]
        if before["rmse_p95"] is not None and after["rmse_p95"] is not None
        else None
    )
    return {
        "before": before,
        "after": after,
        "delta": {
            "crash_rate": after["crash_rate"] - before["crash_rate"],
            "rmse_p95": delta_rmse,
            "num_unique_wavelengths": after["num_unique_wavelengths"] - before["num_unique_wavelengths"],
            "num_witnesses": after["num_witnesses"] - before["num_witnesses"],
            "pre_tp_warnings": after["pre_tp_warnings"] - before["pre_tp_warnings"],
            "toms_strategy_violations": after["toms_strategy_violations"] - before["toms_strategy_violations"],
            "total_switches": after["total_switches"] - before["total_switches"],
        },
    }


def export_roundtrip_lpr(
    output_path: str | Path,
    config: LprRoundtripConfig,
    optimized_strategy: dict[str, Any],
    *,
    process_name: str | None = None,
) -> Path:
    """Write the optimized strategy as a schema-valid ``.LPR`` preserving machine settings."""
    if config.h_dispersion is None or config.l_dispersion is None or config.substrate_dispersion is None:
        raise ValueError(
            "All three dispersion tables (h_dispersion, l_dispersion, substrate_dispersion) "
            "must be present in LprRoundtripConfig to export a round-trip .LPR"
        )
    out = Path(output_path)
    xml_text = build_lpr_xml(
        process_name=process_name or out.name,
        thicknesses_nm=config.thicknesses_nm,
        strategy=optimized_strategy,
        h_dispersion=config.h_dispersion,
        l_dispersion=config.l_dispersion,
        substrate_dispersion=config.substrate_dispersion,
        profile=config.machine_profile,
        layer_materials=config.layer_materials or None,
        extra_dispersions=config.extra_dispersions or None,
        layer_rates_nm_s=config.layer_rates_nm_s or None,
    )
    with atomic_open(str(out), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(xml_text)
    return out
