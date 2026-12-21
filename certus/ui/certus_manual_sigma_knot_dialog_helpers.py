from __future__ import annotations

from typing import Any, cast

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from certus.ui.certus_ui import CertusTheme


def build_action_panels(dlg: Any, initial_delta_ns: float) -> QHBoxLayout:
    # --- Action Panels ---
    actions_layout = QHBoxLayout()
    actions_layout.setSpacing(8)

    # 1. Substrate Tuning
    group_sub = QGroupBox("Substrate tuning")
    group_sub.setStyleSheet(
        f"QGroupBox {{ border: 1px solid {CertusTheme.BORDER}; border-radius: 4px; margin-top: 6px; font-weight: 600; }} QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {CertusTheme.TEXT_SUB}; }}"
    )
    lay_sub = QHBoxLayout(group_sub)
    lay_sub.setContentsMargins(6, 12, 6, 6)
    lay_sub.setSpacing(6)

    lbl_ns = QLabel("Δns:")
    lbl_ns.setToolTip("Reference: theoretical ns without offset")
    lay_sub.addWidget(lbl_ns)
    dlg.spin_delta_ns = QDoubleSpinBox(dlg)
    dlg.spin_delta_ns.setDecimals(6)
    dlg.spin_delta_ns.setRange(-1.0, 1.0)
    dlg.spin_delta_ns.setSingleStep(0.001)
    dlg.spin_delta_ns.setValue(float(initial_delta_ns))
    dlg.spin_delta_ns.setToolTip(
        "Offset applied to the theoretical reference ns. Each time you return to this step, the reference remains the theoretical ns without offset."
    )
    dlg.spin_delta_ns.valueChanged.connect(dlg._on_delta_spin_changed)
    lay_sub.addWidget(dlg.spin_delta_ns)

    dlg.btn_apply_delta = QPushButton("Apply (Polish)", dlg)
    dlg.btn_apply_delta.setToolTip("Applies delta ns and runs a deep polish (d, n, k free) to lower the RMSE.")
    dlg.btn_apply_delta.clicked.connect(dlg._on_apply_keep_open)
    lay_sub.addWidget(dlg.btn_apply_delta)

    dlg.btn_autoshift = QPushButton("Autoshift Δn", dlg)
    dlg.btn_autoshift.setToolTip(
        "Automatically searches for the optimal shift in [-0.002, 0.002] via multiple deep polishes."
    )
    dlg.btn_autoshift.clicked.connect(dlg._on_autoshift_clicked)
    lay_sub.addWidget(dlg.btn_autoshift)

    actions_layout.addWidget(group_sub)

    # 2. Mesh Automation
    group_mesh = QGroupBox("Mesh automation")
    group_mesh.setStyleSheet(
        f"QGroupBox {{ border: 1px solid {CertusTheme.BORDER}; border-radius: 4px; margin-top: 6px; font-weight: 600; }} QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {CertusTheme.TEXT_SUB}; }}"
    )
    lay_mesh = QHBoxLayout(group_mesh)
    lay_mesh.setContentsMargins(6, 12, 6, 6)
    lay_mesh.setSpacing(6)

    dlg.btn_auto_add_one = QPushButton("Auto Add One", dlg)
    dlg.btn_auto_add_one.setToolTip(
        "Try one knot insertion at every mid-gap, evaluate all candidates, and keep the best RMSE result."
    )
    dlg.btn_auto_add_one.clicked.connect(dlg._on_auto_add_one_clicked)
    lay_mesh.addWidget(dlg.btn_auto_add_one)

    dlg.btn_auto_clean = QPushButton("Advanced Clean", dlg)
    dlg.btn_auto_clean.setToolTip("Iteratively removes the least sensitive knots by re-optimizing.")
    dlg.btn_auto_clean.clicked.connect(dlg._on_auto_clean_clicked)
    lay_mesh.addWidget(dlg.btn_auto_clean)

    dlg.btn_force_clean = QPushButton("Force Drop Node", dlg)
    dlg.btn_force_clean.setToolTip("Removes exactly one knot (the least sensitive/penalizing one) unconditionally.")
    dlg.btn_force_clean.clicked.connect(dlg._on_force_clean_clicked)
    lay_mesh.addWidget(dlg.btn_force_clean)

    dlg.btn_auto_repartition_log = QPushButton("Repart. Log", dlg)
    dlg.btn_auto_repartition_log.setToolTip(
        "Redistributes all active knots with uniform spacing in log(sigma), then relaunches a local polish."
    )
    dlg.btn_auto_repartition_log.clicked.connect(dlg._on_auto_repartition_log_clicked)
    lay_mesh.addWidget(dlg.btn_auto_repartition_log)

    dlg.btn_auto_repartition_sigma = QPushButton("Repart. Sigma", dlg)
    dlg.btn_auto_repartition_sigma.setToolTip(
        "Redistributes all active knots with uniform spacing in sigma, then relaunches a local polish."
    )
    dlg.btn_auto_repartition_sigma.clicked.connect(dlg._on_auto_repartition_sigma_clicked)
    lay_mesh.addWidget(dlg.btn_auto_repartition_sigma)

    actions_layout.addWidget(group_mesh)

    # 3. Session / History
    group_hist = QGroupBox("History")
    group_hist.setStyleSheet(
        f"QGroupBox {{ border: 1px solid {CertusTheme.BORDER}; border-radius: 4px; margin-top: 6px; font-weight: 600; }} QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {CertusTheme.TEXT_SUB}; }}"
    )
    lay_hist = QHBoxLayout(group_hist)
    lay_hist.setContentsMargins(6, 12, 6, 6)
    lay_hist.setSpacing(6)

    dlg.btn_recall_best = QToolButton(dlg)
    dlg.btn_recall_best.setText("Recall Best RMSE ▾")
    dlg.btn_recall_best.setToolTip(
        "Reloads the best configuration seen in this session.\nClick the arrow to choose a specific knot count K."
    )
    dlg.btn_recall_best.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    dlg.btn_recall_best.setEnabled(False)
    dlg.btn_recall_best.clicked.connect(dlg._on_recall_best_clicked)
    dlg._recall_menu = QMenu(dlg)
    dlg.btn_recall_best.setMenu(dlg._recall_menu)
    lay_hist.addWidget(dlg.btn_recall_best)

    actions_layout.addWidget(group_hist)
    actions_layout.addStretch(1)
    return actions_layout


