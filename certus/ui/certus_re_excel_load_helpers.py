from __future__ import annotations

import functools
import logging
import os
import time
from typing import Any, cast

import numpy as np

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS
from certus.ui.certus_qt_widgets import QCheckBox
from certus.utils.certus_re_helpers import (
    _RE_CANONICAL_SHEETS,
    _re_resolve_re_workbook_sheets,
)
from certus.utils.certus_re_target_windows import re_target_windows
from certus_physics import ObliqueTarget


def read_re_workbook_sheets(
    host: Any,
    wb: Any,
) -> tuple[dict[str, str], Any, Any, Any, Any, Any, Any, Any, Any, Any, Any, Any] | None:
    sheet_map = _re_resolve_re_workbook_sheets(list(wb.sheetnames))

    not_found = [s for s in _RE_CANONICAL_SHEETS if s not in sheet_map]

    duplicated = len(sheet_map) == 3 and len(set(sheet_map.values())) < 3

    if (not_found or duplicated) and len(wb.sheetnames) == 3:
        host.log(
            "RE: sheet titles do not map cleanly to measurement/design/index; "
            "trying content-based assignment (3 sheets).",
            "WARNING",
        )

        auto_map = host._re_automap_three_sheet_workbook(wb)

        if len(auto_map) == 3:
            sheet_map = auto_map

            not_found = []

    if not_found:
        avail = ", ".join(repr(s) for s in wb.sheetnames)

        host.log(
            f"RE file missing sheet(s): {', '.join(not_found)}  sheets present: {avail}",
            "ERROR",
        )

        return None

    lambda_ref = substrate_name = qwot_list = None

    wls_idx = n1_arr = _k1 = n2_arr = _k2 = None

    wls_meas = spectra_columns = re_header_warnings = None

    parse_err: ValueError | None = None

    for _attempt in range(2):
        ws_meas = wb[sheet_map["measurement"]]

        ws_des = wb[sheet_map["design"]]

        ws_idx = wb[sheet_map["index"]]

        try:
            _t = time.perf_counter()

            lambda_ref, substrate_name, qwot_list = host._parse_re_design(ws_des)

            host.log(
                f"RE: design sheet read ({len(qwot_list)} QWOT) in {time.perf_counter() - _t:.2f}s",
                "INFO",
            )

            _t = time.perf_counter()

            wls_idx, n1_arr, _k1, n2_arr, _k2 = host._parse_re_index(ws_idx)

            host.log(
                f"RE: index sheet read ({len(wls_idx)} points) in {time.perf_counter() - _t:.2f}s",
                "INFO",
            )

            _t = time.perf_counter()

            wls_meas, spectra_columns, re_header_warnings = host._parse_re_measurement(ws_meas)

            host.log(
                f"RE: measurement sheet read ({len(wls_meas)} lambda, "
                f"{len(spectra_columns)} channels) in "
                f"{time.perf_counter() - _t:.2f}s",
                "INFO",
            )

            parse_err = None

            break

        except ValueError as e:
            parse_err = e

            if _attempt == 0 and len(wb.sheetnames) == 3:
                auto_map = host._re_automap_three_sheet_workbook(wb)

                if auto_map and auto_map != sheet_map:
                    host.log(
                        f"RE: parse error ({e}); retrying with content-based sheet assignment.",
                        "WARNING",
                    )

                    sheet_map = auto_map

                    continue

            raise

    if parse_err is not None:
        raise parse_err

    return (
        sheet_map,
        lambda_ref,
        substrate_name,
        qwot_list,
        wls_idx,
        n1_arr,
        _k1,
        n2_arr,
        _k2,
        wls_meas,
        spectra_columns,
        re_header_warnings,
    )


