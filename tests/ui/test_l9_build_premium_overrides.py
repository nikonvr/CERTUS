"""Characterization test for certus.utils.certus_ux.build_premium_overrides (L9 Phase A)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from certus.ui.certus_theme import CertusTheme
from certus.utils import certus_qss_icons
from certus.utils.certus_ux import build_premium_overrides

REF_PATH = Path(__file__).with_name("l9_build_premium_overrides_reference.json")


def _normalize(css: str) -> str:
    return css.replace(certus_qss_icons.CACHE_DIR.as_posix(), "<GLYPH_CACHE_DIR>")


def capture_snapshot(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    results: dict[str, Any] = {}
    try:
        CertusTheme.configure("light")
        css_light = build_premium_overrides()
        results["light"] = _normalize(css_light)
        assert results["light"] != css_light

        CertusTheme.configure("dark")
        css_dark = build_premium_overrides()
        results["dark"] = _normalize(css_dark)
        assert results["dark"] != css_dark

        CertusTheme.configure("light")
        monkeypatch.setattr(certus_qss_icons, "glyph_path", lambda *_a, **_kw: "")
        results["light_no_glyph"] = build_premium_overrides()
    finally:
        CertusTheme.configure("light")
    return results


@pytest.mark.parametrize("case", ["dark", "light", "light_no_glyph"])
def test_build_premium_overrides_matches_reference(qapp: Any, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    _ = qapp
    expected = json.loads(REF_PATH.read_text(encoding="utf-8"))
    actual = capture_snapshot(monkeypatch)
    assert actual[case] == expected[case]
