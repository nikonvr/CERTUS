from __future__ import annotations

from typing import Any

from PyQt6.QtWidgets import (
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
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
