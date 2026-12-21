"""Physical properties of the Abeles engine on stacks drawn by Hypothesis, not on a few hand-picked cases.

The engine that produces CERTUS's results (`calculate_RT_no_backside`, `calc_spectrum_oblique_vectorized`, both built on
`compute_RT_from_matrix`) must, for ANY stack:

- conserve energy without loss (R + T = 1) and never create light with loss (k >= 0: R, T >= 0, R + T <= 1);
- agree with the independent oracle `tests/oracle/tmm_reference.py`;
- give the same R and T when a layer is cut in two, or when a layer of zero thickness is inserted;
- transmit the same fraction in both directions (reciprocity, air on both sides);
- agree with the opt-in S-matrix engine (exception to prohibition 7 granted on 2026-12-20, docs/ETAT.md section 3).

`derandomize=True`: the drawn stacks are the same at every run, so a failure is always reproducible.
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from certus.physics.certus_tmm_matrix import calculate_RT_no_backside
from certus.physics.certus_tmm_oblique import calc_spectrum_oblique_vectorized
from certus.physics.certus_tmm_smatrix import calculate_RT_smatrix, calculate_RT_smatrix_oblique
from tests.oracle import tmm_reference as ref

SETTINGS = settings(max_examples=60, deadline=None, derandomize=True)
TOL = 1e-11

n_real = st.floats(min_value=1.3, max_value=2.6, allow_nan=False, allow_infinity=False)
k_loss = st.floats(min_value=0.0, max_value=0.3, allow_nan=False, allow_infinity=False)
thickness = st.floats(min_value=0.0, max_value=400.0, allow_nan=False, allow_infinity=False)
wavelength = st.floats(min_value=350.0, max_value=1500.0, allow_nan=False, allow_infinity=False)
angle = st.floats(min_value=0.0, max_value=80.0, allow_nan=False, allow_infinity=False)
polarisation = st.sampled_from(["s", "p"])
substrate = st.floats(min_value=1.0, max_value=2.0, allow_nan=False, allow_infinity=False)


@st.composite
def stacks(draw, absorbing: bool = False, n_sub=substrate):
    """(wls, d, n_layers, n_sub): 1 to 12 layers, 1 to 6 wavelengths, non-dispersive indices n - ik."""
    count = draw(st.integers(min_value=1, max_value=12))
    wls = np.array(sorted(draw(st.lists(wavelength, min_size=1, max_size=6, unique=True))))
    d = np.array(draw(st.lists(thickness, min_size=count, max_size=count)))
    reals = draw(st.lists(n_real, min_size=count, max_size=count))
    ks = draw(st.lists(k_loss, min_size=count, max_size=count)) if absorbing else [0.0] * count
    row = np.array([complex(n, -k) for n, k in zip(reals, ks, strict=True)])
    n_layers = np.ascontiguousarray(np.tile(row, (wls.size, 1)), dtype=np.complex128)
    sub = np.full(wls.size, complex(draw(n_sub), 0.0), dtype=np.complex128)
    return wls, d, n_layers, sub


def _normal(wls, d, n_layers, n_sub):
    r, t = calculate_RT_no_backside(d, n_layers, n_sub, wls)
    return np.asarray(r), np.asarray(t)


def _oblique(wls, d, n_layers, n_sub, theta, pol):
    r, t = calc_spectrum_oblique_vectorized(wls, n_layers, d, n_sub, theta, pol)
    return np.asarray(r), np.asarray(t)


# =============================================================================
# Energy
# =============================================================================


@SETTINGS
@given(stack=stacks())
def test_a_lossless_stack_conserves_energy_at_normal_incidence(stack) -> None:
    r, t = _normal(*stack)
    np.testing.assert_allclose(r + t, 1.0, atol=TOL, rtol=0.0)


@SETTINGS
@given(stack=stacks(), theta=angle, pol=polarisation)
def test_a_lossless_stack_conserves_energy_at_oblique_incidence(stack, theta, pol) -> None:
    r, t = _oblique(*stack, theta, pol)
    np.testing.assert_allclose(r + t, 1.0, atol=TOL, rtol=0.0)


@SETTINGS
@given(stack=stacks(absorbing=True), theta=angle, pol=polarisation)
def test_an_absorbing_stack_never_creates_light(stack, theta, pol) -> None:
    """k >= 0 under n - ik (prohibition 6): absorption A = 1 - R - T is never negative."""
    for r, t in (_normal(*stack), _oblique(*stack, theta, pol)):
        assert np.all(r >= -1e-15)
        assert np.all(t >= -1e-15)
        assert np.all(r + t <= 1.0 + 1e-12)


# =============================================================================
# Independent oracle
# =============================================================================


@SETTINGS
@given(stack=stacks(absorbing=True))
def test_normal_incidence_matches_the_independent_oracle(stack) -> None:
    wls, d, n_layers, n_sub = stack
    r, t = _normal(*stack)
    for i, wl in enumerate(wls):
        r_ref, t_ref = ref.rt_stack(wl, n_layers[i], d, n_sub=n_sub[i])
        assert r[i] == pytest.approx(r_ref, abs=TOL)
        assert t[i] == pytest.approx(t_ref, abs=TOL)


@SETTINGS
@given(stack=stacks(absorbing=True), theta=angle, pol=polarisation)
def test_oblique_incidence_matches_the_independent_oracle(stack, theta, pol) -> None:
    wls, d, n_layers, n_sub = stack
    r, t = _oblique(*stack, theta, pol)
    for i, wl in enumerate(wls):
        r_ref, t_ref = ref.rt_stack_oblique(wl, n_layers[i], d, theta, pol == "s", n_sub=n_sub[i])
        assert r[i] == pytest.approx(r_ref, abs=TOL)
        assert t[i] == pytest.approx(t_ref, abs=TOL)


# =============================================================================
# Invariances
# =============================================================================


@SETTINGS
@given(stack=stacks(absorbing=True), data=st.data())
def test_cutting_a_layer_in_two_changes_nothing(stack, data) -> None:
    wls, d, n_layers, n_sub = stack
    j = data.draw(st.integers(min_value=0, max_value=d.size - 1))
    f = data.draw(st.floats(min_value=0.0, max_value=1.0))
    d_cut = np.concatenate([d[:j], [f * d[j], (1.0 - f) * d[j]], d[j + 1:]])
    n_cut = np.ascontiguousarray(np.concatenate([n_layers[:, : j + 1], n_layers[:, j:]], axis=1))
    r, t = _normal(*stack)
    r_cut, t_cut = _normal(wls, d_cut, n_cut, n_sub)
    np.testing.assert_allclose(r_cut, r, atol=TOL, rtol=0.0)
    np.testing.assert_allclose(t_cut, t, atol=TOL, rtol=0.0)


@SETTINGS
@given(stack=stacks(absorbing=True), data=st.data(), theta=angle, pol=polarisation)
def test_a_layer_of_zero_thickness_is_absent(stack, data, theta, pol) -> None:
    wls, d, n_layers, n_sub = stack
    j = data.draw(st.integers(min_value=0, max_value=d.size))
    inserted = complex(data.draw(n_real), -data.draw(k_loss))
    d_more = np.insert(d, j, 0.0)
    n_more = np.ascontiguousarray(np.insert(n_layers, j, inserted, axis=1))
    for compute in (_normal, lambda *s: _oblique(*s, theta, pol)):
        r, t = compute(*stack)
        r_more, t_more = compute(wls, d_more, n_more, n_sub)
        np.testing.assert_allclose(r_more, r, atol=TOL, rtol=0.0)
        np.testing.assert_allclose(t_more, t, atol=TOL, rtol=0.0)


@SETTINGS
@given(stack=stacks(absorbing=True, n_sub=st.just(1.0)), theta=angle, pol=polarisation)
def test_transmission_is_the_same_in_both_directions(stack, theta, pol) -> None:
    """Air on both sides: reversing the stack leaves T unchanged (R may differ when the stack absorbs)."""
    wls, d, n_layers, n_sub = stack
    d_rev = np.ascontiguousarray(d[::-1])
    n_rev = np.ascontiguousarray(n_layers[:, ::-1])
    _, t = _normal(*stack)
    _, t_rev = _normal(wls, d_rev, n_rev, n_sub)
    np.testing.assert_allclose(t_rev, t, atol=TOL, rtol=0.0)
    _, t = _oblique(*stack, theta, pol)
    _, t_rev = _oblique(wls, d_rev, n_rev, n_sub, theta, pol)
    np.testing.assert_allclose(t_rev, t, atol=TOL, rtol=0.0)


# =============================================================================
# The opt-in S-matrix engine agrees with Abeles
# =============================================================================


@SETTINGS
@given(stack=stacks(absorbing=True), theta=angle, pol=polarisation)
def test_the_smatrix_engine_agrees_with_abeles(stack, theta, pol) -> None:
    wls, d, n_layers, n_sub = stack
    r, t = _normal(*stack)
    r_sm, t_sm = calculate_RT_smatrix(d, n_layers, n_sub, wls, with_backside=False)
    np.testing.assert_allclose(r_sm, r, atol=TOL, rtol=0.0)
    np.testing.assert_allclose(t_sm, t, atol=TOL, rtol=0.0)
    r, t = _oblique(*stack, theta, pol)
    r_sm, t_sm = calculate_RT_smatrix_oblique(d, n_layers, n_sub, wls, theta, polarization=pol, with_backside=False)
    np.testing.assert_allclose(r_sm, r, atol=TOL, rtol=0.0)
    np.testing.assert_allclose(t_sm, t, atol=TOL, rtol=0.0)
