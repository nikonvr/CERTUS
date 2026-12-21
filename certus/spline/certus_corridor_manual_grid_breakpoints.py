"""Breakpoints of the manual RMSE(d) grid walk (moved out of certus_corridor_exploration).

After each base-grid point off the centre, ``_manual_grid_side_breakpoint`` checks whether the
RMSE dropped enough to call a breakpoint; an accepted breakpoint runs a global re-optimisation
seeded there, then a reverse exploration whose last seed restarts the opposite arm.
"""

import logging
from dataclasses import dataclass, field

import numpy as np

from certus.core.certus_core import Any
from certus.spline.certus_corridor_orchestrator_utils import (
    _detect_breakpoint,
    _run_global_opt_from_breakpoint,
)

log = logging.getLogger("CERTUS")
_LOG_PREFIX = "INDEX_SPLINE [CORRIDOR EXPLORE]"


@dataclass
class _ManualGridBreakpoints:
    """Breakpoint rules and running state of the manual RMSE(d) grid walk."""

    cfg: Any
    sk: np.ndarray
    k: int
    base_eff: dict[str, Any]
    lookback_points: int
    min_gain_abs_prevn: float
    min_gain_rel_prevn: float
    min_gain_abs_parab: float
    min_breakpoint_spacing_points: int
    max_branch_events: int
    maxfun_global: int
    rmse_abs_ref: float
    branch_events: list[dict[str, float]]
    side_last_rmse: dict[int, float] = field(default_factory=lambda: {+1: float("nan"), -1: float("nan")})
    side_recent_rmse: dict[int, list[float]] = field(default_factory=lambda: {+1: [], -1: []})
    side_recent_d: dict[int, list[float]] = field(default_factory=lambda: {+1: [], -1: []})
    side_last_break_index: dict[int, int] = field(default_factory=lambda: {+1: -10_000_000, -1: -10_000_000})
    global_opt_events: list[dict[str, float]] = field(default_factory=list)
    n_branch_trigger: int = 0
    n_branch_extra_points: int = 0
    n_global_opt_runs: int = 0
    n_global_opt_improved: int = 0
    best_global_rmse: float = float("nan")
    best_global_result: dict[str, Any] | None = None


def _log_break_check(side: int, d_t: float, rm_now: float, check: tuple, is_break: bool, lookback_points: int) -> None:
    (
        _is_break_raw,
        gain_abs,
        gain_rel,
        abs_thr,
        rel_thr,
        trigger_prev5,
        best_prev5,
        gain_vs_prev5,
        trigger_parabola,
        parab_pred,
        parab_gain,
        parab_thr,
    ) = check
    log.info(
        "%s manual grid break-check | side=%s | d=%.6f nm | rmse_now=%.8f | gain_abs=%+.6e vs thr_abs=%.6e | gain_rel=%+.3f%% vs thr_rel=%.3f%% | best_prevN=%.8f (N=%d) | gain_vs_prevN=%+.6e | parab_pred=%.8f | gain_vs_parab=%+.6e vs thr_parab=%.6e | trigger_prevN=%s | trigger_parab=%s | trigger=%s",
        _LOG_PREFIX,
        ("right" if side > 0 else "left"),
        float(d_t),
        float(rm_now),
        float(gain_abs),
        float(abs_thr),
        100.0 * float(gain_rel),
        100.0 * float(rel_thr),
        float(best_prev5) if np.isfinite(best_prev5) else float("nan"),
        int(lookback_points),
        float(gain_vs_prev5) if np.isfinite(gain_vs_prev5) else float("nan"),
        float(parab_pred) if np.isfinite(parab_pred) else float("nan"),
        float(parab_gain) if np.isfinite(parab_gain) else float("nan"),
        float(parab_thr) if np.isfinite(parab_thr) else float("nan"),
        ("yes" if trigger_prev5 else "no"),
        ("yes" if trigger_parabola else "no"),
        ("yes" if is_break else "no"),
    )


