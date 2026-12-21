from __future__ import annotations

import time
from typing import Any

from certus.utils.certus_re_helpers import (
    _RE_CANONICAL_SHEETS,
    _re_resolve_re_workbook_sheets,
)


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
