from __future__ import annotations

__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

from threading import Event
from typing import Any

import pandas as pd
from PyQt6.QtCore import pyqtSignal

from certus.spline.certus_index_spline_core import SplineOptConfig
from certus.ui.certus_index_spline_common import (
    SIO2_DEFAULT_RMSE_FIT_LAMBDA_ENABLED,
    SIO2_DEFAULT_RMSE_FIT_LAMBDA_HI_NM,
    SIO2_DEFAULT_RMSE_FIT_LAMBDA_LO_NM,
    _add_spectrum_thickness_badge,
    _ConfigBuilderMixin,
    _CorridorControlMixin,
    _CorridorExportMixin,
    _CorridorGenMixin,
    _CorridorWorkerMixin,
    _DataMixin,
    _ExcelExportMixin,
    _MeshOptimizationMixin,
    _PlotMixin,
    _RunMixin,
    _SettingsMixin,
    _smart_init_pw_nk_clipboard_df,
    _SmartInitDialogMixin,
    _UIBuilderMixin,
    _UIMixin,
    _worker_corridor_rmse_regular_grid,
)
from certus.ui.certus_index_spline_corridor_state import initial_corridor_state
from certus.ui.certus_index_spline_corridorui_mixin import CertusIndexSplineCorridorUIMixin
from certus.ui.certus_index_spline_eventsextras_mixin import CertusIndexSplineEventsExtrasMixin
from certus.ui.certus_index_spline_layoutextras_mixin import CertusIndexSplineLayoutExtrasMixin
from certus.ui.certus_index_spline_manualmesh_mixin import CertusIndexSplineManualMeshMixin
from certus.ui.certus_index_spline_smartinit_mixin import CertusIndexSplineSmartInitMixin
from certus.ui.certus_index_spline_spectrumui_mixin import CertusIndexSplineSpectrumUIMixin
from certus.ui.certus_index_spline_state_mixin import CertusIndexSplineStateMixin
from certus.ui.certus_ui import (
    CertusBaseApp,
    GenericWorker,
    apply_certus_theme,
    enable_file_drop,
    install_standard_shortcuts,
    open_documentation,
    open_dropped_file,
)
from certus.utils.certus_ux import build_premium_overrides


