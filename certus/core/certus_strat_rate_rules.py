"""Operator rules on which layers may be laid by Rate: first layer allowed, largest optical thickness, largest share.

The owner's rules for the 90-layer Bonne Mere strategy (2026-10-24): no Rate before layer 10, Rate only on a layer whose
optical thickness n.d is at most 50 nm (the rule of the retained sapphire plan), and about as many optical layers as on
sapphire. STRAT ranks on SEEL alone; with indices known to +-0.01 the Rate wins almost everywhere (61 Rate layers out of
90), so these preferences have to be stated, they are not found.

Three settings, all inactive by default (the path is then unchanged):
    rate_min_layer                  first layer index (from 0, substrate side) that may be laid by Rate; 0 = no rule
    rate_max_optical_thickness_nm   Rate only if n(l0).d <= this value, n.d = multiplier . l0 / 4; 0 = no rule
    rate_max_fraction               at most this share of the layers by Rate, e.g. 0.25; 0 or >= 1 = no rule

One place applies them to every evaluated plan (`apply_rate_rules`, called by the robustness pool before any draw): a
forbidden Rate layer is laid optically at the wavelength of its block, and the plan records it in `rate_rules_converted`
so the local search scans its whole wavelength grid. Over the share, the thickest Rate layers go optical first.

`rate_rules_final_only` (off by default) applies them where the hand-made plan did instead: the search runs free, then the
final local search lays each forbidden Rate layer of the free winner optically, from the substrate up, at its best
wavelength of the whole grid, and refines under the rules (reports/BONNE_MERE_strat_90c_2026-10-23: 0.2608 nm by hand).
It needs `strat_local_search`: without the stage the winner keeps its forbidden Rate layers.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class RateRules:
    """The operator Rate rules; zero/False means no rule."""

    min_layer: int = 0
    max_optical_thickness_nm: float = 0.0
    max_fraction: float = 0.0
    require_preceding_optical: bool = False
    max_physical_thickness_nm: float = 0.0

    @property
    def active(self) -> bool:
        return (
            self.min_layer > 0
            or self.max_optical_thickness_nm > 0.0
            or self.max_physical_thickness_nm > 0.0
            or 0.0 < self.max_fraction < 1.0
            or self.require_preceding_optical
        )


def rate_rules_from_params(params: dict[str, Any]) -> RateRules:
    """The rules a run carries; missing or empty keys mean no rule."""
    return RateRules(
        min_layer=int(params.get("rate_min_layer") or 0),
        max_optical_thickness_nm=float(params.get("rate_max_optical_thickness_nm") or 0.0),
        max_fraction=float(params.get("rate_max_fraction") or 0.0),
        require_preceding_optical=bool(params.get("rate_require_preceding_optical") or False),
        max_physical_thickness_nm=float(params.get("rate_max_physical_thickness_nm") or 0.0),
    )


def rate_rules_params(config: Any) -> dict[str, Any]:
    """The settings read from a JSON configuration, for the run's params; a missing or unreadable value is 0 (no rule)."""
    out: dict[str, Any] = {
        "rate_rules_final_only": bool((config or {}).get("rate_rules_final_only") or False),
        "rate_require_preceding_optical": bool((config or {}).get("rate_require_preceding_optical") or False),
    }
    for key in ("rate_min_layer", "rate_max_optical_thickness_nm", "rate_max_physical_thickness_nm", "rate_max_fraction"):
        try:
            value = float((config or {}).get(key) or 0.0)
        except (TypeError, ValueError, AttributeError):
            value = 0.0
        out[key] = int(value) if key == "rate_min_layer" else value
    return out


def optical_thicknesses_nm(params: dict[str, Any]) -> np.ndarray:
    """n(l0).d of every layer from the stack multipliers (QWOT at l0): multiplier . l0 / 4."""
    multipliers = [float(e) for e in str(params.get("stack_string", "")).split(",") if e.strip()]
    return np.asarray(multipliers, dtype=np.float64) * float(params["l0"]) / 4.0


def _resolve_physical_thicknesses_nm(params: dict[str, Any], optical_thickness: np.ndarray) -> np.ndarray | None:
    raw = params.get("p_thick_nominal")
    if raw is not None:
        arr = np.asarray(raw, dtype=np.float64)
        if arr.shape == optical_thickness.shape:
            return arr
    return None


def allowed_rate_layers(
    rules: RateRules,
    optical_thickness: np.ndarray,
    physical_thickness: np.ndarray | None = None,
) -> frozenset[int]:
    """The layers the thickness and min-layer rules allow in Rate."""
    allowed: set[int] = set()
    for k, ot in enumerate(optical_thickness):
        if k < rules.min_layer:
            continue
        if rules.max_optical_thickness_nm > 0.0 and ot > rules.max_optical_thickness_nm:
            continue
        if rules.max_physical_thickness_nm > 0.0 and physical_thickness is not None and k < len(physical_thickness):
            if float(physical_thickness[k]) > rules.max_physical_thickness_nm:
                continue
        allowed.add(k)
    return frozenset(allowed)


def rate_cap(rules: RateRules, n_layers: int) -> int | None:
    """The largest number of Rate layers, or None without a share rule."""
    if not 0.0 < rules.max_fraction < 1.0:
        return None
    return math.floor(rules.max_fraction * n_layers + 1e-9)


def sanitize_rate_layers(
    rate_layers: Any,
    rules: RateRules,
    optical_thickness: np.ndarray,
    material_ids: Sequence[Any] | None = None,
    physical_thickness: np.ndarray | None = None,
) -> tuple[list[int], list[int]]:
    """(kept, converted): the Rate layers the rules keep, and those they lay optically, both sorted."""
    layers = sorted({int(k) for k in rate_layers or []})
    allowed = allowed_rate_layers(rules, optical_thickness, physical_thickness=physical_thickness)
    kept = [k for k in layers if k in allowed]
    if rules.require_preceding_optical:
        # TOMS forbids RATE control until at least one prior optical layer of the same material exists.
        seen_optical: set[Any] = set()
        kept_set = set(kept)
        for k in range(len(optical_thickness)):
            mat_k = material_ids[k] if (material_ids is not None and k < len(material_ids)) else (k % 2)
            if k in kept_set and mat_k not in seen_optical:
                kept_set.remove(k)
            seen_optical.add(mat_k)
        kept = sorted(kept_set)
    cap = rate_cap(rules, len(optical_thickness))
    if cap is not None and len(kept) > cap:
        by_thickness = sorted(kept, key=lambda k: (optical_thickness[k], k))
        kept = sorted(by_thickness[:cap])
    return kept, sorted(set(layers) - set(kept))


def apply_rate_rules(strategies: list[dict[str, Any]], params: dict[str, Any]) -> int:
    """Make every plan obey the rules, in place; return how many plans changed. Nothing happens without an active rule."""
    rules = rate_rules_from_params(params)
    if not rules.active:
        return 0
    optical_thickness = optical_thicknesses_nm(params)
    physical_thickness = _resolve_physical_thicknesses_nm(params, optical_thickness)
    material_ids = params.get("material_indices")
    changed = 0
    for strategy in strategies:
        kept, converted = sanitize_rate_layers(
            strategy.get("rate_layers"),
            rules,
            optical_thickness,
            material_ids=material_ids,
            physical_thickness=physical_thickness,
        )
        if converted:
            strategy["rate_layers"] = kept
            strategy["rate_rules_converted"] = sorted({*strategy.get("rate_rules_converted", []), *converted})
            changed += 1
    return changed
