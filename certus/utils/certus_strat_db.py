__lazy_modules__ = ["pandas"]  # loaded at their first use, not when a window opens (PEP 810)

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS, SELLMEIER_COEFFS_BY_ID, SUBSTRATES
from certus.utils.certus_db_helpers import MergedMaterialDict
from certus.utils.certus_plain_xlsx import read_plain_sheets


def _build_sellmeier_by_name() -> dict:
    """Build a name-keyed Sellmeier dict from certus.core.certus_core's ID-keyed dict (module-level helper)."""

    id_to_name = {v["id"]: k for k, v in SUBSTRATES.items()}

    result = {id_to_name.get(sid, str(sid)): coeffs for sid, coeffs in SELLMEIER_COEFFS_BY_ID.items()}

    result["Silica"] = result["SiO2"]

    result["Sapphire (FR)"] = result["Sapphire (Al2O3)"]

    # Legacy name, kept so that a saved component still loads. It used to carry its own Sellmeier set, fitted to an index
    # deduced from the reflectance of the bare plate (n lower than the true one by 0.0077 at 1 um, closure deficit of R).
    # CERTUS has ONE sapphire index: the law of id 3.
    result["Sapphire Fresnel"] = result["Sapphire (Al2O3)"]

    # Silicon Fresnel Sellmeier REMOVED - Si data comes from clues.xlsx (Single Source of Truth)

    return result


_SELLMEIER_COEFFS_BY_NAME = _build_sellmeier_by_name()


def _read_plain_materials(filepath) -> dict[str, dict[str, np.ndarray]] | None:
    """Every sheet as (wl, n, k) sorted by wl, without pandas, or None: `_load_database` then reads the workbook.

    Same tables, to the bit, as `_standardize_dataframe` gives for sheets of three full columns, with or without a header
    it maps in the order wl, n, k. A sheet in micrometres is left to it, for its warning.
    """
    sheets = read_plain_sheets(filepath)
    if sheets is None:
        return None
    out = {}
    for name, (header, data) in sheets.items():
        if header is not None:
            cols = [text.lower().strip() for text in header]
            wl_col = next((c for c in cols if "wave" in c or "lam" in c or "wl" in c), None)
            n_col = next((c for c in cols if c == "n" or "n_" in c or "ref" in c or c.startswith("n")), None)
            k_col = next((c for c in cols if c == "k" or "ext" in c or "k_" in c or c.startswith("k")), None)
            if len(set(cols)) != 3 or [wl_col, n_col, k_col] != cols:
                return None
        wl = data[:, 0]
        if float(wl.max()) < 50.0 or np.unique(wl).size != wl.size:
            return None
        order = np.argsort(wl)
        out[name] = {key: np.ascontiguousarray(data[order, j]) for j, key in enumerate(("wl", "n", "k"))}
    return out


