import importlib.util
import logging
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    class _FieldHost(Protocol):
        APP_TITLE: str
        btn_calc: Any
        btn_detach_stack: Any
        btn_mc: Any
        btn_opt: Any
        card_stack: Any
        chk_global_opt: Any
        chk_min_field: Any
        combo_mat_H: Any
        combo_mat_L: Any
        combo_mat_Sub: Any
        combo_mat_Sup: Any
        combo_pol: Any
        detached_plot_windows: dict[str, Any]
        edit_alpha: Any
        edit_angle: Any
        edit_l0: Any
        edit_lcalc: Any
        edit_mc_error: Any
        edit_mc_iter: Any
        edit_rmax: Any
        edit_rmin: Any
        edit_seuil1: Any
        edit_seuil2: Any
        lbl_max_e2: Any
        lbl_r: Any
        logger: Any
        material_list: Any
        materials_db: Any
        opt_panel: Any
        pareto_history: dict[Any, Any]
        plot_widget: Any
        profile_plot_widget: Any
        spectral_plot_widget: Any
        stack_panel: Any
        synthesis_mode: Any
        tab_widget: Any
        table_layers: Any
        worker_manager: Any

        def _copy_design_res_to_clipboard(self, *args: Any, **kwargs: Any) -> Any: ...
        def _copy_field_res_to_clipboard(self, *args: Any, **kwargs: Any) -> Any: ...
        def _copy_spectral_res_to_clipboard(self, *args: Any, **kwargs: Any) -> Any: ...
        def _export_pareto_report(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_n_for_material(self, *args: Any, **kwargs: Any) -> Any: ...
        def _get_params(self, *args: Any, **kwargs: Any) -> Any: ...
        def _normalize_layer_material(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_mat_h_changed(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_mat_l_changed(self, *args: Any, **kwargs: Any) -> Any: ...
        def _on_table_item_changed(self, *args: Any, **kwargs: Any) -> Any: ...
        def _revert_to_synthesis_checkpoint(self, *args: Any, **kwargs: Any) -> Any: ...
        def _show_pareto_window(self, *args: Any, **kwargs: Any) -> Any: ...
        def _start_worker(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_index_profile_plot(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_metrics_labels(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_spectral_response(self, *args: Any, **kwargs: Any) -> Any: ...
        def _update_thicknesses(self, *args: Any, **kwargs: Any) -> Any: ...
        def copy_logs_to_clipboard(self, *args: Any, **kwargs: Any) -> Any: ...
        def detach_current_plot(self, *args: Any, **kwargs: Any) -> Any: ...
        def export_data(self, *args: Any, **kwargs: Any) -> Any: ...
        def export_png(self, *args: Any, **kwargs: Any) -> Any: ...
        def load_config(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_calc_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_import_design(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_mc_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_open_reports_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_opt_clicked(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_toggle_details(self, *args: Any, **kwargs: Any) -> Any: ...
        def on_worker_plot(self, *args: Any, **kwargs: Any) -> Any: ...
        def open_help(self, *args: Any, **kwargs: Any) -> Any: ...
        def save_config(self, *args: Any, **kwargs: Any) -> Any: ...
        def smart_cleanup(self, *args: Any, **kwargs: Any) -> Any: ...
        def toggle_detach_stack(self, *args: Any, **kwargs: Any) -> Any: ...
else:
    _FieldHost = object

# certus_load_summary helpers reserved for future use (not yet wired in FIELD)
import pyqtgraph.exporters
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from certus.core.certus_core import SUBSTRATE_CHOICES
from certus.ui.certus_icons import certus_icon, set_themed_icon
from certus.ui.certus_theme import CertusTheme
from certus.ui.certus_ui_widgets_factory import create_styled_button

LIDT_PRESETS = {
    "SiO2": 25.0,
    "MgF2": 20.0,
    "Al2O3": 10.0,
    "HfO2": 5.0,
    "Ta2O5": 3.0,
    "Nb2O5": 2.0,
    "TiO2": 1.0,
    "ZnS": 0.5,
}

scipy_installed = importlib.util.find_spec("scipy") is not None


class DetachedStackWindow(QMainWindow):
    closed_signal = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, stack_panel, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Stack Structure - Floating Panel")
        self.resize(400, 600)
        self.setMinimumSize(360, 400)

        self.stack_panel = stack_panel

        c = QWidget()
        self.setCentralWidget(c)
        lay = QVBoxLayout(c)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(0)
        lay.addWidget(self.stack_panel)

        from certus.ui.certus_ui import apply_certus_theme, set_certus_window_icon

        apply_certus_theme(self)
        set_certus_window_icon(self)

    def closeEvent(self, event):
        self.closed_signal.emit()
        super().closeEvent(event)


class OpticsPanelWidget(QWidget):
    """Standalone UI component for optical parameters."""

    mat_h_changed = pyqtSignal(str)  # type: ignore[call-arg]
    mat_l_changed = pyqtSignal(str)  # type: ignore[call-arg]
    thickness_update_requested = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, material_list, parent=None):
        super().__init__(parent)
        self.material_list = material_list
        self._build_ui()

    def _create_spin(
        self,
        val: float,
        min_val: float = 0.0,
        max_val: float = 10000.0,
        step: float = 0.01,
        dec: int = 2,
        suffix: str = "",
    ) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setDecimals(dec)
        spin.setSingleStep(step)
        spin.setValue(val)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        if suffix:
            spin.setSuffix(suffix)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spin.setMaximumWidth(120)
        _orig_st = spin.setToolTip

        def _set_tip(t: str) -> None:
            _orig_st(t)
            le = spin.lineEdit()
            if le is not None:
                le.setToolTip(t)

        spin_any: Any = spin
        spin_any.setToolTip = _set_tip
        return spin

    def _create_combo(
        self, default_val: str, allow_air: bool = True, items_list: list[str] | tuple[str, ...] | None = None
    ) -> QComboBox:
        combo = QComboBox()
        if allow_air:
            combo.addItem("Air")
        items = items_list if items_list is not None else self.material_list
        for mat in items:
            combo.addItem(mat)
        idx = combo.findText(default_val)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        combo.setMaximumWidth(160)
        return combo

    def _build_ui(self):
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        self.combo_mat_H = self._create_combo("H800-Nb2O5", allow_air=False)
        self.combo_mat_L = self._create_combo("H800-SiO2", allow_air=False)
        self.combo_mat_Sub = self._create_combo("SiO2", allow_air=False, items_list=SUBSTRATE_CHOICES)
        self.combo_mat_Sup = self._create_combo("Air", allow_air=True)
        self.edit_l0 = self._create_spin(1064.0, dec=1, suffix=" nm")
        self.edit_lcalc = QLineEdit("1064.0")
        self.edit_lcalc.setMaximumWidth(120)

        self.combo_mat_H.setToolTip("High index material (H)")
        self.combo_mat_L.setToolTip("Low index material (L)")
        self.combo_mat_Sub.setToolTip("Substrate material index lookup")
        self.combo_mat_Sup.setToolTip("Superstrate medium (incident medium, e.g. Air)")
        self.edit_l0.setToolTip("Reference center wavelength")
        self.edit_lcalc.setToolTip(
            "Field evaluation wavelength. Multiple values can be specified, separated by commas or semicolons (e.g. 1064, 532, 355)."
        )

        self.edit_angle = self._create_spin(0.0, max_val=89.9, step=1.0, dec=1, suffix=" °")
        self.edit_angle.setToolTip("Angle of incidence (degrees)")

        self.combo_pol = QComboBox()
        self.combo_pol.setMaximumWidth(160)
        self.combo_pol.setToolTip("Polarization state of the incident field; Unpolarized is the average of S and P.")
        self.combo_pol.addItems(["S (TE)", "P (TM)", "Unpolarized"])

        # Single label/field column pair. The previous 4-column layout placed two
        # pairs side by side, which made this panel demand 824 px on its own and
        # pushed CERTUS-FIELD's control panel to 846 px - more than the splitter
        # ever gave it, so the controls were clipped (measured 2026-09-03).
        for row, (caption, field) in enumerate(
            (
                ("High index (H):", self.combo_mat_H),
                ("Low index (L):", self.combo_mat_L),
                ("Substrate:", self.combo_mat_Sub),
                ("Superstrate:", self.combo_mat_Sup),
                ("Center λ:", self.edit_l0),
                ("Evaluation λ:", self.edit_lcalc),
                ("Angle:", self.edit_angle),
                ("Polarization:", self.combo_pol),
            )
        ):
            grid.addWidget(QLabel(caption), row, 0)
            grid.addWidget(field, row, 1)

        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

        # Connect signals
        self.combo_mat_H.currentTextChanged.connect(self.mat_h_changed.emit)
        self.combo_mat_L.currentTextChanged.connect(self.mat_l_changed.emit)
        def _emit_thickness_update(_value: object = None) -> None:
            self.thickness_update_requested.emit()

        self.combo_mat_H.currentTextChanged.connect(_emit_thickness_update)
        self.combo_mat_L.currentTextChanged.connect(_emit_thickness_update)
        self.edit_l0.valueChanged.connect(_emit_thickness_update)


class StackPanelWidget(QWidget):
    """Standalone UI component for the stack structure."""

    table_item_changed = pyqtSignal(object)  # type: ignore[call-arg]
    import_requested = pyqtSignal()  # type: ignore[call-arg]
    structure_changed = pyqtSignal()  # type: ignore[call-arg]
    pareto_requested = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_updating_table = False
        self._build_ui()

    def _build_ui(self):
        stack_layout = QVBoxLayout(self)
        stack_layout.setContentsMargins(0, 0, 0, 0)

        self.table_layers = QTableWidget(9, 3)
        # Row order IS the layer stack: never sort it. Only allow column resizing.
        _hdr_layers = self.table_layers.horizontalHeader()
        if _hdr_layers is not None:
            _hdr_layers.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table_layers.setHorizontalHeaderLabels(["Mat.", "QWOT", "Thickness (nm)"])
        self.table_layers.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table_layers.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table_layers.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table_layers.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_layers.setAlternatingRowColors(True)
        self.table_layers.verticalHeader().setDefaultSectionSize(28)

        self.table_layers.setDragEnabled(True)
        self.table_layers.setAcceptDrops(True)
        self.table_layers.viewport().setAcceptDrops(True)
        self.table_layers.setDragDropOverwriteMode(False)
        self.table_layers.setDropIndicatorShown(True)
        self.table_layers.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

        self.table_layers.itemChanged.connect(self.table_item_changed.emit)

        # Populate table
        self.is_updating_table = True
        for i in range(9):
            self.add_row_to_table(i, 1.0)
        self.is_updating_table = False

        self.btn_container = QWidget()
        grid = QGridLayout(self.btn_container)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setSpacing(4)

        self.btn_add_h = create_styled_button("+ H", variant="secondary", icon=certus_icon("plus"))
        self.btn_add_l = create_styled_button("+ L", variant="secondary", icon=certus_icon("plus"))
        self.btn_del_last = create_styled_button("- Last", variant="secondary", icon=certus_icon("minus"))
        self.btn_clear = create_styled_button("Clear", variant="secondary", icon=certus_icon("trash-2"))

        self.btn_add_h.setToolTip("Add a High index layer (H) at the end of the stack")
        self.btn_add_l.setToolTip("Add a Low index layer (L) at the end of the stack")
        self.btn_del_last.setToolTip("Remove the last layer or the currently selected layer")
        self.btn_clear.setToolTip("Clear all layers from the stack")

        def safe_add_layer(mat_str: str) -> None:
            try:
                row = self.table_layers.rowCount()
                self.table_layers.insertRow(row)
                self.is_updating_table = True
                self.add_row_to_table(row, 1.0, mat_str)
                self.is_updating_table = False
                self.structure_changed.emit()
            except Exception as e:
                logging.error(f"Failed to add layer {mat_str}: {e}")
                self.is_updating_table = False

        def safe_clear() -> None:
            try:
                # setRowCount(0) with no confirmation and no undo. FIELD owns no
                # undo machinery (step 2.13), so the stack was unrecoverable.
                # StackPanelWidget is a plain QWidget, hence the walk up to the
                # window that carries confirm_destructive.
                _rows = self.table_layers.rowCount()
                if _rows:
                    _confirm = getattr(self.window(), "confirm_destructive", None)
                    if callable(_confirm) and not _confirm(
                        "Clear the stack?",
                        f"This removes all {_rows} layers from the table.",
                        detail="There is no undo for this table.",
                        confirm_label="Clear",
                        cancel_label="Cancel",
                    ):
                        return
                self.is_updating_table = True
                self.table_layers.setRowCount(0)
                self.is_updating_table = False
                self.structure_changed.emit()
            except Exception as e:
                logging.error(f"Failed to clear table: {e}")

        def safe_import() -> None:
            try:
                self.import_requested.emit()
            except Exception as e:
                logging.error(f"Failed to emit import request: {e}")

        def safe_pareto() -> None:
            try:
                self.pareto_requested.emit()
            except Exception as e:
                logging.error(f"Failed to emit pareto request: {e}")

        def _on_add_h(*_args: object) -> None:
            safe_add_layer("H")

        def _on_add_l(*_args: object) -> None:
            safe_add_layer("L")

        self.btn_add_h.clicked.connect(_on_add_h)
        self.btn_add_l.clicked.connect(_on_add_l)
        self.btn_del_last.clicked.connect(self.on_del_layer)
        self.btn_clear.clicked.connect(safe_clear)

        grid.addWidget(self.btn_add_h, 0, 0)
        grid.addWidget(self.btn_add_l, 0, 1)
        grid.addWidget(self.btn_del_last, 0, 2)
        grid.addWidget(self.btn_clear, 0, 3)

        self.btn_load_json = create_styled_button("Load JSON", variant="secondary", icon=certus_icon("folder-open"))
        self.btn_load_json.setToolTip("Load stack structure from a JSON design file")
        self.btn_load_json.clicked.connect(safe_import)

        self.btn_pareto = create_styled_button("Open Pareto Front", variant="primary")
        set_themed_icon(self.btn_pareto, "line-chart", "PRIMARY_TEXT")
        self.btn_pareto.setToolTip("Open the Pareto Front explorer window to analyze design trade-offs")
        self.btn_pareto.clicked.connect(safe_pareto)

        grid.addWidget(self.btn_load_json, 1, 0, 1, 2)
        grid.addWidget(self.btn_pareto, 1, 2, 1, 2)

        stack_layout.addWidget(self.table_layers)
        stack_layout.addWidget(self.btn_container)

        self.btn_container.setVisible(False)

    def set_controls_visible(self, visible: bool) -> None:
        if hasattr(self, "btn_container"):
            self.btn_container.setVisible(visible)

    def add_row_to_table(self, row: int, qwot: float, mat_str: str | None = None) -> None:
        """Adds or updates a row in the layers table securely."""
        try:
            if mat_str is None:
                mat_str = "H" if row % 2 == 0 else "L"

            # Guardrail: ensure the row exists
            if row >= self.table_layers.rowCount():
                return

            item_mat = QTableWidgetItem(mat_str)
            item_mat.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item_qwot = QTableWidgetItem(f"{qwot:.4f}")
            item_qwot.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item_thick = QTableWidgetItem("0.0")
            item_thick.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.table_layers.setItem(row, 0, item_mat)
            self.table_layers.setItem(row, 1, item_qwot)
            self.table_layers.setItem(row, 2, item_thick)
        except Exception as e:
            logging.error(f"Error in add_row_to_table: {e}")

    def on_del_layer(self) -> None:
        """Safely removes a layer with UI protections."""
        try:
            if self.table_layers.rowCount() == 0:
                return

            row = self.table_layers.currentRow()
            if row >= 0:
                self.table_layers.removeRow(row)
            else:
                row = self.table_layers.rowCount() - 1
                if row >= 0:
                    self.table_layers.removeRow(row)

            self.is_updating_table = True
        except Exception as e:
            logging.error(f"Error deleting layer: {e}")
            self.is_updating_table = False
            return

        try:
            self.rebuild_material_pattern()
        finally:
            self.is_updating_table = False
        self.structure_changed.emit()

    def rebuild_material_pattern(self):
        for row in range(self.table_layers.rowCount()):
            mat_item = self.table_layers.item(row, 0)
            if mat_item is None:
                mat_item = QTableWidgetItem()
                mat_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table_layers.setItem(row, 0, mat_item)
            mat_item.setText("H" if row % 2 == 0 else "L")


class OptimizationPanelWidget(QWidget):
    """Standalone UI component for optimization parameters."""

    calc_requested = pyqtSignal()  # type: ignore[call-arg]
    opt_requested = pyqtSignal()  # type: ignore[call-arg]
    mc_requested = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()

    def _create_spin(
        self,
        val: float,
        min_val: float = 0.0,
        max_val: float = 10000.0,
        step: float = 0.01,
        dec: int = 2,
        suffix: str = "",
    ) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setDecimals(dec)
        spin.setSingleStep(step)
        spin.setValue(val)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        if suffix:
            spin.setSuffix(suffix)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spin.setMaximumWidth(120)
        _orig_st = spin.setToolTip

        def _set_tip(t: str) -> None:
            _orig_st(t)
            le = spin.lineEdit()
            if le is not None:
                le.setToolTip(t)

        spin_any: Any = spin
        spin_any.setToolTip = _set_tip
        return spin

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        form_opt_w = QWidget()
        grid = QGridLayout(form_opt_w)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        self.edit_seuil1 = self._create_spin(3.0, max_val=1000.0, dec=2)
        self.edit_seuil2 = self._create_spin(25.0, max_val=1000.0, dec=2)
        self.edit_alpha = self._create_spin(10.0, max_val=1000.0, dec=1)
        self.edit_mc_error = self._create_spin(2.0, max_val=20.0, step=0.1, dec=1, suffix=" %")
        self.edit_mc_iter = self._create_spin(50, max_val=1000, step=1, dec=0)
        self.edit_rmin = self._create_spin(1.0, min_val=0.0, max_val=1.0, step=0.01, dec=2)
        self.edit_rmax = self._create_spin(1.0, min_val=0.0, max_val=1.0, step=0.01, dec=2)

        self.chk_min_field = QCheckBox("Active Field Minimization")
        self.chk_global_opt = QCheckBox("Global Optimization")
        self.chk_allow_growth = QCheckBox("Authorize change of number layer")

        self.edit_seuil1.setToolTip("Laser Induced Damage Threshold (LIDT) for High index layer material (J/cm²)")
        self.edit_seuil2.setToolTip("Laser Induced Damage Threshold (LIDT) for Low index layer material (J/cm²)")
        self.edit_alpha.setToolTip("Penalty weight alpha for damage threshold violations in the cost function")
        self.edit_mc_error.setToolTip("Monte-Carlo normal thickness perturbation standard deviation percentage")
        self.edit_mc_iter.setToolTip("Number of Monte-Carlo runs for sensitivity and tolerancing analysis")
        self.edit_rmin.setToolTip("Minimum Reflectance constraint applied on all evaluation wavelengths (0.0 to 1.0)")
        self.edit_rmax.setToolTip("Maximum Reflectance constraint applied on all evaluation wavelengths (0.0 to 1.0)")
        self.chk_min_field.setToolTip(
            "Enable continuous field minimization weighted by LIDT, instead of a simple threshold barrier."
        )
        self.chk_global_opt.setToolTip(
            "Use Differential Evolution (global search) instead of Multi-Start L-BFGS-B (local search)."
        )
        self.chk_allow_growth.setToolTip(
            "Authorize automatic layer insertion and deletion during optimization (Needle synthesis loop)."
        )

        self.edit_dmin = self._create_spin(5.0, min_val=0.0, max_val=100.0, step=0.5, dec=1, suffix=" nm")
        self.edit_dmin.setToolTip("Minimum thickness to keep a layer during final cleaning step")

        # Single label/field column pair - see OpticsPanelWidget for why: the old
        # 4-column layout made this panel claim 772 px and clipped the controls.
        for row, (caption, field) in enumerate(
            (
                ("LIDT H (J/cm²):", self.edit_seuil1),
                ("LIDT L (J/cm²):", self.edit_seuil2),
                ("Weight (α):", self.edit_alpha),
                ("Rmin:", self.edit_rmin),
                ("Rmax:", self.edit_rmax),
                ("MC error:", self.edit_mc_error),
                ("MC iterations:", self.edit_mc_iter),
                ("Min thickness:", self.edit_dmin),
            )
        ):
            grid.addWidget(QLabel(caption), row, 0)
            grid.addWidget(field, row, 1)

        # Check boxes span both columns: their labels are sentences.
        for offset, box in enumerate((self.chk_min_field, self.chk_global_opt, self.chk_allow_growth)):
            grid.addWidget(box, 8 + offset, 0, 1, 2)

        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

        # Stacked, not side by side: three action buttons in a row demanded
        # 772 px and were the last thing keeping CERTUS-FIELD's control panel
        # above the width the splitter grants it.
        btn_actions_layout_w = QWidget()
        btn_actions_layout = QVBoxLayout(btn_actions_layout_w)
        btn_actions_layout.setContentsMargins(0, 8, 0, 0)
        btn_actions_layout.setSpacing(6)

        self.btn_calc = create_styled_button(
            "Calculate Field", variant="primary", icon=certus_icon("activity", color=CertusTheme.PRIMARY_TEXT)
        )
        self.btn_calc.setToolTip("Compute and plot the electric field profile for the current design")
        self.btn_opt = create_styled_button(
            "Run Optimization", variant="success", icon=certus_icon("sparkles", color=CertusTheme.SUCCESS_LABEL)
        )
        self.btn_opt.setToolTip("Run thickness optimization to minimize electric field intensity")
        self.btn_mc = create_styled_button("Sensitivity (MC)", variant="secondary", icon=certus_icon("sliders"))
        self.btn_mc.setToolTip("Run Monte-Carlo sensitivity analysis on layer thicknesses")

        if not scipy_installed:
            self.btn_opt.setEnabled(False)
            self.btn_opt.setToolTip("SciPy required for optimization")
            self.btn_opt.setText("Optimization (SciPy not installed)")

        self.btn_calc.clicked.connect(self.calc_requested.emit)
        self.btn_opt.clicked.connect(self.opt_requested.emit)
        self.btn_mc.clicked.connect(self.mc_requested.emit)

        btn_actions_layout.addWidget(self.btn_calc)
        btn_actions_layout.addWidget(self.btn_opt)
        btn_actions_layout.addWidget(self.btn_mc)

        layout.addWidget(form_opt_w)
        layout.addWidget(btn_actions_layout_w)


class _LazyCertusFieldApp:
    def __getattr__(self, name):
        from certus.ui.certus_field_ui import CertusFieldApp

        return getattr(CertusFieldApp, name)


CertusFieldApp = _LazyCertusFieldApp()