def populate_re_targets_and_table(host: Any, wls_meas: Any, spectra_columns: Any) -> None:
    #  Build ObliqueTarget list (stored internally, not in widget)

    windows = re_target_windows(wls_meas)  # local, sorted half-widths (L6-m5)

    host._re_targets = []

    host._re_target_col_groups = []

    for spec, vals in spectra_columns:
        group = []

        for (lo, hi), val in zip(windows, vals, strict=False):
            if np.isnan(val):
                continue

            t = ObliqueTarget(
                angle=float(spec.angle_deg),
                pol=spec.pol,
                target_type=spec.target_type,
                lmin=max(1.0, lo),
                lmax=hi,
                tmin=float(val),
                tmax=float(val),
                w=1.0,
                on=True,
                include_backside=spec.include_backside,
            )

            host._re_targets.append(t)

            group.append(t)

        host._re_target_col_groups.append(group)

    #  Populate target table: ONE display row per spectral column

    host.target_table.blockSignals(True)

    host.target_table.setRowCount(0)

    host.target_table.blockSignals(False)

    for i_col, (spec, _) in enumerate(spectra_columns):
        host.add_target()

        r = host.target_table.rowCount() - 1

        for col, value in [
            (1, float(spec.angle_deg)),
        ]:
            w = host.target_table.cellWidget(r, col)

            if w:
                w.setValue(value)

        for col, text in [
            (2, spec.pol),
            (3, spec.target_type),
        ]:
            w = host.target_table.cellWidget(r, col)

            if w:
                w.setCurrentText(text)

        for col, value in [
            (4, float(wls_meas[0])),
            (5, float(wls_meas[-1])),
            (6, 1.0),
        ]:
            w = host.target_table.cellWidget(r, col)

            if w:
                w.setValue(value)

        cw = host.target_table.cellWidget(r, 0)

        if cw:
            chk = cw.findChild(QCheckBox)

            if chk:
                chk.setChecked(True)

                # Disconnect existing slot to prevent duplicate signals/default UI behavior breaking our override

                try:
                    chk.stateChanged.disconnect()

                except (TypeError, RuntimeError):
                    pass

                chk.stateChanged.connect(functools.partial(host._on_target_group_toggled, host._re_target_col_groups[i_col], chk))

        tip = f"{spec.raw_header}\nBackside (inconsistent plate): {'yes' if spec.include_backside else 'no'}"

        for c in range(1, 7):
            w = host.target_table.cellWidget(r, c)

            if w:
                w.setToolTip(tip)

    n_pts = sum(int(np.sum(~np.isnan(v))) for _, v in spectra_columns)

    ch_summ = ", ".join(f"{int(np.sum(~np.isnan(v)))} pts ({s.raw_header})" for s, v in spectra_columns)

    host.log(
        f"RE: {n_pts} measurement points stored ({ch_summ}). 1 display row per channel.",
        "INFO",
    )


def handle_re_header_warnings(host: Any, re_header_warnings: Any) -> None:
    if re_header_warnings:
        try:
            host.set_validation_status("OK")
            for _w in re_header_warnings:
                host.add_validation_warning(f"RE header inference: {_w}")
        except NUMERICAL_FAULT_EXCEPTIONS as exc:
            host.logger.warning("RE validation status/warnings update skipped: %s", exc)

        if os.environ.get("CERTUS_RE_HEADLESS") == "1":
            logging.warning(
                "RE header warnings (headless): %s",
                " | ".join(re_header_warnings),
            )

        else:
            from PyQt6.QtWidgets import QMessageBox

            QMessageBox.warning(
                cast("Any", host),
                "RE  column header interpretation",
                "The file was loaded, but some settings were **inferred automatically**. "
                "Please verify they match your intent:\n\n " + "\n\n ".join(re_header_warnings),
            )
    else:
        try:
            host.set_validation_status("OK")
        except NUMERICAL_FAULT_EXCEPTIONS as exc:
            host.logger.warning("RE validation status update skipped: %s", exc)


def init_re_fit_window(host: Any) -> None:
    if (
        host._re_meas_lambda_min_nm is not None
        and host._re_meas_lambda_max_nm is not None
        and hasattr(host, "re_fit_lambda_min_spin")
        and hasattr(host, "re_fit_lambda_max_spin")
    ):
        host.re_fit_lambda_min_spin.blockSignals(True)

        host.re_fit_lambda_max_spin.blockSignals(True)

        try:
            host.re_fit_lambda_min_spin.setValue(float(host._re_meas_lambda_min_nm))

            host.re_fit_lambda_max_spin.setValue(float(host._re_meas_lambda_max_nm))

        finally:
            host.re_fit_lambda_min_spin.blockSignals(False)

            host.re_fit_lambda_max_spin.blockSignals(False)

        host.log(
            "RE: fit lambda window initialized from workbook measurement range "
            f"[{float(host._re_meas_lambda_min_nm):.1f}, {float(host._re_meas_lambda_max_nm):.1f}] nm.",
            "INFO",
        )
