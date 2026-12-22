"""CERTUS UX audit harness.

Measures every GUI module against the ergonomics criteria used by the
2026-09-03 audit: horizontal split ratio, keyboard coverage, table usability,
tooltip coverage and click-target sizes.

CRITICAL - one process per application.
Running several CERTUS apps inside a single interpreter produces WRONG split
ratios: the lazy re-export machinery in ``certus.ui.certus_ui`` makes the
measured widths depend on module import order. Measured on 2026-09-03, the same
script gave CERTUS-DESIGN 71.9 % then 60.1 %. This harness therefore re-executes
itself once per module, which is also how the suite really runs.

Usage
-----
    python scripts\\audit_ux_certus.py                 # every module, table output
    python scripts\\audit_ux_certus.py --json          # machine-readable
    python scripts\\audit_ux_certus.py --only CERTUS_FIELD
    python scripts\\audit_ux_certus.py --worker CERTUS_RE   # internal
"""

from __future__ import annotations

import argparse
import atexit
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# name -> (module, class)
MODULES: dict[str, tuple[str, str]] = {
    "CERTUS_HUB": ("CERTUS_HUB", "CertusHub"),
    "CERTUS_DESIGN": ("certus.ui.certus_design_ui", "CertusDesignApp"),
    "CERTUS_STRAT": ("certus.ui.certus_strat_ui", "CertusStratApp"),
    "CERTUS_RE": ("CERTUS_RE", "CertusREApp"),
    "CERTUS_INDEX": ("certus.ui.certus_index_ui", "CertusIndexApp"),
    "CERTUS_INDEX_SPLINE": ("certus.ui.certus_index_spline_ui", "CertusIndexSplineApp"),
    "CERTUS_FIELD": ("certus.ui.certus_field_ui", "CertusFieldApp"),
    "CERTUS_SMOOTHER": ("certus.ui.certus_curve_smoother", "CurveSmootherGUI"),
    "CERTUS_SUBSTRATE_INDEX": ("certus.ui.certus_substrate_ui", "SubstrateIndexGUI"),
    "CERTUS_METAL_SINGLE": ("CERTUS_METAL_SINGLE", "CertusMetalSingleApp"),
    "CERTUS_METAL_BILAYER": ("CERTUS_METAL_BILAYER", "CertusMetalBilayerApp"),
}

# Acceptance thresholds - see docs/archives/UX_PLAN.md
PLOT_PCT_MIN = 65.0
PLOT_PCT_MAX = 80.0
BUTTON_MIN_W = 60  # px, for a button carrying a text label
BUTTON_MIN_H = 24  # px, click-target floor
LABEL_MAX_CHARS = 32  # beyond this a control label belongs in a tooltip
VITAL_KEYS = ("F5", "Esc", "Ctrl+S", "Ctrl+O", "F1")

#: Ce que chaque fenetre doit a un utilisateur au clavier depend de ce qu'elle fait. Un lanceur et deux utilitaires de
#: fichier ne lancent rien de long : F5 et Esc y seraient des touches qui ne font rien (CLAUDE.md, section 4).
VITAL_KEYS_BY_MODULE = {
    "CERTUS_HUB": ("Ctrl+O", "F1"),
    "CERTUS_SMOOTHER": ("Ctrl+S", "Ctrl+O", "F1"),
    "CERTUS_SUBSTRATE_INDEX": ("Ctrl+S", "Ctrl+O", "F1"),
}


def vital_keys_for(tag: str) -> tuple[str, ...]:
    """Les touches que la fenetre `tag` doit porter."""
    return VITAL_KEYS_BY_MODULE.get(tag, VITAL_KEYS)


#: The windows that have no synthesis to show, and why. A synthesis view (a tab or a KPI strip) sums up the outcome of an
#: analysis: the launcher runs none, and the two utilities have one output, which IS their plot or their table. The reason is part
#: of the data: taking a module out of this table turns the check back on for it (tests/unit/test_the_ux_audit_exempts_only_what_it_says.py).
NO_SYNTHESIS_BY_DESIGN = {
    "CERTUS_HUB": "launcher: it starts the other modules and computes nothing",
    "CERTUS_SMOOTHER": "single-purpose utility: one curve in, one smoothed curve out; its result is its plot",
    "CERTUS_SUBSTRATE_INDEX": "single-purpose utility: spectra in, one index out; its result is its plots and its tables",
}


def table_figures(tables: list) -> dict:
    """What the audit counts about tables: all of them, and the RESULT tables apart.

    A table nobody can type in (`NoEditTriggers`) is a result: a column of figures an operator wants to sort (best SEEL first) and
    to widen. A table that can be edited is an INPUT - a stack of layers, a list of spectral windows - and its row order is data:
    sorting it would describe another filter, so asking it to sort would be asking for a defect. Only result tables are judged.
    """
    from PyQt6.QtWidgets import QAbstractItemView, QHeaderView

    def sortable(t) -> bool:
        return bool(getattr(t, "isSortingEnabled", lambda: False)())

    def resizable(t) -> bool:
        header = t.horizontalHeader()
        return header is not None and header.count() > 0 and header.sectionResizeMode(0) == QHeaderView.ResizeMode.Interactive

    results = [t for t in tables if t.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers]
    return {
        "n_tables": len(tables),
        "tables_sortable": sum(map(sortable, tables)),
        "tables_resizable": sum(map(resizable, tables)),
        "n_result_tables": len(results),
        "result_tables_sortable": sum(map(sortable, results)),
        "result_tables_resizable": sum(map(resizable, results)),
    }

MARKER = "__CERTUS_AUDIT_JSON__"


def _isolate_qsettings() -> str:
    """Redirect every QSettings("CERTUS", ...) to a throw-away INI file.

    ``QSettings.setDefaultFormat(IniFormat)`` is NOT enough on Windows: the
    two-string constructor still resolved to
    ``HKEY_CURRENT_USER\\Software\\CERTUS\\...``. The audit was therefore reading
    whatever a previous session (or the pytest suite) had left in the registry,
    which is what made the measured split ratios wander - CERTUS-DESIGN read
    71.9 % on one run and 60.1 % on the next.

    The class is swapped BEFORE any certus module is imported, because those
    modules do ``from PyQt6.QtCore import QSettings`` and capture the symbol.
    """
    import PyQt6.QtCore as qtcore

    tmp = tempfile.mkdtemp(prefix="certus_audit_qs_")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    original = qtcore.QSettings

    class _IsolatedQSettings(original):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            if len(args) == 2 and all(isinstance(a, str) for a in args):
                path = os.path.join(tmp, f"{args[0]}__{args[1]}.ini")
                super().__init__(path, original.Format.IniFormat)
            else:
                super().__init__(*args, **kwargs)

    qtcore.QSettings = _IsolatedQSettings
    return tmp


