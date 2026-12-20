"""Optional TOMS trigger-mode and rate-control helpers for the STRAT growth kernel.

All helpers are compiled with ``inline="always"`` so inactive defaults keep the
same generated machine-code path inside ``simulate_growth_kernel``.
"""

from __future__ import annotations

import numpy as np
from numba import njit

#: TOMS TriggerPointFkt numeric codes for the @njit kernel (`toms_params[2]`).
TPFKT_BACKWARD_2: int = 0
TPFKT_FORWARD_2: int = 1
TPFKT_OFFSET: int = 2
TPFKT_ABSOLUTE: int = 3


# ---- RATE MODE (14, A24) -------------------------------------------------
#
# The machine stops watching and counts turntable revolutions instead. It needs a
# deposition rate to convert a thickness into a number of turns, and the owner settled
# how it gets one (2026-08-11):
#   Q2  Rate is FORBIDDEN until a layer of this material has been deposited under
#       photometric control -- without one there is no measured rate at all.
#   Q4  The estimate AVERAGES over every previous OPTICALLY DEPOSITED layer of the
#       material (only optical layers carry a measurement; Rate layers are blind).
#   The loop is NOT cut at a testglass swap: rate calibration is a machine property.
#   C2 is safe by construction because `_seeded_noise_sample` is hash-keyed.
@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _rate_layer_thickness(
    i_layer: int,
    prev_thicknesses_sim: np.ndarray,
    p_thick_nominal: np.ndarray,
    prev_rate_flags: np.ndarray | None,
    rate_turn_nm: float = 0.5 / 3.0,
    rate_control_window: int = 0,
) -> tuple[bool, float]:
    """Thickness of a layer deposited by RATE: ``(True, thickness)``, else ``(False, 0.0)``.

    Averages ``d_nominal / d_real`` over prior optical layers of the same parity
    (material); when ``rate_control_window > 0``, only the most recent
    ``rate_control_window`` optical layers are averaged.
    """
    turn_nm = rate_turn_nm if rate_turn_nm > 0.0 else (0.5 / 3.0)
    n_ref = 0
    acc = 0.0
    for j in range(i_layer - 2, -1, -2):
        if prev_rate_flags is not None and j < prev_rate_flags.shape[0] and prev_rate_flags[j]:
            continue
        d_real_j = prev_thicknesses_sim[j]
        d_nom_j = p_thick_nominal[j]
        if d_real_j > 1e-9 and d_nom_j > 1e-9:
            acc += d_nom_j / d_real_j
            n_ref += 1
            if rate_control_window > 0 and n_ref >= rate_control_window:
                break
    if n_ref > 0:
        a_est = acc / n_ref
        d_nom_i = p_thick_nominal[i_layer]
        if a_est > 1e-9 and d_nom_i > 0.0:
            turns = np.round(d_nom_i / (a_est * turn_nm))
            if turns < 1.0:
                turns = 1.0
            return True, float(turns * turn_nm)
    return False, 0.0


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _unpack_toms_params(
    toms_params: np.ndarray | None,
    default_turn_nm: float,
) -> tuple[float, int, int, float, float]:
    """Unpack ``toms_params`` into ``(rate_turn_nm, rate_win, fkt_mode, tp_det_rel_pct, trig_tp_rel_pct)``."""
    rate_turn_nm = default_turn_nm
    rate_win = 0
    fkt_mode = TPFKT_BACKWARD_2
    tp_det_rel_pct = 0.0
    trig_tp_rel_pct = 0.0
    if toms_params is not None:
        if toms_params.shape[0] > 0 and toms_params[0] > 0.0:
            rate_turn_nm = float(toms_params[0])
        if toms_params.shape[0] > 1 and toms_params[1] > 0.0:
            rate_win = int(toms_params[1])
        if toms_params.shape[0] > 2:
            fkt_mode = int(toms_params[2])
        if toms_params.shape[0] > 3 and toms_params[3] > 0.0:
            tp_det_rel_pct = float(toms_params[3])
        if toms_params.shape[0] > 4 and toms_params[4] > 0.0:
            trig_tp_rel_pct = float(toms_params[4])
    return rate_turn_nm, rate_win, fkt_mode, tp_det_rel_pct, trig_tp_rel_pct


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _toms_detection_hysteresis(
    tp_hysteresis: float,
    tp_det_rel_pct: float,
    Ts_n: np.ndarray,
    n_tot: int,
) -> float:
    """Apply optional TOMS TP detection release hysteresis as a percent of nominal span."""
    if tp_det_rel_pct <= 0.0:
        return tp_hysteresis
    span_nom = float(np.max(Ts_n[:n_tot]) - np.min(Ts_n[:n_tot]))
    h_toms_det = (tp_det_rel_pct / 100.0) * span_nom
    return h_toms_det if h_toms_det > tp_hysteresis else tp_hysteresis


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _toms_arming_hysteresis(
    tp_hysteresis: float,
    trig_tp_rel_pct: float,
    T_prev_real: float,
    T_last_real: float,
) -> float:
    """Apply optional TOMS trigger-at-TP release hysteresis as a percent of real swing."""
    if 0.0 < trig_tp_rel_pct < 100.0:
        h_toms_arm = ((100.0 - trig_tp_rel_pct) / 100.0) * abs(T_last_real - T_prev_real)
        if h_toms_arm > tp_hysteresis:
            return h_toms_arm
    return tp_hysteresis


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _toms_anchors_from_tp_counts(
    fkt_mode: int,
    n_hist: int,
    Ts_r: np.ndarray,
    Ts_n: np.ndarray,
    n_tp_r: int,
    n_tp_n: int,
    tp_b: int,
    tp_b_n: int,
    poem_enabled: bool,
) -> tuple[bool, float, float, float, float]:
    """Resolve ``(ok, T_prev_nom, T_last_nom, T_prev_real, T_last_real)`` for FORWARD_2 or OFFSET."""
    SWING_MIN = 0.04
    if not poem_enabled or n_tp_r < 1 or n_tp_n < 1 or tp_b < 0 or tp_b_n < 0:
        return False, 0.0, 0.0, 0.0, 0.0
    T_last_r = Ts_r[tp_b]
    T_last_n = Ts_n[tp_b_n]
    if fkt_mode == TPFKT_OFFSET:
        return True, 0.0, T_last_n, 0.0, T_last_r
    if tp_b <= n_hist or tp_b_n <= n_hist:
        return False, 0.0, 0.0, 0.0, 0.0
    T_prev_r = Ts_r[n_hist]
    T_prev_n = Ts_n[n_hist]
    if abs(T_last_n - T_prev_n) > SWING_MIN and abs(T_last_r - T_prev_r) > SWING_MIN:
        return True, T_prev_n, T_last_n, T_prev_r, T_last_r
    return False, 0.0, 0.0, 0.0, 0.0


@njit(cache=True, fastmath=True, nogil=True, error_model="numpy", inline="always")
def _toms_target_level(
    fkt_mode: int,
    fkt_ok: bool,
    f_prev_n: float,
    f_last_n: float,
    f_prev_r: float,
    f_last_r: float,
    target_nominal: float,
) -> tuple[bool, float, float, float, float, float]:
    """Compute ``(poem_ok, target_level, T_prev_nom, T_last_nom, T_prev_real, T_last_real)``."""
    if not fkt_ok:
        return False, target_nominal, 0.0, 0.0, 0.0, 0.0
    if fkt_mode == TPFKT_OFFSET:
        return True, f_last_r + (target_nominal - f_last_n), 0.0, f_last_n, 0.0, f_last_r
    p_fwd = (target_nominal - f_prev_n) / (f_last_n - f_prev_n)
    return True, f_prev_r + p_fwd * (f_last_r - f_prev_r), f_prev_n, f_last_n, f_prev_r, f_last_r
