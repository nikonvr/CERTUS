"""What a card or a section holds must be painted, and its arrow must say whether it is open.

Seen on 2026-12-23: the material fields of STRAT and every parameter of METAL were missing from the screen. The fade of
the outer card left its opacity effect on the widget, and Qt does not paint an effect (the shadow of the inner card)
inside another one: the fields went at the first repaint of the outer card. They still answered `isVisible()`: only the pixels tell.
"""

from __future__ import annotations

import time

import pytest
from PyQt6.QtCore import QAbstractAnimation, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from certus.ui.certus_animations import fade_in, pulse
from certus.ui.certus_ui_widgets_cards import CertusCard
from certus.ui.certus_ui_widgets_layout import CertusCollapsible

MARK = "#ff00ff"
PATIENCE_S = 10.0


def _wait_until(condition) -> bool:
    """Poll: a loaded machine paints late, and a fixed delay would then fail for no defect."""
    deadline = time.monotonic() + PATIENCE_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QTest.qWait(20)
    return True


def _marked_field() -> QLabel:
    field = QLabel()
    field.setFixedSize(60, 30)
    field.setStyleSheet(f"background: {MARK};")
    return field


def _is_painted(window: QWidget, field: QLabel) -> bool:
    image = window.screen().grabWindow(window.winId()).toImage()  # what is on the screen: `grab()` would paint it anew
    ratio = image.devicePixelRatio()
    centre = field.mapTo(window, field.rect().center())
    return image.pixelColor(int(centre.x() * ratio), int(centre.y() * ratio)) == QColor(MARK)


@pytest.fixture
def window(qapp):
    win = QWidget()
    win.resize(400, 300)
    QVBoxLayout(win)
    yield win
    win.close()
    win.deleteLater()


def test_a_card_inside_a_card_is_painted_again_after_an_update(window):
    outer, inner, field = CertusCard("Outer"), CertusCard("Inner"), _marked_field()
    inner.body.addWidget(field)
    outer.body.addWidget(inner)
    window.layout().addWidget(outer)
    window.show()
    assert _wait_until(lambda: outer._certus_anims["fade_in"].state() == QAbstractAnimation.State.Stopped)
    QTest.qWait(100)
    outer.update()  # the first frame was right: the fields went with the next repaint of the card
    QTest.qWait(100)
    assert field.isVisible()
    assert _wait_until(lambda: _is_painted(window, field))


@pytest.mark.parametrize("animate", [fade_in, pulse])
def test_an_animation_that_ends_leaves_no_effect(window, animate):
    field = _marked_field()
    window.layout().addWidget(field)
    window.show()
    animate(field, duration_ms=20)
    assert _wait_until(lambda: field.graphicsEffect() is None)


@pytest.fixture
def section(window):
    field = _marked_field()
    made = CertusCollapsible("Section", field, expanded=True)
    window.layout().addWidget(made)
    window.layout().addStretch()
    return made, field


def _says_open(section: CertusCollapsible) -> bool:
    text, tip = section._hdr.text(), section._hdr.toolTip()
    assert text[0] in "▾▸"
    assert tip.startswith("Collapse" if text[0] == "▾" else "Expand")
    return text[0] == "▾"


def test_the_arrow_follows_the_section(window, section):
    made, field = section
    assert _says_open(made)
    window.show()
    for is_open in (False, True):
        QTest.mouseClick(made._hdr, Qt.MouseButton.LeftButton)
        assert _wait_until(lambda expected=is_open: field.isVisible() is expected)
        assert made.is_expanded() is is_open
        assert _says_open(made) is is_open


def test_a_section_reopened_while_it_closes_stays_open(window, section):
    made, field = section
    window.show()
    made._hdr.click()
    made._hdr.click()
    assert _wait_until(lambda: field.graphicsEffect() is None)
    assert made.is_expanded()
    assert field.isVisible()
    assert _wait_until(lambda: _is_painted(window, field))
