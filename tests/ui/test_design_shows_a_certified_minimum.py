"""The Synthesis tab says whether the design shown is a certified local minimum (owner, 2026-12-22)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from test_design_final_cleanup_at_the_end import _app_with


@pytest.fixture(autouse=True)
def _window_ends_with_the_test(qapp, monkeypatch):
    from qt_lifecycle import qt_lifecycle

    yield from qt_lifecycle(qapp, monkeypatch, "DESIGN certified minimum", main_windows_only=True)


def _tile(app):
    app.worker_manager._refresh_synthesis_kpis(0.01, app.ep_current)
    label = app.kpi_banner._values["minimum"]
    return label.text(), label.toolTip()


def test_the_design_left_by_the_final_cleanup_is_certified(qapp) -> None:
    app = _app_with({1: 2.0})
    app.optimization_manager._final_cleanup()
    text, tip = _tile(app)
    assert text == "Certified", tip
    assert "not a proof of the global minimum" in tip


def test_a_design_edited_by_hand_loses_its_certificate(qapp) -> None:
    app = _app_with({1: 2.0})
    app.optimization_manager._final_cleanup()
    moved = np.asarray(app.ep_current, dtype=float).copy()
    moved[0] += 1.0
    app.ep_current = moved
    text, tip = _tile(app)
    assert text == "Not certified"
    assert "nm" in tip


def test_an_oblique_design_without_a_target_is_not_judged(qapp) -> None:
    app = _app_with()
    app.oblique_mode = True
    text, tip = _tile(app)
    assert text not in ("Certified", "Not certified")
    assert "valid targets" in tip


def _oblique_example():
    from certus.ui.certus_design_ui import CertusDesignApp

    app = CertusDesignApp()
    app.load_config(str(Path(__file__).parents[2] / "example/example_design/JSON-design-oblique-example.json"))
    materials = app._get_materials()
    app.ep_current = np.array([550.0 / (4.0 * materials[layer.mat].n4) for layer in app._get_front_stack()])
    return app


def test_an_oblique_design_is_judged(qapp) -> None:
    """The quarter-wave start of the oblique example is no minimum."""
    text, tip = _tile(_oblique_example())
    assert text == "Not certified", tip


def test_an_oblique_design_lit_from_glass_is_not_judged(qapp) -> None:
    app = _oblique_example()
    app.incident_index_spin.setValue(1.52)
    text, tip = _tile(app)
    assert text not in ("Certified", "Not certified")
    assert "from air" in tip
