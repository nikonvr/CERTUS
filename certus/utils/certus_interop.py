"""Thin-film optical design and material interchange (Interop V1).

Provides clean-room parsers and exporters for widely used thin-film formats:
- RefractiveIndex.INFO YAML material files (tabulated nk/n/k, formulas 1, 2, 5);
- Essential Macleod text design and material tables;
- OptiLayer text design tables;
- OpenFilters project text design files;
- Zemax OpticStudio ``COATING.DAT`` export (``MATE`` and ``COAT`` blocks);
- CERTUS JSON stack interchange.

Layer ordering convention matches CERTUS everywhere inside ``InterchangeStack``:
index ``0`` is adjacent to the substrate and index ``N - 1`` is adjacent to the
incident medium. Zemax export reverses the order to incident-to-substrate.
All complex indices returned by :meth:`MaterialDispersion.nk_at` follow the
Macleod passive convention ``n - i * k`` with ``k >= 0``.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from certus.utils.certus_atomic_io import atomic_open

_DEFAULT_FORMULA_GRID_NM = np.arange(350.0, 2001.0, 5.0, dtype=np.float64)


def _require_finite_scalar(name: str, value: float) -> float:
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return fval


def _checked_sqrt_array(values: np.ndarray, label: str) -> np.ndarray:
    if not np.all(np.isfinite(values)):
        raise ValueError(f"{label} produced non-finite values")
    if np.any(values <= 0.0):
        raise ValueError(f"{label} produced non-positive n^2 values")
    return np.sqrt(values)


def _checked_denom_array(values: np.ndarray, label: str) -> np.ndarray:
    if np.any(np.abs(values) < 1e-12):
        raise ValueError(f"{label} encountered a pole singularity")
    return values


@dataclass(frozen=True)
class MaterialDispersion:
    """Tabulated optical dispersion ``(lambda_nm, n, k)`` with ``k >= 0``."""

    name: str
    wavelengths_nm: tuple[float, ...]
    n_values: tuple[float, ...]
    k_values: tuple[float, ...]

    def __post_init__(self) -> None:
        if not (len(self.wavelengths_nm) == len(self.n_values) == len(self.k_values)):
            raise ValueError("wavelengths_nm, n_values, and k_values must have equal length")
        if not self.wavelengths_nm:
            raise ValueError("MaterialDispersion must contain at least one wavelength point")
        wl = np.asarray(self.wavelengths_nm, dtype=np.float64)
        n_arr = np.asarray(self.n_values, dtype=np.float64)
        k_arr = np.asarray(self.k_values, dtype=np.float64)
        if not (np.all(np.isfinite(wl)) and np.all(np.isfinite(n_arr)) and np.all(np.isfinite(k_arr))):
            raise ValueError("MaterialDispersion arrays must be finite")
        if np.any(wl <= 0.0):
            raise ValueError("wavelengths_nm must be strictly positive")
        if wl.size > 1 and np.any(np.diff(wl) <= 0.0):
            raise ValueError("wavelengths_nm must be strictly ascending")
        if np.any(n_arr <= 0.0):
            raise ValueError("n_values must be strictly positive")
        if np.any(k_arr < 0.0):
            raise ValueError("k_values must be non-negative")

    @classmethod
    def constant(cls, name: str, n: float, k: float = 0.0) -> MaterialDispersion:
        """Create a wavelength-independent dispersion table."""
        n_val = _require_finite_scalar("n", n)
        k_val = _require_finite_scalar("k", k)
        return cls(name=name, wavelengths_nm=(200.0, 10000.0), n_values=(n_val, n_val), k_values=(k_val, k_val))

    def nk_at(self, wls_nm: np.ndarray) -> np.ndarray:
        """Interpolate complex refractive index ``n - i * k`` onto ``wls_nm``."""
        grid = np.asarray(wls_nm, dtype=np.float64)
        if not np.all(np.isfinite(grid)):
            raise ValueError("wls_nm must be finite")
        n_interp = np.interp(grid, self.wavelengths_nm, self.n_values)
        k_interp = np.interp(grid, self.wavelengths_nm, self.k_values)
        return np.asarray(n_interp - 1j * k_interp, dtype=np.complex128)


@dataclass(frozen=True)
class InterchangeLayer:
    """Single homogeneous layer in an interchange stack."""

    material: str
    thickness_nm: float

    def __post_init__(self) -> None:
        if not self.material.strip():
            raise ValueError("Layer material name must be non-empty")
        d = _require_finite_scalar("thickness_nm", self.thickness_nm)
        if d < 0.0:
            raise ValueError(f"thickness_nm must be >= 0, got {d}")


@dataclass(frozen=True)
class InterchangeStack:
    """Multilayer coating stack in CERTUS order (index 0 = substrate side)."""

    name: str
    layers: tuple[InterchangeLayer, ...]
    substrate: str
    incident_medium: str = "Air"
    dispersions: dict[str, MaterialDispersion] = field(default_factory=dict)

    @property
    def thicknesses_nm(self) -> np.ndarray:
        """Physical layer thicknesses (nm) from substrate side to incident side."""
        return np.asarray([layer.thickness_nm for layer in self.layers], dtype=np.float64)

    @property
    def materials(self) -> list[str]:
        """Material names from substrate side to incident side."""
        return [layer.material for layer in self.layers]


# ---------------------------------------------------------------------------
# RefractiveIndex.INFO YAML parser (stdlib-only subset)
# ---------------------------------------------------------------------------


def _eval_riinfo_formula(
    formula_type: str,
    coeffs: list[float],
    wl_range_um: tuple[float, float],
    wl_grid_nm: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray]:
    if not coeffs:
        raise ValueError(f"RefractiveIndex.INFO {formula_type} missing coefficients")
    lo_nm = wl_range_um[0] * 1000.0
    hi_nm = wl_range_um[1] * 1000.0
    if wl_grid_nm is not None:
        grid_nm = np.asarray(wl_grid_nm, dtype=np.float64)
    else:
        grid_nm = _DEFAULT_FORMULA_GRID_NM[(_DEFAULT_FORMULA_GRID_NM >= lo_nm) & (_DEFAULT_FORMULA_GRID_NM <= hi_nm)]
        if grid_nm.size < 2:
            grid_nm = np.linspace(lo_nm, hi_nm, 51, dtype=np.float64)

    lam = grid_nm / 1000.0
    lam2 = lam * lam

    if formula_type == "formula 1":
        # Sellmeier: n^2 - 1 = c0 + sum_i (c_{2i-1} * lam^2) / (lam^2 - c_{2i}^2)
        n2 = np.full_like(lam2, 1.0 + coeffs[0], dtype=np.float64)
        for idx in range(1, len(coeffs) - 1, 2):
            denom = _checked_denom_array(lam2 - coeffs[idx + 1] ** 2, formula_type)
            n2 += (coeffs[idx] * lam2) / denom
        return grid_nm, _checked_sqrt_array(n2, formula_type)

    if formula_type == "formula 2":
        # Sellmeier-2: n^2 - 1 = c0 + sum_i (c_{2i-1} * lam^2) / (lam^2 - c_{2i})
        n2 = np.full_like(lam2, 1.0 + coeffs[0], dtype=np.float64)
        for idx in range(1, len(coeffs) - 1, 2):
            denom = _checked_denom_array(lam2 - coeffs[idx + 1], formula_type)
            n2 += (coeffs[idx] * lam2) / denom
        return grid_nm, _checked_sqrt_array(n2, formula_type)

    if formula_type == "formula 5":
        # Cauchy: n = c0 + sum_i c_{2i-1} * lam^{c_{2i}}
        n_vals = np.full_like(lam, coeffs[0], dtype=np.float64)
        for idx in range(1, len(coeffs) - 1, 2):
            n_vals += coeffs[idx] * np.power(lam, coeffs[idx + 1])
        if not np.all(np.isfinite(n_vals)) or np.any(n_vals <= 0.0):
            raise ValueError(f"{formula_type} produced invalid refractive indices")
        return grid_nm, n_vals

    raise ValueError(f"Unsupported RefractiveIndex.INFO formula type: {formula_type!r}")


def _parse_yaml_data_blocks(yaml_text: str) -> list[dict[str, str]]:
    """Extract ``DATA:`` entries from a RefractiveIndex.INFO YAML file without PyYAML."""
    lines = yaml_text.splitlines()
    in_data = False
    data_indent = 0
    blocks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    in_block_scalar = False
    scalar_key = ""
    scalar_indent = 0
    scalar_lines: list[str] = []

    def _flush_scalar() -> None:
        nonlocal in_block_scalar, scalar_key, scalar_lines
        if current is not None and in_block_scalar:
            current[scalar_key] = "\n".join(scalar_lines)
        in_block_scalar = False
        scalar_key = ""
        scalar_lines = []

    for raw in lines:
        stripped = raw.strip()
        if not in_data:
            if stripped.startswith("DATA:"):
                in_data = True
                data_indent = len(raw) - len(raw.lstrip())
            continue

        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())

        if in_block_scalar:
            if indent > scalar_indent:
                scalar_lines.append(stripped)
                continue
            _flush_scalar()

        if indent <= data_indent and not stripped.startswith("-"):
            break

        if stripped.startswith("- "):
            current = {}
            blocks.append(current)
            item = stripped[2:].strip()
            if ":" in item:
                key, val = item.split(":", 1)
                current[key.strip()] = val.strip().strip("'\"")
            continue

        if current is None:
            continue
        if ":" in stripped:
            key, val = stripped.split(":", 1)
            k_clean = key.strip()
            v_clean = val.strip()
            if v_clean in ("|", ">", "|-", ">-"):
                in_block_scalar = True
                scalar_key = k_clean
                scalar_indent = indent
                scalar_lines = []
            else:
                current[k_clean] = v_clean.strip("'\"")

    _flush_scalar()
    return blocks


def _parse_numeric_rows(block_text: str, cols: int) -> list[tuple[float, ...]]:
    rows: list[tuple[float, ...]] = []
    for line in block_text.splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        parts = clean.split()
        if len(parts) < cols:
            raise ValueError(f"Expected at least {cols} columns in dispersion row, got {clean!r}")
        rows.append(tuple(float(parts[i]) for i in range(cols)))
    rows.sort(key=lambda item: item[0])
    return rows


def parse_refractiveindex_yaml(
    yaml_text: str,
    *,
    name: str = "material",
    wl_grid_nm: np.ndarray | None = None,
) -> MaterialDispersion:
    """Parse a RefractiveIndex.INFO YAML document into a :class:`MaterialDispersion`."""
    blocks = _parse_yaml_data_blocks(yaml_text)
    if not blocks:
        raise ValueError("RefractiveIndex.INFO YAML contains no DATA section")

    grid_n: np.ndarray | None = None
    vals_n: np.ndarray | None = None
    grid_k: np.ndarray | None = None
    vals_k: np.ndarray | None = None

    for block in blocks:
        btype = block.get("type", "").strip().lower()
        if btype == "tabulated nk":
            rows = _parse_numeric_rows(block.get("data", ""), 3)
            grid_n = np.asarray([r[0] * 1000.0 for r in rows], dtype=np.float64)
            vals_n = np.asarray([r[1] for r in rows], dtype=np.float64)
            grid_k = grid_n
            vals_k = np.asarray([abs(r[2]) for r in rows], dtype=np.float64)
        elif btype == "tabulated n":
            rows = _parse_numeric_rows(block.get("data", ""), 2)
            grid_n = np.asarray([r[0] * 1000.0 for r in rows], dtype=np.float64)
            vals_n = np.asarray([r[1] for r in rows], dtype=np.float64)
        elif btype == "tabulated k":
            rows = _parse_numeric_rows(block.get("data", ""), 2)
            grid_k = np.asarray([r[0] * 1000.0 for r in rows], dtype=np.float64)
            vals_k = np.asarray([abs(r[1]) for r in rows], dtype=np.float64)
        elif btype.startswith("formula "):
            range_tokens = block.get("wavelength_range", "").split()
            if len(range_tokens) != 2:
                raise ValueError(f"RefractiveIndex.INFO {btype} missing valid wavelength_range")
            wl_range = (float(range_tokens[0]), float(range_tokens[1]))
            coeffs = [float(tok) for tok in block.get("coefficients", "").split()]
            grid_n, vals_n = _eval_riinfo_formula(btype, coeffs, wl_range, wl_grid_nm)
        else:
            raise ValueError(f"Unsupported RefractiveIndex.INFO DATA type: {btype!r}")

    if grid_n is None or vals_n is None:
        raise ValueError("RefractiveIndex.INFO YAML provides no refractive index data")
    if grid_k is not None and vals_k is not None:
        k_on_n = vals_k if grid_k is grid_n else np.interp(grid_n, grid_k, vals_k)
    else:
        k_on_n = np.zeros_like(vals_n, dtype=np.float64)

    return MaterialDispersion(
        name=name,
        wavelengths_nm=tuple(float(w) for w in grid_n),
        n_values=tuple(float(n) for n in vals_n),
        k_values=tuple(float(k) for k in k_on_n),
    )


def load_refractiveindex_yaml(
    path: str | Path,
    *,
    name: str | None = None,
    wl_grid_nm: np.ndarray | None = None,
) -> MaterialDispersion:
    """Read a RefractiveIndex.INFO YAML file from disk."""
    p = Path(path)
    return parse_refractiveindex_yaml(p.read_text(encoding="utf-8"), name=name or p.stem, wl_grid_nm=wl_grid_nm)


# ---------------------------------------------------------------------------
# Essential Macleod text design & material tables
# ---------------------------------------------------------------------------


def parse_macleod_material(text: str, *, name: str = "material") -> MaterialDispersion:
    """Parse a plain-text Macleod dispersion table (``wl_nm n [k]``)."""
    rows: list[tuple[float, float, float]] = []
    for raw in text.splitlines():
        clean = raw.strip()
        if not clean or clean.startswith(("#", ";", "!")):
            continue
        parts = re.split(r"[\s,;]+", clean)
        if len(parts) < 2:
            continue
        try:
            wl = float(parts[0])
            n_val = float(parts[1])
            k_val = abs(float(parts[2])) if len(parts) >= 3 else 0.0
        except ValueError:
            continue
        rows.append((wl, n_val, k_val))
    if not rows:
        raise ValueError("No valid dispersion rows found in Macleod material text")
    rows.sort(key=lambda item: item[0])
    return MaterialDispersion(
        name=name,
        wavelengths_nm=tuple(r[0] for r in rows),
        n_values=tuple(r[1] for r in rows),
        k_values=tuple(r[2] for r in rows),
    )


def parse_macleod_design(text: str, *, name: str = "macleod_design") -> InterchangeStack:
    """Parse an Essential Macleod text design table (incident-to-substrate or substrate header)."""
    incident = "Air"
    substrate = "SiO2"
    rows: list[InterchangeLayer] = []
    saw_medium = False
    for raw in text.splitlines():
        clean = raw.strip()
        if not clean or clean.startswith(("#", ";")):
            continue
        kv = re.match(r"^(Medium|Incident|Substrate)\s*[:=]\s*(.+)$", clean, re.IGNORECASE)
        if kv:
            key = kv.group(1).lower()
            val = kv.group(2).strip()
            if key in ("medium", "incident"):
                incident = val
                saw_medium = True
            else:
                substrate = val
            continue
        if re.match(r"^(Layer|Material)\b", clean, re.IGNORECASE):
            continue
        parts = re.split(r"[\s,;]+", clean)
        if len(parts) == 2:
            rows.append(InterchangeLayer(material=parts[0], thickness_nm=float(parts[1])))
        elif len(parts) >= 3 and parts[0].isdigit():
            rows.append(InterchangeLayer(material=parts[1], thickness_nm=float(parts[2])))
    if not rows:
        raise ValueError("No layers found in Essential Macleod design text")
    layers = tuple(reversed(rows)) if saw_medium else tuple(rows)
    return InterchangeStack(name=name, layers=layers, substrate=substrate, incident_medium=incident)


def format_macleod_design(stack: InterchangeStack) -> str:
    """Format an :class:`InterchangeStack` as an Essential Macleod text design."""
    lines = [
        f"# CERTUS Essential Macleod Design: {stack.name}",
        f"Medium: {stack.incident_medium}",
        "Layer\tMaterial\tThickness_nm",
    ]
    for idx, layer in enumerate(reversed(stack.layers), start=1):
        lines.append(f"{idx}\t{layer.material}\t{layer.thickness_nm:.6f}")
    lines.append(f"Substrate: {stack.substrate}")
    return "\n".join(lines) + "\n"


def load_macleod_design(path: str | Path) -> InterchangeStack:
    """Load an Essential Macleod text design file from disk."""
    p = Path(path)
    return parse_macleod_design(p.read_text(encoding="utf-8"), name=p.stem)


def export_macleod_design(path: str | Path, stack: InterchangeStack) -> Path:
    """Write an Essential Macleod text design file atomically."""
    out = Path(path)
    with atomic_open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(format_macleod_design(stack))
    return out


# ---------------------------------------------------------------------------
# OptiLayer text design format
# ---------------------------------------------------------------------------


def parse_optilayer_design(text: str, *, name: str = "optilayer_design") -> InterchangeStack:
    """Parse an OptiLayer text design table (substrate-side layer 1 to top)."""
    incident = "Air"
    substrate = "SiO2"
    layers: list[InterchangeLayer] = []
    for raw in text.splitlines():
        clean = raw.strip()
        if not clean or clean.startswith(("#", ";")):
            continue
        kv = re.match(r"^(Design|Name|Substrate|Incident|Medium)\s*[:=]\s*(.+)$", clean, re.IGNORECASE)
        if kv:
            key = kv.group(1).lower()
            val = kv.group(2).strip()
            if key == "substrate":
                substrate = val
            elif key in ("incident", "medium"):
                incident = val
            elif key in ("design", "name"):
                name = val
            continue
        if re.match(r"^(Layer|No\.?|#)\b", clean, re.IGNORECASE):
            continue
        parts = re.split(r"[\s,;]+", clean)
        if len(parts) >= 3 and parts[0].isdigit():
            # OptiLayer convention: index, thickness_nm, material
            try:
                d_nm = float(parts[1])
                mat = parts[2]
            except ValueError:
                mat = parts[1]
                d_nm = float(parts[2])
            layers.append(InterchangeLayer(material=mat, thickness_nm=d_nm))
        elif len(parts) == 2:
            try:
                d_nm = float(parts[0])
                mat = parts[1]
            except ValueError:
                mat = parts[0]
                d_nm = float(parts[1])
            layers.append(InterchangeLayer(material=mat, thickness_nm=d_nm))
    if not layers:
        raise ValueError("No layers found in OptiLayer design text")
    return InterchangeStack(name=name, layers=tuple(layers), substrate=substrate, incident_medium=incident)


def format_optilayer_design(stack: InterchangeStack) -> str:
    """Format an :class:`InterchangeStack` as an OptiLayer text design."""
    lines = [
        f"Design: {stack.name}",
        f"Substrate: {stack.substrate}",
        f"Incident: {stack.incident_medium}",
        "Layer\tThickness_nm\tMaterial",
    ]
    for idx, layer in enumerate(stack.layers, start=1):
        lines.append(f"{idx}\t{layer.thickness_nm:.6f}\t{layer.material}")
    return "\n".join(lines) + "\n"


def load_optilayer_design(path: str | Path) -> InterchangeStack:
    """Load an OptiLayer text design file from disk."""
    p = Path(path)
    return parse_optilayer_design(p.read_text(encoding="utf-8"), name=p.stem)


def export_optilayer_design(path: str | Path, stack: InterchangeStack) -> Path:
    """Write an OptiLayer text design file atomically."""
    out = Path(path)
    with atomic_open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(format_optilayer_design(stack))
    return out


# ---------------------------------------------------------------------------
# OpenFilters project text format (subset)
# ---------------------------------------------------------------------------


def parse_openfilters_project(text: str, *, name: str = "openfilters_project") -> InterchangeStack:
    """Parse an OpenFilters text project file into an :class:`InterchangeStack`."""
    substrate = "SiO2"
    incident = "Air"
    layers: list[InterchangeLayer] = []
    for raw in text.splitlines():
        clean = raw.strip()
        if not clean or clean.startswith("#"):
            continue
        if clean.startswith("Substrate:"):
            substrate = clean.split(":", 1)[1].strip()
        elif clean.startswith("Medium:"):
            incident = clean.split(":", 1)[1].strip()
        elif clean.startswith("Layer:"):
            parts = clean.split(":", 1)[1].strip().split()
            if len(parts) < 2:
                raise ValueError(f"Invalid OpenFilters layer line: {raw!r}")
            layers.append(InterchangeLayer(material=parts[0], thickness_nm=float(parts[1])))
    if not layers:
        raise ValueError("No layers found in OpenFilters project text")
    return InterchangeStack(name=name, layers=tuple(layers), substrate=substrate, incident_medium=incident)


def format_openfilters_project(stack: InterchangeStack) -> str:
    """Format an :class:`InterchangeStack` in OpenFilters project text format."""
    lines = [
        f"# OpenFilters project exported by CERTUS: {stack.name}",
        f"Medium: {stack.incident_medium}",
        f"Substrate: {stack.substrate}",
    ]
    lines.extend(f"Layer: {layer.material} {layer.thickness_nm:.6f}" for layer in stack.layers)
    return "\n".join(lines) + "\n"


def load_openfilters_project(path: str | Path) -> InterchangeStack:
    """Load an OpenFilters project file from disk."""
    p = Path(path)
    return parse_openfilters_project(p.read_text(encoding="utf-8"), name=p.stem)


def export_openfilters_project(path: str | Path, stack: InterchangeStack) -> Path:
    """Write an OpenFilters project file atomically."""
    out = Path(path)
    with atomic_open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(format_openfilters_project(stack))
    return out


# ---------------------------------------------------------------------------
# Zemax OpticStudio COATING.DAT exporter
# ---------------------------------------------------------------------------


def format_zemax_coating(stack: InterchangeStack, *, include_materials: bool = True) -> str:
    """Format an :class:`InterchangeStack` as a Zemax ``COATING.DAT`` snippet.

    Zemax stores layers from incident medium to substrate with thicknesses in
    micrometres and flag ``1`` indicating absolute physical thickness.
    """
    lines: list[str] = [f"! Zemax coating exported by CERTUS: {stack.name}"]
    if include_materials and stack.dispersions:
        for mat_name, disp in stack.dispersions.items():
            lines.append(f"MATE {mat_name}")
            for wl_nm, n_val, k_val in zip(disp.wavelengths_nm, disp.n_values, disp.k_values, strict=True):
                lines.append(f"  {wl_nm / 1000.0:.6f} {n_val:.6f} {-k_val:.6f}")
    lines.append(f"COAT {stack.name}")
    # Zemax orders layers from incident medium down to the substrate.
    lines.extend(f"  {layer.material} {layer.thickness_nm / 1000.0:.6f} 1" for layer in reversed(stack.layers))
    return "\n".join(lines) + "\n"


def export_zemax_coating(
    path: str | Path,
    stack: InterchangeStack,
    *,
    include_materials: bool = True,
) -> Path:
    """Write a Zemax ``COATING.DAT`` snippet atomically."""
    out = Path(path)
    with atomic_open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(format_zemax_coating(stack, include_materials=include_materials))
    return out


# ---------------------------------------------------------------------------
# CERTUS JSON stack interchange
# ---------------------------------------------------------------------------


def stack_to_dict(stack: InterchangeStack) -> dict[str, Any]:
    """Serialize an :class:`InterchangeStack` to a JSON-compatible dict."""
    return {
        "schema": "certus.stack/v1",
        "name": stack.name,
        "substrate": stack.substrate,
        "incident_medium": stack.incident_medium,
        "layers": [{"material": layer.material, "thickness_nm": layer.thickness_nm} for layer in stack.layers],
        "dispersions": {
            k: {
                "wavelengths_nm": list(v.wavelengths_nm),
                "n_values": list(v.n_values),
                "k_values": list(v.k_values),
            }
            for k, v in stack.dispersions.items()
        },
    }


def stack_from_dict(payload: dict[str, Any]) -> InterchangeStack:
    """Deserialize an :class:`InterchangeStack` from a dict."""
    layers = tuple(
        InterchangeLayer(material=str(item["material"]), thickness_nm=float(item["thickness_nm"]))
        for item in payload.get("layers", [])
    )
    dispersions: dict[str, MaterialDispersion] = {}
    for mat_name, d_obj in (payload.get("dispersions") or {}).items():
        dispersions[str(mat_name)] = MaterialDispersion(
            name=str(mat_name),
            wavelengths_nm=tuple(float(x) for x in d_obj["wavelengths_nm"]),
            n_values=tuple(float(x) for x in d_obj["n_values"]),
            k_values=tuple(float(x) for x in d_obj["k_values"]),
        )
    return InterchangeStack(
        name=str(payload.get("name", "stack")),
        layers=layers,
        substrate=str(payload.get("substrate", "SiO2")),
        incident_medium=str(payload.get("incident_medium", "Air")),
        dispersions=dispersions,
    )


def load_json_stack(path: str | Path) -> InterchangeStack:
    """Load a CERTUS JSON stack file from disk."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON stack root must be an object")
    return stack_from_dict(data)


def export_json_stack(path: str | Path, stack: InterchangeStack) -> Path:
    """Write a CERTUS JSON stack file atomically."""
    out = Path(path)
    with atomic_open(out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(stack_to_dict(stack), fh, indent=2)
        fh.write("\n")
    return out
