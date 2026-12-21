"""The colour probe must classify what it sees: an export document is not a widget sheet."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sonde_couleurs_en_dur.py"


def _load():
    spec = importlib.util.spec_from_file_location("sonde_couleurs_en_dur", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sonde = _load()


def test_an_exported_document_written_as_an_f_string_is_markup() -> None:
    # Python 3.12+ tokenizes an f-string as FSTRING_START/MIDDLE/END, not STRING.
    source = 'def export(n):\n    html = f"""\n    <html><head><style>\n    body {{ color: #333; }}\n    </style></head>{n}</html>\n    """\n    return html\n'
    assert {3, 4, 5} <= sonde._lignes_de_balisage(source)


def test_a_pen_style_keyword_is_a_trace_not_markup() -> None:
    # `style=` is an HTML attribute only when a quoted value follows it.
    assert sonde._classe('pen = pg.mkPen("#a855f7", width=2, style=Qt.PenStyle.DashLine)', False) == "trace"
    assert sonde._classe("label = \"<b style='color: #123456'>n</b>\"", False) == "html"


def test_a_sheet_colour_is_a_declaration_not_a_word() -> None:
    # A key, a variable name or a type annotation holding the word is not a style sheet.
    assert sonde._classe('    "background": getattr(CertusTheme, "SURFACE", "#ffffff"),', False) == "indetermine"
    assert sonde._classe('    border_color = "#334155" if dark_mode else "#cbd5e1"', False) == "indetermine"
    assert sonde._classe('    color: Any = "#1e3a8a",', False) == "indetermine"
    assert sonde._classe('    "#split::handle { background-color: #7a8798; }"', False) == "qss"
    assert sonde._classe("    background: qlineargradient(stop:0 {primary}, stop:1 #2563eb);", False) == "qss"