#: Widgets that come and go on their own. A toast auto-closes after 2.8 s and is
#: raised when the Numba warmup ends, so whether its close button is on screen
#: depends on the JIT cache being warm - not on the interface. Recording it in the
#: skeleton made three modules fail reproducibly for a reason unrelated to the UI.
TRANSIENT_OBJECT_NAMES = ("toast", "CertusToastStack")


def _is_transient(widget) -> bool:
    """True when the widget, or an ancestor, is a self-dismissing notification."""
    node = widget
    while node is not None:
        name = node.objectName() or ""
        if any(name.startswith(p) for p in TRANSIENT_OBJECT_NAMES):
            return True
        node = node.parentWidget()
    return False


def is_inner_line_edit(widget) -> bool:
    """Le QLineEdit interne d'un QAbstractSpinBox ou d'un QComboBox editable : une piece de ce controle, pas un champ.

    Qt montre l'info-bulle du spinbox au-dessus de son champ interne : le QLineEdit qui n'en a pas laisse remonter
    l'evenement a son parent. Le compter comme un champ sans info-bulle ajoutait 14 faux constats sur 3 fenetres.
    """
    from PyQt6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit

    return isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), QAbstractSpinBox | QComboBox)


#: Les controles qu'un utilisateur de lecteur d'ecran doit pouvoir nommer : tout ce qui prend le focus ou se manipule.
def interactive_controls(win) -> list:
    """Les controles visibles d'une fenetre qui se manipulent, sans les champs internes des spinbox et des combos."""
    from PyQt6.QtWidgets import (
        QAbstractSpinBox,
        QCheckBox,
        QComboBox,
        QLineEdit,
        QPushButton,
        QRadioButton,
        QSlider,
        QToolButton,
    )

    kinds = (QPushButton, QToolButton, QCheckBox, QRadioButton, QLineEdit, QComboBox, QAbstractSpinBox, QSlider)
    return [w for w in win.findChildren(kinds) if w.isVisible() and not is_inner_line_edit(w)]