class RobustMaterialDatabase:
    """

    A robust replacement for MaterialDatabase that handles:

    1. Excel files with missing headers (creates default headers).

    2. Excel files with headers (fuzzy matching).

    3. Silent fallbacks (logs warnings instead).

    """

    # ---------------------------------------------------------------------

    # DATA SOURCES & VALIDATION (2026-02 Upgrade)

    # 1. Sapphire: the Sellmeier law of id 3 (ordinary ray, Malitson and Dodge), the only sapphire index of CERTUS;
    #    'Sapphire (FR)' and 'Sapphire Fresnel' are legacy names for that same index.
    # 2. Silicon: Data from clues.xlsx -> Si-substrate (Single Source of Truth).

    # ---------------------------------------------------------------------

    # Name-keyed Sellmeier dict built from certus.core.certus_core (Single Source of Truth)

    SELLMEIER_COEFFS = _SELLMEIER_COEFFS_BY_NAME

    def __init__(self, filepath, logger=None):

        self.filepath = filepath

        self.logger = logger or logging.getLogger("ThinFilm")

        self.materials = {}

        self._load_database()

        if not isinstance(self.materials, MergedMaterialDict):
            # A built-in substrate ("SiO2") is its Sellmeier law unless a sheet has exactly that name: see exact_keys.
            self.materials = MergedMaterialDict(
                self.materials, list(self.materials.keys()), self.logger, exact_keys=frozenset(self.SELLMEIER_COEFFS)
            )

    def _load_database(self):

        if not self.filepath or not Path(self.filepath).exists() or Path(self.filepath).is_dir():
            if self.filepath:
                self.logger.error(f"Material DB file not found or is a directory: {self.filepath}")

            return

        self.logger.info(f"Loading Material DB (Robust): {self.filepath}")

        plain = _read_plain_materials(self.filepath)
        if plain is not None:
            self.materials.update(plain)
            self.logger.info(f"Robust DB Loaded {len(self.materials)} materials.")
            return

        try:
            # Read all sheets

            xls = pd.read_excel(self.filepath, sheet_name=None)

            for sheet_name, df in xls.items():
                try:
                    clean_df = self._standardize_dataframe(df, sheet_name)

                    if clean_df is not None:
                        # Store as (wl, n, k) numpy arrays sorted by wl

                        clean_df.sort_values(by="wl", inplace=True)

                        self.materials[sheet_name] = {
                            "wl": clean_df["wl"].to_numpy(dtype=np.float64),
                            "n": clean_df["n"].to_numpy(dtype=np.float64),
                            "k": clean_df["k"].to_numpy(dtype=np.float64),
                        }

                        # Self-test

                        # self.logger.info(f"Loaded '{sheet_name}': {len(clean_df)} points.")

                except (
                    ValueError,
                    TypeError,
                    RuntimeError,
                    AttributeError,
                    KeyError,
                    IndexError,
                    FileNotFoundError,
                ) as e:
                    self.logger.warning(f"Skipping sheet '{sheet_name}': {e}")

            self.logger.info(f"Robust DB Loaded {len(self.materials)} materials.")

        except NUMERICAL_FAULT_EXCEPTIONS as e:
            self.logger.error(f"Failed to load Excel DB: {e}")

    def _standardize_dataframe(self, df, sheet_name):

        # 1. Check if empty

        if df.empty:
            return None

        # 2. Check header strategy

        # If headers are floats/ints, it's likely headerless

        first_col = df.columns[0]

        is_headerless = isinstance(first_col, (int, float))

        if is_headerless:
            # Reload? No, just push columns to row 0

            # Create a new df including the 'header' as the first row

            # But wait, df.columns contains the first row data.

            # We must reconstruct.

            # Extract data from columns

            header_row = pd.DataFrame([df.columns], columns=range(len(df.columns)))

            # Rename original df columns to range

            df.columns = range(len(df.columns))

            # Concat

            df = pd.concat([header_row, df], ignore_index=True)

            # Now we have data. Expect 3 cols: wl, n, k (or 2: wl, n)

            if df.shape[1] >= 3:
                df.columns = ["wl", "n", "k", *range(3, df.shape[1])]

            elif df.shape[1] == 2:
                df.columns = ["wl", "n"]

                df["k"] = 0.0

            else:
                return None

        else:
            # Has headers? Try to map them

            # normalize cols

            cols = [str(c).lower().strip() for c in df.columns]

            df.columns = cols

            # Map WL

            wl_col = next((c for c in cols if "wave" in c or "lam" in c or "wl" in c), None)

            if not wl_col:
                wl_col = cols[0]  # Fallback col 0

            # Map N

            n_col = next(
                (c for c in cols if c == "n" or "n_" in c or "ref" in c or c.startswith("n")),
                None,
            )

            if not n_col:
                # Fallback: col 1 if it's not wl

                n_col = cols[1] if len(cols) > 1 else None

            # Map K

            k_col = next(
                (c for c in cols if c == "k" or "ext" in c or "k_" in c or c.startswith("k")),
                None,
            )

            if not k_col:
                # Fallback: col 2

                k_col = cols[2] if len(cols) > 2 else None

            if not wl_col or not n_col:
                # Fallback purely position based if mapping failed

                if df.shape[1] >= 2:
                    wl_col = df.columns[0]

                    n_col = df.columns[1]

                    k_col = df.columns[2] if df.shape[1] > 2 else None

                else:
                    return None

            # Rename

            rename_map = {wl_col: "wl", n_col: "n"}

            if k_col:
                rename_map[k_col] = "k"

            df.rename(columns=rename_map, inplace=True)

            if "k" not in df.columns:
                df["k"] = 0.0

        # Ensure types

        df["wl"] = pd.to_numeric(df["wl"], errors="coerce")

        df["n"] = pd.to_numeric(df["n"], errors="coerce")

        df["k"] = pd.to_numeric(df["k"], errors="coerce")

        df.dropna(subset=["wl", "n"], inplace=True)

        # A sheet in micrometres (every wavelength under 50) was read as nanometres: np.interp then clamped every query
        # to its last row, a constant index (audit 2026-11-15, L4-m3). Same threshold as _detect_x_unit.
        if len(df) and float(df["wl"].max()) < 50.0:
            self.logger.warning(f"Sheet '{sheet_name}': wavelengths read as micrometres, converted to nm")
            df["wl"] = df["wl"] * 1000.0

        return df[["wl", "n", "k"]]

    def _sellmeier_n(self, wl_um, B1, C1, B2, C2, B3, C3):
        """Calculate n from Sellmeier coefficients. wl in µm."""

        wl2 = wl_um**2

        n_sq = 1 + (B1 * wl2) / (wl2 - C1) + (B2 * wl2) / (wl2 - C2) + (B3 * wl2) / (wl2 - C3)

        return np.sqrt(max(1.0, n_sq))

    def get_refractive_index(self, mat_id, wl, db_instance=None):

        # db_instance arg for compatibility but ignored (self is instance)

        # Check Excel sheets first

        if mat_id in self.materials:
            mat_data = self.materials[mat_id]

            n_val = np.interp(wl, mat_data["wl"], mat_data["n"])

            k_arr = mat_data.get("k", np.zeros_like(mat_data["wl"]))
            k_val = np.interp(wl, mat_data["wl"], k_arr)

            return complex(n_val, -k_val)

        # Fallback: Standard substrates via Sellmeier

        if mat_id in self.SELLMEIER_COEFFS:
            coeffs = self.SELLMEIER_COEFFS[mat_id]

            wl_um = wl / 1000.0  # nm -> µm

            n = self._sellmeier_n(wl_um, *coeffs)

            return complex(n, 0.0)

        # Do not fall back to air: an unfound material returned n = 1.0, which
        # silently short-circuits the layer in all calculations (a layer of
        # index 1 in air is optically absent). KeyError is in
        # NUMERICAL_FAULT_EXCEPTIONS, so _resolve_clues_at_wavelength falls back to its
        # ALREADY logged fallback instead of propagating air.

        raise KeyError(f"Material {mat_id!r} not found in index database")

    def get_refractive_clues_vectorized(self, mat_id, wls, db_instance=None):

        # Check Excel sheets first

        if mat_id in self.materials:
            mat_data = self.materials[mat_id]

            n_vals = np.interp(wls, mat_data["wl"], mat_data["n"])

            k_arr = mat_data.get("k", np.zeros_like(mat_data["wl"]))
            k_vals = np.interp(wls, mat_data["wl"], k_arr)

            return (n_vals - 1j * k_vals).astype(np.complex128)

        # Fallback: Standard substrates via Sellmeier (vectorized)

        if mat_id in self.SELLMEIER_COEFFS:
            B1, C1, B2, C2, B3, C3 = self.SELLMEIER_COEFFS[mat_id]

            wl_um = np.asarray(wls) / 1000.0

            wl2 = wl_um**2

            n_sq = 1 + (B1 * wl2) / (wl2 - C1) + (B2 * wl2) / (wl2 - C2) + (B3 * wl2) / (wl2 - C3)

            n_vals = np.sqrt(np.maximum(1.0, n_sq))

            return n_vals.astype(np.complex128)

        # Same reason as in get_refractive_index: returning air for an unfound
        # material makes the layer optically invisible without a trace.

        raise KeyError(f"Material {mat_id!r} not found in index database")

    def clear_cache(self):

        pass  # No cache logic needed for simple interp