def build_rows_splitter(dlg: Any, runtime_log_panel: QWidget, accent: Any) -> QSplitter:
    row_controls = QHBoxLayout()
    dlg.btn_add = QPushButton("Add a knot")
    dlg.btn_add.clicked.connect(dlg._add_default_row)
    dlg.btn_add.setToolTip("Adds a knot at the default position.")
    row_controls.addWidget(dlg.btn_add)
    dlg.btn_remove_selected = QPushButton("Remove selected knot")
    dlg.btn_remove_selected.setEnabled(False)
    dlg.btn_remove_selected.clicked.connect(dlg._remove_selected_row)
    dlg.btn_remove_selected.setToolTip("Removes the currently selected knot (shortcut: Delete).")
    row_controls.addWidget(dlg.btn_remove_selected)
    dlg.btn_remove_last = QPushButton("Remove last")
    dlg.btn_remove_last.clicked.connect(dlg._remove_last_row)
    dlg.btn_remove_last.setToolTip("Removes the last row of the list.")
    row_controls.addWidget(dlg.btn_remove_last)
    row_controls.addStretch(1)
    dlg.lbl_selection_hint = QLabel(
        "Tip: left-click to select, right-click to remove, Delete to remove selection."
    )
    dlg.lbl_selection_hint.setStyleSheet(f"color: {CertusTheme.TEXT_SUB};")

    rows_toolbar = QWidget(dlg)
    rows_toolbar_layout = QVBoxLayout(rows_toolbar)
    rows_toolbar_layout.setContentsMargins(0, 0, 0, 0)
    rows_toolbar_layout.setSpacing(6)
    rows_toolbar_layout.addLayout(row_controls)
    rows_toolbar_layout.addWidget(dlg.lbl_selection_hint)

    scroll = QScrollArea(dlg)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    dlg.rows_host = QWidget(scroll)
    dlg.rows_layout = QVBoxLayout(dlg.rows_host)
    dlg.rows_layout.setContentsMargins(0, 0, 0, 0)
    dlg.rows_layout.setSpacing(8)
    dlg.rows_layout.addStretch(1)
    scroll.setWidget(dlg.rows_host)

    rows_panel = QWidget(dlg)
    rows_panel_layout = QVBoxLayout(rows_panel)
    rows_panel_layout.setContentsMargins(0, 0, 0, 0)
    rows_panel_layout.setSpacing(6)
    rows_panel_layout.addWidget(rows_toolbar)
    rows_panel_layout.addWidget(scroll, 1)
    rows_toolbar.setMinimumHeight(15)
    scroll.setMinimumHeight(30)

    # Vertical splitter: horizontal handle that actually resizes log vs knot list.
    dlg.rows_splitter = QSplitter(Qt.Orientation.Vertical, dlg)
    dlg.rows_splitter.setChildrenCollapsible(False)
    dlg.rows_splitter.setHandleWidth(10)
    dlg.rows_splitter.addWidget(runtime_log_panel)
    dlg.rows_splitter.addWidget(rows_panel)
    runtime_log_panel.setMinimumHeight(30)
    rows_panel.setMinimumHeight(30)
    dlg.rows_splitter.setStretchFactor(0, 0)
    dlg.rows_splitter.setStretchFactor(1, 1)
    dlg.rows_splitter.setSizes([130, 260])
    # f-string: the QSS braces are doubled, otherwise Python takes them for format
    # fields and raises when the module is loaded.
    dlg.rows_splitter.setStyleSheet(
        f"""
            QSplitter::handle:vertical {{
                background: qlineargradient(
                    x1: 0, y1: 0, x2: 0, y2: 1,
                    stop: 0 {accent.POIGNEE_BORD},
                    stop: 0.5 {accent.POIGNEE_MILIEU},
                    stop: 1 {accent.POIGNEE_BORD}
                );
                border-top: 1px solid {accent.POIGNEE_TRAIT};
                border-bottom: 1px solid {accent.POIGNEE_TRAIT};
                margin: 2px 0;
            }}
            QSplitter::handle:vertical:hover {{
                background: qlineargradient(
                    x1: 0, y1: 0, x2: 0, y2: 1,
                    stop: 0 {accent.VIF_CLAIR},
                    stop: 0.5 {accent.VIF},
                    stop: 1 {accent.VIF_CLAIR}
                );
                border-top: 1px solid {accent.VIF_TRAIT};
                border-bottom: 1px solid {accent.VIF_TRAIT};
            }}
            """
    )
    cast("Any", dlg.rows_splitter.handle(1)).setCursor(Qt.CursorShape.SizeVerCursor)
    return dlg.rows_splitter
