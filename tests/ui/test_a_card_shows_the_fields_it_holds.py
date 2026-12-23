"""What a card or a section holds must be painted, and its arrow must say whether it is open.

Seen on 2026-12-23: the material fields of STRAT and every parameter of METAL were missing from the screen. The fade of
the outer card left its opacity effect on the widget, and Qt does not paint an effect (the shadow of the inner card)
inside another one: the fields went at the first repaint of the outer card. They still answered `isVisible()`: only the pixels tell.
"""

from __future__ import annotations

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from certus.ui.certus_animations import fade_in, pulse
from certus.ui.certus_ui_widgets_cards import CertusCard
from certus.ui.certus_ui_widgets_layout import CertusCollapsible

MARK = "#ff00ff"
FADE_IS_OVER_MS = 500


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
    QTest.qWait(FADE_IS_OVER_MS)
    outer.update()  # the first frame was right: the fields went with the next repaint of the card
    QTest.qWait(100)
    assert field.isVisible()
    assert _is_painted(window, field)


@pytest.mark.parametrize("animate", [fade_in, pulse])
def test_an_animation_that_ends_leaves_no_effect(window, animate):
    field = _marked_field()
    window.layout().addWidget(field)
    window.show()
    animate(field, duration_ms=20)
    QTest.qWait(200)
    assert field.graphicsEffect() is None
