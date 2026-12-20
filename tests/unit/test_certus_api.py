"""Unit tests for the public headless SDK (certus.api), cross-checked against the TMM oracle."""

from __future__ import annotations

import sys

import numpy as np
import pytest

import certus.api as api
from tests.oracle import tmm_reference as ref


def _test_stack() -> api.CoatingStack:
    h_disp = api.MaterialDispersion.constant("H", 2.35, 0.01)
    l_disp = api.MaterialDispersion.constant("L", 1.46, 0.0)
    sub_disp = api.MaterialDispersion.constant("Sub", 1.52, 0.0)
    return api.CoatingStack(
        name="OracleCheck",
        layers=(
            api.LayerSpec("H", 60.0),
            api.LayerSpec("L", 95.0),
            api.LayerSpec("H", 45.0),
        ),
        substrate="Sub",
        dispersions={"H": h_disp, "L": l_disp, "Sub": sub_disp},
    )


def test_simulate_normal_matches_independent_oracle() -> None:
    stack = _test_stack()
    wls = np.array([450.0, 550.0, 650.0], dtype=np.float64)
    res = api.simulate(stack, wls)
    n_layers = [2.35 - 0.01j, 1.46 + 0j, 2.35 - 0.01j]
    d_layers = [60.0, 95.0, 45.0]
    for i, wl in enumerate(wls):
        r_ref, t_ref = ref.rt_stack(float(wl), n_layers, d_layers, n_inc=1.0, n_sub=1.52)
        assert res.R[i] == pytest.approx(r_ref, abs=1e-12)
        assert res.T[i] == pytest.approx(t_ref, abs=1e-12)
        assert res.A[i] == pytest.approx(max(0.0, 1.0 - r_ref - t_ref), abs=1e-12)


@pytest.mark.parametrize("pol", ["s", "p", "avg"])
def test_simulate_oblique_and_backside_match_oracle(pol: str) -> None:
    stack = _test_stack()
    wls = np.array([500.0, 633.0], dtype=np.float64)
    angle = 35.0
    n_layers = [2.35 - 0.01j, 1.46 + 0j, 2.35 - 0.01j]
    d_layers = [60.0, 95.0, 45.0]

    res_front = api.simulate(stack, wls, angle_deg=angle, polarization=pol, backside=False)
    res_back = api.simulate(stack, wls, angle_deg=angle, polarization=pol, backside=True)

    for i, wl in enumerate(wls):
        if pol == "avg":
            rs, ts = ref.rt_stack_oblique(float(wl), n_layers, d_layers, angle, True, n_sub=1.52)
            rp, tp = ref.rt_stack_oblique(float(wl), n_layers, d_layers, angle, False, n_sub=1.52)
            r_exp, t_exp = 0.5 * (rs + rp), 0.5 * (ts + tp)

            rsb, tsb = ref.rt_plate_incoherent(float(wl), n_layers, d_layers, [], [], 1.52, angle, True, 1e6)
            rpb, tpb = ref.rt_plate_incoherent(float(wl), n_layers, d_layers, [], [], 1.52, angle, False, 1e6)
            rb_exp, tb_exp = 0.5 * (rsb + rpb), 0.5 * (tsb + tpb)
        else:
            is_s = pol == "s"
            r_exp, t_exp = ref.rt_stack_oblique(float(wl), n_layers, d_layers, angle, is_s, n_sub=1.52)
            rb_exp, tb_exp = ref.rt_plate_incoherent(float(wl), n_layers, d_layers, [], [], 1.52, angle, is_s, 1e6)

        assert res_front.R[i] == pytest.approx(r_exp, abs=1e-11)
        assert res_front.T[i] == pytest.approx(t_exp, abs=1e-11)
        assert res_back.R[i] == pytest.approx(rb_exp, abs=1e-11)
        assert res_back.T[i] == pytest.approx(tb_exp, abs=1e-11)


def test_substrate_dispersion_color_and_no_pyqt_import() -> None:
    wls = np.arange(380.0, 781.0, 5.0, dtype=np.float64)
    sio2 = api.substrate_dispersion("SiO2", wls)
    assert sio2.nk_at(np.array([587.6]))[0].real == pytest.approx(1.45846, abs=1e-4)

    air = api.substrate_dispersion("Air", np.array([500.0]))
    assert air.nk_at(np.array([500.0]))[0] == pytest.approx(1.0 + 0j)

    color = api.color_from_spectrum(wls, np.ones_like(wls))
    assert color["L"] == pytest.approx(100.0, abs=0.5)
    assert color["r"] == pytest.approx(255.0, abs=2.0)

    # Confirm the headless SDK never pulls in PyQt6 itself.
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[2] / "certus" / "api.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("PyQt6")
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("PyQt6")
    assert "certus.api" in sys.modules
