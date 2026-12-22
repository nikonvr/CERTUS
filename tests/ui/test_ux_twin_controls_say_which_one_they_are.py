"""Two controls that do the same thing for two objects say which object (audit of 2026-12-22, lot A1).

Measured on the eleven windows, by the rule a screen reader follows: four combos of the DESIGN stack all said "Select
material", the H and L cards of STRAT each had their "n (real)", METAL had twelve buttons that all said "Help", and the
two plots of INDEX SPLINE a pair of "Reset". Each name was right, and none told which layer, material, field or plot.

The name keeps its beginning and gains its context, only where a twin exists: the row of the table, the title of the
card, the tab or the plot. A help button says the label it stands beside.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from certus.ui.certus_a11y import apply_accessibility_defaults
from certus.ui.certus_ui_widgets_cards import CertusCard
from certus.ui.certus_ui_widgets_factory import create_info_icon


def stack(rows: int) -> tuple[QWidget, QTableWidget]:
    page = QWidget()
    table = QTableWidget(rows, 2)
    QVBoxLayout(page).addWidget(table)
    for r in range(rows):
        combo = QComboBox()
        combo.setToolTip("Select material.")
        table.setCellWidget(r, 0, combo)
        cell = QWidget()
        lay = QHBoxLayout(cell)
        box = QCheckBox()
        box.setToolTip("Mark this layer for removal")
        lay.addWidget(box)
        table.setCellWidget(r, 1, cell)
    return page, table


def test_the_controls_of_a_table_say_their_row(qapp) -> None:
    page, table = stack(3)
    apply_accessibility_defaults(page)
    assert [table.cellWidget(r, 0).accessibleName() for r in range(3)] == [f"Select material, row {r}" for r in (1, 2, 3)]
    assert table.cellWidget(1, 1).findChild(QCheckBox).accessibleName() == "Mark this layer for removal, row 2"


def test_a_second_pass_changes_nothing_and_a_removed_row_renumbers(qapp) -> None:
    page, table = stack(3)
    apply_accessibility_defaults(page)
    apply_accessibility_defaults(page)
    assert table.cellWidget(2, 0).accessibleName() == "Select material, row 3"
    table.removeRow(0)
    apply_accessibility_defaults(page)
    assert [table.cellWidget(r, 0).accessibleName() for r in range(2)] == ["Select material, row 1", "Select material, row 2"]


def test_a_row_added_later_is_named_without_turning_a_page(qapp) -> None:
    from certus.ui.certus_a11y import keep_names_current

    page, table = stack(2)
    keep_names_current(page, delay_ms=0)
    apply_accessibility_defaults(page)
    table.insertRow(2)
    combo = QComboBox()
    combo.setToolTip("Select material.")
    table.setCellWidget(2, 0, combo)
    for _ in range(20):
        qapp.processEvents()
    assert combo.accessibleName() == "Select material, row 3"


def test_the_same_field_of_two_cards_says_its_card(qapp) -> None:
    page = QWidget()
    lay = QVBoxLayout(page)
    fields = []
    for title in ("H-Index Material", "L-Index Material"):
        card = CertusCard(title)
        row = QHBoxLayout()
        row.addWidget(QLabel("n (real):"))
        fields.append(QLineEdit())
        row.addWidget(fields[-1])
        card.body.addLayout(row)
        lay.addWidget(card)
    apply_accessibility_defaults(page)
    assert [f.accessibleName() for f in fields] == ["n (real), H-Index Material", "n (real), L-Index Material"]


def test_a_captioned_button_with_a_twin_keeps_its_caption_first(qapp) -> None:
    """WCAG 2.5.3: the name starts with what is written on the button, or a voice command would miss it."""
    page = QWidget()
    lay = QVBoxLayout(page)
    buttons = []
    for title in ("Targets", "Layers"):
        card = CertusCard(title)
        row = QHBoxLayout()
        buttons.append(QPushButton("&Remove"))
        row.addWidget(buttons[-1])
        card.body.addLayout(row)
        lay.addWidget(card)
    apply_accessibility_defaults(page)
    assert [b.accessibleName() for b in buttons] == ["Remove, Targets", "Remove, Layers"]


def test_a_help_button_says_the_field_it_helps(qapp) -> None:
    page = QWidget()
    lay = QVBoxLayout(page)
    helps = []
    for text in ("Thickness (nm):", "Rate:"):
        row = QHBoxLayout()
        row.addWidget(QLabel(text))
        helps.append(create_info_icon(f"About {text}"))
        row.addWidget(helps[-1])
        row.addWidget(QLineEdit())
        lay.addLayout(row)
    apply_accessibility_defaults(page)
    assert [h.accessibleName() for h in helps] == ["Help: Thickness (nm)", "Help: Rate"]


def test_a_control_without_a_twin_keeps_its_name(qapp) -> None:
    page, table = stack(1)
    button = QPushButton("Run")
    page.layout().addWidget(button)
    apply_accessibility_defaults(page)
    assert button.accessibleName() == ""  # Qt reads the caption
    assert table.cellWidget(0, 0).accessibleName() == "Select material"


def test_the_plot_toolbars_say_their_plot_and_take_the_keyboard(qapp) -> None:
    from PyQt6.QtWidgets import QMainWindow, QToolBar, QToolButton

    from certus.ui.certus_plot import CertusScientificPlot, wrap_scientific_plot_with_toolbar

    window = QMainWindow()
    page = QWidget()
    window.setCentralWidget(page)
    lay = QHBoxLayout(page)
    plots = [CertusScientificPlot(title=t) for t in ("Transmission", "Reflection")]
    for plot in plots:
        lay.addWidget(wrap_scientific_plot_with_toolbar(window, plot))
    apply_accessibility_defaults(page)
    buttons = [b for bar in page.findChildren(QToolBar) for b in bar.findChildren(QToolButton) if b.text() == "Detach"]
    assert sorted(b.accessibleName() for b in buttons) == ["Detach, Reflection", "Detach, Transmission"]
    assert all(b.focusPolicy() & Qt.FocusPolicy.TabFocus for b in buttons)
