from __future__ import annotations

import functools
import logging
from typing import Any, cast

import numpy as np
import pyqtgraph as pg

from certus.core.certus_core import (
    CFG,
)
from certus.core.certus_design_worker_utils import design_substrate_thickness_nm
from certus.ui.certus_overview_tab import CertusKpiBanner, build_synthesis_tab
from certus.ui.certus_qt_widgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QColor,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QKeySequence,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QShortcut,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    Qt,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from certus.ui.certus_re_plots_mixin import CertusREPlotsMixin
from certus.ui.certus_re_ui import CertusREResultsDialog
from certus.ui.certus_ui import (
    CertusCard,
    CertusCollapsible,
    CertusScientificPlot,
    CertusStatusPill,
    CertusTheme,
    CertusThemeToggle,
    EnhancedProgressWidget,
    ExcelTableWidget,
    FlashyCard,
    WelcomeGuideWidget,
    attach_excel_clipboard_context_menu,
    create_flashy_grid,
    create_header_logo_widget,
    create_styled_button,
    create_top_actions_bar,
    enable_file_drop,
    install_standard_shortcuts,
    open_dropped_file,
    set_certus_window_icon,
    wrap_scientific_plot_with_toolbar,
)
from certus.ui.certus_ui_utils import notify
from certus.ui.certus_ui_widgets_factory import create_workflow_hint
from certus.utils.certus_re_helpers import (
    RE_GUI_DEFAULT_BEAM_APERTURE_DEG,
    RE_SPLINE_NODE2_DEFAULT_NM,
    _re_calc_spectrum_for_config,
    _re_p4_ap_staircase_polyline,
    _re_p4_kwargs_from_opt_result,
    _re_p4_sort_knot_pairs,
    re_apply_re_index_model,
    re_delta_qwot_per_layer,
    re_interp_delta_knots_clamped,
    re_knots_wavelengths,
)
from certus.utils.certus_re_math import re_substrate_cauchy_n_re_from_theta
from certus.utils.certus_ux import OBJ, Typography, build_premium_overrides
from certus_physics import (
    calc_spectrum_front_wrapper,
    calc_spectrum_full_exact_wrapper,
)

calc_spectrum_front = calc_spectrum_front_wrapper
calc_spectrum_full_exact = calc_spectrum_full_exact_wrapper


