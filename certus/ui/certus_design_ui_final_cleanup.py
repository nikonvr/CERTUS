"""Apply the final layer cleanup to the DESIGN window."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS
from certus.core.certus_design_worker_utils import optim_var_indices_from_stack

if TYPE_CHECKING:
    from certus.core.certus_design_certificate import MinimumCertificate

    class _FinalCleanupHost(Protocol):
        ui: Any

        def _optional_step(self, name: str) -> Any: ...
        def _save_table_state(self) -> Any: ...
        def _min_layer_thickness(self, mats: Any) -> Any: ...
        def _restore_table_state(self, state: Any) -> Any: ...
else:
    _FinalCleanupHost = object


class FinalCleanupMixin(_FinalCleanupHost):
    def _normal_cost_context(self) -> Any:
        """The merit of the window's design at normal incidence, or None when it has no wavelength or no target."""
        targets = [t for t in self.ui._get_tgts() if t.valid()]
        return self._cost_context(targets)[0] if targets else None

    def _cost_context(self, targets: list | None) -> tuple[Any, bool]:
        """The indices of the window's design on its wavelengths, with `targets` at normal incidence (None: oblique
        targets, which the caller groups itself), and whether the back is coated. (None, False) without a wavelength."""
        from certus.core.certus_design_cost_context import prepare_design_cost_context
        from certus.core.certus_design_worker_utils import (
            design_substrate_thickness_nm,
            optim_backside_flags_from_cfg,
        )

        wls = np.asarray(self.ui._get_optim_wls(), dtype=np.float64)
        if len(wls) == 0:
            return None, False
        has_back_stack, has_back_calc, back_stack = optim_backside_flags_from_cfg(
            {
                "back": self.ui.back_check.isChecked(),
                "use_back_coat": self.ui.back_coat_check.isChecked(),
                "stack_back": self.ui._get_back_stack(),
            }
        )
        ep_back = np.asarray(self.ui.ep_back_current) if self.ui.ep_back_current is not None else np.array([])
        context = prepare_design_cost_context(
            self.ui._get_materials(), self.ui._get_front_stack(), wls, targets,
            stack_back=back_stack, ep_back=ep_back, has_back_stack=has_back_stack, has_back_calc=has_back_calc,
            substrate_thickness_nm=design_substrate_thickness_nm(self.ui),
        )
        return context, has_back_stack

    def minimum_certificate(self, ep: Any) -> MinimumCertificate | None:
        """Is the design `ep` a local minimum of the window's merit? None where the question has no answer here."""
        from certus.core.certus_design_certificate import certify_local_minimum

        if ep is None:
            return None
        try:
            stack = self.ui._get_front_stack()
            if getattr(self.ui, "oblique_mode", False):
                return self._oblique_minimum_certificate(ep, stack)
            context = self._normal_cost_context()
            if context is None or len(ep) != len(stack) or len(stack) == 0:
                return None
            floors = self._min_layer_thickness([layer.mat for layer in stack])
            return certify_local_minimum(context, ep, optim_var_indices_from_stack(stack), floors)
        except (*NUMERICAL_FAULT_EXCEPTIONS, KeyError, TypeError, AttributeError, ValueError):
            logging.getLogger("CERTUS").debug("No minimum certificate", exc_info=True)
            return None

    def _oblique_minimum_certificate(self, ep: Any, stack: Any) -> MinimumCertificate | None:
        """The certificate at oblique incidence, from air (an immersed design is optimized on an equivalent problem)."""
        from certus.core.certus_design_certificate import MinimumCertificate, certify_oblique_local_minimum
        from certus.core.certus_design_immersion import AIR_INDEX, incident_index_of
        from certus.core.certus_design_oblique_configs import attach_precomputed_targets, build_oblique_configs

        targets = [t for t in self.ui._get_oblique_tgts() if t.valid()]
        if not targets or len(ep) != len(stack) or len(stack) == 0:
            return None
        if incident_index_of(self.ui) != AIR_INDEX:
            return MinimumCertificate(None, "the light must come from air")
        context, coated_back = self._cost_context(None)
        if context is None:
            return None
        configs = build_oblique_configs(context.wls, targets, context.n_sub, context.n_front)
        attach_precomputed_targets(
            configs, has_back_calc=context.has_back_calc, has_back_stack=coated_back, n_back_T=context.n_back,
            d_back=context.d_back, substrate_thickness_nm=context.substrate_thickness_nm)
        floors = self._min_layer_thickness([layer.mat for layer in stack])
        return certify_oblique_local_minimum(
            configs, context.has_back_calc, ep, optim_var_indices_from_stack(stack), floors)

    def _final_cleanup(self) -> int | None:
        """Clean the final design: each thin layer removed or raised to its floor, then a last polish.

        Owner's request of 2026-11-13, automatic. The thinnest variable layer under its floor (the window's
        `Min. Layer`, or the file's optical floor) is tried removed and raised, each polished, and the better is
        kept (certus/core/certus_design_final_cleanup.py); the design is then polished above its floors. Returns
        how many layers the design lost, or None when the cleanup does not run here: oblique incidence (its cost
        kernel is the normal-incidence one), `final_cleanup: false` in the file, or nothing to judge the design by.
        The caller then applies the 5 nm rule, so a thin layer never stays unnoticed.
        """
        if not self._optional_step("final_cleanup") or getattr(self.ui, "oblique_mode", False):
            return None
        state = self._save_table_state()
        ep0 = np.asarray(self.ui.ep_current, dtype=np.float64) if self.ui.ep_current is not None else np.zeros(0)
        if len(state) == 0 or len(ep0) != len(state):
            return None
        try:
            from certus.core.certus_design_final_cleanup import design_cost_factory, final_cleanup

            context = self._normal_cost_context()
            if context is None:
                return None
            names = [row["mat"] for row in state]
            floors = {name: float(self._min_layer_thickness([name])[0]) for name in set(names)}
            result = final_cleanup(
                names, ep0, [bool(row["var"]) for row in state], floors.__getitem__,
                design_cost_factory(context),
            )
        except (*NUMERICAL_FAULT_EXCEPTIONS, KeyError, TypeError, AttributeError, ValueError) as exc:
            self.ui.log(f"[FINAL CLEANUP] Not run ({type(exc).__name__}: {exc}); the 5 nm rule applies", "WARNING")
            return None

        def rmse(cost: float | None) -> str:
            return "n/a" if cost is None else f"{float(np.sqrt(max(cost, 0.0))):.6f}"

        for step in result.steps:
            other = (f"raised to its floor: {rmse(step.cost_raised)}" if step.action == "removed"
                     else f"removed: {rmse(step.cost_removed)}")
            kept = step.cost_removed if step.action == "removed" else step.cost_raised
            self.ui.log(
                f"[FINAL CLEANUP] {step.material} layer of {step.thickness:.2f} nm {step.action}: "
                f"RMSE {rmse(step.cost_before)} -> {rmse(kept)} ({other})",
                "INFO",
            )
        if result.kept_fixed:
            self.ui.log(
                f"[FINAL CLEANUP] Keeping {len(result.kept_fixed)} fixed layers under their floor: the operator fixed them",
                "WARNING",
            )
        removed = len(state) - len(result.materials)
        new_state = [dict(state[o], var=v) for o, v in zip(result.origin, result.var, strict=True)]
        if new_state != state:
            self._restore_table_state(new_state)
        # Same order as _revert_to_checkpoint: table, QWOT from the exact thicknesses, display, then ep_current.
        self.ui._update_qwot_from_ep(result.ep)
        self.ui._update_thickness_display()
        self.ui.ep_current = result.ep.copy()
        self.ui._use_exact_ep = True
        self.ui._update_layer_count()
        self.ui.orchestrator._target_layer_count = self.ui.front_table.rowCount()
        # The RMSE of THIS design: the topology may have changed, the earlier value would name another one.
        self.ui._workflow_best_rmse = float(np.sqrt(max(result.cost, 0.0)))
        self.ui.log(
            f"[FINAL CLEANUP] {len(state)} -> {len(result.materials)} layers, thinnest "
            f"{float(np.min(result.ep)):.2f} nm, RMSE {rmse(result.cost_start)} -> {rmse(result.cost)}",
            "SUCCESS",
        )
        return removed
