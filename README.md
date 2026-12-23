<p align="center">
  <img src="certus.svg" alt="CERTUS — Optical Thin-Film Suite (Calculated Error Reduction Through Unbiased Simulation)" width="560">
</p>

# CERTUS

Optical thin-film suite: design, manufacturing strategy, index extraction and field analysis of multilayer
coatings (Python 3.15, PyQt6, NumPy/SciPy/Numba). The transfer-matrix core is checked against an independent
reference (`tests/oracle/`): a silent error here is a wrong filter that someone builds.

| Module | What it does |
|---|---|
| **DESIGN** | synthesis: stochastic global optimization (PGLOBAL), needle insertion, analytic gradients |
| **STRAT** | manufacturing: predictive monitoring strategy, error self-compensation |
| **INDEX**, **INDEX SPLINE** | n, k extraction: Tauc-Lorentz (Kramers-Kronig consistent), or piecewise-linear splines |
| **RE** | reverse engineering of deposition parameters (thicknesses, tooling, calibration) from experimental spectra |
| **FIELD** | electric-field profile and LIDT optimization |
| **METAL SINGLE**, **METAL BILAYER** | optical constant (n, k) and thickness extraction for metallic films on transparent or opaque substrates |
| **SMOOTHER**, **SUBSTRATE INDEX** | smoothing of spectral data; refractive index of a substrate |

## Run

Python 3.15.1 or later in the 3.15 series (`requires-python = ">=3.15.1,<3.16"`): tests, measurements and the frozen build run on it
only. Install the locked dependencies with `pip install --require-hashes -r requirements.lock`. CERTUS runs from source: there is no build system, and
`pip install .` is not supported.

```bash
uv sync --no-install-project    # the dependencies, never the project
python scripts/preflight.py     # must end with PREFLIGHT=GO
python CERTUS_HUB.py            # the launcher; or CERTUS_DESIGN.py, CERTUS_STRAT.py, ...
```

Windows is the development and release platform.

## Test

```bash
python -m pytest tests/oracle/ -q --no-cov    # the independent transfer-matrix reference
python -m pytest tests/unit/ -q --no-cov
```

## More

- Method pages, to open in a browser: [`pages/CERTUS_HUB.html`](pages/CERTUS_HUB.html) (index of all modules), [`pages/CERTUS_DESIGN.html`](pages/CERTUS_DESIGN.html), [`pages/CERTUS_STRAT.html`](pages/CERTUS_STRAT.html).
- Working rules: [`CLAUDE.md`](CLAUDE.md). State of the project (measured figures, decisions, open defects): [`docs/ETAT.md`](docs/ETAT.md).
- Licence: GPL-3.0-only ([`LICENSE`](LICENSE)); third-party notices: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
