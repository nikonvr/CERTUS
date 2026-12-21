"""An unattended METAL batch (`--auto-run --auto-close`) has nobody to click a dialog.

Loading a configuration ended with a modal « Load Successful » box, twice per batch (the
launcher and the batch kickoff both load the file): the run waited forever, offscreen
included (D39 of docs/ETAT.md, seen with faulthandler on 2026-09-28).
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _window_ends_with_the_test(qapp, monkeypatch):
    from qt_lifecycle import qt_lifecycle

    yield from qt_lifecycle(qapp, monkeypatch, "METAL auto batch", main_windows_only=True)


@pytest.fixture
def dialogs(monkeypatch):
    import certus.metal.certus_metal_common as common

    opened: list[str] = []
    monkeypatch.setattr(common.QMessageBox, "information", lambda *a, **k: opened.append("information"))
    # Since U11 the confirmation goes through the window's toast (`notify_info`), a dialog only for a long message.
    from certus.ui.certus_base_app import CertusBaseApp

    monkeypatch.setattr(CertusBaseApp, "notify_info", lambda *a, **k: opened.append("information"))
    # `_post_load_config` lives in certus_metal_base_app and calls the name bound there.
    import certus.ui.certus_metal_base_app as base_app

    monkeypatch.setattr(base_app, "show_load_summary_dialog", lambda *a, **k: opened.append("summary"))
    return opened


@pytest.mark.parametrize(("module_name", "class_name"), [
    ("certus.ui.certus_metal_single_gui", "CertusMetalSingleApp"),
    ("certus.ui.certus_metal_bilayer_gui", "CertusMetalBilayerApp"),
])
def test_loading_a_configuration_in_auto_batch_opens_no_dialog(qapp, dialogs, module_name, class_name) -> None:
    import importlib

    window = getattr(importlib.import_module(module_name), class_name)()
    window._auto_batch_mode = True

    window._post_load_config("config.json", {"physical_params": {}})

    assert dialogs == []


def test_an_interactive_load_still_confirms(qapp, dialogs) -> None:
    """Negative control: outside a batch the confirmation stays, so the patch above is live."""
    from certus.ui.certus_metal_single_gui import CertusMetalSingleApp

    window = CertusMetalSingleApp()
    window._auto_batch_mode = False

    window._post_load_config("config.json", {"physical_params": {}})

    assert "information" in dialogs


def test_the_summary_patch_is_the_one_the_metal_windows_call(dialogs) -> None:
    """Negative control: `_post_load_config` calls the name bound in certus_metal_base_app, not the real dialog."""
    import certus.ui.certus_metal_base_app as base_app

    assert base_app.show_load_summary_dialog.__module__ != "certus.utils.certus_load_summary"
