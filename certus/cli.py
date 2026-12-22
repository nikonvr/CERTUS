"""Headless command-line interface for CERTUS (``python -m certus.cli``).

Provides scriptable access to provenance info, optical stack simulation,
format conversion, and clean-room XML recipe/report validation without PyQt6.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from certus.api import CoatingStack

# `certus.api` loads numba and scipy (3 s): each command imports it when it runs, so that the help and a mistyped option answer at once.


def _detect_stack_format(path: Path, explicit: str) -> str:
    fmt = explicit.strip().lower()
    if fmt != "auto":
        return fmt
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".dds", ".mdd"):
        return "macleod"
    if suffix == ".ofp":
        return "openfilters"
    if suffix in (".opx", ".dsg"):
        return "optilayer"
    text = path.read_text(encoding="utf-8")
    if text.lstrip().startswith("{"):
        return "json"
    if "Layer:" in text:
        return "openfilters"
    if "Thickness_nm\tMaterial" in text or text.lstrip().startswith("Design:"):
        return "optilayer"
    return "macleod"


def _load_stack(path: Path, fmt: str) -> CoatingStack:
    from certus import api

    resolved = _detect_stack_format(path, fmt)
    try:
        if resolved == "json":
            return api.load_json_stack(path)
        if resolved == "macleod":
            return api.load_macleod_design(path)
        if resolved == "optilayer":
            return api.load_optilayer_design(path)
        if resolved == "openfilters":
            return api.load_openfilters_project(path)
    except KeyError as exc:
        raise ValueError(f"{path}: no entry {exc} in this {resolved} file") from exc
    raise ValueError(f"Unsupported input stack format: {resolved!r}")


def _save_stack(path: Path, stack: CoatingStack, fmt: str) -> Path:
    from certus import api

    resolved = fmt.strip().lower()
    if resolved == "json":
        return api.export_json_stack(path, stack)
    if resolved == "macleod":
        return api.export_macleod_design(path, stack)
    if resolved == "optilayer":
        return api.export_optilayer_design(path, stack)
    if resolved == "openfilters":
        return api.export_openfilters_project(path, stack)
    if resolved == "zemax":
        return api.export_zemax_coating(path, stack)
    raise ValueError(f"Unsupported output stack format: {resolved!r}")


def _cmd_info(args: argparse.Namespace) -> int:
    from certus.core.certus_metrology import provenance

    data: dict[str, Any] = provenance()
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(f"CERTUS {data['certus_version']} (Python {data['python']}, commit {data.get('git_commit') or 'unknown'})")
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    if not args.wl_step > 0:
        raise ValueError(f"--wl-step must be above 0, not {args.wl_step:g}")
    if not args.wl_max >= args.wl_min:
        raise ValueError(f"--wl-max ({args.wl_max:g} nm) is below --wl-min ({args.wl_min:g} nm)")
    import numpy as np

    from certus.api import simulate
    from certus.utils.certus_atomic_io import atomic_open

    stack = _load_stack(Path(args.stack_file), args.format)
    # Never past the bound: `round` gave 411 nm for 410.7. The 1e-9 keeps the bound itself when the division falls just short of it.
    n_steps = int((args.wl_max - args.wl_min) / args.wl_step + 1e-9)
    wls = args.wl_min + np.arange(n_steps + 1, dtype=np.float64) * args.wl_step
    res = simulate(
        stack,
        wls,
        angle_deg=args.angle,
        polarization=args.pol,
        backside=args.backside,
        method=args.method,
    )
    if args.out:
        out_path = Path(args.out)
        if out_path.suffix.lower() == ".json":
            payload = {
                "name": stack.name,
                "angle_deg": res.angle_deg,
                "polarization": res.polarization,
                "backside": res.backside,
                "wavelengths_nm": res.wavelengths_nm.tolist(),
                "R": res.R.tolist(),
                "T": res.T.tolist(),
                "A": res.A.tolist(),
            }
            with atomic_open(out_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, indent=2)
                fh.write("\n")
        else:
            with atomic_open(out_path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["wavelength_nm", "R", "T", "A"])
                for wl_val, r_val, t_val, a_val in zip(res.wavelengths_nm, res.R, res.T, res.A, strict=True):
                    writer.writerow([f"{wl_val:.6f}", f"{r_val:.8f}", f"{t_val:.8f}", f"{a_val:.8f}"])
    else:
        print(
            f"Simulated {stack.name!r} ({len(res.wavelengths_nm)} pts, pol={res.polarization}, "
            f"angle={res.angle_deg:g} deg, backside={res.backside}): "
            f"mean R={res.R.mean():.6f}, mean T={res.T.mean():.6f}, mean A={res.A.mean():.6f}"
        )
    return 0


def _cmd_convert(args: argparse.Namespace) -> int:
    stack = _load_stack(Path(args.input), args.src_format)
    _save_stack(Path(args.output), stack, args.dst_format)
    print(f"Converted {args.input} -> {args.output} ({args.dst_format})")
    return 0


def _cmd_validate_xml(args: argparse.Namespace) -> int:
    from certus.api import validate_lmr_structure, validate_lpr_structure, validate_tpr_structure

    path = Path(args.file)
    raw = path.read_bytes()
    kind = args.kind.strip().lower()
    if kind == "auto":
        suffix = path.suffix.lower()
        if suffix == ".lpr":
            kind = "lpr"
        elif suffix == ".tpr":
            kind = "tpr"
        elif suffix == ".lmr":
            kind = "lmr"
        else:
            print(f"ERROR: cannot infer XML kind from extension {suffix!r}; pass --kind", file=sys.stderr)
            return 2

    try:
        if kind == "lpr":
            validate_lpr_structure(raw)
        elif kind == "tpr":
            validate_tpr_structure(raw)
        elif kind == "lmr":
            validate_lmr_structure(raw)
        else:
            print(f"ERROR: unsupported XML kind {kind!r}", file=sys.stderr)
            return 2
    except ValueError as exc:
        print(f"INVALID ({kind.upper()}): {exc}", file=sys.stderr)
        return 2

    print(f"VALID ({kind.upper()}): {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(prog="certus", description="CERTUS headless optical thin-film CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_info = sub.add_parser("info", help="Print CERTUS version and runtime provenance.")
    p_info.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_info.set_defaults(func=_cmd_info)

    p_sim = sub.add_parser("simulate", help="Simulate R, T, and A for a multilayer stack file.")
    p_sim.add_argument("stack_file", help="Path to stack file.")
    p_sim.add_argument("--wl-min", type=float, required=True, help="Start wavelength (nm).")
    p_sim.add_argument("--wl-max", type=float, required=True, help="End wavelength (nm).")
    p_sim.add_argument("--wl-step", type=float, required=True, help="Wavelength step (nm).")
    p_sim.add_argument("--angle", type=float, default=0.0, help="Incidence angle (deg).")
    p_sim.add_argument("--pol", choices=("s", "p", "avg"), default="s", help="Polarization.")
    p_sim.add_argument("--backside", action="store_true", help="Include incoherent bare backside.")
    p_sim.add_argument(
        "--method",
        choices=("abeles", "smatrix"),
        default="abeles",
        help="Optical simulation engine.",
    )
    p_sim.add_argument(
        "--format",
        choices=("auto", "json", "macleod", "optilayer", "openfilters"),
        default="auto",
        help="Input stack format.",
    )
    p_sim.add_argument("--out", help="Output CSV or JSON path.")
    p_sim.set_defaults(func=_cmd_simulate)

    p_conv = sub.add_parser("convert", help="Convert a stack between supported interchange formats.")
    p_conv.add_argument("input", help="Input stack file.")
    p_conv.add_argument("output", help="Output stack file.")
    p_conv.add_argument(
        "--from",
        dest="src_format",
        choices=("auto", "json", "macleod", "optilayer", "openfilters"),
        default="auto",
        help="Input format.",
    )
    p_conv.add_argument(
        "--to",
        dest="dst_format",
        choices=("json", "macleod", "optilayer", "openfilters", "zemax"),
        required=True,
        help="Output format.",
    )
    p_conv.set_defaults(func=_cmd_convert)

    p_val = sub.add_parser("validate-xml", help="Validate .LPR, .TPR, or .LMR structure (clean-room).")
    p_val.add_argument("file", help="Path to XML file.")
    p_val.add_argument("--kind", choices=("auto", "lpr", "tpr", "lmr"), default="auto", help="XML format kind.")
    p_val.set_defaults(func=_cmd_validate_xml)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning a POSIX exit code: 0, or 2 and one line on stderr for an entry that cannot be used."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
