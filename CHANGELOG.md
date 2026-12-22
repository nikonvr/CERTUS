# Changelog

All notable changes to CERTUS are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- DESIGN: the Synthesis tab says whether the design shown is a certified local
  minimum of its merit, from exact second derivatives (normal or oblique
  incidence, layers without absorption).
- DESIGN: the local descent of the global search chooses its own step,
  Levenberg-Marquardt or Newton's method with exact second derivatives. The
  option `memetic_polisher` is removed. The same seed gives other designs than
  before.
- DESIGN: oblique runs use the memetic global search and the exact descent, as
  normal incidence does, instead of PGLOBAL. On four oblique problems, with the
  window's settings, it ends on a better merit for 2 to 4 times less computing
  time.
- Headless public Python SDK (`certus/api.py`): `simulate`,
  `substrate_dispersion`, `color_from_spectrum`, and interchange re-exports
  supporting `s`, `p`, and `avg` (unpolarized) modes with zero PyQt6 dependency.
- Headless CLI (`certus/cli.py`, `python -m certus.cli`) with `info`,
  `simulate`, `convert`, and `validate-xml` subcommands.
- Interoperability V1 (`certus/utils/certus_interop.py`): clean-room support
  for RefractiveIndex.INFO YAML, Essential Macleod, OptiLayer, OpenFilters,
  Zemax `COATING.DAT` export, and CERTUS JSON stacks.
- Safe XML parsing and clean-room structural validators
  (`certus/utils/certus_xml_safe.py`) for `.LPR`, `.TPR`, and `.LMR` files.
- Open-source governance files: `CITATION.cff`, `SECURITY.md`,
  `CONTRIBUTING.md`, `CHANGELOG.md`, `CODE_OF_CONDUCT.md`, and GitHub
  PR/issue templates.
- `.gitleaks.toml` allowlisting verified non-secret report metadata under
  `reports/`.

### Fixed
- Eliminated the last runtime import cycle (10 modules across `certus_strat_*`
  and `certus_strat_service.py`): `cycles` in `tests/architecture_debt.json`
  is now empty.
- Fixed total internal reflection (TIR) evanescent branch-cut sign in
  `certus/core/certus_field_core.py` (`Im(n * cos_theta) <= 0`).
- Fixed `failure_hist` reset bug in `certus/metal/pglobal_adapter.py` that
  discarded `x0_probe_failed` counts.
- Fixed return type annotations and optional guards in
  `certus/spline/certus_spline_report.py`, `certus/core/certus_field_gradient.py`,
  `certus/utils/certus_lpr_import.py`, and `certus/utils/certus_toms_tpr_lmr.py`.
- Expanded CI-blocking `mypy` configuration to cover `certus/metal`,
  `certus/spline/certus_spline_report.py`, `certus/api.py`, `certus/cli.py`,
  and the interchange/XML modules.

## [26.05.0] - 2026-05-01

### Added
- Initial public GPL-3.0-only release of the CERTUS optical thin-film suite
  (DESIGN, STRAT, INDEX, INDEX SPLINE, RE, FIELD, METAL SINGLE, METAL BILAYER,
  SMOOTHER, SUBSTRATE INDEX) with independent TMM oracle verification.