class CertusIndexSplineApp(  # type: ignore[misc]  # mixin bases infer differing attribute types for shared window fields
    _CorridorControlMixin,
    _SettingsMixin,
    _CorridorGenMixin,
    _DataMixin,
    _RunMixin,
    _CorridorExportMixin,
    _UIBuilderMixin,
    _PlotMixin,
    _CorridorWorkerMixin,
    _SmartInitDialogMixin,
    _ConfigBuilderMixin,
    _MeshOptimizationMixin,
    _ExcelExportMixin,
    CertusIndexSplineStateMixin,
    CertusIndexSplineSmartInitMixin,
    CertusIndexSplineManualMeshMixin,
    CertusIndexSplineCorridorUIMixin,
    CertusIndexSplineSpectrumUIMixin,
    CertusIndexSplineLayoutExtrasMixin,
    CertusIndexSplineEventsExtrasMixin,
    CertusBaseApp,
):
    """CERTUS application to optimize spline parameters for a given substrate index model."""

    APP_NAME = "CERTUS_INDEX_SPLINE"
    APP_TITLE = "Index Spline Optimization"
    # What an empty plot says at opening (U10, constat C1; CertusEmptyStateMixin).
    _EMPTY_PLOT_HINT = ('line-chart', 'No spectrum loaded', 'Step 1: load a measured spectrum. Then press Run Optimization (F5).')
    DEFAULT_WIDTH = 1380
    DEFAULT_HEIGHT = 650
    MIN_WIDTH = 1100
    MIN_HEIGHT = 200

    smart_preview_requested = pyqtSignal(object)  # type: ignore[call-arg]

    def __init__(self) -> None:

        super().__init__()

        # The corridor state, whole and at its defaults, before anything can read it (the table of corridor_state).
        for name, value in initial_corridor_state().items():
            setattr(self, name, value)

        self._setup_logger(self.APP_NAME)

        self._log_prog_last: int = -1

        self._prog_ui_last: int = 0

        self._last_live_log_mono: float = 0.0

        self._live_best_detail_log_mono: float = 0.0

        self.df: pd.DataFrame | None = None

        self_any: Any = self

        self_any._worker = None

        self._stop_event = Event()

        self_any._last_result = None

        self_any._last_worker_result = None

        self._corridor_rmse_base_snapshot: dict | None = None

        self_any._last_run_cfg = None

        self._worker_role: str = "idle"

        self._best_live_rmse: float = float("inf")

        self_any._best_live_result = None

        self._corridor_rmse_manual_active: bool = False

        self._corridor_rmse_manual_lo: float = float("nan")

        self._corridor_rmse_manual_hi: float = float("nan")

        self._corridor_rmse_manual_slider_scale: int = 100

        self._last_spectrum_path: str = ""

        self._pending_auto_best_adaptive: dict[str, Any] | None = None

        self._auto_best_local_warm: dict[str, Any] | None = None

        self._auto_best_force_smart_init: bool = False

        self._auto_best_two_stage_refine: bool = False

        self_any._auto_best_second_stage_pending = None
        self._corridor_auto_refine_plan: dict[str, Any] | None = None

        self_any._preview_wait_event = None

        self._rmse_fit_lambda_enabled: bool = SIO2_DEFAULT_RMSE_FIT_LAMBDA_ENABLED

        self._rmse_fit_lambda_lo: float = SIO2_DEFAULT_RMSE_FIT_LAMBDA_LO_NM

        self._rmse_fit_lambda_hi: float = SIO2_DEFAULT_RMSE_FIT_LAMBDA_HI_NM

        self._rmse_fit_lambda_lo_default: float = SIO2_DEFAULT_RMSE_FIT_LAMBDA_LO_NM

        self._rmse_fit_lambda_hi_default: float = SIO2_DEFAULT_RMSE_FIT_LAMBDA_HI_NM

        self._rmse_fit_overlay_items: list[Any] = []

        self._simple_auto_uncertainty: bool = True

        self._build_ui()

        install_standard_shortcuts(
            self,
            save=getattr(self, "save_config", None),
            load=lambda: self._on_load(),
            export=getattr(self, "export_excel", None),
            run=getattr(self, "_on_run", None),
            stop=getattr(self, "_on_stop", None),
            help=lambda: open_documentation("CERTUS_INDEX_SPLINE"),
            zoom_in=getattr(self, "zoom_in_ui", None),
            zoom_out=getattr(self, "zoom_out_ui", None),
            reset_zoom=getattr(self, "reset_ui_zoom", None),
        )

        def _on_spectrum_drop(paths) -> None:
            if paths:
                open_dropped_file(self, paths[0], self._on_load)

        enable_file_drop(self, _on_spectrum_drop, extensions=("csv", "xlsx", "xls", "txt"))

        self._restore_simple_auto_uncertainty_pref()

        self._restore_spectrum_fit_settings()

        self._restore_splitter_states()

        self._maybe_apply_uncertainty_defaults_migrated()

        self._refresh_corridors_gui_state_labels()

        self._update_epured_visibility()

        self._wire_spectrum_fit_settings_persistence()

        self._persist_spectrum_fit_settings()

        self.smart_preview_requested.connect(self._on_smart_preview_requested)

        apply_certus_theme(
            self,
            overrides=f"""
            {build_premium_overrides()}
            """,
            plots=[
                self.plot_T,
                self.plot_n,
                self.plot_k,
                self.plot_n_corridor,
                self.plot_k_corridor,
                self.plot_corridor_rmse_d,
            ],
        )

        self._finalize_init()
        self.mark_config_saved()


def main():
    import sys

    from certus.ui.certus_ui import init_certus_app

    app = init_certus_app()
    certus_app = CertusIndexSplineApp()
    certus_app.show()

    try:
        sys.exit(app.exec())
    except Exception as e:
        import traceback
        print(f"Exception during execution: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    main()
