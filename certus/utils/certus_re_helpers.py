from __future__ import annotations

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, create_module_environment
from certus.core.certus_re_worker_utils import (
    re_objective_wls_weight_log_trap,
    re_ranking_combined_rmse,
)

# =============================================================================


# BOOTSTRAP - Centralized app initialization


# =============================================================================


env = create_module_environment(__file__, "CERTUS_RE")


script_dir = env["script_dir"]


# =============================================================================


# FURTHER IMPORTS


# =============================================================================


from certus.physics.certus_substrate_absorption import DEFAULT_SUBSTRATE_THICKNESS_NM
from certus.utils.certus_re_config import RE_GUI_DEFAULT_BEAM_APERTURE_DEG, RE_SPLINE_CORREC_KINDS
from certus.utils.certus_re_extrapolation import warn_once_if_extrapolating
from certus.utils.certus_re_math import (
    _RE_FT_COL_MAT,
    _RE_FT_COL_N,
    _RE_FT_COL_NUM,
    _RE_FT_COL_QW,
    _RE_FT_COL_THICK,
    RE_SPLINE_KNOTS_NM,
    RE_SPLINE_N_KNOTS,
    RE_SPLINE_NODE2_DEFAULT_NM,
    Any,
    _re_deadzone_excess_abs,
    _re_p4_ap_band_intervals_str,
    _re_p4_ap_staircase_polyline,
    _re_p4_band_ap_deg,
    _re_p4_beam_knots_lam_nm_from_wls,
    _re_p4_chromatic_band_masks,
    _re_p4_effective_half_width_deg,
    _re_p4_sort_knot_pairs,
    dataclass,
    field,
    logging,
    np,
    re,
    re_apply_re_index_model,
    re_interp_delta_knots_clamped,
    re_knots_wavelengths,
    unicodedata,
)
from certus.utils.certus_re_objective import (  # moved there, still readable from here
    _parse_re_rmse_combined_from_progress_message,
    _re_apply_correc,
    _re_backside_bundle_fixed,
    _re_calc_spectrum_for_config,
    _re_correc_to_nk_preview_payload,
    _re_diagnostic_action_hints,
    _re_eval_angle_physics_for,
    _re_log_objective_diagnostic,
    _re_objective_variance_fractions,
    _re_oblique_config_groups,
    _re_p4_kwargs_from_opt_result,
    _re_qwot_rmse_abs_delta_at_l0,
    _re_rmse_combined_spectral_qwot,
    _re_rmse_oblique_weighted,
    _re_sort_results_best_for_table_and_apply,
    _re_trf_residual_rms,
    format_re_spline_knots_log,
    re_delta_qwot_per_layer,
    re_drift_result_log_suffix,
    re_n_corr_at_lambda_ref,
)
from certus_physics import (
    calc_spectrum_oblique_backside_vectorized,
    calc_spectrum_oblique_vectorized,
)

# --- 3. UI (Theme, Widgets) ---


# =============================================================================


# TABULAR MATERIAL (Reverse Engineering  bypasses Cauchy model)


# =============================================================================


