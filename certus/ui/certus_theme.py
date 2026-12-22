# =============================================================================
# CERTUS THEME
# Extracted from certus.ui.certus_ui.py to solve 8 circular imports
# =============================================================================

import logging
import re
from typing import Any, ClassVar

from PyQt6.QtGui import QFont, QPalette
from PyQt6.QtWidgets import QApplication

# Step 3.9 - the brand palette is defined once, in the low layer. See the comment on
# `BRAND_INDEX` below for why it lives there rather than here.
from certus.core.certus_hub_config import (
    HUB_BRAND_DESIGN as _HUB_BRAND_DESIGN,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_FIELD as _HUB_BRAND_FIELD,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_INDEX as _HUB_BRAND_INDEX,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_METAL as _HUB_BRAND_METAL,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_RE as _HUB_BRAND_RE,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_SMOOTHER as _HUB_BRAND_SMOOTHER,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_STRAT as _HUB_BRAND_STRAT,
)
from certus.core.certus_hub_config import (
    HUB_BRAND_SUBSTRATE as _HUB_BRAND_SUBSTRATE,
)

# The WCAG contrast is computed once, in `certus_a11y` (pure Python, imports nothing of `certus`).
from certus.ui.certus_a11y import contrast_ratio as _contrast_ratio
from certus.ui.certus_qt_widgets import QColor, QGraphicsDropShadowEffect

# Step 3.1 - the typographic scale already exists in the UX token layer, so it is READ
# here rather than restated. `certus/utils/certus_ux.py` imports only `dataclasses` and
# `typing` at module level, so this cannot cycle back; and `ui -> utils` is the allowed
# direction (it is `utils -> ui` that CLAUDE.md counts as an inversion).
from certus.utils.certus_ux import ClickTarget
from certus.utils.certus_ux import Typography as _Typography

#: The two inks a solid button's label is drawn in: white, and the dark ink of the light theme. A label is
#: whichever of the two reads better on its fill (`CertusTheme.label_on`), never a colour chosen for one theme.
_LABEL_WHITE = "#ffffff"
_LABEL_INK = "#0f172a"

#: How far a solid button's fill moves, toward the side AWAY from its label, when hovered and when pressed.
_HOVER_SHIFT = 0.10
_PRESSED_SHIFT = 0.20

#: The colours of the palette that change with the theme, aliases included: the names `configure` writes.
#: `TEXT` is left out on purpose, it is the same dark navy in both themes.
_TOKEN_NAMES = (
    "BACKGROUND", "SURFACE", "SURFACE_HOVER", "BORDER", "BORDER_STRONG", "TEXT_MAIN", "TEXT_SUB", "TEXT_DISABLED",
    "PRIMARY", "PRIMARY_TEXT", "PRIMARY_HOVER", "SECONDARY", "SUCCESS", "WARNING", "DANGER", "DANGER_LABEL",
    "DANGER_HOVER", "INFO", "SUCCESS_BG", "SUCCESS_TEXT", "WARNING_BG", "WARNING_TEXT", "DANGER_BG", "DANGER_TEXT",
    "INFO_BG", "INFO_TEXT", "BASE_ELEVATED", "ACCENT", "ERROR", "ELEVATED", "CHART_PRIMARY", "CHART_SECONDARY",
    "CHART_DANGER", "CHART_SUCCESS", "CHART_WARNING", "CHART_INFO", "CHART_ACCENT",
    "SUCCESS_LABEL", "WARNING_LABEL", "SECONDARY_LABEL", "INFO_LABEL",
)  # fmt: skip

#: The ink drawn ON a solid fill of the palette, derived from the fill (`label_on`) each time the palette is written: `(fill, ink)`.
#: `PRIMARY_TEXT` and `DANGER_LABEL` are the same thing for the two fills that had a name first, set by hand in `configure`.
_DERIVED_LABELS = (
    ("SUCCESS", "SUCCESS_LABEL"),
    ("WARNING", "WARNING_LABEL"),
    ("SECONDARY", "SECONDARY_LABEL"),
    ("INFO", "INFO_LABEL"),
)

#: What an f-string leaves after a colour of the palette (`{CertusTheme.SURFACE}` -> `#ffffff/*T:SURFACE*/`): a CSS comment
#: that Qt reads as white space, in a style sheet and in the style attribute of rich text alike.
_SHEET_TOKEN = re.compile(r"(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\))/\*T:(\w+)\*/")

#: A colour of the palette at a given opacity (`CertusTheme.tint`): `rgba(15, 98, 254, 0.18)/*A:PRIMARY:0.18*/`.
_SHEET_TINT = re.compile(r"rgba\([^)]*\)/\*A:(\w+):([0-9.]+)\*/")

#: The style of a solid button, between two markers that say how to build it again: its label and its hover and pressed
#: fills are DERIVED from its fill (`button_states`), so the colour of a token cannot be rewritten in place.
_BUTTON_SEGMENT = re.compile(r"/\*B:([^*]*)\*/.*?/\*B-END\*/", re.DOTALL)


class _Token(str):
    """A colour of the palette: a plain `str` to everything (Qt, JSON, comparisons, `lstrip`), except an f-string.

    A style sheet is an f-string evaluated ONCE, while its widget is built: after a click on the theme toggle, 483 widget
    sheets on nine windows kept a colour of the other palette (measured 2026-10-01; 105 of the 171 of INDEX SPLINE). The
    value alone cannot be mapped back to its token, the same hex serving as text in one theme and as a fill in the other.
    So an f-string writes the colour WITH its name, `#ffffff/*T:SURFACE*/`, and `CertusTheme.refresh_widget_sheets` rewrites
    each of them from the name. `str(token)`, `%` and `+` give the bare colour: only an f-string or `format` annotates, and
    it writes the colour the palette has NOW: a token kept by a widget since before the change (a default argument, an
    attribute) must not write the old palette back the next time the widget repaints itself.
    """

    name: str

    def __new__(cls, value: str, name: str) -> _Token:
        token = super().__new__(cls, value)
        token.name = name
        return token

    def __format__(self, spec: str) -> str:
        if spec:
            return super().__format__(spec)
        return f"{getattr(CertusTheme, self.name, self)!s}/*T:{self.name}*/"

    def __reduce__(self):
        # A worker process must not import Qt to read a colour: it unpickles as the plain string it is.
        return (str, (str(self),))