def _breakpoint_global_opt(brk: _ManualGridBreakpoints, ctx: Any, *, side: int, d_t: float, fit: dict[str, Any]) -> None:
    """Global re-optimisation seeded at a breakpoint; keeps it when it beats the absolute reference."""
    brk.n_global_opt_runs += 1
    cand_global = _run_global_opt_from_breakpoint(
        d_break=float(d_t),
        fit_break=fit,
        side_origin=int(side),
        k=brk.k,
        base_eff=brk.base_eff,
        sk=brk.sk,
        cfg=brk.cfg,
        maxfun_global=brk.maxfun_global,
    )
    rmse_global = float(cand_global.get("rmse", float("nan"))) if isinstance(cand_global, dict) else float("nan")
    d_global_eval = float(d_t)
    if isinstance(cand_global, dict):
        dg_ev = cand_global.get("d_nm")
        if isinstance(dg_ev, (int, float)) and np.isfinite(float(dg_ev)):
            d_global_eval = float(dg_ev)
    if np.isfinite(rmse_global):
        ctx._touch_absolute_best(d_global_eval, float(rmse_global), tag="global_opt_eval")
    rmse_abs_ref = brk.rmse_abs_ref
    best_global_rmse = brk.best_global_rmse
    beat_abs = bool(
        np.isfinite(rmse_global)
        and (
            (not np.isfinite(rmse_abs_ref) and (not np.isfinite(best_global_rmse) or rmse_global < best_global_rmse))
            or (np.isfinite(rmse_abs_ref) and rmse_global + 1e-12 < rmse_abs_ref)
            or (np.isfinite(best_global_rmse) and rmse_global + 1e-12 < best_global_rmse)
        )
    )
    if beat_abs and isinstance(cand_global, dict):
        brk.n_global_opt_improved += 1
        brk.best_global_rmse = float(rmse_global)
        brk.best_global_result = dict(cand_global)
        if np.isfinite(rmse_abs_ref):
            brk.rmse_abs_ref = float(min(rmse_abs_ref, rmse_global))
        else:
            brk.rmse_abs_ref = float(rmse_global)
    brk.global_opt_events.append(
        {
            "d_break_nm": float(d_t),
            "side": float(side),
            "rmse_global": float(rmse_global),
            "beat_absolute_best": float(1.0 if beat_abs else 0.0),
        }
    )
    if np.isfinite(rmse_global):
        log.info(
            "%s manual grid breakpoint global-opt | d_break=%.6f nm | side_origin=%s | rmse_global=%.8f | rmse_abs_ref=%.8f | beat_abs=%s",
            _LOG_PREFIX,
            float(d_t),
            ("right" if side > 0 else "left"),
            float(rmse_global),
            float(brk.rmse_abs_ref) if np.isfinite(brk.rmse_abs_ref) else float("nan"),
            ("yes" if beat_abs else "no"),
        )
    else:
        log.info(
            "%s manual grid breakpoint global-opt | d_break=%.6f nm | side_origin=%s | rmse_global=n/a | beat_abs=no",
            _LOG_PREFIX,
            float(d_t),
            ("right" if side > 0 else "left"),
        )


