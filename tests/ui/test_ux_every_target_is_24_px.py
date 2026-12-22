"""Check boxes, radio buttons and the button that closes a notification are at least 24 x 24 px (WCAG 2.2, 2.5.8).

Measured on the eleven windows on 2026-12-22, fonts loaded: 38 check boxes and radio buttons were 18, 19 or 22 px high, and the button
that dismisses a notification was 22 px wide. METAL also carried two theme toggles: after a click on one, the other went on announcing the
action that had just been done.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest
from PyQt6.QtWidgets import QApplication, QCheckBox, QPushButton, QRadioButton, QVBoxLayout, QWidget

from certus.utils.certus_ux import ClickTarget


@pytest.mark.parametrize("cls", [QCheckBox, QRadioButton])
@pytest.mark.parametrize("caption", ["Auto Y scale", ""])
def test_a_box_of_the_suite_meets_the_floor(qapp, cls, caption):
    from certus.ui.certus_ui_utils import apply_certus_theme

    host = QWidget()
    apply_certus_theme(host)
    layout = QVBoxLayout(host)
    box = cls(caption)
    layout.addWidget(box)
    layout.addStretch()
    host.resize(300, 200)
    host.show()
    try:
        QApplication.processEvents()
        assert box.height() >= ClickTarget.MIN_HEIGHT
        assert box.width() >= ClickTarget.MIN_HEIGHT
    finally:
        host.close()


def test_the_export_box_of_the_hub_meets_the_floor(qapp):
    import CERTUS_HUB

    box = QCheckBox("Auto Export Reports")
    box.setStyleSheet(CERTUS_HUB.CertusHub._hub_export_checkbox_stylesheet())
    box.show()
    try:
        QApplication.processEvents()
        assert box.height() >= ClickTarget.MIN_HEIGHT
    finally:
        box.close()


def test_the_button_that_closes_a_notification_meets_the_floor_and_says_which_one(qapp):
    from certus.ui.certus_toast_stack import show_toast_stack

    host = QWidget()
    host.resize(800, 600)
    host.show()
    toasts = [show_toast_stack(host, "Saved in report.xlsx"), show_toast_stack(host, "The run took 12 s", title="Done")]
    try:
        buttons = []
        for toast in toasts:
            toast.show()
            QApplication.processEvents()
            (button,) = toast.findChildren(QPushButton)
            assert min(button.width(), button.height()) >= ClickTarget.MIN_HEIGHT
            buttons.append(button)
        assert [b.accessibleName() for b in buttons] == ["Dismiss notification: Saved in report.xlsx", "Dismiss notification: Done"]
    finally:
        host.close()


@pytest.mark.parametrize(("module", "name"), [("CERTUS_METAL_SINGLE", "CertusMetalSingleApp"), ("CERTUS_METAL_BILAYER", "CertusMetalBilayerApp")])
def test_a_metal_window_has_one_theme_toggle(qapp, module, name):
    import importlib

    from certus.ui.certus_ui_widgets_utils import CertusThemeToggle

    window = getattr(importlib.import_module(module), name)()
    try:
        toggles = window.findChildren(CertusThemeToggle)
        assert len(toggles) == 1
        assert window.btn_theme is toggles[0]
    finally:
        window.close()