class CertusTheme:
    """

    Centralized theme configuration for CERTUS (Style 2026/Opus 4.5).

    """

    DARK_MODE = False

    # Fonts

    FONT_FAMILY = "'Segoe UI', 'Roboto', 'Helvetica Neue', sans-serif"

    # Step 3.1 - the typographic scale, in POINTS, the unit the base already used.
    #
    # Measured 2026-09-06: 162 inline `font-size:` declarations outside the palette files,
    # across 23 distinct values, with px and pt MIXED. Mixing the two is the deeper defect:
    # at 96 dpi 10pt is 13.3px, so a 11px label is SMALLER than the base while looking
    # bigger in the source.
    #
    # 🔴 ROUTING THE px VALUES IS A SEPARATE DECISION AND IS NOT DONE HERE. Converting
    # 11px (56 occurrences, the most common size in the whole suite) to a pt token changes
    # what every one of the eleven windows renders. That is a judgement call for the
    # project owner, made with eyes on a screen, not a refactor to slip in.
    #
    # What IS done: the pt declarations that already land exactly on a scale step are
    # routed here, so the stylesheets come out BYTE-IDENTICAL. Off-scale pt values
    # (9.5, 11, 13, 15) are left alone rather than nudged onto a step - rounding them
    # would be a rendering change wearing the clothes of a refactor.
    #
    # 🔑 THESE ARE VIEWS ON AN EXISTING SCALE, NOT A NEW ONE. `certus/utils/certus_ux.py`
    # already declares `Typography` with the same sizes in the same unit -- and its eight
    # SIZE tokens were used NOWHERE in production, only by a test asserting they increase.
    # `FONT_SIZE_BASE = 10` and `Typography.BODY = 10` were therefore already the same fact
    # written twice. Declaring a second scale here would have made it three. The step asked
    # for these names; they are provided as aliases so the value lives in one place.
    FONT_SIZE_XS = _Typography.CAPTION
    FONT_SIZE_SM = _Typography.BODY_SM
    FONT_SIZE_BASE = _Typography.BODY
    FONT_SIZE_LG = _Typography.H3
    FONT_SIZE_XL = _Typography.H2
    #: Not routed anywhere yet: no pt declaration in the suite asks for it. Kept because a
    #: scale with a hole in it invites a fresh hardcoded value at that size.
    FONT_SIZE_DISPLAY = _Typography.DISPLAY

    # Colors (Light Mode Default)

    BACKGROUND = "#eef2f7"

    SURFACE = "#ffffff"
    BASE_ELEVATED = SURFACE  # Backward compatibility alias used by dashboard cards

    SURFACE_HOVER = "#f8fafc"

    BORDER = "#d7dfe8"

    #: Step 3.3 - the border of a control whose OUTLINE IS THE AFFORDANCE.
    #:
    #: Measured 2026-09-06: `BORDER` sits at **1.35:1** on SURFACE in light mode and
    #: **1.48:1** in dark, where WCAG 1.4.11 requires **3.0** for the boundary of a user
    #: interface component. An input field was therefore delimited by nothing perceptible.
    #:
    #: WHY A SECOND TOKEN RATHER THAN RAISING `BORDER`. `BORDER` has **122 usages**, and it
    #: serves as the FILL -- not the border -- of DISABLED buttons, of menu separators and
    #: of scrollbar handles. Raising it wholesale would have made a disabled control darker,
    #: hence more present, than an active one: a usability regression dressed up as an
    #: accessibility gain. It would also have over-applied the rule, since WCAG **explicitly
    #: exempts** disabled elements from any contrast requirement.
    #:
    #: Hue and saturation are those of `BORDER`; only lightness changes.
    #: Measured: 3.58:1 on SURFACE and 3.18:1 on BACKGROUND in light mode, 3.19 and 3.21 in
    #: dark. BOTH backgrounds matter, as a field may sit on either one.
    BORDER_STRONG = "#6d8aab"

    TEXT_MAIN = "#0f172a"
    TEXT = TEXT_MAIN  # Backward compatibility alias

    TEXT_SUB = "#475569"

    TEXT_DISABLED = "#94a3b8"

    PRIMARY = "#0f62fe"
    PRIMARY_TEXT = "#ffffff"
    PRIMARY_HOVER = "#0353e9"
    #: Label ON the solid DANGER fill. NOT DANGER_TEXT, which is the text of a
    #: light DANGER_BG badge (#b91c1c on #fee2e2) and would be illegible here.
    #: Measured 2026-09-04: white on the dark-mode DANGER #f87171 is 2.77:1,
    #: below AA 4.5:1; #0f172a reaches 6.45:1.
    DANGER_LABEL = "#ffffff"
    DANGER_HOVER = "#b02a37"

    SECONDARY = "#334155"

    SUCCESS = "#15803d"

    WARNING = "#b45309"

    DANGER = "#dc2626"

    INFO = "#0369a1"

    #: The ink ON a solid fill of the palette, one name per fill, so a label or an icon drawn on it follows the theme. DERIVED from the
    #: fill by `label_on` (`_annotate_tokens`), never a literal white: white on the dark theme's PRIMARY or INFO is 2.54:1, on SECONDARY
    #: 2.56:1, on SUCCESS 1.92:1. The light values below are what the derivation gives for the light fills.
    SUCCESS_LABEL = "#ffffff"
    WARNING_LABEL = "#ffffff"
    SECONDARY_LABEL = "#ffffff"
    INFO_LABEL = "#ffffff"

    ACCENT = PRIMARY  # Alias for backward compatibility

    ERROR = DANGER  # Alias for backward compatibility

    # Extended Palette (Backgrounds/Texts for tables)

    SUCCESS_BG = "#dcfce7"

    SUCCESS_TEXT = "#166534"

    WARNING_BG = "#fef3c7"

    WARNING_TEXT = "#92400e"

    DANGER_BG = "#fee2e2"

    DANGER_TEXT = "#b91c1c"

    INFO_BG = "#dbeafe"

    INFO_TEXT = "#1d4ed8"

    @staticmethod
    def get_status_bar_stylesheet() -> str:
        """Returns the standardized stylesheet for QStatusBar across all modules."""

        return f"""

            QStatusBar {{

                background-color: {CertusTheme.SURFACE};

                border-top: 1px solid {CertusTheme.BORDER};

                color: {CertusTheme.TEXT_MAIN};

            }}

            QLabel {{ font-family: {CertusTheme.FONT_FAMILY}; }}

        """

    @staticmethod
    def get_primary_button_stylesheet() -> str:
        """DEPRECATED: Use OBJ.PRIMARY_BUTTON instead. Returns U1 premium styling inline."""

        return f"""

            QPushButton {{

                background-color: {CertusTheme.PRIMARY};

                color: {CertusTheme.PRIMARY_TEXT};

                border: none;

                border-radius: 10px;

                padding: 8px 16px;

                font-weight: 600;

                min-height: 28px;

                font-family: {CertusTheme.FONT_FAMILY};

            }}

            QPushButton:hover {{ background-color: {CertusTheme.PRIMARY_HOVER}; }}

            QPushButton:pressed {{

                background-color: {CertusTheme.PRIMARY};

                padding-top: 9px;

            }}

            QPushButton:disabled {{

                background-color: {CertusTheme.BORDER};

                color: {CertusTheme.TEXT_SUB};

            }}

        """

    @staticmethod
    def get_danger_button_stylesheet() -> str:
        """DEPRECATED: Returns standard danger button style with U1 tokens."""

        return f"""

            QPushButton {{

                background-color: {CertusTheme.DANGER};

                color: {CertusTheme.DANGER_LABEL};

                border: none;

                border-radius: 10px;

                padding: 8px 16px;

                font-weight: 600;

                min-height: 28px;

                font-family: {CertusTheme.FONT_FAMILY};

            }}

            QPushButton:hover {{ background-color: {CertusTheme.DANGER_HOVER}; }}

            QPushButton:pressed {{

                background-color: {CertusTheme.DANGER};

                padding-top: 9px;

            }}

        """

    # Chart Colors

    CHART_PRIMARY = PRIMARY

    CHART_SECONDARY = SECONDARY

    CHART_DANGER = DANGER

    CHART_PURPLE = "#a855f7"

    CHART_SUCCESS = SUCCESS

    CHART_WARNING = WARNING

    CHART_INFO = INFO

    CHART_ACCENT = PRIMARY  # Added missing

    CHART_COLORS: ClassVar[list[str]] = [PRIMARY, SECONDARY, DANGER, CHART_PURPLE, WARNING, INFO]

    # Brand Colors (Module Specific) - Added missing

    # Step 3.9 - READ, not redeclared. These four hex values were written out a second
    # time here, so the theme and the HUB catalogue could drift apart silently.
    #
    # The single source is `certus/core/certus_hub_config.py`, and it lives in the LOW
    # layer on purpose: `core` may never import `certus.ui`, so the shared fact had to
    # descend. `ui` importing `core` is the allowed direction, and that module is a leaf
    # (it imports only `typing`), so there is no cycle.
    BRAND_INDEX = _HUB_BRAND_INDEX  # Blue

    BRAND_DESIGN = _HUB_BRAND_DESIGN  # Violet

    BRAND_METAL = _HUB_BRAND_METAL  # Slate

    BRAND_STRAT = _HUB_BRAND_STRAT  # Emerald

    BRAND_RE = _HUB_BRAND_RE

    BRAND_FIELD = _HUB_BRAND_FIELD

    BRAND_SMOOTHER = _HUB_BRAND_SMOOTHER

    BRAND_SUBSTRATE = _HUB_BRAND_SUBSTRATE

    # UI Constants - Added missing

    ELEVATED = SURFACE_HOVER

    RADIUS_XL = 16

    SPACING_XS = 2

    SPACING_SM = 4

    SPACING_MD = 8

    SPACING_LG = 16

    SPACING_XL = 24

    # Font Weights (Qt Constants) - Added missing

    FONT_WEIGHT_NORMAL = 50  # QFont.Weight.Normal

    FONT_WEIGHT_MEDIUM = 57  # QFont.Weight.Medium

    FONT_WEIGHT_SEMIBOLD = 63  # QFont.Weight.DemiBold

    # Dark Mode Colors

    DARK_BACKGROUND = "#0f172a"

    DARK_SURFACE = "#1e293b"

    DARK_CARD = "#334155"

    DARK_TEXT_MAIN = "#e2e8f0"

    # Radii

    RADIUS_SM = 4

    RADIUS_MD = 6

    RADIUS_LG = 12

    @classmethod
    def get_progress_bar_style(cls) -> str:
        """Centralized Pro 2026 style for QProgressBar with smooth transitions."""

        return f"""

        QProgressBar {{

            border: 1px solid {cls.BORDER};

            border-radius: 10px;

            background-color: {cls.ELEVATED};

            text-align: center;

            color: {cls.TEXT_MAIN};

            font-size: 11px;

            font-weight: 600;

            min-height: 18px;

        }}

        QProgressBar::chunk {{

            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {cls.PRIMARY}, stop:1 {cls.SECONDARY});

            border-radius: 9px;

        }}

        """

    @classmethod
    def get_font(cls, size: int | None = None, weight: int = FONT_WEIGHT_NORMAL) -> QFont:
        """Returns a standardized QFont using the theme's font family."""

        family = cls.FONT_FAMILY.split(",")[0].strip("'")

        font = QFont(family, size if size is not None else cls.FONT_SIZE_BASE)

        # Handle QFont.Weight enum vs int for backward/forward compatibility

        if isinstance(weight, int):
            # Map standard ints to QFont.Weight if needed by PyQt6

            # In PyQt6 QFont.Weight is an enum: Normal=50, Medium=57, DemiBold=63, Bold=75

            if weight == 50:
                fw = QFont.Weight.Normal

            elif weight == 57:
                fw = QFont.Weight.Medium

            elif weight == 63:
                fw = QFont.Weight.DemiBold

            elif weight >= 75:
                fw = QFont.Weight.Bold

            else:
                fw = QFont.Weight(weight)

        else:
            fw = weight

        font.setWeight(fw)

        return font

    @classmethod
    def configure(cls, mode: str = "auto") -> None:
        """Configures theme based on mode ('light', 'dark', 'auto')"""

        if mode == "auto":
            # Simple heuristic or default to light
            mode = "light"

        if mode == "dark":
            cls.DARK_MODE = True
            cls.BACKGROUND = "#0f172a"
            cls.SURFACE = "#111827"
            cls.SURFACE_HOVER = "#1f2937"
            cls.BORDER = "#2d3748"
            cls.BORDER_STRONG = "#566989"
            cls.TEXT_MAIN = "#e2e8f0"
            cls.TEXT_SUB = "#94a3b8"
            cls.TEXT_DISABLED = "#4a5568"
            cls.PRIMARY = "#60a5fa"
            cls.PRIMARY_TEXT = "#0f172a"
            cls.PRIMARY_HOVER = "#93c5fd"
            cls.SECONDARY = "#94a3b8"
            cls.SUCCESS = "#34d399"
            cls.WARNING = "#fbbf24"
            cls.DANGER = "#f87171"
            cls.DANGER_LABEL = "#0f172a"
            cls.DANGER_HOVER = "#fca5a5"
            cls.INFO = "#60a5fa"
            # Step 3.4 - the badge pairs used to keep their LIGHT values in dark mode.
            # Not an accessibility failure: text held 5.30 to 6.49:1 on its own fill in
            # both. It was a visual one -- a pastel chip measured 14.5 to 16.2:1 against
            # the dark SURFACE, punching a hole in the window. Recomputed at the same hue,
            # text >= 5.9:1 on its own fill, fill 1.45 to 1.72:1 against SURFACE so the
            # chip still reads as a chip.
            cls.SUCCESS_BG = "#244731"
            cls.SUCCESS_TEXT = "#60dc8f"
            cls.WARNING_BG = "#61351a"
            cls.WARNING_TEXT = "#f0ba98"
            cls.DANGER_BG = "#572828"
            cls.DANGER_TEXT = "#f1a2a2"
            cls.INFO_BG = "#273458"
            cls.INFO_TEXT = "#9db3f1"
        else:
            cls.DARK_MODE = False
            cls.BACKGROUND = "#eef2f7"
            cls.SURFACE = "#ffffff"
            cls.SURFACE_HOVER = "#f8fafc"
            cls.BORDER = "#d7dfe8"
            cls.BORDER_STRONG = "#6d8aab"
            cls.TEXT_MAIN = "#0f172a"
            cls.TEXT_SUB = "#475569"
            cls.TEXT_DISABLED = "#94a3b8"
            cls.PRIMARY = "#0f62fe"
            cls.PRIMARY_TEXT = "#ffffff"
            # Step 3.4 - restated explicitly so switching back from dark restores them.
            cls.SUCCESS_BG = "#dcfce7"
            cls.SUCCESS_TEXT = "#166534"
            cls.WARNING_BG = "#fef3c7"
            cls.WARNING_TEXT = "#92400e"
            cls.DANGER_BG = "#fee2e2"
            cls.DANGER_TEXT = "#b91c1c"
            cls.INFO_BG = "#dbeafe"
            cls.INFO_TEXT = "#1d4ed8"
            cls.PRIMARY_HOVER = "#0353e9"
            cls.SECONDARY = "#334155"
            cls.SUCCESS = "#15803d"
            cls.WARNING = "#b45309"
            cls.DANGER = "#dc2626"
            cls.DANGER_LABEL = "#ffffff"
            cls.DANGER_HOVER = "#b02a37"
            cls.INFO = "#0369a1"

        # Synchronize backward compatibility aliases and derivatives
        cls.BASE_ELEVATED = cls.SURFACE
        cls.ACCENT = cls.PRIMARY
        cls.ERROR = cls.DANGER
        cls.ELEVATED = cls.SURFACE_HOVER

        cls.CHART_PRIMARY = cls.PRIMARY
        cls.CHART_SECONDARY = cls.SECONDARY
        cls.CHART_DANGER = cls.DANGER
        cls.CHART_SUCCESS = cls.SUCCESS
        cls.CHART_WARNING = cls.WARNING
        cls.CHART_INFO = cls.INFO
        cls.CHART_ACCENT = cls.PRIMARY
        cls.CHART_COLORS = [cls.PRIMARY, cls.SECONDARY, cls.DANGER, cls.CHART_PURPLE, cls.WARNING, cls.INFO]
        cls._annotate_tokens()

    @classmethod
    def _annotate_tokens(cls) -> None:
        """Make each colour of the active palette a `_Token` carrying its own name (see `_Token`)."""
        for fill, label in _DERIVED_LABELS:
            setattr(cls, label, cls.label_on(str(getattr(cls, fill))))
        for name in _TOKEN_NAMES:
            setattr(cls, name, _Token(str(getattr(cls, name)), name))
        cls.CHART_COLORS = [cls.PRIMARY, cls.SECONDARY, cls.DANGER, cls.CHART_PURPLE, cls.WARNING, cls.INFO]

    @staticmethod
    def variant_reference(variant: str) -> str:
        """What a button style remembers of its variant: a role name, or `token:NAME` for a fill given as a palette colour."""
        return f"token:{variant.name}" if isinstance(variant, _Token) else str(variant)

    @classmethod
    def _button_from_reference(cls, reference: str) -> str:
        return cls.get_button_style(getattr(cls, reference[6:]) if reference.startswith("token:") else reference)

    @staticmethod
    def tint(colour: str, alpha: float) -> str:
        """`colour` at `alpha` (0 to 1) opacity, written the way a Qt style sheet reads it: `rgba(r, g, b, a)`.

        Never `#rrggbbaa`: Qt reads eight digits as `#aarrggbb`, so `#0f62fe2e` is a lime green at 6 %, not a blue at 18 %
        (what `certus_ux._hex_with_alpha` wrote for the hover of every ghost button and header section, measured 2026-10-01),
        and `f"{token}11"` is worse, the comment of the token sitting inside the number. A colour of the palette keeps its
        name, `rgba(15, 98, 254, 0.18)/*A:PRIMARY:0.18*/`, so the tint follows the theme like the colour itself.
        """
        shade = QColor(str(colour))
        if not shade.isValid():
            return str(colour)
        text = f"rgba({shade.red()}, {shade.green()}, {shade.blue()}, {alpha:g})"
        return f"{text}/*A:{colour.name}:{alpha:g}*/" if isinstance(colour, _Token) else text

    @classmethod
    def current_sheet(cls, sheet: str) -> str:
        """`sheet` with the colours of the ACTIVE palette: what `refresh_widget_sheets` writes on a widget, for a text kept elsewhere.

        A sheet kept as a string (a validator keeps the one of its field, to put it back) holds the palette of the day it
        was written: applied later, it would bring that palette back. `#hex/*T:NAME*/` takes the present value of NAME (the
        annotation is kept, a second change works the same), a tint is computed again, and the style of a solid button is
        built again from its variant (`get_button_style` marks it).
        """

        def token(match: re.Match[str]) -> str:
            name = match.group(2)
            value = getattr(cls, name, None) if name in _TOKEN_NAMES else None
            return f"{value!s}/*T:{name}*/" if isinstance(value, str) else match.group(0)

        def tinted(match: re.Match[str]) -> str:
            name = match.group(1)
            value = getattr(cls, name, None) if name in _TOKEN_NAMES else None
            return cls.tint(value, float(match.group(2))) if isinstance(value, _Token) else match.group(0)

        sheet = _BUTTON_SEGMENT.sub(lambda m: cls._button_from_reference(m.group(1)), sheet)
        return _SHEET_TINT.sub(tinted, _SHEET_TOKEN.sub(token, sheet))

    @classmethod
    def refresh_widget_sheets(cls, app: QApplication | None = None) -> int:
        """Rewrite the style sheet of every widget that carries palette colours with those of the active palette.

        Called when the theme changes, after `configure`: each sheet goes through `current_sheet`, and so does a label
        that spells a colour in rich text. Returns how many widgets were rewritten.
        """
        from PyQt6.QtWidgets import QLabel

        app = app or QApplication.instance()
        if app is None:
            return 0

        from certus.ui.certus_icons import redraw_themed_icon

        rewritten = 0
        for widget in app.allWidgets():
            try:
                rewritten += redraw_themed_icon(widget)
                new_sheet = cls.current_sheet(widget.styleSheet())
                if new_sheet != widget.styleSheet():
                    widget.setStyleSheet(new_sheet)
                    rewritten += 1
                if isinstance(widget, QLabel) and "/*" in widget.text():
                    new_text = cls.current_sheet(widget.text())
                    if new_text != widget.text():
                        widget.setText(new_text)
                        rewritten += 1
            except RuntimeError:  # the widget was destroyed under us
                continue
        return rewritten

    @classmethod
    def load_inter_font(cls) -> str:
        """Resolve the Inter family from what is INSTALLED. Never touches the network.

        Step 3.2. This method used to DOWNLOAD two TTF files from github.com, with a
        2 s timeout each, on every call -- and `apply_to_app()` calls it unconditionally
        at the start of every window.

        Measured 2026-09-06, and every part of it had stopped working:

            %APPDATA%/certus_fonts   exists, and is EMPTY (created 2026-09-04)
            both GitHub URLs         HTTP 404 -- they are dead

        So the download failed every time, nothing was ever cached, and it was retried at
        each launch. The cost falls on the machine most likely to be offline: a coating
        bench in the shop, where each of the eleven windows would stall up to 2 s per file
        before giving up. On a connected machine DNS resolves and the error comes back in
        0.11 s, which is precisely why nobody noticed.

        A production scientific tool must not depend on a third-party repository to draw
        its own interface. The fallback chain is now explicit and local:

            1. Inter already installed on the system            -> "Inter"
            2. TTFs dropped by hand into the cache directory    -> "Inter"
            3. otherwise                                        -> "Segoe UI"

        Case 2 is kept on purpose: an operator on an offline bench can still install the
        family by copying two files, which is the supported way to get Inter now.
        """
        from PyQt6.QtGui import QFontDatabase

        if "Inter" in QFontDatabase.families():
            return "Inter"

        import os
        from pathlib import Path

        try:
            cache_dir = Path(os.environ.get("APPDATA", "")) / "certus_fonts"
        except (OSError, ValueError):
            import tempfile

            cache_dir = Path(tempfile.gettempdir()) / "certus_fonts"

        loaded = False
        for name in ("Inter-Regular.ttf", "Inter-Bold.ttf"):
            path = cache_dir / name
            if not path.exists():
                continue
            try:
                if QFontDatabase.addApplicationFont(str(path)) != -1:
                    loaded = True
            except (OSError, RuntimeError):
                pass

        return "Inter" if loaded else "Segoe UI"

    @classmethod
    def apply_to_app(cls, app: QApplication, dark_mode: bool | None = None) -> None:
        from certus.core.certus_core import load_font_config, load_theme_config
        from certus.ui.certus_ui_utils import update_global_plot_config
        """Apply the theme to the QApplication.

        🔴 `dark_mode` defaults to the PERSISTED PREFERENCE, not to light. It used
        to default to `False`, and four call sites passed nothing - among them
        `init_certus_app`, the shared bootstrap. Each of them therefore FORCED the
        light palette over whatever the operator had chosen, and every widget
        stylesheet built afterwards froze that light palette on a dark window.
        Measured 2026-09-08 with a dark preference: 21 such sheets on DESIGN.
        """

        # Synchronize active theme configuration
        if dark_mode is None:
            dark_mode = load_theme_config() == "dark"
        cls.configure("dark" if dark_mode else "light")

        # Load font preference
        font_choice = load_font_config()
        
        # Ensure Inter is available as a reliable fallback or if explicitly chosen
        cls.load_inter_font()
        
        if font_choice == "Gemini":
            base_font = "Google Sans"
        elif font_choice == "iOS (San Francisco)":
            base_font = ".AppleSystemUIFont"
        elif font_choice == "Roboto":
            base_font = "Roboto"
        elif font_choice == "Open Sans":
            base_font = "Open Sans"
        elif font_choice == "Inter":
            base_font = "Inter"
        else:
            base_font = "Segoe UI"

        cls.FONT_FAMILY = f"'{base_font}', 'Inter', 'Segoe UI', 'Roboto', 'Helvetica Neue', sans-serif"

        app.setStyle("Fusion")
        app.setFont(QFont(base_font, cls.FONT_SIZE_BASE))

        p = QPalette()
        if dark_mode:
            p.setColor(QPalette.ColorRole.Window, QColor(cls.DARK_BACKGROUND))
            p.setColor(QPalette.ColorRole.WindowText, QColor(cls.DARK_TEXT_MAIN))
            p.setColor(QPalette.ColorRole.Base, QColor(cls.DARK_SURFACE))
            p.setColor(QPalette.ColorRole.AlternateBase, QColor(cls.DARK_CARD))
            p.setColor(QPalette.ColorRole.Button, QColor(cls.DARK_SURFACE))
            p.setColor(QPalette.ColorRole.ButtonText, QColor(cls.DARK_TEXT_MAIN))
            p.setColor(QPalette.ColorRole.Highlight, QColor(cls.PRIMARY))
            p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
            p.setColor(
                QPalette.ColorGroup.Disabled,
                QPalette.ColorRole.WindowText,
                QColor(cls.TEXT_SUB),
            )
        else:
            p.setColor(QPalette.ColorRole.Window, QColor(cls.BACKGROUND))
            p.setColor(QPalette.ColorRole.WindowText, QColor(cls.TEXT_MAIN))
            p.setColor(QPalette.ColorRole.Base, QColor(cls.SURFACE))
            p.setColor(QPalette.ColorRole.AlternateBase, QColor("#e2e8f0"))
            p.setColor(QPalette.ColorRole.Button, QColor(cls.SURFACE))
            p.setColor(QPalette.ColorRole.ButtonText, QColor(cls.TEXT_MAIN))
            p.setColor(QPalette.ColorRole.Highlight, QColor(cls.PRIMARY))
            p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))

        app.setPalette(p)

        # Audit theme palette accessibility against surface background
        try:
            import logging

            from certus.ui.certus_a11y import audit_palette
            logger = logging.getLogger("certus_theme")
            # Only audit foreground/accent colors against surface (not background-vs-surface,
            # which is a background-on-background pair and WCAG AA 4.5:1 does not apply).
            _BACKGROUND_ONLY_KEYS = {"background", "surface"}
            palette_dict = {
                "surface": cls.SURFACE,
                "primary": cls.PRIMARY,
                "secondary": cls.SECONDARY,
                "success": cls.SUCCESS,
                "warning": cls.WARNING,
                "danger": cls.DANGER,
                "info": cls.INFO,
            }
            report = audit_palette(palette_dict, background_key="surface")
            for key, val in report.items():
                if key == "_summary":
                    continue
                if key in _BACKGROUND_ONLY_KEYS:
                    continue
                if not val.get("passes_aa", True):
                    logger.warning(
                        f"Accessibility Contrast Warning: Theme color '{key}' ({palette_dict[key]}) vs 'surface' ({cls.SURFACE}) "
                        f"has contrast ratio {val.get('ratio')}:1 (min WCAG AA requirement is 4.5:1)"
                    )
        except Exception:
            logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

        # Apply theme stylesheet to app (if supported) instead of relying on QApplication.instance()
        # This handles testing with mocks better
        if hasattr(app, "setStyleSheet"):
            app.setStyleSheet(cls.get_standard_stylesheet())

        # If running globally, update other widgets if needed but prioritize robustness
        instance: Any = QApplication.instance()
        if instance and instance != app:
            cls.apply_to_app(instance, dark_mode=dark_mode)

        update_global_plot_config(dark_mode)

    @classmethod
    def get_log_stylesheet(cls) -> Any:
        """Returns the standardized stylesheet for log windows."""

        return (
            f"QTextEdit {{ border: none; border-top: 1px solid {cls.BORDER}; "
            f"font-family: 'Consolas', monospace; font-size: 10pt; "
            f"color: {cls.TEXT_MAIN}; background-color: {cls.SURFACE}; }}"
        )

    @classmethod
    def get_button_style(cls, variant: str = "primary") -> str:
        # A name is a role; anything else is a fill (`create_styled_button("Load", CertusTheme.SECONDARY)`).
        fills = {
            "primary": cls.PRIMARY,
            "secondary": cls.SECONDARY,
            "info": cls.INFO,
            "success": cls.SUCCESS,
            "warning": cls.WARNING,
            "danger": cls.DANGER,
        }
        bg = fills.get(variant, variant)
        fg, hover, pressed = cls.button_states(bg)
        # The focus ring is a border that grows where the padding shrinks, so that taking focus moves nothing.
        # The widget's own sheet says `border: none`, which the application-level `QPushButton:focus` rule cannot
        # override: without a rule here a focused button painted exactly as before (0 pixels changed, 73 sites).
        pad_v, pad_h, ring = 7, 14, 2

        return f"""/*B:{cls.variant_reference(variant)}*/

            QPushButton {{

                background-color: {bg}; color: {fg}; border: none; border-radius: 10px;

                padding: {pad_v}px {pad_h}px; font-weight: 700; font-family: {cls.FONT_FAMILY};

                min-height: 28px;

            }}

            QPushButton:hover {{ background-color: {hover}; }}

            QPushButton:pressed {{ background-color: {pressed}; }}

            QPushButton:focus {{ border: {ring}px solid {fg}; padding: {pad_v - ring}px {pad_h - ring}px; }}

            QPushButton:disabled {{ background-color: {cls.BORDER}; color: {cls.TEXT_DISABLED}; }}

        /*B-END*/"""

    @staticmethod
    def label_on(fill: str) -> str:
        """The ink that reads best on a solid `fill`: white or the dark ink, by WCAG contrast.

        A label is derived from the fill because the fill changes with the theme and a label chosen once
        does not follow it: white on the dark theme's secondary fill is 2.56:1, on its success fill 1.92:1.
        Not a colour Qt can parse: white, what every button used to get."""
        colour = QColor(fill)
        if not colour.isValid():
            return _LABEL_WHITE
        hexa = colour.name()
        return _LABEL_WHITE if _contrast_ratio(_LABEL_WHITE, hexa) >= _contrast_ratio(_LABEL_INK, hexa) else _LABEL_INK

    @classmethod
    def button_states(cls, fill: str) -> tuple[str, str, str]:
        """`(label, hover fill, pressed fill)` of a solid button.

        Hover and pressed move the fill AWAY from the label (darker under a white label, lighter under the
        dark ink), so the contrast of the label grows in those states. They used to blend the fill with the
        window behind it, 10 % and 20 %, which is the other way round: on the light theme a white label on
        the primary fill fell from 5.00:1 to 4.26:1 under the pointer and to 3.63:1 when pressed. A fill Qt
        cannot parse keeps its label and its fill in every state."""
        label = cls.label_on(fill)
        colour = QColor(fill)
        if not colour.isValid():
            return label, fill, fill
        toward = QColor("#000000") if label == _LABEL_WHITE else QColor("#ffffff")

        def shifted(amount: float) -> str:
            return QColor(
                *(round(a + (b - a) * amount) for a, b in zip(colour.getRgb()[:3], toward.getRgb()[:3], strict=True))
            ).name()

        return label, shifted(_HOVER_SHIFT), shifted(_PRESSED_SHIFT)

    @staticmethod
    def get_shadow(parent=None) -> QGraphicsDropShadowEffect:
        """Returns a standard drop shadow effect"""

        shadow = QGraphicsDropShadowEffect(parent)

        shadow.setBlurRadius(16)

        shadow.setOffset(0, 4)

        shadow.setColor(QColor(0, 0, 0, 30))

        return shadow

    @classmethod
    def get_hint_text_style(cls) -> str:
        """Returns standard styling for small hint texts and labels."""
        return f"color: {cls.TEXT_SUB}; font-size: 11px;"

    @staticmethod
    def hex_to_rgba_tuple(hex_color: str, alpha: float = 1.0) -> tuple:
        """Converts #RRGGBB to (r, g, b, a) with alpha as 0-255 int."""

        c = QColor(hex_color)

        alpha_int = int(alpha) if alpha > 1 else int(alpha * 255)

        return (c.red(), c.green(), c.blue(), alpha_int)

    @staticmethod
    def get_standard_stylesheet() -> str:
        return f"""

            /* ── Base ────────────────────────────────────────────────────────── */
            QWidget {{
                font-family: {CertusTheme.FONT_FAMILY};
                font-size: {CertusTheme.FONT_SIZE_BASE}pt;
                color: {CertusTheme.TEXT_MAIN};
            }}
            QMainWindow, QDialog, QDockWidget, QScrollArea {{
                background: {CertusTheme.BACKGROUND};
            }}

            /* ── Inputs ──────────────────────────────────────────────────────── */
            /* Step 3.3 — `BORDER_STRONG`, not `BORDER`: here the outline IS the
             * affordance, it alone says where the field begins. At 1.35:1 it was not
             * perceptible. Decoration (cards, separators) and the fills of DISABLED
             * controls stay on `BORDER`, which WCAG exempts. */
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
                background: {CertusTheme.SURFACE};
                border: 1px solid {CertusTheme.BORDER_STRONG};
                padding: 5px 10px;
                min-height: 28px;
                border-radius: 10px;
                color: {CertusTheme.TEXT_MAIN};
                selection-background-color: {CertusTheme.PRIMARY};
                selection-color: {CertusTheme.PRIMARY_TEXT};
            }}
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
                border: 1px solid {CertusTheme.PRIMARY};
                background: {CertusTheme.SURFACE};
                outline: none;
            }}
            QComboBox::drop-down {{ border: none; width: 22px; }}
            /* Step 3.8 — a rule here used to erase the QComboBox arrow by forcing its
             * image property to the empty value, WITHOUT putting anything in its place. A
             * QComboBox then looked exactly like a QLineEdit: nothing said it drops down.
             * Measured 2026-09-04: 6 combos in DESIGN alone.
             *
             * The NATIVE arrow is restored rather than a custom one drawn. The repository
             * does carry a `chevron-down` in `certus/ui/certus_icons.py`, but QSS wants an
             * image PATH, and that same module keeps `is_svg_icon_rendering_disabled()` --
             * the QtSvg stack is known unstable here. Making the most elementary affordance
             * depend on a subsystem the project itself sometimes disables would trade a
             * certain defect for an intermittent one, which is worse.
             *
             * The wording of this comment is DELIBERATELY descriptive: written as literal
             * QSS it would be emitted into the sheet, and a plain grep -- or this step's own
             * guardrail -- would mistake it for the rule it describes. That happened once,
             * while writing this very fix.
             *
             * Do not erase the arrow again without supplying the replacement image. */

            /* ── GroupBox (flat) ─────────────────────────────────────────────── */
            QGroupBox {{
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 14px;
                margin-top: 1.1em;
                background: {CertusTheme.SURFACE};
                padding: 8px 10px 10px 10px;
            }}
            QGroupBox::title {{
                color: {CertusTheme.PRIMARY};
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
                font-weight: 700;
                font-size: 10pt;
            }}

            /* ── Tables ──────────────────────────────────────────────────────── */
            QTableWidget {{
                gridline-color: {CertusTheme.BORDER};
                background: {CertusTheme.SURFACE};
                alternate-background-color: {CertusTheme.SURFACE_HOVER};
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 12px;
                selection-background-color: {CertusTheme.INFO_BG};
            }}
            QHeaderView::section {{
                background: {CertusTheme.SURFACE_HOVER};
                border: none;
                padding: 8px 10px;
                border-right: 1px solid {CertusTheme.BORDER};
                border-bottom: 1px solid {CertusTheme.BORDER};
                color: {CertusTheme.TEXT_SUB};
                font-weight: 700;
                font-size: 9pt;
            }}
            QTableCornerButton::section {{
                background: {CertusTheme.SURFACE_HOVER};
                border: 1px solid {CertusTheme.BORDER};
            }}

            /* ── Tabs (underline style) ───────────────────────────────────────── */
            QTabWidget::pane {{
                border: none;
                border-top: 1px solid {CertusTheme.BORDER};
                background: {CertusTheme.SURFACE};
            }}
            QTabWidget::tab-bar {{ alignment: left; }}
            QTabBar {{
                background: {CertusTheme.BACKGROUND};
                border-bottom: 1px solid {CertusTheme.BORDER};
            }}
            QTabBar::tab {{
                background: transparent;
                color: {CertusTheme.TEXT_SUB};
                padding: 9px 18px;
                font-weight: 600;
                font-size: 9pt;
                border: none;
                border-bottom: 2px solid transparent;
                margin-bottom: -1px;
            }}
            QTabBar::tab:selected {{
                color: {CertusTheme.PRIMARY};
                font-weight: 700;
                border-bottom: 2px solid {CertusTheme.PRIMARY};
                background: {CertusTheme.SURFACE};
            }}
            QTabBar::tab:hover:!selected {{
                color: {CertusTheme.TEXT_MAIN};
                border-bottom: 2px solid {CertusTheme.BORDER};
            }}

            /* ── Scrollbars (thin, modern) ────────────────────────────────────── */
            QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {CertusTheme.BORDER};
                min-height: 24px;
                border-radius: 4px;
                margin: 1px 1px;
            }}
            QScrollBar::handle:vertical:hover {{ background: {CertusTheme.TEXT_SUB}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar:horizontal {{
                background: transparent;
                height: 8px;
                margin: 0px;
            }}
            QScrollBar::handle:horizontal {{
                background: {CertusTheme.BORDER};
                min-width: 24px;
                border-radius: 4px;
                margin: 1px 1px;
            }}
            QScrollBar::handle:horizontal:hover {{ background: {CertusTheme.TEXT_SUB}; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}

            /* ── Splitter ─────────────────────────────────────────────────────── */
            QSplitter::handle {{
                background: {CertusTheme.BORDER};
            }}
            QSplitter::handle:horizontal {{ width: 1px; }}
            QSplitter::handle:vertical {{ height: 1px; }}

            /* ── ProgressBar ──────────────────────────────────────────────────── */
            QProgressBar {{
                text-align: center;
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 8px;
                background: {CertusTheme.SURFACE_HOVER};
                color: {CertusTheme.TEXT_MAIN};
                font-size: 9pt;
                min-height: 14px;
            }}
            QProgressBar::chunk {{
                background: {CertusTheme.PRIMARY};
                border-radius: 7px;
            }}

            /* ── Checkboxes / Radio ───────────────────────────────────────────── */
            QCheckBox {{ color: {CertusTheme.TEXT_MAIN}; spacing: 6px; min-height: {ClickTarget.MIN_HEIGHT}px; }}
            QRadioButton {{ color: {CertusTheme.TEXT_MAIN}; spacing: 6px; min-height: {ClickTarget.MIN_HEIGHT}px; }}
            QCheckBox::indicator, QRadioButton::indicator {{
                width: 14px;
                height: 14px;
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 3px;
                background: {CertusTheme.SURFACE};
            }}
            QCheckBox::indicator:checked {{
                background: {CertusTheme.PRIMARY};
                border-color: {CertusTheme.PRIMARY};
            }}

            /* ── Menu ─────────────────────────────────────────────────────────── */
            QMenu {{
                background-color: {CertusTheme.SURFACE};
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 6px;
                padding: 4px 0;
            }}
            QMenu::item {{ padding: 5px 24px; color: {CertusTheme.TEXT_MAIN}; }}
            QMenu::item:selected {{ background-color: {CertusTheme.PRIMARY}; color: {CertusTheme.PRIMARY_TEXT}; border-radius: 4px; }}
            QMenu::separator {{ height: 1px; background: {CertusTheme.BORDER}; margin: 4px 8px; }}

            /* ── ToolTip ──────────────────────────────────────────────────────── */
            QToolTip {{
                background: {CertusTheme.SURFACE};
                color: {CertusTheme.TEXT_MAIN};
                border: 1px solid {CertusTheme.BORDER};
                border-radius: 5px;
                padding: 4px 8px;
                font-size: 9pt;
            }}

            /* ── Scroll area ──────────────────────────────────────────────────── */
            QScrollArea {{ border: none; background: transparent; }}

            /* ── Typography object-names ──────────────────────────────────────── */
            QLabel#h1 {{ font-size: 14pt; font-weight: 700; color: {CertusTheme.TEXT_MAIN}; }}
            QLabel#h2 {{ font-size: 11pt; font-weight: 700; color: {CertusTheme.TEXT_MAIN}; }}
            QLabel#caption {{ font-size: 9pt; color: {CertusTheme.TEXT_SUB}; }}

        """

def get_standard_stylesheet() -> str:
    return CertusTheme.get_standard_stylesheet()


CertusTheme._annotate_tokens()  # the light palette of the class body, before any `configure`