class CertusRELayoutMixin(CertusREPlotsMixin):
    """CertusRELayoutMixin for CERTUS_RE."""

    def _get_default_splitter_sizes(self) -> list[int]:
        """RE specific splitter sizes."""

        return [500, 1400]

    def _build_left_panel(self) -> QWidget:
        """Left panel: RE workflow, options, Excel data, display, actions."""

        left_panel = QWidget()

        left_panel.setMinimumWidth(300)

        left_panel.setObjectName("LeftPanel")

        left_layout = QVBoxLayout(left_panel)

        left_layout.setSpacing(0)

        left_layout.setContentsMargins(0, 0, 0, 0)

        header_widget = create_header_logo_widget(
            "RE",
            self.APP_TITLE,
            logo_width=176,
            module_name="CERTUS_RE",
        )

        self.btn_theme = CertusThemeToggle(header_widget)

        cast("Any", header_widget.layout()).addWidget(self.btn_theme)

        left_layout.addWidget(header_widget)

        action_bar = create_top_actions_bar(
            self,
            None,
            None,
            self.export_excel,
            self.open_help,
            action_tooltips={
                "Export": (
                    "Excel snapshot: materials, stack thicknesses, targets (oblique columns if RE/oblique), "
                    "and last evaluated spectrum (R+T columns per angle/pol when available). "
                    "For full target-vs-theory tables after a fit, use the dedicated RE export action if present."
                ),
                "Help": "Open pages/CERTUS_RE.html in the default browser (CERTUS-RE scientific datasheet).",
            },
        )

        left_layout.addWidget(action_bar)

        scroll = QScrollArea()

        scroll.setWidgetResizable(True)

        scroll.setFrameShape(QFrame.Shape.NoFrame)

        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        scroll_content = QWidget()

        scroll_layout = QVBoxLayout(scroll_content)

        scroll_layout.setContentsMargins(0, 0, 4, 0)

        scroll_layout.setSpacing(12)

        workflow_card = CertusCard("Workflow")

        workflow_hint = create_workflow_hint(['Load workbook', 'Evaluate spectrum', 'Run RE', 'Inspect results'])

        workflow_card.body.addWidget(workflow_hint)

        scroll_layout.addWidget(workflow_card)

        re_workflow_widget = self._build_re_workflow_group()

        re_options_widget = self._build_re_options_group()

        re_excel_widget = self._build_re_excel_data_group()

        display_widget = self._build_display_group()

        self._init_re_calc_param_widgets()

        refine_widget = self._build_refine_group()

        scroll_layout.addWidget(CertusCollapsible("1  RE workflow", re_workflow_widget, expanded=True))

        scroll_layout.addWidget(CertusCollapsible("2  Options", re_options_widget, expanded=True))

        scroll_layout.addWidget(CertusCollapsible("3  Excel data", re_excel_widget, expanded=True))

        scroll_layout.addWidget(CertusCollapsible("4  Display", display_widget, expanded=False))

        scroll_layout.addWidget(CertusCollapsible("5  Refinement", refine_widget, expanded=True))

        actions_wrap = CertusCard("Actions")

        actions_wrap.body.setContentsMargins(10, 8, 10, 10)

        actions_wrap.body.setSpacing(12)

        actions_wrap.body.addLayout(self._build_action_buttons())

        scroll_layout.addWidget(actions_wrap)

        scroll_layout.addStretch()

        scroll.setWidget(scroll_content)

        left_layout.addWidget(scroll, 1)

        try:
            from certus.ui.certus_animations import fade_in

            fade_in(actions_wrap, duration_ms=200)
        except ImportError:
            pass

        return left_panel

    def _apply_theme(self):
        """Apply Certus theme dynamically"""

        self._apply_certus_compact_theme(
            plots=[
                getattr(self, "spectrum_plot", None),
                getattr(self, "profile_plot", None),
                getattr(self, "nk_plot", None),
            ]
        )

        self.setStyleSheet(self.styleSheet() + "\n" + build_premium_overrides())

    def _build_re_workflow_group(self) -> CertusCard:
        """Main RE steps: load Excel then optimize."""

        c = CertusCard("RE workflow")

        lay = c.body

        lay.setSpacing(12)

        btn_lay = QHBoxLayout()

        btn_lay.setContentsMargins(0, 0, 0, 0)

        btn_lay.setSpacing(12)

        self.load_re_btn = QPushButton(" Load RE file (Excel)")
        self.load_re_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.load_re_btn.setToolTip("Select and load a previously saved R/E inversion file.")

        self.load_re_btn.clicked.connect(self.load_reverse_engineering)

        self.load_re_btn.setFixedHeight(32)

        btn_lay.addWidget(self.load_re_btn)

        self.launch_re_btn = QPushButton(" Run RE")
        self.launch_re_btn.setObjectName(OBJ.PRIMARY_BUTTON)
        self.launch_re_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.launch_re_btn.setToolTip("Run the R/E inversion process on current targets.")

        self.launch_re_btn.clicked.connect(self.launch_re)

        self.launch_re_btn.setFixedHeight(32)

        self.launch_re_btn.setEnabled(False)

        btn_lay.addWidget(self.launch_re_btn)

        lay.addLayout(btn_lay)

        self.display_re_results_btn = QPushButton(" Display results")
        self.display_re_results_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.display_re_results_btn.setToolTip(
            "Reopen the results table from the last Run RE (QWOT, DeltaQWOT, splines DeltaRe, RMSE, exports...)."
        )

        self.display_re_results_btn.setEnabled(False)

        self.display_re_results_btn.clicked.connect(self._on_display_re_results_clicked)

        lay.addWidget(self.display_re_results_btn)

        return c

    def _build_re_options_group(self) -> CertusCard:
        """RE speed preset (Slow / Medium / Fast)  other hyperparameters are internal."""

        c = CertusCard("RE optimization")

        lay = c.body

        lay.setSpacing(12)

        hint = QLabel(
            "Modes run from <b>Slow</b> (largest budget, best minimum) to <b>Fast</b> (quick run). "
            "Hover a mode for its budget."
        )

        hint.setWordWrap(True)

        hint.setStyleSheet(f"color: {CertusTheme.TEXT_SUB}; font-size: {Typography.BODY}pt;")

        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addWidget(QLabel("Mode :"))
        _re_speed_btn_group = QButtonGroup(cast("Any", self))
        self.re_speed_slow_radio = QRadioButton("Slow")
        self.re_speed_slow_radio.setToolTip("Multistarts ×4, top-K 5, shakes 8, increased P1/2a/2b iterations.")
        self.re_speed_medium_radio = QRadioButton("Medium")

        self.re_speed_medium_radio.setToolTip(
            "Matches optimal batch defaults (multistarts 2, top-K 3, shakes 4, maxiter 85/45/110)."
        )

        self.re_speed_fast_radio = QRadioButton("Fast")

        self.re_speed_fast_radio.setToolTip(
            "Single multistart, top-K 1, no shakes, reduced iterations — good for a first try."
        )

        self.re_speed_medium_radio.setChecked(True)

        for rb in (
            self.re_speed_slow_radio,
            self.re_speed_medium_radio,
            self.re_speed_fast_radio,
        ):
            _re_speed_btn_group.addButton(rb)

            row.addWidget(rb)

        row.addStretch()

        lay.addLayout(row)

        # Short label, full explanation in the tooltip: at 533 px this single
        # caption used to dictate the whole control panel's width.
        self.re_qwot_penalty_chk = QCheckBox("QWOT penalty")
        self.re_qwot_penalty_chk.setChecked(bool(self.cfg.get("re_enable_qwot_penalty", True)))
        self.re_qwot_penalty_chk.setToolTip(
            "ON: displayed RMSE_facade = sqrt(RMSE_sp2 + alpha·RMSE_QWOT2) (alpha varies by phase). "
            "The solver minimizes TRF_RMS(r) (see iter logs). OFF: RMSE_facade = RMSE_sp."
        )
        self.re_qwot_penalty_chk.stateChanged.connect(self._on_re_qwot_penalty_changed)
        self.cfg["re_enable_qwot_penalty"] = bool(self.re_qwot_penalty_chk.isChecked())
        lay.addWidget(self.re_qwot_penalty_chk)
        self._build_re_aperture_choice(lay)
        self.cfg["re_beam_aperture_deg"] = float(RE_GUI_DEFAULT_BEAM_APERTURE_DEG)
        return c

    def _on_re_qwot_penalty_changed(self, state: int) -> None:
        self.cfg["re_enable_qwot_penalty"] = bool(state)

    def _build_re_excel_data_group(self) -> CertusCard:
        """Indices + lambda₀ / back face: all from the RE Excel file."""
        c = CertusCard("Data from Excel")
        lay = c.body
        lay.setSpacing(12)
        lbl_idx = QLabel("<b>Optical indices</b> — H, L and substrate: 'index' sheet (n(λ), k(λ) tables).")
        lbl_idx.setWordWrap(True)
        lbl_idx.setStyleSheet(f"color: {CertusTheme.TEXT_SUB}; font-size: {Typography.BODY}pt;")
        lay.addWidget(lbl_idx)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        lay.addWidget(sep)
        sub = QLabel("<b>Design and measurement reference</b>")
        sub.setStyleSheet(f"color: {CertusTheme.TEXT_MAIN}; font-size: {Typography.BODY}pt;")
        lay.addWidget(sub)
        self._re_readout_lambda_lbl = QLabel()
        self._re_readout_lambda_lbl.setWordWrap(True)
        self._re_readout_lambda_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._re_readout_lambda_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._re_readout_backside_lbl = QLabel()
        self._re_readout_backside_lbl.setWordWrap(True)

        self._re_readout_backside_lbl.setTextFormat(Qt.TextFormat.RichText)

        self._re_readout_backside_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        lay.addWidget(self._re_readout_lambda_lbl)

        lay.addWidget(self._re_readout_backside_lbl)

        # Chantier 47: the thickness of the substrate, the plate an absorbing substrate (k > 0) is with the back face
        sub_t_row = QHBoxLayout()
        sub_t_row.setContentsMargins(0, 0, 0, 0)
        self.sub_thickness_mm_spin = QDoubleSpinBox()
        self.sub_thickness_mm_spin.setRange(0.001, 100.0)
        self.sub_thickness_mm_spin.setDecimals(3)
        self.sub_thickness_mm_spin.setSingleStep(0.1)
        self.sub_thickness_mm_spin.setValue(1.0)
        self.sub_thickness_mm_spin.setSuffix(" mm")
        self.sub_thickness_mm_spin.setToolTip(
            "Substrate thickness, used with the back face when the substrate absorbs (k > 0): the light loses part of "
            "its flux on each pass. No effect on a substrate with k = 0."
        )
        sub_t_row.addWidget(QLabel("substrate thickness:"))
        sub_t_row.addWidget(self.sub_thickness_mm_spin)
        sub_t_row.addStretch()
        lay.addLayout(sub_t_row)

        fit_label = QLabel("RE fit λ window:")
        lay.addWidget(fit_label)

        fit_row = QHBoxLayout()
        fit_row.setContentsMargins(0, 0, 0, 0)
        fit_row.setSpacing(8)

        self.re_fit_lambda_min_spin = QDoubleSpinBox()
        self.re_fit_lambda_min_spin.setRange(200.0, 20000.0)
        self.re_fit_lambda_min_spin.setDecimals(1)
        self.re_fit_lambda_min_spin.setSingleStep(10.0)
        self.re_fit_lambda_min_spin.setSuffix(" nm")
        self.re_fit_lambda_min_spin.setToolTip("Ignore all RE measurement points with λ below this minimum.")
        self.re_fit_lambda_min_spin.valueChanged.connect(self._on_re_fit_window_changed)
        fit_row.addWidget(self.re_fit_lambda_min_spin)

        fit_row.addWidget(QLabel("->"))

        self.re_fit_lambda_max_spin = QDoubleSpinBox()
        self.re_fit_lambda_max_spin.setRange(200.0, 20000.0)
        self.re_fit_lambda_max_spin.setDecimals(1)
        self.re_fit_lambda_max_spin.setSingleStep(10.0)
        self.re_fit_lambda_max_spin.setSuffix(" nm")
        self.re_fit_lambda_max_spin.setToolTip("Ignore all RE measurement points with λ above this maximum.")
        self.re_fit_lambda_max_spin.valueChanged.connect(self._on_re_fit_window_changed)
        fit_row.addWidget(self.re_fit_lambda_max_spin)

        fit_row.addStretch()

        lay.addLayout(fit_row)

        self._clear_re_excel_readout_ui()

        return c

    def _build_display_group(self) -> CertusCard:
        """Spectrum plot display options."""

        c = CertusCard("Display")

        lay = c.body

        self.auto_scale_y_check = QCheckBox("Auto Y scale (spectrum)")

        self.auto_scale_y_check.setChecked(True)

        self.auto_scale_y_check.setToolTip("Adjust spectrum Y axis to the range of displayed curves.")

        self.auto_scale_y_check.stateChanged.connect(self._on_update_spectrum_y_scale_signal)

        lay.addWidget(self.auto_scale_y_check)

        return c

    def _init_re_calc_param_widgets(self) -> None:
        """lambda0 and substrate back face: same fields as elsewhere, but hidden here

        (duplicate of "Data from Excel"  values read / locked from the workbook)."""

        if hasattr(self, "l0_spin"):
            return

        self.l0_spin = QDoubleSpinBox(cast("Any", self))
        self.l0_spin.setRange(200, 20000)
        self.l0_spin.setValue(CFG.DEFAULT_L0)
        self.l0_spin.setDecimals(1)
        self.l0_spin.setSuffix(" nm")
        self.l0_spin.valueChanged.connect(self._on_schedule_eval_signal)
        self.l0_spin.valueChanged.connect(self._on_l0_changed_refresh_front_table)
        self.l0_spin.valueChanged.connect(self._on_l0_changed_update_substrate_info)
        self.l0_spin.setToolTip(
            "λ₀ (nm) after loading RE, fixed by the <b>design</b> sheet (see Excel box above)."
        )
        self.l0_spin.setVisible(False)
        self.back_check = QCheckBox(cast("Any", self))
        self.back_check.setText("Substrate back face (Fresnel)")
        self.back_check.setToolTip("Back side substrate after RE loading, fixed by <b>measurement</b> headers.")
        self.back_check.stateChanged.connect(self._on_schedule_eval_instant_signal)
        self.back_check.setVisible(False)

    def _build_refine_group(self) -> CertusCard:
        """Options to refine or fix optical material indices during Reverse Engineering."""

        c = CertusCard("Index Refinement (Degrees of Freedom)")

        lay = c.body

        def _add_check(k: str, title: str, tooltip: str) -> QCheckBox:

            chk = QCheckBox(title)

            chk.setChecked(bool(self.cfg.get(k, False)))

            chk.setToolTip(tooltip)

            def _update_cfg_from_state(state: int, *, cfg_key=k) -> None:
                self.cfg.update({cfg_key: bool(state)})

            chk.stateChanged.connect(_update_cfg_from_state)

            lay.addWidget(chk)

            return chk

        self.sub_refine_check = _add_check(
            "re_phase2b_substrate_cauchy",
            "Refine Substrate Index (Cauchy)",
            "Refine substrate Cauchy parameters if a Cauchy model is available.",
        )

        self.h_refine_check = _add_check(
            "re_refine_h", "Refine Material 1 Index (H)", "Enable B-Spline refinement for the high-index material."
        )

        self.l_refine_check = _add_check(
            "re_refine_l", "Refine Material 2 Index (L)", "Enable B-Spline refinement for the low-index material."
        )

        return c

    def _build_action_buttons(self) -> QGridLayout:
        """Four actions in 2x2 grid."""

        g = QGridLayout()

        g.setHorizontalSpacing(12)

        g.setVerticalSpacing(12)

        # Evaluate

        self.eval_btn = QPushButton("Evaluate")
        self.eval_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.eval_btn.setToolTip("Compute RMSE and spectral curves for current stack (Ctrl+E)")

        self.eval_btn.setEnabled(False)

        self.eval_btn.clicked.connect(functools.partial(self._schedule_eval, True))

        g.addWidget(self.eval_btn, 0, 0)

        # Stop (evaluation or RE in progress)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName(OBJ.DANGER_BUTTON)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.stop_btn.setToolTip("Stop spectral evaluation or RE optimization in progress.")

        self.stop_btn.clicked.connect(self.stop_optim)

        g.addWidget(self.stop_btn, 0, 1)

        # Stack Info Button

        self.substrate_info_btn = QPushButton(" Stack Info")

        self.substrate_info_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.substrate_info_btn.setToolTip("Substrate summary and stack structure in QWOT in a separate window.")

        self.substrate_info_btn.clicked.connect(self._show_substrate_info_window)

        g.addWidget(self.substrate_info_btn, 1, 0)

        # Clear / Reset (use app's full reset: tables, state, plots, then _load_defaults)

        from certus.utils.certus_reset_framework import create_reset_button

        self.clear_btn = create_reset_button(self, use_app_reset=True)

        g.addWidget(self.clear_btn, 1, 1)

        g.setColumnStretch(0, 1)

        g.setColumnStretch(1, 1)

        return g

    def _build_right_panel(self):
        """Constructs right panel with visualization and tables"""

        right_panel = QWidget()

        right_layout = QVBoxLayout(right_panel)

        right_layout.setContentsMargins(0, 0, 0, 0)

        right_layout.setSpacing(0)

        right_splitter = QSplitter(Qt.Orientation.Vertical)

        # Visualization Area

        self.viz_stack = QStackedWidget()

        self.viz_stack.addWidget(WelcomeGuideWidget("CERTUS_RE"))

        viz_container = QWidget()

        v_lay = QVBoxLayout(viz_container)

        self.plot_tabs = QTabWidget()

        # Y Label dynamically updated

        self.spectrum_plot = CertusScientificPlot(self, "Spectrum", "Transmission", "lambda (nm)")

        # Init X scale (def: 380-780nm)

        self.spectrum_plot.setXRange(200, 3000, 0)

        self.spectrum_plot.plotItem.enableAutoRange(y=True)

        self.profile_plot = CertusScientificPlot(self, "Refractive Index Profile", "n", "z (nm)")

        self.nk_plot = CertusScientificPlot(self, "Dispersion n(lambda)", "n", "lambda (nm)")

        # Buttons to detach plots

        plot_header = QWidget()

        plot_header.setStyleSheet(f"background: {CertusTheme.SURFACE}; border-bottom: 1px solid {CertusTheme.BORDER};")

        plot_header_layout = QHBoxLayout(plot_header)

        plot_header_layout.setContentsMargins(6, 2, 6, 2)

        plot_header_layout.setSpacing(10)

        detach_btn = create_styled_button("⬡  Detach plot", "secondary")

        detach_btn.setToolTip("Open the current plot tab in a separate window.")

        detach_btn.clicked.connect(self.detach_current_plot)

        plot_header_layout.addWidget(detach_btn)

        plot_hint = QLabel(
            f'<span style="color:{CertusTheme.TEXT_SUB}; font-size: {Typography.BODY}pt;">'
            "RE load, run, and optimization options: left panel."
            "</span>"
        )

        plot_hint.setWordWrap(True)

        plot_header_layout.addWidget(plot_hint, 1)

        plot_container = QWidget()

        plot_container_layout = QVBoxLayout(plot_container)

        plot_container_layout.setContentsMargins(0, 0, 0, 0)

        plot_container_layout.addWidget(plot_header)

        plot_container_layout.addWidget(self.plot_tabs)

        # Synthesis tab first (matching DESIGN / INDEX / METAL style)
        self.kpi_banner = CertusKpiBanner(
            [
                ("rmse", "RMSE"),
                ("layers", "LAYERS"),
                ("thickness", "TOTAL THICKNESS"),
                ("status", "STATUS"),
            ]
        )
        self.plot_tabs.addTab(
            build_synthesis_tab(
                self.kpi_banner,
                "Reverse engineering synthesis — figures refresh after each evaluation.",
            ),
            "✦ Synthesis",
        )

        self.plot_tabs.addTab(self.spectrum_plot, "Spectrum (T)")

        self.plot_tabs.addTab(self.profile_plot, "Index profile")

        self.plot_tabs.addTab(self.nk_plot, "n(λ)")

        c1 = FlashyCard(
            "Excel workbook",
            "Measurement, design, and index sheets\nwith tabulated n(lambda), k(lambda)",
            icon="",
        )

        c2 = FlashyCard(
            "Spectral evaluation",
            "Target vs model display\nRMSE before RE optimization",
            icon="",
        )

        c3 = FlashyCard(
            "Reverse engineering",
            "Two-phase fit: thicknesses\nthen DeltaRe drift on H, L",
            icon="",
        )

        c4 = FlashyCard(
            "Reports",
            "Excel / HTML export\nstack and spectrum",
            icon="",
        )

        self.perf_tab = create_flashy_grid([c1, c2, c3, c4])
        # "Why CERTUS-RE?" marketing content moved out of scientific plot tabs (Option A)

        v_lay.addWidget(plot_container)

        self.viz_stack.addWidget(viz_container)

        right_splitter.addWidget(self.viz_stack)

        # Table Area

        bottom_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.bottom_splitter = bottom_splitter

        bottom_splitter.addWidget(self._build_front_table_widget())

        bottom_splitter.addWidget(self._build_target_table_widget())

        bottom_splitter.setStretchFactor(0, 2)

        bottom_splitter.setStretchFactor(1, 3)

        bottom_splitter.setSizes([440, 560])

        right_splitter.addWidget(bottom_splitter)

        right_splitter.setSizes([620, 320])

        right_layout.addWidget(right_splitter)

        # Log Container

        self.log_container = self._build_log_container()

        self.log_container.setVisible(False)  # Start hidden

        right_layout.addWidget(self.log_container)

        # Show spectral window by default
        self.viz_stack.setCurrentIndex(1)

        return right_panel

    def _build_front_table_widget(self) -> QWidget:
        """Front stack table (loaded from Excel or edited manually)."""

        self.front_tabs = QTabWidget()

        self.front_tabs.setMaximumWidth(580)

        # Tab 1: Front Structure

        self.front_container = QWidget()

        f_lay = QVBoxLayout(self.front_container)

        f_head = QHBoxLayout()

        f_head.addWidget(QLabel("<b>Stack (front face)</b>"))

        self.layer_count_label = QLabel("0 layers")

        f_head.addStretch()

        self.detach_btn = QPushButton("Detach")

        self.detach_btn.setObjectName(OBJ.GHOST_BUTTON)

        self.detach_btn.setToolTip("Open the front layer table in a separate floating window.")

        self.detach_btn.clicked.connect(self.detach_front_table)

        f_head.addWidget(self.detach_btn)

        f_head.addWidget(self.layer_count_label)

        f_lay.addLayout(f_head)

        self.front_table = ExcelTableWidget()
        # Row order IS the layer order here: certus_re_table_mixin writes the
        # fitted thicknesses back by row index. Sorting would silently describe
        # a different stack than the one on screen.
        self.front_table.certus_lock_row_order()
        self.front_table.setColumnCount(5)

        self.front_table.setRowCount(0)

        self.front_table.setHorizontalHeaderLabels(["#", "Mat", "n@λ₀", "QWOT", "Thick(nm)"])

        header = cast("Any", self.front_table.horizontalHeader())

        self.front_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        self.front_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)

        for idx, width in enumerate((26, 52, 54, 72, 78)):
            header.resizeSection(idx, width)

        cast("Any", self.front_table.verticalHeader()).setVisible(False)

        self.front_table.setAlternatingRowColors(True)

        table_font = self.front_table.font()

        if table_font.pointSize() > 0:
            table_font.setPointSize(max(8, table_font.pointSize() - 1))

            self.front_table.setFont(table_font)

        f_lay.addWidget(self.front_table)

        # Install event filter for Excel copy/paste

        self.front_table.installEventFilter(cast("Any", self))

        # No Add/Remove/Undo here: reserved for CERTUS_DESIGN (stack edited via Excel / RE file).

        self.front_tabs.addTab(self.front_container, "Layers")

        return self.front_tabs

    def _build_target_table_widget(self) -> QWidget:
        """Constructs spectral targets table widget"""

        tgt_widget = QWidget()

        t_lay = QVBoxLayout(tgt_widget)

        t_lay.addWidget(QLabel("<b>Spectral targets</b>"))

        # Table with adaptive columns by mode

        self.target_table = ExcelTableWidget()
        # Every cell here is a widget (certus_re_table_mixin.py:474-578: checkbox,
        # combos, spinboxes). Qt does not move cell widgets when sorting, so a
        # sort would pair one target's widgets with another target's data.
        self.target_table.certus_lock_row_order()

        self.target_table.setColumnCount(6)

        self.target_table.setRowCount(0)

        self._update_target_table_headers()

        cast("Any", self.target_table.horizontalHeader()).setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self.target_table.setAlternatingRowColors(True)

        t_lay.addWidget(self.target_table)

        return tgt_widget

    def _build_status_bar(self):
        """Constructs status bar"""

        self.status_bar = QStatusBar()

        self.setStatusBar(self.status_bar)

        self.status_bar.setStyleSheet(CertusTheme.get_status_bar_stylesheet())

        self.best_rmse_label = QLabel("Best RMSE:  N/A")

        self.best_rmse_label.setStyleSheet(
            f"color: {CertusTheme.PRIMARY}; font-weight: bold; padding-left: 15px; padding-right: 15px;"
        )

        self.zoom_label = self._zoom_status_label = QLabel("Zoom 100%")  # the one scale label, the base class updates it too
        self.zoom_label.setStyleSheet(
            f"color: {CertusTheme.TEXT_SUB}; font-weight: 600; padding-left: 10px; padding-right: 10px;"
        )

        self.status_label = CertusStatusPill("Ready", "ready")

        self.stats_label = QLabel("Evals: 0")

        self.stats_label.setStyleSheet(
            f"QLabel {{ color: {CertusTheme.TEXT_MAIN}; font-weight: bold; font-size: {Typography.H3}pt; padding: 2px 8px; background-color: transparent; }}"
        )

        self.progress_widget = EnhancedProgressWidget()

        self.log_btn = QPushButton("Show Details")

        self.log_btn.setObjectName(OBJ.GHOST_BUTTON)

        self.log_btn.setToolTip("Toggle log panel and detail view.")

        self.log_btn.setCheckable(True)

        self.log_btn.setChecked(False)

        self.log_btn.clicked.connect(self.toggle_logs)

        self.log_btn.setStyleSheet(f"font-size: {Typography.BODY}pt; padding: 2px 8px;")

        self.status_bar.addWidget(self.log_btn)

        self.status_bar.addWidget(self.status_label)

        self.status_bar.addPermanentWidget(self.zoom_label)

        self.status_bar.addPermanentWidget(self.stats_label)

        self.status_bar.addPermanentWidget(self.best_rmse_label)

        self.status_bar.addPermanentWidget(self.progress_widget)

    def _setup_shortcuts(self):
        """Configures keyboard shortcuts"""

        # RE reads Ctrl+E as "evaluate", like DESIGN, and that predates the
        # suite-wide map where Ctrl+E means "export". Asking for export= as well
        # did NOT produce a second binding: install_unique_shortcut declines a
        # sequence already claimed, and used to decline in silence, so the Excel
        # export simply had no keyboard access. Measured 2026-09-05.
        QShortcut(QKeySequence("Ctrl+E"), self, lambda: self._schedule_eval(True))

        install_standard_shortcuts(
            self,
            save=getattr(self, "save_config", None),
            load=getattr(self, "load_config", None),
            run=self.run_eval,
            stop=self.stop_optim,
            help=self.open_help,
            zoom_in=getattr(self, "zoom_in_ui", None),
            zoom_out=getattr(self, "zoom_out_ui", None),
            reset_zoom=getattr(self, "reset_ui_zoom", None),
            # Not export=: that would ask for the taken Ctrl+E and warn at every
            # launch. Ctrl+Shift+E is the export here, and the F1 overlay derives
            # itself from the real bindings, so it shows that and not a promise.
            # Ctrl+Z: RE owns the whole undo machinery (front_table,
            # _get_front_stack, _add_front_row, _trigger_post_undo_action) and had
            # no key to reach it. Measured 2026-09-05.
            extra={"Ctrl+L": self.toggle_logs, "Ctrl+Shift+E": self.export_excel, "Ctrl+Z": self._undo},
        )
        self._zoom_factor = getattr(self, "_zoom_factor", 1.0)
        self._update_zoom_label(self._zoom_factor)
        self._update_zoom_label(self._zoom_factor)

        def _on_re_drop(paths):
            if paths and hasattr(self, "load_reverse_engineering_from_path"):
                open_dropped_file(self, paths[0], self.load_reverse_engineering_from_path)

        enable_file_drop(self, _on_re_drop, extensions=("xlsx", "xls", "csv"))

    def _update_target_table_headers(self):
        """RE oblique table without Val min/max (spectral targets are _re_targets points from the file)."""

        if getattr(self, "oblique_mode", False):
            self.target_table.setColumnCount(7)

            self.target_table.setHorizontalHeaderLabels(
                [
                    "Active",
                    "Angle()",
                    "Pol",
                    "Type",
                    "lambdamin",
                    "lambdamax",
                    "Weight",
                ]
            )

        else:
            super()._update_target_table_headers()

    def _show_re_p4_beam_aperture_plot(self, results: list, *, parent=None) -> None:
        """ap(lambda) staircase curve for each results entry with phase 4 nodes (RE Results table)."""

        runs: list[tuple[str, np.ndarray, np.ndarray]] = []

        for i, r in enumerate(results):
            ak = r.get("re_p4_beam_ap_knots_deg")

            nm = r.get("re_p4_beam_ap_knots_nm")

            if ak is None or nm is None:
                continue

            ak_a = np.asarray(ak, dtype=np.float64).ravel()

            nm_a = np.asarray(nm, dtype=np.float64).ravel()

            n = int(min(ak_a.size, nm_a.size))

            if n < 2:
                continue

            star = " " if i == 0 else ""

            runs.append(
                (
                    f"{r.get('label', f'run {i + 1}')}{star}",
                    nm_a[:n].copy(),
                    ak_a[:n].copy(),
                )
            )

        if not runs:
            notify(parent or cast("Any", self),  # at its line ceiling, the file keeps the parent on the line of the call (U11)
                "Beam width ap(lambda)",
                "No result row contains phase 4 data "
                "(re_p4_beam_ap_knots_deg / re_p4_beam_ap_knots_nm).\n\n"
                "Launch an RE optimization with phase 4 (beam).",
            )

            return

        w_lo: float | None = None

        w_hi: float | None = None

        tgts = self._re_filter_targets_by_fit_window(
            [t for t in getattr(self, "_re_targets", []) if getattr(t, "on", True)]
        )

        for t in tgts:
            if not t.valid():
                continue

            lo, hi = float(t.lmin), float(t.lmax)

            w_lo = lo if w_lo is None else min(w_lo, lo)

            w_hi = hi if w_hi is None else max(w_hi, hi)

        for _lbl, knm, _kap in runs:
            w_lo = float(np.min(knm)) if w_lo is None else min(w_lo, float(np.min(knm)))

            w_hi = float(np.max(knm)) if w_hi is None else max(w_hi, float(np.max(knm)))

        if w_lo is None or w_hi is None:
            w_lo, w_hi = 400.0, 2500.0

        pad = 0.03 * max(w_hi - w_lo, 1.0)

        w_lo_pad = float(max(1.0, w_lo - pad))

        w_hi_pad = float(w_hi + pad)

        dlg = QDialog(parent or cast("Any", self))
        dlg.setWindowTitle("RE — ap(λ) (phase 4)")
        set_certus_window_icon(dlg)
        dlg.resize(820, 560)

        lay = QVBoxLayout(dlg)

        lay.setContentsMargins(10, 10, 10, 10)

        _cap_lines: list[str] = [
            "Values displayed = same coupling as phase 4 (TRF): lambda nodes in ascending order, "
            "ap constant per step between midpoint of consecutive lambda; circles = exact (lambdak, apk).",
        ]

        for _lbl, _knm, _kap in runs:
            _ks, _as = _re_p4_sort_knot_pairs(_knm, _kap)

            _pairs = "    ".join(f"lambda={float(lam):.0f} nm -> ap={float(apv):.2f}" for lam, apv in zip(_ks, _as, strict=False))

            _cap_lines.append(f"{_lbl}: {_pairs}")

        _cap_lbl = QLabel("\n".join(_cap_lines))

        _cap_lbl.setWordWrap(True)

        _cap_lbl.setStyleSheet(f"color: {CertusTheme.TEXT_SUB}; font-size: {Typography.BODY}pt; padding-bottom: 6px;")

        lay.addWidget(_cap_lbl)

        pw = CertusScientificPlot(
            title="ap(lambda)  P4 steps (identical to TRF objective; nodes sorted by lambda, ap non-monotonic)"
        )

        pw.addLegend(offset=(10, 10))

        pw.setLabel("bottom", "Wavelength", units="nm")

        pw.setLabel("left", "ap", units="")

        pw.showGrid(x=True, y=True, alpha=0.3)

        pw.setXRange(w_lo_pad, w_hi_pad, padding=0.0)

        colors = list(getattr(CertusTheme, "CHART_COLORS", [])) or [
            CertusTheme.PRIMARY,
            CertusTheme.SECONDARY,
            CertusTheme.DANGER,
        ]

        y_min, y_max = float("inf"), float("-inf")

        for idx, (lbl, knm, kap) in enumerate(runs):
            c = colors[idx % len(colors)]

            sx, sy = _re_p4_ap_staircase_polyline(knm, kap, w_lo_pad, w_hi_pad)

            y_min = min(y_min, float(np.nanmin(sy)))

            y_max = max(y_max, float(np.nanmax(sy)))

            line_pen = pg.mkPen(c, width=2.2)

            pw.plot(
                sx,
                sy,
                pen=line_pen,
                name=str(lbl)[:72],
            )

            k_s, a_s = _re_p4_sort_knot_pairs(knm, kap)

            if k_s.size >= 2:
                _cuts = np.array(
                    [0.5 * (k_s[i] + k_s[i + 1]) for i in range(k_s.size - 1)],
                    dtype=np.float64,
                )

                _cuts = _cuts[(_cuts >= w_lo_pad) & (_cuts <= w_hi_pad)]

                for _xc in _cuts:
                    pw.addItem(
                        pg.InfiniteLine(
                            pos=float(_xc),
                            angle=90,
                            pen=pg.mkPen(pg.mkColor(c), width=1, style=Qt.PenStyle.DotLine),
                            movable=False,
                        )
                    )

            sym_pen = pg.mkPen(pg.mkColor(c), width=1.2)

            pw.plot(
                k_s,
                a_s,
                pen=None,
                symbol="o",
                symbolSize=11,
                symbolBrush=pg.mkBrush(c),
                symbolPen=sym_pen,
                name=None,
            )

            if idx == 0:
                for _lam, _ap in zip(k_s, a_s, strict=False):
                    _txt = pg.TextItem(
                        text=f"lambda={float(_lam):.0f}nm\nap={float(_ap):.2f}",
                        color=pg.mkColor(c),
                        anchor=(0.0, 1.0),
                    )

                    _txt.setPos(float(_lam), float(_ap))

                    pw.addItem(_txt)

        if np.isfinite(y_min) and np.isfinite(y_max):
            if y_max <= y_min:
                y_max = y_min + 0.1

            pad_y = 0.06 * max(y_max - y_min, 0.05)

            pw.setYRange(y_min - pad_y, y_max + pad_y)

        attach_excel_clipboard_context_menu(pw)

        lay.addWidget(wrap_scientific_plot_with_toolbar(dlg, pw))

        hb = QHBoxLayout()

        hb.addStretch()

        close_b = QPushButton("Close")

        close_b.clicked.connect(dlg.close)

        hb.addWidget(close_b)

        lay.addLayout(hb)

        dlg.exec()