def screen_reader_name(widget) -> str:
    """Ce qu'un lecteur d'ecran annonce pour ce controle, selon la regle de Qt (PyQt6 n'expose pas QAccessible).

    Le nom accessible ; a defaut le texte du QLabel dont il est le compagnon (`setBuddy`) parmi les freres ; a defaut,
    pour un bouton, sa legende. Une chaine vide : le lecteur dit seulement « champ de saisie ». Le nom d'une classe
    (`QDoubleSpinBox`) n'est pas un nom : c'est ce que le parcours generique de `certus_a11y` pose faute de mieux.
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QAbstractButton, QLabel

    name = widget.accessibleName().strip()
    if not name and widget.parentWidget() is not None:
        for label in widget.parentWidget().findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if label.buddy() is widget:
                name = label.text()
                break
    if not name and isinstance(widget, QAbstractButton):
        name = widget.text()
    return re.sub(r"&(.)", r"\1", name).strip()


def is_poor_name(widget, name: str) -> bool:
    """Un nom qui ne dit rien : vide, sans une lettre ni un chiffre (`◐`, `✕`), le nom de la classe (`QSpinBox`), ou celui
    de l'objet (`certus_primary_btn`).

    Les deux derniers sont pires qu'un nom vide : le lecteur d'ecran les dit A LA PLACE de la legende que Qt aurait lue.
    """

    def squash(text: str) -> str:
        return re.sub(r"[\W_]+", "", text).lower()

    object_name = widget.objectName() or ""
    nothing_to_say = not re.search(r"[^\W_]", name)
    return nothing_to_say or name == type(widget).__name__ or (bool(object_name) and squash(name) == squash(object_name))


def light_only_colours() -> set[str]:
    """Les couleurs que la palette claire emploie et que la sombre n'emploie pas.

    Un widget qui en garde une apres le passage au sombre n'a pas ete repeint. La palette active est remise comme elle etait.
    """
    from certus.ui.certus_theme import CertusTheme

    was_dark = CertusTheme.DARK_MODE
    palettes: dict[str, set[str]] = {}
    try:
        for mode in ("light", "dark"):
            CertusTheme.configure(mode)
            palettes[mode] = {
                str(v).lower() for n, v in vars(CertusTheme).items() if n.isupper() and isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)
            }
    finally:
        CertusTheme.configure("dark" if was_dark else "light")
    return palettes["light"] - palettes["dark"]


def sheet_light_colours(sheet: str, light_only: set[str]) -> list[str]:
    """Les couleurs de `light_only` que porte cette feuille de style, sans la regle des infobulles.

    L'infobulle a un fond sombre et une encre claire dans les DEUX themes : ce n'est pas une couleur gelee.
    """
    without_tooltip = re.sub(r"QToolTip\s*\{[^}]*\}", "", sheet)
    return sorted({h.lower() for h in re.findall(r"#[0-9a-fA-F]{6}\b", without_tooltip)} & light_only)


def frozen_light_sheets(win, light_only: set[str]) -> list[str]:
    """Les widgets de `win` dont la feuille de style porte encore une couleur claire : `Classe|nomObjet|couleurs`."""
    from PyQt6.QtWidgets import QWidget

    stale = []
    for widget in [win, *win.findChildren(QWidget)]:
        colours = sheet_light_colours(widget.styleSheet(), light_only)
        if colours:
            stale.append(f"{type(widget).__name__}|{widget.objectName() or '-'}|{','.join(colours)}")
    return stale


_SHEET_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_SHEET_RULE = re.compile(r"([^{}]*)\{([^{}]*)\}")
_INK_OR_FILL = re.compile(r"(?<![\w-])(color|background-color|background)\s*:\s*([^;}]+)")


def declared_colour(value: str) -> str | None:
    """`#rrggbb` d'une valeur de feuille de style ; None si ce n'est pas une couleur PLEINE que l'on sait lire (degrade, transparent, translucide).

    Qt lit huit chiffres comme `#aarrggbb` et un alpha de `rgba()` jusqu'a 1 comme une fraction, au-dela comme un octet : mesure du 2026-10-01.
    """
    from PyQt6.QtGui import QColor

    text = _SHEET_COMMENT.sub("", value).replace("!important", "").strip()
    if not text or "gradient" in text or text.lower() in ("transparent", "inherit", "none"):
        return None
    rgba = re.fullmatch(r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)(%?)\s*\)", text)
    if rgba:
        raw = float(rgba.group(4))
        alpha = raw / 100 if rgba.group(5) else (raw if raw <= 1 else raw / 255)
        opaque = QColor(int(rgba.group(1)), int(rgba.group(2)), int(rgba.group(3)))
        return opaque.name() if alpha >= 0.99 else None
    colour = QColor(text)
    return colour.name() if colour.isValid() and colour.alpha() == 255 else None


def sheet_contrast_pairs(sheet: str) -> list[tuple[str, str, str]]:
    """`(selecteur, encre, fond)` de chaque regle de `sheet` qui declare une encre ET un fond pleins.

    Sont ecartees les regles `:disabled` (une commande inactive n'a pas a etre lisible, WCAG 1.4.3) et celle des infobulles (fond
    sombre, encre claire dans les DEUX themes). Une feuille sans accolades est une seule regle ; la derniere declaration d'une
    propriete l'emporte, et une declaration que l'on ne sait pas lire (degrade) efface la precedente : on ne juge que ce qu'on lit.
    """
    text = _SHEET_COMMENT.sub("", sheet)
    blocks = _SHEET_RULE.findall(text)
    if not blocks and "{" not in text and text.strip():
        blocks = [("", text)]
    pairs = []
    for selector, body in blocks:
        if ":disabled" in selector or "QToolTip" in selector:
            continue
        ink = fill = None
        for key, value in _INK_OR_FILL.findall(body):
            colour = declared_colour(value)
            if key == "color":
                ink = colour
            else:
                fill = colour
        if ink and fill:
            pairs.append((selector.strip(), ink, fill))
    return pairs


def low_contrast_sheets(win, minimum: float = 4.5) -> list[str]:
    """Les feuilles de `win` dont une regle apparie une encre et un fond sous `minimum`:1 : `Classe|nomObjet|selecteur|encre sur fond = rapport`."""
    from PyQt6.QtWidgets import QWidget

    from certus.ui.certus_a11y import contrast_ratio

    found = []
    for widget in [win, *win.findChildren(QWidget)]:
        for selector, ink, fill in sheet_contrast_pairs(widget.styleSheet()):
            if ink == fill:  # un filet dessine d'une seule couleur (QFrame HLine : `color` et `background` pareils), pas un texte
                continue
            ratio = contrast_ratio(ink, fill)
            if ratio < minimum:
                found.append(f"{type(widget).__name__}|{widget.objectName() or '-'}|{selector[:60]}|{ink} sur {fill} = {ratio:.2f}")
    return found


def owns_undo_machinery(win) -> bool:
    """La fenetre peut-elle annuler ? `undo_stack` seul ne le dit pas : CertusBaseApp le donne a TOUTES les fenetres.

    Elle le peut si elle sait REJOUER un etat (`front_table`, le test meme de `CertusBaseApp._save_undo_state`) ou si
    elle a sa propre ecriture (STRAT). Une pile que personne n'ecrit, ou que rien ne relit, n'est pas un annuler.
    """
    from certus.ui.certus_base_app import CertusBaseApp

    own = getattr(type(win), "_save_undo_state", None)
    own_writer = own is not None and own is not CertusBaseApp._save_undo_state
    return hasattr(win, "undo_stack") and (hasattr(win, "front_table") or own_writer)


def libelle_affiche(source: str) -> str:
    """Ce que Qt PEINT, a partir du texte source d'un libelle.

    Un signe double se peint en signe simple ; un signe seul est le prefixe du raccourci
    et disparait. 🔴 Cette ligne effacait les deux, donc le cliquet rendait le MEME texte
    avant et apres la correction de l'etape 3.0 : il ne pouvait ni la constater ni la
    proteger. Mesure le 2026-09-07 sur les quatre onglets concernes.

    🔑 Source unique : `tests/ui/test_ux_index_detach.py` en portait une copie, et deux
    copies d'une meme regle divergent au premier correctif.
    """
    return re.sub(r"&(.)", r"\1", source).strip()


def skeleton(win) -> list[str]:
    """One line per interactive control, in traversal order.

    A QTabWidget contributes its tab titles, so losing or renaming a tab shows up
    here too. Measured 2026-09-04 on three modules, two consecutive runs each:
    identical every time (DESIGN 118 controls, FIELD 52, METAL_SINGLE 33).

    Transient notifications are skipped - see TRANSIENT_OBJECT_NAMES.
    """
    from PyQt6.QtWidgets import (
        QAbstractSpinBox,
        QCheckBox,
        QComboBox,
        QLineEdit,
        QPushButton,
        QRadioButton,
        QTabWidget,
        QToolButton,
    )

    out = []
    for w in win.findChildren(
        (
            QPushButton,
            QToolButton,
            QCheckBox,
            QRadioButton,
            QComboBox,
            QLineEdit,
            QAbstractSpinBox,
            QTabWidget,
        )
    ):
        if not w.isVisible() or _is_transient(w):
            continue
        if isinstance(w, QTabWidget):
            # ONE ENTRY PER TAB, not one joined signature. The joined form made
            # ADDING a tab look like a removal - the baseline string simply no
            # longer existed - which contradicts this guard's own contract that
            # additions are allowed. Measured 2026-09-04: wiring the Help menu
            # into RE reported its whole tab widget as "missing". Per-tab entries
            # still catch a lost or renamed tab, and they name which one.
            out.extend(f"{type(w).__name__}|{libelle_affiche(w.tabText(i))[:48]}" for i in range(w.count()))
            continue
        label = (w.text() if hasattr(w, "text") else "") or ""
        out.append(f"{type(w).__name__}|{(label or w.objectName())[:48]}")
    return out


def clipped_texts(win) -> dict[str, list[str]]:
    """The texts of the visible interface that lack room, as `kind|text|needed>given`, in two lists.

    `clipped`: the text itself is wider than what it is drawn in, so the user sees it cut (a label, a button, a check
    box) or ended by an ellipsis (a table header). `tight`: the text is whole, but only because it eats the padding its
    widget asks for (the size hint is wider than the widget). What the user does not see (another tab, a collapsed
    panel) is not measured, and a label that wraps is not cut by its width.

    Widths are those of the font the widget draws with. A label in rich text has no plain width: its size hint decides.
    A header is counted clipped on the margin of the style (PM_HeaderMargin); a style sheet that pads its sections more
    hides a few pixels from this count, and they show in `tight`.
    """
    import re

    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QAbstractButton, QHeaderView, QLabel, QStyle

    def shown(text: str) -> str:
        return " ".join(re.sub(r"<[^>]+>", "", text).split())[:60]

    def advance(widget, text: str) -> int:
        plain = text.replace("&&", "\x00").replace("&", "").replace("\x00", "&") if isinstance(widget, QAbstractButton) else text
        return max((widget.fontMetrics().horizontalAdvance(line) for line in plain.split("\n")), default=0)

    clipped: set[str] = set()
    tight: set[str] = set()
    for widget in [*win.findChildren(QLabel), *win.findChildren(QAbstractButton)]:
        text = widget.text()
        if not shown(text) or not widget.isVisible() or _is_transient(widget):
            continue
        is_label = isinstance(widget, QLabel)
        if is_label and (widget.wordWrap() or not widget.pixmap().isNull()):
            continue
        kind = "label" if is_label else "button"
        hint, width = widget.sizeHint().width(), widget.width()
        rich = is_label and "<" in text and ">" in text
        if rich:
            needed, given = hint, width
        elif is_label:
            needed, given = advance(widget, text), widget.contentsRect().width()
        else:
            icon = 0 if widget.icon().isNull() else widget.iconSize().width() + 4
            needed, given = advance(widget, text) + icon, width
        if needed > given + 1:
            clipped.add(f"{kind}|{shown(text)}|{needed}>{given}")
        elif hint > width + 1:
            tight.add(f"{kind}|{shown(text)}|{hint}>{width}")
    for header in win.findChildren(QHeaderView):
        if header.orientation() != Qt.Orientation.Horizontal or not header.isVisible() or header.model() is None:
            continue
        margin = header.style().pixelMetric(QStyle.PixelMetric.PM_HeaderMargin, None, header)
        for section in range(header.count()):
            if header.isSectionHidden(section):
                continue
            text = str(header.model().headerData(section, Qt.Orientation.Horizontal) or "")
            if not shown(text):
                continue
            given = header.sectionSize(section)
            # A header may hold several lines (the unit under the name): its width is that of its longest line.
            needed = max(header.fontMetrics().horizontalAdvance(line) for line in text.split("\n")) + 2 * margin
            if needed > given + 1:
                clipped.add(f"header|{shown(text)}|{needed}>{given}")
            elif header.sectionSizeHint(section) > given + 1:
                tight.add(f"header|{shown(text)}|{header.sectionSizeHint(section)}>{given}")
    return {"clipped": sorted(clipped), "tight": sorted(tight)}


def zoom_indicators(win) -> list[str]:
    """`where|text` for each visible label that shows the interface scale ("Zoom 100%").

    `where` is `status bar` when the label sits in a status bar of the window, else the class of its parent: a label
    parented to the window itself is drawn on its top-left corner, under the menu bar.
    """
    import re

    from PyQt6.QtWidgets import QLabel, QStatusBar

    bars = win.findChildren(QStatusBar)
    found = []
    for label in win.findChildren(QLabel):
        if label.isVisible() and not _is_transient(label) and re.fullmatch(r"Zoom \d+ ?%", label.text().strip()):
            inside = any(bar.isAncestorOf(label) for bar in bars)
            found.append(f"{'status bar' if inside else type(label.parentWidget()).__name__}|{label.text().strip()}")
    return sorted(found)


def unlabelled_counters(win) -> list[str]:
    """The numbers of the status bar that no word names, as the piece of text that holds each.

    A status bar label is read piece by piece (pieces are separated by `|`). A piece that shows a number and no word
    of two letters or more is a bare counter: `0`, or a number beside a pictogram. A percentage says what it is.
    """
    import re

    from PyQt6.QtWidgets import QLabel, QStatusBar

    found = []
    for bar in win.findChildren(QStatusBar):
        for label in bar.findChildren(QLabel):
            if not label.isVisible() or _is_transient(label):
                continue
            found.extend(
                " ".join(piece.split())
                for piece in label.text().split("|")
                if re.search(r"\d", piece) and not re.search(r"\d\s*%", piece) and not re.search(r"[^\W\d_]{2,}", piece)
            )
    return found


#: The object names the application sheet styles as a button role (`certus.utils.certus_ux.Objects`).
BUTTON_ROLE_NAMES = {
    "CertusPrimaryBtn": "primary",
    "CertusFeaturedBtn": "primary",
    "CertusDangerBtn": "danger",
    "CertusSuccessBtn": "success",
    "CertusGhostBtn": "ghost",
    "CertusIconBtn": "icon",
}


def button_role(button) -> str:
    """The role a push button is painted with: `primary`, `danger`, `secondary`, ..., `default`, or `raw:<colour>`.

    Read, in this order, from the object name that the application sheet styles (`CertusPrimaryBtn`), from the variant
    that `CertusTheme.get_button_style` writes at the head of a sheet (`/*B:primary*/`, `/*B:token:DANGER*/`), from the
    palette token of the fill (`#0f62fe/*T:PRIMARY*/`), and last from a fill written as a bare colour, which no theme
    follows (`raw:#5a3a00`). A button with none of these is drawn by the application sheet: `default`.
    """
    import re

    role = BUTTON_ROLE_NAMES.get(button.objectName())
    if role:
        return role
    sheet = button.styleSheet() or ""
    marker = re.search(r"/\*B:(?:token:)?([A-Za-z_]+)\*/", sheet)
    if marker:
        return marker.group(1).lower()
    fill = re.search(r"QPushButton\s*\{[^}]*?background(?:-color)?\s*:\s*([^;}]+)", sheet) or re.search(
        r"^\s*background(?:-color)?\s*:\s*([^;}]+)", sheet, re.MULTILINE
    )
    if not fill:
        return "default"
    value = fill.group(1).strip()
    token = re.search(r"/\*T:([A-Z_]+)\*/", value)
    if token:
        return token.group(1).lower()
    if value.split("/*")[0].strip().lower() in {"transparent", "none"}:
        return "ghost"
    return f"raw:{value.split('/*')[0].strip()}"


def action_buttons(win) -> list[str]:
    """`role|text` for each push button visible at opening; the text keeps its letters, digits and punctuation only."""
    from PyQt6.QtWidgets import QPushButton

    found = []
    for button in win.findChildren(QPushButton):
        if not button.isVisible() or _is_transient(button):
            continue
        kept = "".join(ch for ch in button.text().replace("&", "") if ch.isascii() or ch.isalpha())
        found.append(f"{button_role(button)}|{' '.join(kept.split())}")
    return sorted(found)


#: A pictogram drawn by the emoji font of the system: its look depends on the machine (U8). The typographic shapes the
#: suite uses as glyphs (▶ ■ ◆ ◈ ⬡ ◐ → ✓) are text, drawn by the text font, and are not counted.
EMOJI = re.compile("[\U0001f300-\U0001faff☀-⛿✀-➿⭐⭕⏩-⏺⌚⌛]️?")
TEXT_GLYPHS = frozenset("✓✔✕✗✦★➔➜")


def emoji_labels(win) -> list[str]:
    """`kind|text` for each visible label, button, tab or group title that draws an emoji (U8)."""
    from PyQt6.QtWidgets import QAbstractButton, QGroupBox, QLabel, QTabBar

    def has_emoji(text: str) -> bool:
        return any(m.group(0)[0] not in TEXT_GLYPHS for m in EMOJI.finditer(text or ""))

    found = []
    for widget in win.findChildren((QAbstractButton, QLabel, QGroupBox, QTabBar)):
        if not widget.isVisible() or _is_transient(widget):
            continue
        if isinstance(widget, QTabBar):
            texts = [widget.tabText(i) for i in range(widget.count())]
        elif isinstance(widget, QGroupBox):
            texts = [widget.title()]
        else:
            texts = [widget.text()]
        found.extend(f"{type(widget).__name__}|{' '.join(t.split())[:60]}" for t in texts if has_emoji(t))
    return sorted(found)


def empty_plots(win) -> list[str]:
    """The title of each visible pyqtgraph plot that holds no data and carries no card saying what to do (U10, C1)."""
    try:
        import pyqtgraph as pg
    except ImportError:
        return []
    from PyQt6.QtWidgets import QWidget

    from certus.ui.certus_empty_state import PLOT_EMPTY_STATE_NAME, plot_has_data

    found = []
    for plot in win.findChildren(pg.PlotWidget):
        if not plot.isVisible() or plot_has_data(plot):
            continue
        cards = [c for c in plot.findChildren(QWidget, PLOT_EMPTY_STATE_NAME) if c.isVisible()]
        if not cards:
            label = plot.getPlotItem().titleLabel
            found.append(str(label.text if label is not None else "") or "(untitled)")
    return sorted(found)


def font_sizes(win) -> dict:
    """The point sizes painted on the visible texts of the window, with how many texts each (U9).

    `scale` gives the painted size of Typography.CAPTION and BODY in the same process: a point size depends on the
    resolution of the screen, and the offscreen one is not 96 dpi.
    """

    from PyQt6.QtGui import QFont, QFontInfo
    from PyQt6.QtWidgets import QAbstractButton, QAbstractSpinBox, QComboBox, QGroupBox, QLabel, QLineEdit, QTabBar

    from certus.utils.certus_ux import Typography

    def painted(font) -> float:
        return round(QFontInfo(font).pointSizeF(), 1)

    sizes: Counter = Counter()
    for widget in win.findChildren((QAbstractButton, QLabel, QGroupBox, QTabBar, QLineEdit, QComboBox, QAbstractSpinBox)):
        if not widget.isVisible() or _is_transient(widget):
            continue
        if isinstance(widget, (QLabel, QAbstractButton)) and not widget.text().strip():
            continue
        sizes[painted(widget.font())] += 1
    scale = {}
    for name in ("CAPTION", "BODY"):
        font = QFont(win.font())
        font.setPointSize(getattr(Typography, name))
        scale[name] = painted(font)
    return {"sizes": {str(k): v for k, v in sorted(sizes.items())}, "scale": scale}


def painted_role_fills(win) -> list[str]:
    """`role|text|painted|expected` for each enabled, visible primary or danger button.

    A role is a promise that a sheet must keep: an object name paints nothing in a window that does not install the
    application sheet (FIELD painted its `CertusDangerBtn` #f5f5f5, measured 2026-11-12). The pixel read is 6 px inside
    the left edge, half-way down, clear of the label and of the rounded corner.
    """
    from PyQt6.QtWidgets import QPushButton

    from certus.ui.certus_theme import CertusTheme

    expected = {"primary": str(CertusTheme.PRIMARY), "danger": str(CertusTheme.DANGER)}
    found = []
    for button in win.findChildren(QPushButton):
        role = button_role(button)
        if role not in expected or not button.isVisible() or not button.isEnabled() or _is_transient(button):
            continue
        image = button.grab().toImage()
        painted = image.pixelColor(6, image.height() // 2).name()
        found.append(f"{role}|{' '.join(button.text().split())}|{painted}|{expected[role].lower()}")
    return sorted(found)


_CONFIRM_S = 1.5


def wait_until_built(read, pump, floor_s: float = 1.5, budget_s: float = 30.0, step_s: float = 0.05) -> dict:
    """Wait until the list of controls given by `read` stops changing, and stays unchanged for `_CONFIRM_S` more.

    An unchanging count is NOT proof that the window finished building. Three
    identical readings span 150 ms, while the startup timers deferred in this
    suite reach 600 ms (1200 ms for the HUB splash) - and a window blocked in a
    Numba compilation reports a perfectly constant count for as long as it is
    blocked. Measured 2026-09-04 on CERTUS_DESIGN: the first worker of a cold
    series returns 84 controls with stable=True and settle=1.53 s; warm, the
    same code returns 86. So the count is read again after a pause that outlasts
    those timers. A count that moved means the window was still building: wait for
    it to settle again, within the budget. Until 2026-12-22 the worker gave up
    there; on a busy machine its three attempts fell in the same trap (131
    controls, then 141), one minute each.
    """
    started = time.monotonic()
    limit = started + budget_s
    rounds, delta, added = 0, 0, []
    while time.monotonic() < limit:
        rounds += 1
        previous, same = -1, 0
        # Three identical readings in a row, and never before the fixed floor
        # that lets the 600 ms onboarding timer fire.
        while (same < 3 or time.monotonic() < started + floor_s) and time.monotonic() < limit:
            pump()
            time.sleep(step_s)
            count = len(read())
            same = same + 1 if count == previous else 0
            previous = count
        settled = same >= 3
        before = Counter(read())
        confirm_until = time.monotonic() + _CONFIRM_S
        while time.monotonic() < confirm_until:
            pump()
            time.sleep(step_s)
        pump()
        after = Counter(read())
        delta = after.total() - before.total()
        added = sorted((after - before).elements())
        if settled and after == before:
            return {"stable": True, "elapsed_s": round(time.monotonic() - started, 2), "rounds": rounds, "delta": 0, "last_added": []}
    return {"stable": False, "elapsed_s": round(time.monotonic() - started, 2), "rounds": rounds, "delta": delta, "last_added": added}


def _measure(tag: str, modname: str, clsname: str, width: int = 1920, height: int = 1080) -> dict:
    """Instantiate one app and collect every metric. Runs in a dedicated process."""
    # The offscreen plugin resolves NO font unless QT_QPA_FONTDIR points at a font
    # directory: every glyph then renders as the missing-glyph box, whose advance
    # width is not a real one. Measured 2026-09-04 on "Enable QWOT penalty":
    #   offscreen bare            228 px
    #   offscreen + FONTDIR       78 px  (default family, still wrong)
    #   offscreen + FONTDIR + pinned Segoe UI 9pt   114 px
    #   real windows platform                       115 px
    # Pinning the family is what makes the measurement both headless and true.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

    _isolate_qsettings()

    from PyQt6.QtGui import QAction, QFont, QFontDatabase, QKeySequence, QShortcut
    from PyQt6.QtWidgets import (
        QAbstractSpinBox,
        QApplication,
        QCheckBox,
        QComboBox,
        QLabel,
        QLineEdit,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSplitter,
        QTableView,
        QTabWidget,
        QToolButton,
    )

    app = QApplication.instance() or QApplication(sys.argv[:1])

    # After the QApplication, before any certus module: the cache of the compiled kernels is keyed by their sources (ETAT D49).
    from certus.core.certus_core import ensure_numba_cache_dir

    ensure_numba_cache_dir()
    _PINNED_FAMILY = "Segoe UI"
    if _PINNED_FAMILY not in QFontDatabase.families():
        raise SystemExit(
            f"AUDIT ABORTED: font '{_PINNED_FAMILY}' did not resolve. "
            "Every width would be measured on a machine that does not exist."
        )
    app.setFont(QFont(_PINNED_FAMILY, 10))

    from certus.ui.certus_theme import CertusTheme

    CertusTheme.configure("light")

    cls = getattr(__import__(modname, fromlist=[clsname]), clsname)

    # CertusTheme.configure("light") above fixes the COLOURS, but the theme
    # toggle and the OS frame call load_theme_config() directly, and that reads a
    # config FILE which _isolate_qsettings does not cover. Measured 2026-09-04:
    # the persisted preference here is "dark", so the toggle recorded itself as
    # 'CertusThemeToggle|◑' - on a machine set to light it would be '◐', and the
    # skeleton baseline would then fail for a reason absent from the code.
    # Every importer captured the symbol with `from ... import`, so patch them all.
    # The preference lives in memory: the toggle measured at the end must not write the user's configuration.
    theme_state = {"mode": "light"}
    for _mod in list(sys.modules.values()):
        if getattr(_mod, "load_theme_config", None) is not None:
            try:
                _mod.load_theme_config = lambda: theme_state["mode"]
            except (AttributeError, TypeError):  # C extensions and frozen modules
                pass
        if getattr(_mod, "save_theme_config", None) is not None:
            try:
                _mod.save_theme_config = lambda mode: theme_state.__setitem__("mode", mode) or True
            except (AttributeError, TypeError):
                pass

    # What the window says about itself while it is built: a shortcut asked for a key that is already taken. Read at
    # the creation of the log record: a window may replace the handlers of its logger while it starts.
    import logging

    conflicts: list[str] = []
    make_record = logging.getLogRecordFactory()

    def _listening(*args, **kwargs) -> logging.LogRecord:
        record = make_record(*args, **kwargs)
        if record.levelno >= logging.WARNING and "already claimed" in record.getMessage():
            conflicts.append(record.getMessage())
        return record

    logging.setLogRecordFactory(_listening)
    win = cls()
    app.setFont(QFont(_PINNED_FAMILY, 10))
    win.setFont(QFont(_PINNED_FAMILY, 10))
    win.resize(width, height)
    win.show()

    # Drain the deferred timers before measuring. Several modules re-lay out from
    # QTimer.singleShot(0 / 100 / 600) - warmup, apply_default_layout, onboarding.
    # Measuring after two bare processEvents() gave CERTUS-INDEX 58.0 % on one run
    # and 77.9 % on the next: the ratio depended on which timers had fired.
    #
    # A fixed delay is not enough either: under the load of a full pytest run the
    # same modules had not finished building, and CERTUS-DESIGN reported a missing
    # tab that is present when the test runs alone. So wait for the control count
    # to STOP CHANGING - the interface itself says when it is done.
    built = wait_until_built(lambda: skeleton(win), app.processEvents)

    out: dict = {"app": tag}
    out["skeleton_stable"] = built["stable"]
    out["skeleton_settle_s"] = built["elapsed_s"]
    out["skeleton_settle_rounds"] = built["rounds"]
    out["skeleton_confirm_delta"] = built["delta"]
    if not built["stable"]:
        # The budget ran out: _run_worker retries, and the retry runs warm.
        out["ERROR"] = f"skeleton was still building after {built['elapsed_s']} s: {built['last_added'][:12]}"
    out["window"] = f"{width}x{height}"
    out["qpa_platform"] = os.environ.get("QT_QPA_PLATFORM", "default")
    out["font_family"] = QApplication.font().family()
    out["font_point"] = QApplication.font().pointSizeF()
    out["font_resolved"] = QApplication.font().family() in QFontDatabase.families()

    # --- horizontal split -----------------------------------------------------
    split = win.centralWidget()
    if not isinstance(split, QSplitter):
        split = next(
            (s for s in win.findChildren(QSplitter) if s.orientation().name == "Horizontal" and s.count() >= 2),
            None,
        )
    if split is not None and sum(split.sizes()):
        sizes = split.sizes()
        left = split.widget(0)
        out["left_px"] = sizes[0]
        out["plot_pct"] = round(100.0 * sizes[-1] / sum(sizes), 1)
        out["left_min_px"] = left.minimumSizeHint().width() if left is not None else None
    else:
        out["left_px"] = out["plot_pct"] = out["left_min_px"] = None

    # A vertical scrollbar in a control panel is normal. A HORIZONTAL one means part
    # of the interface is simply unreachable without scrolling sideways.
    # left.minimumSizeHint() cannot see this: the QScrollArea absorbs its content's
    # width. Measured 2026-09-04, CERTUS_STRAT: minimumSizeHint says 446 px while the
    # scroll area's content demands 886 px in a 556 px viewport.
    out["panel_hscroll_px"] = 0
    if split is not None and split.widget(0) is not None:
        for area in split.widget(0).findChildren(QScrollArea):
            # A page never shown keeps Qt's default 640x480 geometry and reports
            # an overflow it does not have (that false positive credited
            # INDEX_SPLINE with 143 px on 2026-09-04).
            if not area.isVisible():
                continue
            bar = area.horizontalScrollBar()
            # Content can be unreachable two ways: a visible scrollbar, or
            # ScrollBarAlwaysOff with content wider than the viewport. Testing
            # isVisible() alone missed the second, which is the worse of the two:
            # nothing on screen says the content is there. Measured 2026-09-04 at
            # 1366x768: METAL_SINGLE 143 px, METAL_BILAYER 24 px, both reported 0.
            if bar is not None and bar.maximum() > 0:
                out["panel_hscroll_px"] = max(out["panel_hscroll_px"], int(bar.maximum()))

    # --- tabs -----------------------------------------------------------------
    titles = [tw.tabText(i).replace("&", "").strip() for tw in win.findChildren(QTabWidget) for i in range(tw.count())]
    joined = " | ".join(t.lower() for t in titles)
    # The ORDERED list, because nothing else records it: the skeleton used to
    # carry tab order by accident, in the joined signature that has just been
    # split per tab. Order is a real requirement (the promotional tab must not
    # sit before the synthesis tab), so it gets recorded on purpose instead.
    out["tab_titles"] = titles
    out["n_tabs"] = len(titles)
    out["has_synthesis"] = any(k in joined for k in ("synthesis", "overview", "synth"))
    out["marketing_tabs"] = sum(1 for t in titles if any(k in t.lower() for k in ("why certus", "about")))

    # --- click targets --------------------------------------------------------
    buttons = [b for b in win.findChildren((QPushButton, QToolButton)) if b.isVisible()]
    out["n_buttons"] = len(buttons)
    # Only buttons carrying a real caption. A 28 px "+" or "-" stepper is a
    # legitimate icon button, not a cramped label.
    out["btn_narrow"] = sum(1 for b in buttons if len(b.text().strip()) >= 3 and b.width() < BUTTON_MIN_W)
    out["btn_short"] = sum(1 for b in buttons if b.height() < BUTTON_MIN_H)
    out["btn_no_tooltip"] = sum(1 for b in buttons if not b.toolTip().strip())

    # --- inputs ---------------------------------------------------------------
    inputs = [
        w
        for w in win.findChildren((QLineEdit, QComboBox, QAbstractSpinBox, QCheckBox))
        if w.isVisible() and not is_inner_line_edit(w)
    ]
    out["n_inputs"] = len(inputs)
    out["input_no_tooltip"] = sum(1 for w in inputs if not w.toolTip().strip())

    # --- accessible names: what a screen reader says -------------------------------
    controls = interactive_controls(win)
    unnamed = [w for w in controls if is_poor_name(w, screen_reader_name(w))]
    out["n_interactive"] = len(controls)
    out["a11y_unnamed"] = [f"{type(w).__name__}|{w.objectName() or '-'}|{w.toolTip()[:40]}" for w in unnamed]
    out["a11y_named_pct"] = round(100.0 * (len(controls) - len(unnamed)) / len(controls), 1) if controls else None
    out["a11y_names"] = [f"{type(w).__name__}|{screen_reader_name(w)[:60]}" for w in controls]

    # --- tables ---------------------------------------------------------------
    # QTableWidget IS-A QTableView: findChildren(QTableView) already returns every
    # QTableWidget. Adding the two lists counted every table twice, which is why the
    # suite was reported as having 32 tables when it has 16.
    out.update(table_figures(win.findChildren(QTableView)))

    # --- keyboard -------------------------------------------------------------
    seqs = {QKeySequence(sc.key()).toString() for sc in win.findChildren(QShortcut)}
    for act in win.findChildren(QAction):
        for ks in act.shortcuts():
            seqs.add(QKeySequence(ks).toString())
    seqs.discard("")
    out["n_shortcuts"] = len(seqs)
    out["missing_vital_keys"] = [k for k in vital_keys_for(tag) if k not in seqs]
    out["has_undo_key"] = "Ctrl+Z" in seqs
    out["has_undo_stack"] = owns_undo_machinery(win)

    # --- long control labels (they dictate panel width) -----------------------
    long_labels: list[str] = []
    if split is not None and split.widget(0) is not None:
        for c in split.widget(0).findChildren((QCheckBox, QPushButton, QRadioButton)):
            text = (c.text() or "").strip()
            if len(text) > LABEL_MAX_CHARS:
                long_labels.append(text)
    out["long_labels"] = long_labels
    out["n_long_labels"] = len(long_labels)

    # --- misc -----------------------------------------------------------------
    out["has_kpi_banner"] = hasattr(win, "kpi_banner")
    out["accepts_drops"] = bool(win.acceptDrops())
    out["persists_tables"] = hasattr(win, "_qs_save_table_headers")
    out["skeleton"] = skeleton(win)
    out.update(clipped_texts(win))
    out["zoom_indicators"] = zoom_indicators(win)
    out["unlabelled_counters"] = unlabelled_counters(win)
    out["action_buttons"] = action_buttons(win)
    out["painted_role_fills"] = painted_role_fills(win)
    out["emoji_labels"] = emoji_labels(win)
    out["font_sizes"] = font_sizes(win)
    out["empty_plots"] = empty_plots(win)
    logging.setLogRecordFactory(make_record)
    out["shortcut_conflicts"] = conflicts
    # The scale the window was really drawn at: a `--scale` that does not reach Qt would audit 1x and say HiDPI (U13).
    out["device_pixel_ratio"] = round(win.devicePixelRatioF(), 3)
    out["toasts"] = sorted(
        " ".join(label.text().split())
        for label in win.findChildren(QLabel)
        if label.objectName() == "toast-body" and label.isVisible()
    )

    # --- the theme toggle reaches the widget sheets (LAST: it changes the palette) -----------------------
    from PyQt6.QtWidgets import QWidget

    toggles = [w for w in win.findChildren(QWidget) if type(w).__name__ == "CertusThemeToggle"]
    out["dark_stale"] = None
    out["low_contrast_light"] = low_contrast_sheets(win)
    out["low_contrast_dark"] = None
    if toggles:
        light_only = light_only_colours()
        toggles[0].toggle()
        _settle_until = time.monotonic() + 1.0
        while time.monotonic() < _settle_until:
            app.processEvents()
            time.sleep(0.02)
        out["dark_stale"] = frozen_light_sheets(win, light_only)
        out["low_contrast_dark"] = low_contrast_sheets(win)

    win.close()
    return out


def _verdicts(row: dict) -> list[str]:
    """Human-readable failures for one module."""
    bad: list[str] = []
    pct = row.get("plot_pct")
    if pct is not None and pct < PLOT_PCT_MIN:
        bad.append(f"plot area {pct} % < {PLOT_PCT_MIN} %")
    lmin, lpx = row.get("left_min_px"), row.get("left_px")
    if lmin and lpx and lmin > lpx:
        bad.append(f"control panel overflows ({lmin} px needed, {lpx} px given)")
    if row.get("panel_hscroll_px"):
        bad.append(f"control panel hides {row['panel_hscroll_px']} px behind a horizontal scrollbar")
    # Only RESULT tables are judged (see `table_figures`): an editable table is an input, and its row order is data.
    if row.get("n_result_tables") and not row.get("result_tables_sortable"):
        bad.append(f"{row['n_result_tables']} result tables, none sortable")
    # A table set to Stretch fills the width on purpose; only flag a module where
    # no result table is either sortable or resizable.
    if row.get("n_result_tables") and not row.get("result_tables_resizable") and not row.get("result_tables_sortable"):
        bad.append(f"{row['n_result_tables']} result tables, neither sortable nor resizable")
    if row.get("missing_vital_keys"):
        bad.append("missing keys: " + ", ".join(row["missing_vital_keys"]))
    if row.get("btn_narrow"):
        bad.append(f"{row['btn_narrow']} buttons < {BUTTON_MIN_W} px wide")
    if row.get("btn_short"):
        bad.append(f"{row['btn_short']} buttons < {BUTTON_MIN_H} px high")
    if row.get("n_long_labels"):
        bad.append(f"{row['n_long_labels']} control labels > {LABEL_MAX_CHARS} chars")
    if row.get("has_undo_stack") and not row.get("has_undo_key"):
        bad.append("undo_stack present but no Ctrl+Z")
    if row.get("marketing_tabs"):
        bad.append(f"{row['marketing_tabs']} marketing tab(s) in the plot area")
    if row.get("input_no_tooltip"):
        bad.append(f"{row['input_no_tooltip']} inputs without a tooltip")
    if row.get("btn_no_tooltip"):
        bad.append(f"{row['btn_no_tooltip']} buttons without a tooltip")
    if row.get("dark_stale"):
        bad.append(f"{len(row['dark_stale'])} widget sheets keep a light colour after the dark toggle")
    bad.extend(
        f"{len(row[f'low_contrast_{theme}'])} widget sheets pair an ink and a fill under 4.5:1 in the {theme} theme"
        for theme in ("light", "dark")
        if row.get(f"low_contrast_{theme}")
    )
    if row.get("a11y_unnamed"):
        bad.append(f"{len(row['a11y_unnamed'])} of {row['n_interactive']} controls have no name for a screen reader")
    # A permanent KPI strip answers the same need as a synthesis tab - CERTUS-STRAT
    # uses one because its plot area is a QStackedWidget, not a QTabWidget.
    if not row.get("has_synthesis") and not row.get("has_kpi_banner") and row.get("app") not in NO_SYNTHESIS_BY_DESIGN:
        bad.append("no synthesis view (neither tab nor KPI banner)")
    return bad


#: Les lignes deja mesurees, par (module, largeur, hauteur). Une fenetre coute 10 a 15 s a mesurer (un processus, la construction, l'attente que les
#: minuteries se vident), et quatre fichiers de `tests/ui/` (squelette, hauteur des boutons, ordre des onglets, cliquet) demandaient les MEMES onze
#: lignes a 1920 x 1080 : l'arbre ne change pas pendant une session, la mesure non plus. Les lecteurs recoivent une COPIE : aucun ne peut abimer celle des autres.
_ROWS: dict[tuple[str, int, int, float], dict] = {}


def _run_worker(tag: str, width: int = 1920, height: int = 1080, fresh: bool = False, scale: float = 1.0) -> dict:
    """La mesure d'un module a une taille. `fresh=True` la refait meme si elle est en memoire (jamais une ligne en ERROR n'est gardee)."""
    # `scale` : le facteur d'echelle de l'ecran (1,5 = Windows a 150 %) ; `width` et `height` sont alors LOGIQUES,
    # ce que voit la fenetre : 1920x1080 a 150 % donne 1280x720 (U13).
    key = (tag, width, height, scale)
    if not fresh and key in _ROWS:
        return copy.deepcopy(_ROWS[key])
    env = dict(
        os.environ,
        PYTHONIOENCODING="utf-8",
        QT_QPA_PLATFORM="offscreen",
        QT_QPA_FONTDIR=r"C:\Windows\Fonts",
    )
    if scale != 1.0:
        env["QT_SCALE_FACTOR"] = f"{scale:g}"
    # Three retries: instantiating a full Qt app occasionally fails on a cold
    # offscreen platform, and a spurious ERROR row would look like a regression.
    # If all 3 fail, exit with explicit error code and message.
    row: dict = {"app": tag, "ERROR": "not run"}
    for _ in range(3):
        row = _run_worker_once(tag, env, width, height)
        if "ERROR" not in row:
            _ROWS[key] = row
            return copy.deepcopy(row)
    sys.exit(f"AUDIT CRITICAL: {tag} worker failed 3 times: {row.get('ERROR')}")


def _run_worker_once(tag: str, env: dict, width: int = 1920, height: int = 1080) -> dict:
    proc = subprocess.run(
        [
            sys.executable,
            os.path.abspath(__file__),
            "--worker",
            tag,
            "--width",
            str(width),
            "--height",
            str(height),
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
        encoding="utf-8",
        errors="replace",
    )
    for line in (proc.stdout or "").splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER) :])
    return {"app": tag, "ERROR": (proc.stderr or "no output")[-400:]}


def _audit_pass(names: list[str], width: int, height: int, scale: float = 1.0) -> tuple[list[dict], int]:
    rows = [_run_worker(n, width, height, scale=scale) for n in names]
    shown = f" logical, scale {scale:g}" if scale != 1.0 else ""
    print(f"\n--- RESOLUTION: {width}x{height}{shown} ---")
    print(f"{'MODULE':<21}{'plot%':>7}{'panel':>7}{'min':>6}{'keys':>6}{'tables':>8}  ISSUES")
    print("-" * 100)
    failures = 0
    for row in rows:
        if "ERROR" in row:
            print(f"{row['app']:<21}  ERROR {row['ERROR'][:60]}")
            failures += 1
            continue
        bad = _verdicts(row)
        failures += bool(bad)
        pct = "n/a" if row["plot_pct"] is None else f"{row['plot_pct']}"
        tables = f"{row['tables_sortable']}/{row['n_tables']}"
        print(
            f"{row['app']:<21}{pct:>7}{row['left_px']!s:>7}"
            f"{row['left_min_px']!s:>6}{row['n_shortcuts']:>6}{tables:>8}  "
            f"{('OK' if not bad else bad[0])}"
        )
        for extra in bad[1:]:
            print(f"{'':<55}  {extra}")
    print("-" * 100)
    print(f"modules with at least one issue: {failures}/{len(rows)}")
    return rows, failures


def main() -> int:
    parser = argparse.ArgumentParser(description="CERTUS UX audit")
    parser.add_argument("--worker", metavar="APP", help=argparse.SUPPRESS)
    parser.add_argument("--width", type=int, default=1920, help="window width (default 1920)")
    parser.add_argument("--height", type=int, default=1080, help="window height (default 1080)")
    parser.add_argument("--both", action="store_true", help="run audit at 1920x1080 and 1366x768")
    parser.add_argument("--only", metavar="APP", help="audit a single module")
    parser.add_argument("--json", action="store_true", help="raw JSON output")
    parser.add_argument("--scale", type=float, default=1.0,
                        help="screen scale factor (1.5 = Windows at 150 %%); width and height are then logical")
    args = parser.parse_args()

    if args.worker:
        modname, clsname = MODULES[args.worker]
        sys.path.insert(0, REPO_ROOT)
        print(MARKER + json.dumps(_measure(args.worker, modname, clsname, args.width, args.height), ensure_ascii=False))
        return 0

    names = [args.only] if args.only else list(MODULES)

    if args.both:
        if args.json:
            r1 = [_run_worker(n, 1920, 1080) for n in names]
            r2 = [_run_worker(n, 1366, 768) for n in names]
            print(json.dumps({"1920x1080": r1, "1366x768": r2}, indent=2, ensure_ascii=False))
            f1 = sum(1 for r in r1 if "ERROR" in r or _verdicts(r))
            f2 = sum(1 for r in r2 if "ERROR" in r or _verdicts(r))
            return 1 if (f1 or f2) else 0
        _, f1 = _audit_pass(names, 1920, 1080)
        _, f2 = _audit_pass(names, 1366, 768)
        return 1 if (f1 or f2) else 0

    if args.json:
        rows = [_run_worker(n, args.width, args.height, scale=args.scale) for n in names]
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        failures = sum(1 for r in rows if "ERROR" in r or _verdicts(r))
        return 1 if failures else 0

    _, failures = _audit_pass(names, args.width, args.height, args.scale)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