class TabularMaterial:
    """Material backed by tabulated n(\u03bb) data instead of the Cauchy 2-point model.

    Used exclusively for Reverse Engineering loads.  ``get_nk(wls)`` returns

    values by linear interpolation (constant extrapolation at boundaries).

    The ``n4`` attribute is set to n(\u03bb_ref) so that ``init_thickness`` converts

    QWOT values correctly for the actual working wavelength.

    """

    _is_tabular: bool = True

    def __init__(self, wls_nm: np.ndarray, n_arr: np.ndarray, k_arr: np.ndarray | None = None, l0_ref: float = 500.0):

        self.wls_nm = np.asarray(wls_nm, dtype=np.float64)

        self.n_arr = np.asarray(n_arr, dtype=np.float64)

        self.k_arr = np.zeros_like(self.n_arr) if k_arr is None else np.asarray(k_arr, dtype=np.float64)

        # n4 = n(\u03bb_ref): used by init_thickness for correct QWOT\u2192nm conversion

        self.n4 = float(np.interp(l0_ref, self.wls_nm, self.n_arr, left=self.n_arr[0], right=self.n_arr[-1]))

        self.n7 = self.n4  # kept for code that reads n7 (not used in RE calcs)

    def get_nk(self, wls: np.ndarray) -> np.ndarray:
        """n - ik (Macleod: the table stores k >= 0, the kernels take n - ik), by linear interpolation."""

        wls_f = np.asarray(wls, dtype=np.float64)
        warn_once_if_extrapolating(self, self.wls_nm, wls_f)
        n_i = np.interp(wls_f, self.wls_nm, self.n_arr, left=self.n_arr[0], right=self.n_arr[-1])
        k_i = np.interp(wls_f, self.wls_nm, self.k_arr, left=self.k_arr[0], right=self.k_arr[-1])
        return (n_i + 1j * (0.0 - k_i)).astype(np.complex128)  # 0.0 - 0.0 is +0.0: k = 0 keeps its bits


# =============================================================================


# RE measurement column header parser (incidence, pol, R/T, backside)


# =============================================================================


def _re_ascii_fold_lower(s: str) -> str:
    """Lowercase without accents (mixed Excel FR/EN labels)."""

    if not s:
        return ""

    s = unicodedata.normalize("NFD", str(s))

    return "".join(c for c in s.lower() if unicodedata.category(c) != "Mn")


_re_no_back_tokens = frozenset(
    {
        "nobk",
        "no-bk",
        "noback",
        "nobackside",
        "no-backside",
        "nobs",
        "semisub",
        "semi",
        "inf",
        "infinite",
        "frontonly",
        "subinf",
        "semiinf",
        # Acronyms for 1 side / 2 sides (often 1f / 2f in exports)
        "1f",
        "1face",
        "1-face",
        "singleface",
        "1-face-only",
        # FR (single token or abbreviation without space)
        "sansarriere",
        "sansverso",
        "faceavant",
        "recto",
        "monoface",
    }
)


