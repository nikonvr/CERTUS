"""The targets of an oblique DESIGN merit, grouped by angle and polarization, with their precomputed optics.

One builder for the worker, which optimizes that merit, and for the certificate, which says whether the design is at a
minimum of it.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from certus.core.certus_design_worker_utils import (
    optim_oblique_attach_local_positions,
    optim_oblique_config_weights,
    optim_oblique_configs_from_groups,
    optim_oblique_group_targets_on_wavelengths,
)
from certus.physics.design_fast_oblique import precompute_oblique_optical_terms


def build_oblique_configs(wls: np.ndarray, valid_targets: list, n_sub: np.ndarray, n_layers_T: np.ndarray) -> list[dict[str, Any]]:
    """One configuration per angle and polarization on the grid `wls`, with its trapezoidal weights."""
    groups = optim_oblique_group_targets_on_wavelengths(wls, valid_targets)
    configs = optim_oblique_configs_from_groups(groups, wls, n_sub, n_layers_T)
    optim_oblique_attach_local_positions(configs)
    for config in configs:
        config["sw_cfg"] = optim_oblique_config_weights(config)
    return configs


def attach_precomputed_targets(
    oblique_configs: list[dict[str, Any]], *, has_back_calc: bool, has_back_stack: bool, n_back_T: Any, d_back: Any,
    substrate_thickness_nm: float,
) -> None:
    """Give each configuration the terms of its targets that do not depend on the thicknesses being optimized."""
    coated_back = has_back_calc and has_back_stack
    for config in oblique_configs:
        precomputed: list[dict[str, Any] | None] = []
        for target in config["targets"]:
            loc = target["local_positions"]
            if loc.size == 0:
                precomputed.append(None)
                continue
            pre = precompute_oblique_optical_terms(
                wls=config["wls_config"][loc],
                n_layers_T=config["n_layers_T_config"][loc, :],
                n_sub=config["n_sub_config"][loc],
                angle_deg=float(config["angle"]),
                is_s_pol=bool(config["is_s_pol"]),
                has_back_calc=has_back_calc,
                n_back_T=n_back_T[config["all_clues"], :][loc, :] if coated_back else None,
                d_back=np.asarray(d_back, dtype=np.float64) if (coated_back and d_back is not None) else None,
                substrate_thickness_nm=substrate_thickness_nm,
            )
            precomputed.append({
                "pre": pre,
                "tgt_vals": np.asarray(target["tgt_vals"], dtype=np.float64),
                "tgt_w": config["sw_cfg"][loc] * float(target["weight"]),
                "is_reflectance": bool(target["target_type"] == "R"),
            })
        config["precomputed_targets"] = precomputed
