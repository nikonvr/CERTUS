"""Reading of a RE workbook: index, design and measurement sheets, and the summary shown after a load."""

from __future__ import annotations

import functools
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import numpy as np

from certus.core.certus_core import get_resource_path
from certus.ui.certus_qt_widgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    Qt,
    QTextEdit,
    QVBoxLayout,
)
from certus.utils.certus_re_helpers import (
    ParsedREColumn,
    TabularMaterial,
    _re_cell_str,
    _re_find_measurement_wavelength_column,
    _re_header_is_wavelength_label,
    _re_header_looks_like_spectrum_title,
    _re_index_column_map,
    _re_index_split_header_and_data,
    _re_measurement_values_are_percent,
    _re_parse_design_metadata_row,
    _re_parse_design_qwot_rows,
    parse_re_column_header,
)

if TYPE_CHECKING:
    from certus.ui.certus_re_state_mixin import _REHost
else:
    _REHost = object


class CertusREExcelParseMixin(_REHost):
    """Workbook reading for `CertusREExcelMixin`."""

    @staticmethod
    def _re_walk_up_indices_paths(start_dir: str | None, *, max_levels: int = 64) -> list[str]:
        """Common indices.xlsx locations in *start_dir* and each parent directory."""

        if not start_dir:
            return []

        d = Path(start_dir).resolve()

        out: list[str] = []

        for _ in range(max(1, int(max_levels))):
            out.append(str(d / "indices.xlsx"))

            out.append(str(d / "example" / "indices.xlsx"))

            out.append(str(d / "example" / "database_index" / "indices.xlsx"))

            parent = d.parent

            if parent == d:
                break

            d = parent

        return out

    def _re_indices_xlsx_candidate_paths(self, re_workbook_dir: str | None = None) -> list[str]:
        """Ordered search list for indices.xlsx with canonical DB-first policy."""

        cand: list[str] = []

        env = os.environ.get("CERTUS_INDICES_XLSX")

        if env:
            cand.append(str(Path(env.strip()).resolve()))

        root_app = Path(__file__).resolve().parent

        # Canonical location used by the whole CERTUS suite.

        cand.append(str(root_app / "example" / "database_index" / "indices.xlsx"))

        cand.extend(self._re_walk_up_indices_paths(re_workbook_dir))

        cand.append(str(Path(get_resource_path("indices.xlsx")).resolve()))

        cand.extend(self._re_walk_up_indices_paths(str(root_app)))

        try:
            cand.extend(self._re_walk_up_indices_paths(os.getcwd()))

        except (OSError, ValueError):
            pass

        seen: set[str] = set()

        out: list[str] = []

        for p in cand:
            ap = str(Path(p).resolve())

            if ap not in seen:
                seen.add(ap)

                out.append(ap)

        return out

    def _re_builtin_substrate_tabular(self, substrate_name: str, l0_ref: float) -> TabularMaterial | None:
        """Tabular substrate from built-in analytical models (Sellmeier SiO2, Si table).

        Returns a TabularMaterial sampled on a fine grid [200, 6000] nm.
        Priority: SiO2 (Sellmeier Malitson) > Silicon (table).
        """

        sub = substrate_name.lower().strip()

        # --- SiO2 / fused silica / silice (Sellmeier Malitson 1965) ---
        _sio2_names = {"sio2", "silica", "fused silica", "silice", "fusedsilica", "quartz"}
        if sub in _sio2_names or sub.startswith("sio2") or sub.startswith("fused"):
            lam_um = np.linspace(0.20, 6.00, 1161)  # step 5 nm
            l2 = lam_um ** 2
            n2 = (
                1.0
                + 0.6961663 * l2 / (l2 - 0.0684043 ** 2)
                + 0.4079426 * l2 / (l2 - 0.1162414 ** 2)
                + 0.8974794 * l2 / (l2 - 9.896161 ** 2)
            )
            n_sio2 = np.sqrt(np.maximum(n2, 1.0))
            wls_nm = lam_um * 1000.0
            return TabularMaterial(
                wls_nm,
                n_sio2,
                np.zeros_like(n_sio2),
                l0_ref=float(l0_ref),
            )

        # --- Silicon (tabulated) ---
        if "silicon" in sub or sub in ("si", "si-wafer") or sub.startswith("if ") or sub.startswith("si-"):
            from certus_physics.materials_data import SI_K_DATA, SI_N_DATA, SI_WAVELENGTH_NM

            return TabularMaterial(
                np.asarray(SI_WAVELENGTH_NM, dtype=np.float64),
                np.asarray(SI_N_DATA, dtype=np.float64),
                np.asarray(SI_K_DATA, dtype=np.float64),
                l0_ref=float(l0_ref),
            )

        return None

    def _load_re_substrate(
        self, substrate_name: str, l0_ref: float, *, re_workbook_dir: str | None = None
    ) -> TabularMaterial:
        """Load substrate TabularMaterial; raise ValueError when no source has it."""

        mat, source, raw_name, sub_norm = self._re_resolve_substrate_material(
            substrate_name, l0_ref, re_workbook_dir=re_workbook_dir
        )
        if mat is not None:
            self._re_last_substrate_source_path = source
            self._re_last_substrate_sheet = f"analytical/{sub_norm}" if source.startswith("builtin/") else source
            self.log(
                f"RE: substrate raw='{raw_name}' normalized='{sub_norm}' source={source} n@{l0_ref:.0f}nm={mat.n4:.4f}",
                "INFO",
            )
            return mat

        raise ValueError(f"RE: substrate '{raw_name}' is neither in indices.xlsx nor built in: the workbook is not loaded (D88)")

    def _parse_re_design(self, ws) -> tuple:
        """Parse 'design' sheet -> (lambda_ref_nm, substrate_name, qwot_list).

        Tolerant layout: lambda_ref and substrate anywhere on row 1; QWOT in the

        longest numeric column below (skips 1,2,3... row-index columns).

        """

        rows = list(ws.iter_rows(values_only=True))

        if not rows:
            raise ValueError("'design' sheet is empty.")

        lambda_ref, substrate_name = _re_parse_design_metadata_row(tuple(rows[0]))

        qwot_list = _re_parse_design_qwot_rows(rows)

        if not qwot_list:
            raise ValueError("'design' sheet contains no QWOT values.")

        return lambda_ref, substrate_name, qwot_list

    def _parse_re_index(self, ws) -> tuple:
        """Parse 'index' sheet -> (wls, n1, k1, n2, k2) as numpy arrays.

        Accepts an optional header row (text labels). Column order may vary:

        wavelength is detected by header name or defaults to column A; the next

        four data columns (left-to-right) are n1,k1,n2,k2. Missing k columns

        default to zero; missing n to 1.5. Within a present column, a decimal comma is read and an

        unreadable cell, or an empty n cell, raises ValueError (an empty k cell means k = 0).

        """

        rows = list(ws.iter_rows(values_only=True))

        if not rows:
            raise ValueError("'index' sheet is empty.")

        hdr, data_rows = _re_index_split_header_and_data(rows)

        if not data_rows:
            raise ValueError("'index' sheet has no data rows.")

        max_c = max((len(r) for r in data_rows if r), default=0)

        wl_i, i1, i2, i3, i4 = _re_index_column_map(hdr, max_c)

        compact: list[tuple] = []

        for row in data_rows:
            if not row or all(v is None for v in row):
                break

            compact.append(row)

        data_rows = compact

        n_rows = len(data_rows)

        if n_rows == 0:
            raise ValueError("'index' sheet: no numeric data found.")

        def _get(row: tuple, idx: int | None, default: float) -> float | None:

            if idx is None:
                return None

            if len(row) <= idx:
                return None

            v = row[idx]

            if v is None:
                return None

            try:
                return float(v)

            except (TypeError, ValueError):
                return None

        raw_wls: list = [_get(row, wl_i, 0.0) for row in data_rows]

        wls_arr = np.array(self._reconstruct_lambda_list(raw_wls))

        if len(wls_arr) == 0:
            raise ValueError("'index' sheet: could not reconstruct wavelength column.")

        n_rows = min(n_rows, len(wls_arr))

        from certus.utils.certus_re_index_cells import index_column_values

        n1 = index_column_values(data_rows, i1, n_rows, 1.5, "n1", empty_ok=False)
        k1 = index_column_values(data_rows, i2, n_rows, 0.0, "k1", empty_ok=True)
        n2 = index_column_values(data_rows, i3, n_rows, 1.5, "n2", empty_ok=False)
        k2 = index_column_values(data_rows, i4, n_rows, 0.0, "k2", empty_ok=True)

        # Keep workbook order unless the sheet headers explicitly request a swap.
        # The reverse-engineering sample relies on a stable H/L mapping from the file itself.
        return wls_arr[:n_rows], n1, k1, n2, k2

    def _parse_re_measurement(self, ws) -> tuple[np.ndarray, list[tuple[ParsedREColumn, np.ndarray]], list[str]]:
        """Parse the *measurement* sheet -> ``(wls, spectra_columns, user_warnings)``.

        ``spectra_columns``: list of ``(ParsedREColumn, ndarray)`` as **fractions**.

        The lambda column is found by header or heuristic; spectral labels via

        `parse_re_column_header` (`interpretation_notes` if uncertain).

        The whole sheet is taken as **percent** as soon as one column exceeds 1.05.

        """

        rows = list(ws.iter_rows(values_only=True))

        if not rows:
            raise ValueError("'measurement' sheet is empty.")

        header = rows[0]

        if not header:
            raise ValueError("'measurement' sheet: empty header row.")

        data_rows: list[tuple] = []

        for row in rows[1:]:
            if not row or all(v is None for v in row):
                break

            data_rows.append(row)

        n_rows = len(data_rows)

        if n_rows == 0:
            raise ValueError("'measurement' sheet: no numeric data found.")

        n_header_cols = len(header)

        header_user_notes: list[str] = []

        wl_col, wl_ambiguity = _re_find_measurement_wavelength_column(tuple(header), data_rows)

        if wl_ambiguity:
            header_user_notes.append(wl_ambiguity)

            self.log(f"RE measurement: {wl_ambiguity}", "WARNING")

        col_specs: list[tuple[int, ParsedREColumn]] = []

        for i in range(n_header_cols):
            if i == wl_col:
                continue

            h = header[i] if i < len(header) else None

            if h is None:
                continue

            hs = _re_cell_str(h)

            if not hs:
                continue

            if _re_header_is_wavelength_label(hs):
                continue

            # guard: never treat a wavelength label as a spectrum column

            hsl = hs.lower()

            if "wavelength" in hsl or "length" in hsl:
                continue

            try:
                spec = parse_re_column_header(str(h))

            except ValueError as e:
                if _re_header_looks_like_spectrum_title(hs):
                    self.log(f"RE measurement: skip column {i} ({hs!r}): {e}", "WARNING")

                continue

            col_specs.append((i, spec))

            for note in spec.interpretation_notes:
                msg = f"Spectral column {i} ( {spec.raw_header} ): {note}"

                header_user_notes.append(msg)

                self.log(f"RE measurement: {msg}", "WARNING")

        if not col_specs:
            raise ValueError("'measurement' sheet: no usable spectral column (need R/T-style headers).")

        wl_lbl = _re_cell_str(header[wl_col]) if wl_col < len(header) and header[wl_col] is not None else "?"

        self.log(
            f"RE measurement: lambda column index={wl_col} ({wl_lbl!r}), {len(col_specs)} spectral channel(s).",
            "INFO",
        )

        raw_wls: list = []

        for row in data_rows:
            if len(row) > wl_col:
                raw_wls.append(row[wl_col])

            else:
                raw_wls.append(None)

        wls_arr = np.array(self._reconstruct_lambda_list(raw_wls))

        if len(wls_arr) == 0:
            raise ValueError("'measurement' sheet: could not reconstruct wavelength column.")

        n_rows = min(n_rows, len(wls_arr))

        raw_columns: list[np.ndarray] = []

        for col_idx, _spec in col_specs:
            cells = [row[col_idx] if len(row) > col_idx else None for row in data_rows[:n_rows]]

            nums = np.array([float(v) if isinstance(v, (int, float)) else np.nan for v in cells], dtype=np.float64)

            raw_columns.append(np.where(np.isfinite(nums), nums, np.nan))

        # One unit for the whole sheet: decided per column, an antireflection R in percent (maximum below 1) next to
        # a T in percent was kept as a fraction, 100 times too large (audit 2026-11-15, M-L4c).
        use_pct = any(bool(np.isfinite(c).any()) and _re_measurement_values_are_percent(list(c)) for c in raw_columns)

        if use_pct:
            self.log("RE measurement: sheet interpreted as **percent** -> every spectral column scaled /100.", "INFO")

        spectra_columns: list[tuple[ParsedREColumn, np.ndarray]] = [
            (spec, col / 100.0 if use_pct else col) for (_i, spec), col in zip(col_specs, raw_columns, strict=True)
        ]

        return (
            np.asarray(wls_arr[:n_rows], dtype=np.float64),
            spectra_columns,
            header_user_notes,
        )

    def _re_automap_three_sheet_workbook(self, wb) -> dict[str, str]:
        """Infer measurement / design / index when the workbook has exactly three sheets.

        Tries all sheet permutations (six) and keeps the first that parses without error.

        Used when titles are generic (e.g. *Sheet1*, *Feuil1*) or synonyms collide.

        """

        from itertools import permutations

        names = list(wb.sheetnames)

        if len(names) != 3:
            return {}

        keys = ("measurement", "design", "index")

        for perm in permutations(names, 3):
            trial = dict(zip(keys, perm, strict=False))

            try:
                _lambda_ref, _sub, qwot = self._parse_re_design(wb[trial["design"]])

                if not qwot:
                    continue

                wls_idx, *_rest = self._parse_re_index(wb[trial["index"]])

                if len(wls_idx) < 2:
                    continue

                wls_meas, specs, _warn = self._parse_re_measurement(wb[trial["measurement"]])

                if not specs or len(wls_meas) < 2:
                    continue

            except (ValueError, TypeError, KeyError):
                continue

            return trial

        return {}

    def _re_build_load_summary_text(
        self,
        *,
        file_path: str,
        workbook_sheetnames: list[str],
        sheet_map: dict[str, str],
        lambda_ref: float,
        substrate_name: str,
        qwot_list: list[float],
        wls_idx: np.ndarray,
        wls_meas: np.ndarray,
        spectra_columns: list[tuple[ParsedREColumn, np.ndarray]],
        header_warnings: list[str],
        need_back: bool,
    ) -> str:
        """Human-readable RE load summary (metadata only, no raw spectral arrays)."""

        lines: list[str] = []

        def _push(msg: str, *, suspicious: bool = False) -> None:

            lines.append(f"!! {msg}" if suspicious else msg)

        lines.append("RE workbook interpretation summary")

        lines.append("")

        _push(f"File: {Path(file_path).resolve()}")

        _push(f"Workbook sheets ({len(workbook_sheetnames)}): {', '.join(workbook_sheetnames)}")

        _push(
            "Resolved sheets: "
            f"measurement='{sheet_map.get('measurement', '?')}', "
            f"design='{sheet_map.get('design', '?')}', "
            f"index='{sheet_map.get('index', '?')}'"
        )

        lines.append("")

        lines.append("Design")

        _push(
            f"- lambda_ref: {float(lambda_ref):.3f} nm",
            suspicious=not (200.0 <= float(lambda_ref) <= 10000.0),
        )

        _push(f"- substrate (from workbook): '{substrate_name}'")

        _push(f"- layers (QWOT entries): {len(qwot_list)}", suspicious=len(qwot_list) <= 0)

        if len(qwot_list) > 0:
            q = np.asarray(qwot_list, dtype=np.float64).ravel()

            qv = q[np.isfinite(q)]

            if qv.size > 0:
                qmin = float(np.min(qv))

                qmax = float(np.max(qv))

                _push(
                    f"- QWOT range: [{qmin:.4f}, {qmax:.4f}]",
                    suspicious=(qmin <= 0.0 or qmax > 25.0),
                )

        lines.append("")

        lines.append("Index")

        _push(f"- points: {len(wls_idx)}", suspicious=len(wls_idx) < 20)

        if len(wls_idx) > 0:
            wi = np.asarray(wls_idx, dtype=np.float64).ravel()

            wiv = wi[np.isfinite(wi)]

            if wiv.size > 0:
                wmin_i = float(np.min(wiv))

                wmax_i = float(np.max(wiv))

                _push(
                    f"- wavelength range: [{wmin_i:.1f}, {wmax_i:.1f}] nm",
                    suspicious=(wmax_i <= wmin_i or (wmax_i - wmin_i) < 50.0),
                )

        nH = float(getattr(self._re_tabular_H, "n4", np.nan))

        nL = float(getattr(self._re_tabular_L, "n4", np.nan))

        _push(
            f"- H/L n@lambda_ref: {nH:.4f} / {nL:.4f}",
            suspicious=(not (1.0 <= nH <= 5.0) or not (1.0 <= nL <= 5.0)),
        )

        if getattr(self, "_re_tabular_Sub", None) is not None:
            sub_n4 = float(getattr(self._re_tabular_Sub, "n4", np.nan))

            src = getattr(self, "_re_last_substrate_source_path", None)

            sh = getattr(self, "_re_last_substrate_sheet", None)

            if src and sh:
                _push(
                    f"- Substrate loaded: yes ({sh} from {src}), n@lambda_ref={sub_n4:.4f}",
                    suspicious=not np.isfinite(sub_n4),
                )

            else:
                _push(
                    f"- Substrate loaded: yes, n@lambda_ref={sub_n4:.4f}",
                    suspicious=not np.isfinite(sub_n4),
                )

        else:
            _push(
                "- Substrate loaded: no (RE cannot optimize without a substrate model)",
                suspicious=True,
            )

        lines.append("")

        lines.append("Measurement")

        _push(f"- channels: {len(spectra_columns)}", suspicious=len(spectra_columns) <= 0)

        _push(f"- backside model required: {'yes' if need_back else 'no'}")

        if len(wls_meas) > 0:
            wm = np.asarray(wls_meas, dtype=np.float64).ravel()

            wmv = wm[np.isfinite(wm)]

            if wmv.size > 0:
                wmin_m = float(np.min(wmv))

                wmax_m = float(np.max(wmv))

                _push(
                    f"- wavelength range: [{wmin_m:.1f}, {wmax_m:.1f}] nm",
                    suspicious=(wmax_m <= wmin_m or (wmax_m - wmin_m) < 50.0),
                )

                npts = int(np.sum(np.isfinite(np.concatenate([v for _, v in spectra_columns]))))

                _push(f"- active target points generated: {npts}", suspicious=npts < 20)

        for i, (spec, vals) in enumerate(spectra_columns, start=1):
            n_pts = int(np.sum(np.isfinite(vals)))

            _push(
                f"  {i}. {spec.raw_header} -> {spec.target_type}, angle={spec.angle_deg:.1f}, "
                f"pol={spec.pol}, back={'on' if spec.include_backside else 'off'}, points={n_pts}",
                suspicious=(n_pts < 5),
            )

            for note in spec.interpretation_notes:
                _push(f"     note: {note}", suspicious=True)

        lines.append("")

        lines.append("Warnings / inferred assumptions")

        if header_warnings:
            for w in header_warnings:
                _push(f"- {w}", suspicious=True)

        else:
            lines.append("- none")

        if self._re_meas_lambda_min_nm is not None and self._re_meas_lambda_max_nm is not None:
            lines.append("")

            _push(
                "Fit window initialized to measurement range: "
                f"[{float(self._re_meas_lambda_min_nm):.1f}, {float(self._re_meas_lambda_max_nm):.1f}] nm",
                suspicious=(float(self._re_meas_lambda_max_nm) <= float(self._re_meas_lambda_min_nm)),
            )

        return "\n".join(lines)

    def _re_show_load_summary_dialog(self, text: str) -> None:
        """Show non-modal summary dialog after RE file load."""

        import html
        dlg = QDialog(cast("Any", self))
        dlg.setWindowTitle("RE Load Summary")
        dlg.setMinimumSize(920, 640)
        lay = QVBoxLayout(dlg)
        info = QLabel("Parsed metadata and assumptions (spectral raw arrays intentionally omitted).")
        info.setWordWrap(True)

        lay.addWidget(info)

        box = QTextEdit()

        box.setReadOnly(True)

        html_lines: list[str] = []

        for ln in text.splitlines():
            if ln.startswith("!! "):
                html_lines.append(f"<b>{html.escape(ln[3:])}</b>")

            else:
                html_lines.append(html.escape(ln))

        box.setHtml("<pre style='font-family: Consolas, monospace;'>" + "\n".join(html_lines) + "</pre>")

        lay.addWidget(box, 1)

        row = QHBoxLayout()

        btn_copy = QPushButton("Copy summary")

        btn_copy.clicked.connect(functools.partial(cast("Any", QApplication.clipboard()).setText, text))

        btn_close = QPushButton("Close")

        btn_close.clicked.connect(dlg.close)

        row.addWidget(btn_copy)

        row.addStretch()

        row.addWidget(btn_close)

        lay.addLayout(row)

        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        dlg.show()