def _breakpoint_branch(
    brk: _ManualGridBreakpoints,
    ctx: Any,
    *,
    side: int,
    ji: int,
    step_i: int,
    d_t: float,
    fit: dict[str, Any],
    rm_now: float,
    x_seed_new: np.ndarray,
    check: tuple,
) -> np.ndarray | None:
    """Accepted breakpoint: global re-optimisation, then reverse exploration; returns the opposite-side seed."""
    gain_abs, gain_rel, trigger_prev5, trigger_parabola = check[1], check[2], check[5], check[8]
    brk.n_branch_trigger += 1
    brk.side_last_break_index[side] = int(ji)

    log.info(
        "%s manual grid breakpoint detected | side=%s | d=%.6f nm | DeltaRMSE=%+.6e (%.2f%%) -> reverse exploration",
        _LOG_PREFIX,
        ("right" if side > 0 else "left"),
        float(d_t),
        float(gain_abs),
        100.0 * float(gain_rel),
    )

    _breakpoint_global_opt(brk, ctx, side=side, d_t=d_t, fit=fit)

    branch_sign = ctx._choose_branch_direction_sign(
        d_break=float(d_t),
        x_seed_start=x_seed_new.copy(),
        side_origin=int(side),
        rmse_break=float(rm_now),
    )
    if int(branch_sign) == 0:
        log.info(
            "%s manual grid breakpoint branch-sense | d_break=%.6f nm | side_origin=%s | no viable direction",
            _LOG_PREFIX,
            float(d_t),
            ("right" if side > 0 else "left"),
        )
        n_extra, x_seed_rev_end = 0, x_seed_new.copy()
    else:
        log.info(
            "%s manual grid breakpoint branch-sense | d_break=%.6f nm | side_origin=%s | chosen=%s",
            _LOG_PREFIX,
            float(d_t),
            ("right" if side > 0 else "left"),
            ("right" if int(branch_sign) > 0 else "left"),
        )
        n_extra, x_seed_rev_end = ctx._branch_reverse_from_breakpoint(
            d_break=float(d_t),
            x_seed_start=x_seed_new.copy(),
            side_origin=int(side),
            branch_sign=int(branch_sign),
            primary_step_idx=int(step_i),
        )

    brk.n_branch_extra_points += int(n_extra)
    seed_out = None
    if np.asarray(x_seed_rev_end, dtype=np.float64).size == np.asarray(x_seed_new, dtype=np.float64).size:
        seed_out = np.asarray(x_seed_rev_end, dtype=np.float64).ravel().copy()

    log.info(
        "%s manual grid reverse-explore done | d_break=%.6f nm | side_origin=%s | n_extra=%d | opposite_seed_updated=%s",
        _LOG_PREFIX,
        float(d_t),
        ("right" if side > 0 else "left"),
        int(n_extra),
        ("yes" if int(n_extra) > 0 else "no"),
    )

    brk.branch_events.append(
        {
            "d_break_nm": float(d_t),
            "gain_abs_rmse": float(gain_abs),
            "gain_rel_frac": float(gain_rel),
            "side": float(side),
            "n_extra_points": float(n_extra),
            "trigger_prevN": float(1.0 if bool(trigger_prev5) else 0.0),
            "trigger_parabola": float(1.0 if bool(trigger_parabola) else 0.0),
            "branch_dir_sign": float(branch_sign),
        }
    )
    return seed_out


def _manual_grid_side_breakpoint(
    brk: _ManualGridBreakpoints,
    ctx: Any,
    *,
    side: int,
    ji: int,
    step_i: int,
    d_t: float,
    fit: dict[str, Any],
    x_seed_new: np.ndarray,
) -> np.ndarray | None:
    """Breakpoint check after a base-grid point off the centre; returns the new opposite-side seed or None."""
    rm_now = float(fit.get("rmse", float("nan")))
    check = _detect_breakpoint(
        side,
        float(d_t),
        rm_now,
        brk.side_last_rmse,
        brk.side_recent_rmse,
        brk.side_recent_d,
        brk.lookback_points,
        float(brk.min_gain_abs_prevn),
        float(brk.min_gain_rel_prevn),
        float(brk.min_gain_abs_parab),
    )
    is_break, gain_abs, gain_rel = check[0], check[1], check[2]

    if bool(is_break):
        if int(abs(int(ji) - int(brk.side_last_break_index.get(side, -10_000_000)))) < int(
            brk.min_breakpoint_spacing_points
        ):
            is_break = False

    brk.side_last_rmse[side] = rm_now
    brk.side_recent_rmse.setdefault(side, []).append(float(rm_now))
    brk.side_recent_d.setdefault(side, []).append(float(d_t))

    if np.isfinite(gain_abs) and np.isfinite(gain_rel):
        should_trace = bool(is_break or step_i <= 10 or step_i % 10 == 0 or gain_abs > 0.0)
        if should_trace:
            _log_break_check(side, d_t, rm_now, check, is_break, brk.lookback_points)

    if is_break and brk.n_branch_trigger < int(brk.max_branch_events):
        return _breakpoint_branch(
            brk, ctx, side=side, ji=ji, step_i=step_i, d_t=d_t, fit=fit, rm_now=rm_now, x_seed_new=x_seed_new, check=check
        )
    if is_break:
        log.info(
            "%s manual grid breakpoint skipped | side=%s | d=%.6f nm | reason=max_branch_events reached (%d/%d)",
            _LOG_PREFIX,
            ("right" if side > 0 else "left"),
            float(d_t),
            int(brk.n_branch_trigger),
            int(brk.max_branch_events),
        )
    return None
