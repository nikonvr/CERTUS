from typing import TYPE_CHECKING, Any

from certus.core.certus_strat_config import precompute_clues_and_matrices
from certus.core.certus_strat_core import generate_excel_report
from certus.core.certus_strat_robustness import run_final_simulation_block
from certus.utils.certus_exclusions import filter_params_for_serialization
from certus.utils.certus_strat_service import calculate_nominal_properties, extract_best_rmse

if TYPE_CHECKING:
    from certus.workers.certus_strat_workers import WorkerThread


class ExternalEvaluationStrategy:
    def execute(self, worker: WorkerThread) -> None:

        params: Any = worker.params
        params["logger"].info("--- STEP 33: EXTERNAL STRATEGIES SIMULATION ---")

        loaded_strategies = params.get("loaded_strategies", [])

        if not loaded_strategies:
            raise ValueError("No strategies loaded in params['loaded_strategies']")

        opti_results: Any = worker.opti_results
        if not opti_results:
            nominal_results = getattr(worker, "nominal_results", None)
            if nominal_results is None:
                nominal_results, _ = calculate_nominal_properties(params)

            p_thick_nominal = nominal_results["physical_thicknesses_nominal"]

            clues_at_wl, nominal_matrix_cache, all_wls = precompute_clues_and_matrices(
                params, p_thick_nominal, params["logger"]
            )

            opti_results = {
                "p_thick_nominal": p_thick_nominal,
                "clues_at_wl": clues_at_wl,
                "nominal_matrix_cache": nominal_matrix_cache,
                "all_wls": all_wls,
            }
            worker.opti_results = opti_results

        sim_context = opti_results.copy()

        sim_context["all_strategies"] = loaded_strategies

        num_runs = int(params.get("robustness_num_runs", 150))

        params["logger"].info(f"🚀 Simulating {len(loaded_strategies)} external strategies ({num_runs} runs)...")

        final_results = run_final_simulation_block(sim_context, params, num_runs)

        if "all_strategies_results" in final_results:
            worker.signals.show_strategies_table.emit(final_results["all_strategies_results"])

        if params.get("export_excel", True):
            # SAFETY — reuse cached nominal properties to avoid redundant calculation
            nominal_results = getattr(worker, "nominal_results", None)
            if nominal_results is None:
                nominal_results, _ = calculate_nominal_properties(params)

            excel_data = generate_excel_report(nominal_results, sim_context, final_results, params)

            # Keep signal contract (excel_data, metadata).

            best_rmse = extract_best_rmse(final_results.get("all_strategies_results", []))
            worker.logger.info("STRAT Export (Simulation): Extracted best RMSE %f from strategies results", best_rmse)

            metadata = {
                "rmse": best_rmse,
                "strategies_count": len(final_results.get("all_strategies_results", [])),
                "params": filter_params_for_serialization(params),
            }

            worker.signals.excel_ready.emit(excel_data, metadata)

        if params.get("show_plots", True):
            if "all_strategies_results" in final_results:
                heatmap_data = opti_results.get("raw_results_thickness", None)

                strat_data = {
                    "strategies": final_results["all_strategies_results"],
                    "p_thick_nominal": opti_results["p_thick_nominal"],
                    "heatmap_data": heatmap_data,
                }

                worker.signals.plot.emit(strat_data, "block_assignments")
