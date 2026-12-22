"""DTO boundaries for CERTUS_DESIGN workers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field


class DesignParamsDTO(BaseModel):
    """Runtime-validated DTO for DESIGN calculation parameters."""
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    mats: dict[str, Any] = Field(default_factory=dict)
    stack: list[Any] = Field(default_factory=list)
    ep0: Any | None = None
    ep: Any | None = None
    wls: Any | None = None
    tgts: Any | None = None
    l0: float | None = None
    mode: str = "global"
    ep_back: Any | None = None
    oblique_mode: bool = False
    oblique_tgts: list[Any] = Field(default_factory=list)
    local_delta_nm: float = 2.0
    pre_polish: bool = False
    cycle_rel_gain_min: float = 2e-4
    cycle_no_gain_patience: int = 1
    run_seed: int = 0
    n: int | None = None
    sigma: float | None = None
    has_back: bool = False
    n_back_T: Any | None = None
    d_back: Any | None = None
    # Thickness of an absorbing substrate (plate loss), nm; None: 1 mm (`certus_substrate_absorption`)
    substrate_thickness_nm: float | None = None


# Optional DESIGN steps added on 2026-10-26, each read from the file's `optimization` block. The defaults are the
# behaviour before them (C1): a file that names none of them computes exactly as before.
DESIGN_OPTIONAL_STEPS: dict[str, Any] = {
    "gauss_newton_max_iter": 0,  # > 0: bounded Gauss-Newton before the final coordinate descent (normal incidence)
    "memetic_layer_qwot_max": 3.0,  # upper bound of every memetic layer, in quarter waves
    "memetic_merge_shift_every": 0,  # > 0: one memetic child in this many is a thin-layer removal (N+2 -> N)
    "final_refine_lower_bounds": False,  # the final refinement keeps every layer at or above the search floor
    "restart_flip_alternation": False,  # an automatic restart may shift the stack by one layer (HL <-> LH)
    "polish_after_5nm_rule": False,  # re-polish above the floor after the 5 nm rule removed layers
    # 2026-11-13 (owner): the final cleanup, on unless the file says false (then the 5 nm rule, as before)
    "final_cleanup": True,
    # 2026-11-13: "lm" polishes the memetic designs by Levenberg-Marquardt (certus_design_lm), "lbfgs_then_lm" by
    # L-BFGS-B then Levenberg-Marquardt; "lbfgs" keeps L-BFGS-B alone. Default "lbfgs_then_lm" (owner, 2026-11-13):
    # an exception to C1, as the final cleanup; falls back to L-BFGS-B alone where LM does not apply
    # 2026-12-22: "cubic_newton" polishes by Newton's method with the exact Hessian (certus_design_cubic), an option
    "memetic_polisher": "lbfgs_then_lm",
    # 2026-11-13: the wavelength grid finds its own points (certus_design_auto_grid): a base grid per band from the TOT,
    # then, after each global or local stage, points added where the quadrature of the merit is not resolved, to
    # `auto_grid_rel_tol` of the merit. Normal incidence only; off by default (C1): points per target, as before
    "auto_wavelength_grid": False,
    # 2026-11-13: > 0 judges the memetic population by its cost plus sigma^2 sum |dr/dd|^2 (independent thickness
    # errors of this standard deviation, nm): a robust selection, the polish staying nominal. Needs the LM polisher
    "memetic_robust_sigma_nm": 0.0,
    "auto_grid_rel_tol": 0.01,
    # 2026-10-30: threads polishing memetic designs at once (1: one after another; 0: cores - 2, as PGLOBAL's pool)
    "memetic_workers": 1,
}


def _copy_legacy_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        return {}
    return dict(cfg)


@dataclass(frozen=True)
class TracePayload:
    """Standardized trace payload for worker logging and progression."""
    run_id: str | None = None
    created_at: str | None = None
    initiated_by: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OptimWorkerRequest:
    """DTO boundary for DESIGN OptimWorker payload."""

    cfg: dict[str, Any] = field(default_factory=dict)
    params: DesignParamsDTO = field(default_factory=lambda: DesignParamsDTO())
    run_context: Any | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    def __post_init__(self) -> None:
        if not isinstance(self.params, DesignParamsDTO):
            object.__setattr__(self, "params", DesignParamsDTO.model_validate(self.params or {}))

    @staticmethod
    def from_legacy(cfg: dict[str, Any] | None) -> OptimWorkerRequest:
        copied = _copy_legacy_cfg(cfg)
        return OptimWorkerRequest(
            cfg=copied,
            params=DesignParamsDTO.model_validate(copied),
            run_context=copied.get("run_context"),
            trace=TracePayload(
                run_id=copied.get("run_id"),
                created_at=copied.get("created_at"),
                initiated_by=copied.get("initiated_by"),
                metadata=copied.get("metadata", {}),
            ),
        )


@dataclass(frozen=True)
class ColorWorkerRequest:
    """DTO boundary for DESIGN ColorWorker payload."""

    cfg: dict[str, Any] = field(default_factory=dict)
    params: DesignParamsDTO = field(default_factory=lambda: DesignParamsDTO())
    run_context: Any | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    def __post_init__(self) -> None:
        if not isinstance(self.params, DesignParamsDTO):
            object.__setattr__(self, "params", DesignParamsDTO.model_validate(self.params or {}))

    @staticmethod
    def from_legacy(cfg: dict[str, Any] | None) -> ColorWorkerRequest:
        copied = _copy_legacy_cfg(cfg)
        return ColorWorkerRequest(
            cfg=copied,
            params=DesignParamsDTO.model_validate(copied),
            run_context=copied.get("run_context"),
            trace=TracePayload(
                run_id=copied.get("run_id"),
                created_at=copied.get("created_at"),
                initiated_by=copied.get("initiated_by"),
                metadata=copied.get("metadata", {}),
            ),
        )


@dataclass(frozen=True)
class NeedleWorkerRequest:
    """DTO boundary for DESIGN NeedleWorker payload."""

    cfg: dict[str, Any] = field(default_factory=dict)
    params: DesignParamsDTO = field(default_factory=lambda: DesignParamsDTO())
    run_context: Any | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    def __post_init__(self) -> None:
        if not isinstance(self.params, DesignParamsDTO):
            object.__setattr__(self, "params", DesignParamsDTO.model_validate(self.params or {}))

    @staticmethod
    def from_legacy(cfg: dict[str, Any] | None) -> NeedleWorkerRequest:
        copied = _copy_legacy_cfg(cfg)
        return NeedleWorkerRequest(
            cfg=copied,
            params=DesignParamsDTO.model_validate(copied),
            run_context=copied.get("run_context"),
            trace=TracePayload(
                run_id=copied.get("run_id"),
                created_at=copied.get("created_at"),
                initiated_by=copied.get("initiated_by"),
                metadata=copied.get("metadata", {}),
            ),
        )


@dataclass(frozen=True)
class ColorWorkerResult:
    """DTO boundary for DESIGN ColorWorker output payload."""

    ok: bool
    lab_nom: tuple[float, float, float] | list[float] | None = None
    labs: list[tuple[float, float, float]] | list[list[float]] | np.ndarray | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    @staticmethod
    def success(
        lab_nom: tuple[float, float, float] | list[float],
        labs: list[tuple[float, float, float]] | list[list[float]] | np.ndarray,
        trace: TracePayload | None = None,
    ) -> ColorWorkerResult:
        return ColorWorkerResult(ok=True, lab_nom=lab_nom, labs=labs, trace=trace or TracePayload())

    @staticmethod
    def failure(
        trace: TracePayload | None = None,
    ) -> ColorWorkerResult:
        return ColorWorkerResult(ok=False, trace=trace or TracePayload())

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": bool(self.ok)}
        if self.ok:
            out["lab_nom"] = self.lab_nom
            out["labs"] = self.labs
        out["run_id"] = self.trace.run_id
        out["created_at"] = self.trace.created_at
        out["initiated_by"] = self.trace.initiated_by
        out["metadata"] = self.trace.metadata
        return out


@dataclass(frozen=True)
class OptimWorkerResult:
    """DTO boundary for DESIGN OptimWorker output payload."""

    ok: bool
    ep: list[float] | np.ndarray | None = None
    rmse: float | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    @staticmethod
    def success(
        ep: list[float] | np.ndarray,
        rmse: float,
        trace: TracePayload | None = None,
    ) -> OptimWorkerResult:
        return OptimWorkerResult(ok=True, ep=ep, rmse=float(rmse), trace=trace or TracePayload())

    @staticmethod
    def failure(
        trace: TracePayload | None = None,
    ) -> OptimWorkerResult:
        return OptimWorkerResult(ok=False, trace=trace or TracePayload())

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": bool(self.ok)}
        if self.ok:
            out["ep"] = self.ep
            out["rmse"] = self.rmse
        out["run_id"] = self.trace.run_id
        out["created_at"] = self.trace.created_at
        out["initiated_by"] = self.trace.initiated_by
        out["metadata"] = self.trace.metadata
        return out


@dataclass(frozen=True)
class NeedleWorkerResult:
    """DTO boundary for DESIGN NeedleWorker output payload."""

    action: str
    layer_idx: int | None = None
    depth: float | None = None
    needle_mat: str | None = None
    cost: float | None = None
    trace: TracePayload = field(default_factory=TracePayload)

    @staticmethod
    def action_only(
        action: str,
        trace: TracePayload | None = None,
    ) -> NeedleWorkerResult:
        return NeedleWorkerResult(action=str(action), trace=trace or TracePayload())

    @staticmethod
    def from_legacy(payload: dict[str, Any] | None) -> NeedleWorkerResult:
        data = payload if isinstance(payload, dict) else {}
        return NeedleWorkerResult(
            action=str(data.get("action", "none")),
            layer_idx=int(data["layer_idx"]) if data.get("layer_idx") is not None else None,
            depth=float(data["depth"]) if data.get("depth") is not None else None,
            needle_mat=str(data["needle_mat"]) if data.get("needle_mat") is not None else None,
            cost=float(data["cost"]) if data.get("cost") is not None else None,
            trace=TracePayload(
                run_id=data.get("run_id"),
                created_at=data.get("created_at"),
                initiated_by=data.get("initiated_by"),
                metadata=data.get("metadata", {}),
            ),
        )

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"action": self.action}
        if self.layer_idx is not None:
            out["layer_idx"] = int(self.layer_idx)
        if self.depth is not None:
            out["depth"] = float(self.depth)
        if self.needle_mat is not None:
            out["needle_mat"] = self.needle_mat
        if self.cost is not None:
            out["cost"] = float(self.cost)
        out["run_id"] = self.trace.run_id
        out["created_at"] = self.trace.created_at
        out["initiated_by"] = self.trace.initiated_by
        out["metadata"] = self.trace.metadata
        return out