_re_with_back_tokens = frozenset(
    {
        "withback",
        "with-bk",
        "withbk",
        "wbk",
        "plate",
        "finite",
        "backside",
        "wback",
        "2f",
        "2face",
        "2faces",
        "2-face",
        "twoface",
        "twofaces",
        "rear",
        "doubleface",
        # FR ( verso = back / return side)
        "derriere",
        "facedos",
        "verso",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedREColumn:
    """Metadata for a spectral column (RE measurement sheet)."""

    target_type: str  # 'R' or 'T'

    angle_deg: float

    pol: str  # 's', 'p', or 'Avg'

    include_backside: bool

    raw_header: str

    #: User-facing messages when interpretation relies on assumptions.

    interpretation_notes: tuple[str, ...] = field(default_factory=tuple)


def _re_header_normalize_for_tokens(raw: str) -> str:
    """Normalize before splitting column titles (mixed Excel FR/EN)."""

    s = _re_cell_str(raw)

    s = re.sub(r",\s*", " ", s)

    # Common FR -> tokens already handled by the parser

    # The class below holds e and its two accented forms: they had been lost from it, so the accented spelling kept the backside
    # (audit 2026-11-15, M-L4b).
    s = re.sub(
        r"sans\s*[-_/]?\s*arri[eèé]res?",
        " noBK ",
        s,
        flags=re.IGNORECASE,
    )

    s = re.sub(
        r"face\s*[-_/]?\s*avant(?:\s+seule)?",
        " noBK ",
        s,
        flags=re.IGNORECASE,
    )

    s = re.sub(
        r"avec\s*[-_/]?\s*arri[eèé]res?",
        " withback ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\bincidence\b", " aoi ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bmoyenne\b", " Avg ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bnon[\s-]*polaris", " unpol ", s, flags=re.IGNORECASE)
    # Detach 1f / 2f glued after a letter (e.g. ``Rs1f``, ``RnoBKs2f``)
    s = re.sub(r"(?<=[A-Za-z])(1f|2f)\b", r" \1 ", s, flags=re.IGNORECASE)
    # Split a glued leading type+angle(+pol): "R45p" read as R at 0 deg, s (audit 2026-11-15, M-L4a).
    s = re.sub(r"^\s*([RT])(\d+(?:\.\d+)?)([SPsp])?(?=\s|$)", r"\1 \2 \3 ", s)
    return s


def _re_header_tokens(raw_stripped: str) -> list[str]:
    """Split an RE label into tokens (robust: - _ / space, parentheses)."""

    s = _re_header_normalize_for_tokens(raw_stripped)

    parts = [p for p in re.split(r"[\s\-_,/]+", s) if p]

    out: list[str] = []

    for p in parts:
        t = p.strip()

        if len(t) >= 2 and t[0] in "([{" and t[-1] in ")]}":
            t = t[1:-1].strip()

        if t:
            out.append(t)

    return out


def parse_re_column_header(raw: str | None) -> ParsedREColumn:
    """Infer R/T, angle (deg), polarization, and backside model from a column title.

    Accepts **French and/or English** labels (accents normalized), e.g.

    ``Reflection 45 s noBK``, ``Transmission AOI 30 p``,

    ``R-45-s-noBK``, ``T-30-P-BACK``, ``R45s1f``, legacy ``R`` / ``T``.

    * **noBK-type tokens** -> front side only (see ``_re_no_back_tokens``).

    * **with-back tokens** -> inconsistent plate (see ``_re_with_back_tokens``).

    * If both no-back and with-back hints appear, raises ``ValueError``.

    Ambiguous cases are recorded in ``interpretation_notes`` (for logs and optional

    dialog when loading Excel).

    """

    raw_header = "" if raw is None else str(raw).strip()

    if not raw_header:
        raise ValueError("measurement column header is empty")

    legacy_u = _re_ascii_fold_lower(raw_header).upper()

    if legacy_u == "R":
        return ParsedREColumn("R", 0.0, "s", True, raw_header, ())

    if legacy_u == "T":
        return ParsedREColumn("T", 0.0, "s", True, raw_header, ())

    tokens = _re_header_tokens(raw_header)

    if not tokens:
        raise ValueError(f"cannot parse measurement header: {raw_header!r}")

    notes: list[str] = []

    assumed_rt = False

    t0 = tokens[0].upper()

    t0_fold = _re_ascii_fold_lower(tokens[0])

    # Order: transmission (avoids ambiguous "T...") then reflection / R... (excluding "reference").

    if t0_fold.startswith("transm") or (
        t0.startswith("T")
        and not t0_fold.startswith("travail")
        and not t0_fold.startswith("titre")
        and not t0_fold.startswith("taux")
    ):
        target_type = "T"

        rest = tokens[1:]

    elif (
        t0_fold.startswith("refle")
        or t0_fold.startswith("reflex")
        or (t0.startswith("R") and not t0_fold.startswith("reference"))
    ):
        target_type = "R"

        rest = tokens[1:]

    else:
        raw_low = _re_ascii_fold_lower(raw_header)

        if any(_re_ascii_fold_lower(t).startswith("transm") for t in tokens) or (
            "transmission" in raw_low or "transmittance" in raw_low
        ):
            target_type = "T"

            rest = tokens[:]

        elif any(
            _re_ascii_fold_lower(t).startswith("refle") or _re_ascii_fold_lower(t).startswith("reflex") for t in tokens
        ) or ("reflection" in raw_low or "reflectance" in raw_low or "reflexion" in raw_low):
            target_type = "R"

            rest = tokens[:]

        else:
            target_type = "R"

            rest = tokens

            assumed_rt = True

            notes.append(
                "No R/T header or reflection/transmission keyword at the start of the label: "
                "the column is interpreted as **reflectance (R)**."
            )

            logging.warning(
                "RE measurement header %r: no leading R/T; assuming Reflectance (R).",
                raw_header,
            )

    angle_deg = 0.0

    pol = "s"

    no_back = False

    with_back = False

    unknown_tokens: list[str] = []

    for tok in rest:
        tl = _re_ascii_fold_lower(tok)

        if tl in _re_no_back_tokens or (tl.startswith("no") and tl.endswith("bk")):
            no_back = True

            continue

        if tl in _re_with_back_tokens or tl in ("back", "bk"):
            with_back = True

            continue

        if tl in ("s", "pols", "pol-s", "spol", "te"):
            pol = "s"

            continue

        if tl in ("p", "polp", "pol-p", "ppol", "tm"):
            pol = "p"

            continue

        if "avg" in tl or "unpol" in tl or tl == "amb" or "moyen" in tl:
            pol = "Avg"

            continue

        m_ang = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([sp]?)", tl, re.IGNORECASE)

        if m_ang:
            a = float(m_ang.group(1))

            if 0.0 <= a <= 90.0:
                angle_deg = a

            suf = (m_ang.group(2) or "").lower()

            if suf == "s":
                pol = "s"

            elif suf == "p":
                pol = "p"

            continue

        m_theta = re.match(r"(?:aoi|th(?:eta)?|deg|angle)\s*[\s_\-:]*(\d+(?:\.\d+)?)", tl, re.IGNORECASE)

        if m_theta:
            a = float(m_theta.group(1))

            if 0.0 <= a <= 90.0:
                angle_deg = a

            continue

        m_inc_fr = re.fullmatch(r"(?:i|inc|inci)(?:idence)?\s*[\s_\-:]*(\d+(?:\.\d+)?)", tl, re.IGNORECASE)

        if m_inc_fr:
            a = float(m_inc_fr.group(1))

            if 0.0 <= a <= 90.0:
                angle_deg = a

            continue

        if re.fullmatch(r"\d+(?:\.\d+)?", tl):
            a = float(tl)

            if 0.0 <= a <= 90.0:
                angle_deg = a

            continue

        unknown_tokens.append(tok)

    if unknown_tokens:
        notes.append(
            f"Unrecognized label segments (ignored by the parser): {', '.join(repr(t) for t in unknown_tokens)}."
        )

    if no_back and with_back:
        raise ValueError(f"RE header {raw_header!r}: conflicting backside hints (no back vs with back)")

    if no_back:
        include_backside = False

    elif with_back:
        include_backside = True

    else:
        include_backside = True

        if assumed_rt or unknown_tokens:
            notes.append(
                "No explicit rear-face marker (noBK, 1f, sans arriere, plate, 2f, back...): "
                "model **with** incoherent rear face on substrate (**default behaviour**)."
            )

    return ParsedREColumn(target_type, angle_deg, pol, include_backside, raw_header, tuple(notes))


# --- Robust Excel RE layout helpers (variable column order / count) -------------


_RE_DESIGN_LABEL_SKIP = frozenset(
    {
        "lambda",
        "l0",
        "wl",
        "wave",
        "wavelength",
        "longueur",
        "longueurdonde",
        "design",
        "sub",
        "substrate",
        "ref",
        "lref",
        "nm",
        "qwot",
        "qwuot",
        "ot",
        "couche",
        "layers",
        "layer",
        "materiau",
        "materiaux",
        "thickness",
        "conception",
        "reference",
        "empilement",
        "pile",
        "multicouche",
    }
)


def _re_cell_str(cell) -> str:

    if cell is None:
        return ""

    s = str(cell).strip().replace("\u00a0", " ").replace("\u202f", " ")

    return " ".join(s.split())


def _re_header_is_wavelength_label(s: str) -> bool:

    s_clean = _re_cell_str(s)

    sl = s_clean.lower()

    fold = _re_ascii_fold_lower(s_clean)

    if "wavelength" in sl or "longueur" in sl or "lambda" in s_clean:
        return True

    if "longueur" in fold and "onde" in fold:
        return True

    t = sl.replace(" ", "").replace("(", "").replace(")", "")

    if not t:
        return False

    if any(
        k in t
        for k in (
            "wavelength",
            "longueurd'onde",
            "longueurdonde",
            "lambda",
            "lambda",
        )
    ):
        return True

    if t in ("wl", "wave", "lenm", "lnm"):
        return True

    if "nm" in t and not t.startswith("r") and not t.startswith("t-") and "r_" not in t[:3]:
        if "n_" in t or "n1" in t or "k_" in t:
            return False

        return True

    return False


def _re_header_looks_like_spectrum_title(s: str) -> bool:

    u = _re_ascii_fold_lower(_re_cell_str(s))

    if not u:
        return False

    if u in ("r", "t"):
        return True

    if u.startswith("r") or u.startswith("t"):
        return True

    if any(k in u for k in ("reflect", "reflex", "transmi", "transmission")):
        return True

    return False


def _re_parse_design_metadata_row(header: tuple) -> tuple[float, str]:
    """First row of ``design``: lambda_ref (nm) + substrate name, any column order."""

    import re as _re

    lambda_ref = 500.0

    for cell in header:
        if cell is None:
            continue

        if isinstance(cell, (int, float)):
            v = float(cell)

            if 200.0 <= v <= 200_000.0:
                lambda_ref = v

                break

        if isinstance(cell, str):
            m = _re.search(r"(\d+\.?\d*)", cell)

            if m:
                v = float(m.group(1))

                if 200.0 <= v <= 200_000.0:
                    lambda_ref = v

                    break

    substrate_name = ""

    for cell in header:
        if cell is None or isinstance(cell, (int, float)):
            continue

        s = _re_cell_str(cell)

        if not s:
            continue

        if "lambda" in s:
            continue

        sl = _re_ascii_fold_lower(s)

        if sl in _RE_DESIGN_LABEL_SKIP:
            continue

        if _re.fullmatch(r"\d+\.?\d*\s*(nm)?", sl):
            continue

        substrate_name = s

        break

    return lambda_ref, substrate_name


def _re_looks_like_layer_index_sequence(seq: list[float]) -> bool:
    """Reject columns that are 1,2,3... (layer row counters)."""

    if len(seq) < 3:
        return False

    arr = np.asarray(seq, dtype=np.float64)

    if not np.allclose(arr, np.round(arr), rtol=0.0, atol=1e-9):
        return False

    arr_i = np.round(arr).astype(int)

    if int(arr_i[0]) != 1:
        return False

    return bool(np.all(np.diff(arr_i) == 1))


def _re_qwot_cell_value(v) -> float | None:
    """Return *v* as QWOT if plausibly a quarter-wave fraction, else None."""

    try:
        fv = float(v)

    except (TypeError, ValueError):
        return None

    if fv <= 0.0 or fv > 1.0e6:
        return None

    return fv


def re_qwot_penalty_weight_from_preset(*, speed_preset: dict[str, Any], default: float) -> float:
    """Return the configured QWOT penalty weight from a speed preset."""
    try:
        return float(speed_preset["re_qwot_penalty_weight"])
    except (KeyError, TypeError, ValueError):
        return float(default)


def _re_row_left_qwot_run(row: tuple) -> list[float]:
    """Consecutive QWOT-like numbers from column 0 until None or invalid (one row)."""

    if not row:
        return []

    out: list[float] = []

    for j in range(len(row)):
        v = row[j]

        if v is None:
            break

        fv = _re_qwot_cell_value(v)

        if fv is None:
            break

        out.append(fv)

    return out


def _re_parse_design_qwot_rows(rows: list[tuple]) -> list[float]:
    """QWOT list below the metadata header.

    Supports **multi-column** rows (e.g. H and L on the same line) by flattening

    row-major, and **single-column** legacy (longest vertical run).

    """

    if len(rows) < 2:
        return []

    data_rows = [r for r in rows[1:] if r and any(c is not None for c in r)]

    if not data_rows:
        return []

    head = min(5, len(data_rows))

    multi = any(len(_re_row_left_qwot_run(r)) >= 2 for r in data_rows[:head])

    if multi:
        flat: list[float] = []

        for row in data_rows:
            flat.extend(_re_row_left_qwot_run(row))

        if flat and not _re_looks_like_layer_index_sequence(flat):
            return flat

    max_w = max((len(r) for r in rows if r), default=0)

    best_seq: list[float] = []

    for j in range(max_w):
        seq: list[float] = []

        for row in rows[1:]:
            if not row or len(row) <= j:
                break

            v = row[j]

            if v is None:
                break

            fv = _re_qwot_cell_value(v)

            if fv is None:
                break

            seq.append(fv)

        if _re_looks_like_layer_index_sequence(seq):
            continue

        if len(seq) > len(best_seq):
            best_seq = seq

    return best_seq


def _re_normalize_sheet_key(name: str) -> str:
    """Normalized key to match sheet names (FR accents ignored)."""

    return _re_ascii_fold_lower(_re_cell_str(name))


_RE_CANONICAL_SHEETS = ("measurement", "design", "index")


_RE_SHEET_SYNONYMS: dict[str, tuple[str, ...]] = {
    "measurement": (
        "measurement",
        "measurment",
        "measure",
        "measures",
        "mesure",
        "mesures",
        "spectrum",
        "spectres",
        "spectrum",
        "data",
        "re data",
        "data",
        "mesuree",
        "results",
    ),
    "design": (
        "design",
        "stack",
        "structure",
        "empilement",
        "conception",
        "pile",
        "multicouche",
    ),
    "index": (
        "index",
        "indices",
        "nk",
        "materials",
        "material clues",
        "clues",
        "materiaux",
        "materiaux",
        "indice",
        "optique",
    ),
}


def _re_resolve_re_workbook_sheets(sheetnames: list[str]) -> dict[str, str]:
    """Map canonical keys *measurement* / *design* / *index* to actual sheet titles."""

    norm_to_actual: dict[str, str] = {}

    for s in sheetnames:
        k = _re_normalize_sheet_key(s)

        if not k:
            continue

        norm_to_actual.setdefault(k, s)

    def resolve_one(canonical: str) -> str | None:

        for syn in _RE_SHEET_SYNONYMS.get(canonical, (canonical,)):
            sk = _re_normalize_sheet_key(syn)

            if sk and sk in norm_to_actual:
                return norm_to_actual[sk]

        for raw in sheetnames:
            rk = _re_normalize_sheet_key(raw).replace("_", " ")

            for syn in _RE_SHEET_SYNONYMS.get(canonical, (canonical,)):
                sk = _re_normalize_sheet_key(syn).replace("_", " ")

                if not sk:
                    continue

                pad = f" {rk} "

                if rk == sk or rk.startswith(sk + " ") or rk.endswith(" " + sk) or f" {sk} " in pad:
                    return raw

        return None

    out: dict[str, str] = {}

    for c in _RE_CANONICAL_SHEETS:
        r = resolve_one(c)

        if r:
            out[c] = r

    return out


def _re_index_split_header_and_data(rows: list[tuple]) -> tuple[tuple | None, list[tuple]]:
    """If row 0 looks like text headers, return (row0, data). Else (None, all)."""

    if not rows:
        return None, []

    r0 = rows[0]

    text_n = sum(1 for c in r0 if c is not None and isinstance(c, str) and _re_cell_str(c))

    num_n = sum(1 for c in r0 if isinstance(c, (int, float)))

    if text_n >= 2 and text_n >= num_n:
        return tuple(r0), list(rows[1:])

    return None, list(rows)


def _re_index_column_map(
    header: tuple | None, _max_cols: int
) -> tuple[int, int | None, int | None, int | None, int | None]:
    """Map wavelength + n1,k1,n2,k2 columns. None = missing column (use defaults).

    Priority:
    1. If header labels explicitly contain n_H/k_H and n_B|n_L/k_B|k_L prefixes,
       use name-based mapping so columns don't have to be in positional order.
    2. Fallback: positional order (col after wavelength = n1,k1,n2,k2).
    """

    if header is None:
        return 0, 1, 2, 3, 4

    # --- wavelength column (unchanged) ---
    wl = 0
    for i, c in enumerate(header):
        if c is not None and _re_header_is_wavelength_label(_re_cell_str(c)):
            wl = i
            break

    # --- name-based detection of H / L columns ---
    # Accept multiple conventions used in Excel exports:
    #   n_H / k_H / n_L / k_L
    #   n_high / k_high / n_low / k_low
    #   n_haut / k_haut / n_bas / k_bas
    #   n1 / k1 / n2 / k2
    col_nH = col_kH = col_nL = col_kL = None
    for i, c in enumerate(header):
        if i == wl or c is None:
            continue
        s = _re_cell_str(c).lower().replace(" ", "_").replace("-", "_")
        if s.startswith(("n_h", "n_high", "n_haut", "n1")):
            col_nH = i
        elif s.startswith(("k_h", "k_high", "k_haut", "k1")):
            col_kH = i
        elif s.startswith(("n_l", "n_low", "n_bas", "n_b", "n2")):
            col_nL = i
        elif s.startswith(("k_l", "k_low", "k_bas", "k_b", "k2")):
            col_kL = i

    # If we identified at least n_H and n_L by name, use name-based mapping
    if col_nH is not None and col_nL is not None:
        return wl, col_nH, col_kH, col_nL, col_kL

    # --- fallback: positional order ---
    rest = [i for i in range(len(header)) if i != wl and header[i] is not None and _re_cell_str(header[i])]
    rest.sort()

    if len(rest) >= 4:
        return wl, rest[0], rest[1], rest[2], rest[3]

    if len(rest) == 3:
        return wl, rest[0], rest[1], rest[2], None

    if len(rest) == 2:
        return wl, rest[0], None, rest[1], None

    if len(rest) == 1:
        return wl, rest[0], None, None, None

    return 0, 1, 2, 3, 4


def _re_find_measurement_wavelength_column(header: tuple, data_rows: list[tuple]) -> tuple[int, str | None]:
    """Find the lambda column; returns (index, user message if ambiguous, else None)."""

    if header:
        for i, h in enumerate(header):
            if h is not None and _re_header_is_wavelength_label(_re_cell_str(h)):
                return i, None

    n = len(data_rows)

    if n < 2:
        return 0, (
            "Few rows in the sheet: the wavelength column is assumed to be the **first column (A)**; check values (nm)."
        )

    max_c = max((len(r) for r in data_rows if r), default=0)

    best_i, best_score = 0, -1.0

    for j in range(max_c):
        vals: list[float] = []

        bad = False

        for r in data_rows:
            if not r or len(r) <= j:
                bad = True

                break

            v = r[j]

            if not isinstance(v, (int, float)):
                bad = True

                break

            vals.append(float(v))

        if bad or len(vals) < 3:
            continue

        med = float(np.median(vals))

        if not (80.0 < med < 55000.0):
            continue

        dif = np.diff(vals)

        inc_ratio = float(np.sum(dif >= 0.0)) / max(len(dif), 1)

        score = inc_ratio * len(vals)

        if score > best_score:
            best_score, best_i = score, j

    if best_score >= 0.55 * n:
        # Heuristic clear enough: no user alert (see business logs if needed).

        return best_i, None

    return 0, (
        "**lambda** column not discriminative enough: falling back to **column A**. "
        "Add a header such as 'wavelength (nm)' on the correct column if needed."
    )


def _re_measurement_values_are_percent(vals: list[float]) -> bool:

    arr = np.asarray(vals, dtype=np.float64)

    arr = arr[np.isfinite(arr)]

    if arr.size == 0:
        return True

    # R and T as fractions cannot exceed 1: above 1.05 (noise margin) the column can only be percent
    # (was 1.25: an antireflection R in percent up to 1.25 was read x100; audit 2026-11-15, M-L4c).
    return float(np.nanmax(np.abs(arr))) > 1.05


