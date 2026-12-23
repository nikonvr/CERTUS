from __future__ import annotations

from collections.abc import Callable
from typing import Any


def collect_strat_search_levers(
    host: Any,
    config_flag: Callable[..., bool],
    config_float: Callable[..., float],
    config_list_int: Callable[[object, str], list[int]],
    config_list_of_list_int: Callable[[object, str], list[list[int]]],
    config_flag_default: Callable[[object, str, bool], bool],
    rate_rules_params: Callable[[object], dict[str, Any]],
) -> dict[str, Any]:
    """Collect search-lever parameters routed from `_loaded_config`."""
    return {
        "screen_seed_list": str(
            getattr(host, "_loaded_config", {}).get("screen_seed_list", "")
        ),
        # 🔑 INJECT GIVEN PLANS INTO THE POPULATION -- a path or a list of plans.
        #
        # 📏 On `r75x2` at 2 nm, four SEARCH levers returned zero depositable at seed 42:
        # ELITE cap at 480, union of five screenings, confidence gate, Rate tail. One
        # question has not moved for two days and no search lever can answer it -- does
        # the healthy region exist at this seed? The 12 best plans of seed 77 are on disk
        # with their wavelengths; pouring them into the population and letting the
        # PRODUCTION PATH score them answers it.
        #
        # 🔒 They enter through `inherited_strategies`, a channel that already exists and
        # is already tested: filter on `n_blocks == n_blk`, contract check, screening,
        # scoring. No second path to get wrong -- unlike the rebuilt context of
        # `probe_renoter.py`, which never reproduced its fixed point.
        #
        # Empty ⇒ nothing is added ⇒ former path TO THE BIT.
        "injected_strategies": str(
            getattr(host, "_loaded_config", {}).get("injected_strategies", "")
        ),
        # 🔑 WAVELENGTH DIVERSITY OF THE PARENT POOL -- the axis along which ELITE moves.
        #
        # 📏 Measured on 2026-08-21 on r75x2 at 2 nm, seed 42, with the [ELITE-PARENTS]
        # instrument: the FIVE ten-block ELITE parents carried ONE SINGLE set of
        # wavelengths. They were near-duplicates of one lineage -- one block removed, one
        # duplicated, and that is all. `elite_parent_top_k` buys ten COPIES, not ten
        # DIRECTIONS, and `enable_block_diversity` does not prevent it: it diversifies the
        # block PARTITION, an axis orthogonal to the one along which ELITE moves.
        #
        # That is what explains why four widening levers returned ZERO depositable: a
        # larger cap, a wider span and five seeds all search harder AROUND THE SAME POINT.
        #
        # 📏 And the spreading budget is already spent -- on redundancy. Phase A declares a
        # MEDIAN of 86 admissible wavelengths per layer; the search produces 14 to 29 per
        # block count, i.e. ~5 to 7 strategies PER wavelength.
        #
        # 🔒 INERT BY DEFAULT: without the key, former path TO THE BIT.
        # ⚠️ And it fabricates nothing: it CHOOSES. On this component the winning family
        # requires 450 nm, absent from the 1617 strategies -- spreading is necessary and
        # NOT sufficient.
        "enable_wl_diversity": config_flag(
            getattr(host, "_loaded_config", {}), "enable_wl_diversity", False
        ),
        # 🔴 ZERO, NEVER None. `params.get(key, default)` returns None when the key EXISTS
        # with the value None -- it does NOT fall back on the default. An `int(None)` would
        # raise, and only on the armed path, hence invisible to the test suite.
        "wl_diversity_top_k": int(
            config_float(getattr(host, "_loaded_config", {}), "wl_diversity_top_k", 0.0)
        ),
        # 🔑 WAVELENGTH COVERAGE. It FORCES an admissible wavelength that the `top_k`
        # groupings do not use, by restricting one layer of the `cost_map` to that single
        # wavelength, and lets the DP re-optimise the rest of the plan. That is the difference
        # with an ELITE mutation, which breaks the coherence of the plan.
        # 📏 Mechanism measured on 2026-08-21 on `r75x2` at 2 nm, full range, seed 42:
        # at block 15, 140 wavelengths already used, 763 absent, **300 added, 0 infeasible**,
        # and the population goes from 601 to 901 groupings. Forcing a wavelength is therefore
        # feasible, and the pass does reach the computation.
        # 🔒 INERT BY DEFAULT: without the key, former path TO THE BIT.
        # ⚠️ It was reachable ONLY through `CERTUS_PROBE_OVERRIDES` before this routing --
        # measurable, not deliverable. It is the reverse pattern of the former
        # `fast_auto_blocks` key, set and never read until it was removed: this one was
        # read and never settable.
        "enable_wl_coverage": config_flag(getattr(host, "_loaded_config", {}), "enable_wl_coverage", False),
        # 🔴 ZERO, NEVER None -- same trap as `wl_diversity_top_k` above, and it would
        # only raise on the armed path. At zero, the consumer falls back on `dp_top_k`.
        # ⚠️ The kernel then CLIPS it to the width of the reserved identifier range (100
        # per origin) and logs it: the hard cap is not a search setting.
        "wl_coverage_top_k": int(config_float(getattr(host, "_loaded_config", {}), "wl_coverage_top_k", 0.0)),
        "rate_tail_sweep": config_list_int(getattr(host, "_loaded_config", {}), "rate_tail_sweep"),
        "rate_layer_sets": config_list_of_list_int(getattr(host, "_loaded_config", {}), "rate_layer_sets"),
        "rate_by_swing": config_flag_default(getattr(host, "_loaded_config", {}), "rate_by_swing", True),
        "rate_tail_keep_optical": int(config_float(getattr(host, "_loaded_config", {}), "rate_tail_keep_optical", 0.0)),
        **rate_rules_params(getattr(host, "_loaded_config", {})),  # the operator's Rate rules, 0 = no rule
        "rate_rescue": config_flag_default(getattr(host, "_loaded_config", {}), "rate_rescue", True),
        "rate_rescue_few": int(config_float(getattr(host, "_loaded_config", {}), "rate_rescue_few", 10.0)),
        "elite_rate_moves": config_flag_default(getattr(host, "_loaded_config", {}), "elite_rate_moves", True),
        "elite_rate_max_candidates": int(config_float(getattr(host, "_loaded_config", {}), "elite_rate_max_candidates", 120.0)),
        "require_turning_point": int(config_float(getattr(host, "_loaded_config", {}), "require_turning_point", 0.0)),
        "optical_prefix_sweep": config_list_int(getattr(host, "_loaded_config", {}), "optical_prefix_sweep"),
        # ⚠️ `elite_min_improvement` is CLIPPED AT ZERO by
        # `certus_strat_consensus.py` (`max(0.0, ...)`), so it can only TIGHTEN the
        # ELITE gate, never loosen it. Routing it here at least makes it settable; lifting
        # the clipping is a separate decision, to be measured (plan §10, A0bis).
        "elite_min_improvement": config_float(
            getattr(host, "_loaded_config", {}), "elite_min_improvement", 0.0
        ),
        # ── THE FIVE LEVERS OF THE ELITE REFINEMENT ─────────────────────────────
        #
        # 🔑 WHY THESE ONES IN PARTICULAR. On `r75x2` at 2 nm, ELITE is the ONLY
        # generator that produces depositable strategies: all the other families
        # (RATE_L*, SMART_MERGE, SYM, THICKNESS²) return zero, at both measured seeds.
        # And it returns 743 strategies at one seed, ZERO at the other.
        #
        # 📏 What the log shows, and it draws a timid local search:
        #     elite_wl_neighbor_span = 1     -> only lambda ± 1 nm is tried per block
        #     elite_max_candidates   = 120   -> but the log measures `generated=9`
        #     elite_stop_on_no_gain  = True  -> ONE sterile round stops EVERYTHING,
        #                                        rounds 2 and 3 never run
        #
        # ⚠️ NONE IS YET ESTABLISHED AS THE CAUSE. The rejection counters placed in
        # `certus_strat_consensus.py` will tell. Routing them prejudges nothing --
        # it only makes the hypothesis TESTABLE, which it was not.
        #
        # 🔒 Each takes its historical default when the JSON key is absent: the default
        # path is the former one, to the bit. `_config_flag_default` for the flag,
        # whose ABSENCE must give `True`, not `False`.
        "elite_wl_neighbor_span": int(
            config_float(getattr(host, "_loaded_config", {}), "elite_wl_neighbor_span", 1.0)
        ),
        "elite_max_candidates": int(
            config_float(getattr(host, "_loaded_config", {}), "elite_max_candidates", 120.0)
        ),
        "elite_stop_on_no_gain": config_flag_default(
            getattr(host, "_loaded_config", {}), "elite_stop_on_no_gain", True
        ),
        "elite_max_full_evals": int(
            config_float(getattr(host, "_loaded_config", {}), "elite_max_full_evals", 36.0)
        ),
    }


def collect_strat_monitoring_and_error_sources(
    host: Any,
    config_flag: Callable[..., bool],
    config_float: Callable[..., float],
    config_flag_default: Callable[[object, str, bool], bool],
    index_corridor_default: float,
    photometric_curvature_amp: float,
    witness_key: str,
) -> dict[str, Any]:
    """Collect monitoring-signal and error-source parameters."""
    return {
        "poem_anchor_noise": config_flag(
            getattr(host, "_loaded_config", {}), "poem_anchor_noise"
        ),
        "poem_anchor_noise_phase_a": config_flag(
            getattr(host, "_loaded_config", {}),
            "poem_anchor_noise_phase_a",
            config_flag(getattr(host, "_loaded_config", {}), "poem_anchor_noise"),
        ),
        # ── AXIS 1.2: Turning point detection rule ──────────────
        #
        # Detector hysteresis, in MULTIPLE of the noise amplitude `trigger_tolerance`. 0 = historical rule
        # (sign change beyond a numerical guard of 1e-12), which is not a physical rule.
        #
        # 👤 "The 4%, for me, was a wild guess, to be certain that we will
        # get there" (2026-08-06). This threshold is NOT the 4% starting
        # amplitude: the 4% pre-selects a wavelength, this describes
        # how the machine READS. Its reference magnitude is the noise, which is
        # measured: the draw being bounded to +/- A, the maximum apparent deviation that the
        # noise alone can produce is 2A, so from factor 2 the noise can
        # no longer create a turning point.
        #
        # The value is not set here: it is swept and decided by the
        # measurement. Default 0 = path unchanged.
        "tp_hysteresis_factor": config_float(getattr(host, "_loaded_config", {}), "tp_hysteresis_factor"),
        "tp_hysteresis_floor": config_float(getattr(host, "_loaded_config", {}), "tp_hysteresis_floor", 0.000415),  # T, 0 = off
        "strat_local_search": config_flag_default(getattr(host, "_loaded_config", {}), "strat_local_search", True),
        **{"strat_local_search_rounds": getattr(host, "_loaded_config", {}).get("strat_local_search_rounds", 1), "strat_local_search_check_seeds": getattr(host, "_loaded_config", {}).get("strat_local_search_check_seeds", 2)},
        **{k: v for k in ("strat_local_search_span_nm", "strat_local_search_accept_stops") if (v := getattr(host, "_loaded_config", {}).get(k)) is not None},
        # ── Safety margin at turning point, in noise multiples ──────
        # > 0 : the stopping level must be separated from neighboring turning points
        # by at least `factor x trigger_tolerance/100`, IN TRANSMISSION. Activates at the
        # same time the true accumulated matrix in Phase A -- the zeros placeholder
        # made the turning points rule inert. 0 = previous path.
        "phase_a_level_margin_factor": config_float(
            getattr(host, "_loaded_config", {}), "phase_a_level_margin_factor"
        ),
        # ── Photometric affine distortion (a, b) & POEM enable ──────────────
        "affine_scale_amp": config_float(
            getattr(host, "_loaded_config", {}), "affine_scale_amp"
        ),
        "affine_offset_amp": config_float(
            getattr(host, "_loaded_config", {}), "affine_offset_amp"
        ),
        "poem_enabled": config_flag(
            getattr(host, "_loaded_config", {}), "poem_enabled", True
        ),
        # ── Machine reading smoothing window k (T4) ───────────────────────
        "reading_smoothing_window": int(host._get_float_safe(
            "reading_smoothing_window", config_float(getattr(host, "_loaded_config", {}), "reading_smoothing_window") or 1,
        ) or 1),
        witness_key: host._witness_layers(),
        # ── 👤 MONOCHROMATOR SLIT, part of the strategy to report ──────────
        #
        # "Finding a strategy is finding the control wavelengths or the rate layers,
        # AND giving the user a slit value." So it is an OUTPUT, not just a machine
        # setting -- a strategy is not executable in the chamber without it.
        # 2 nm is the nominal, the one the measured noise amplitude corresponds to,
        # so the default leaves every existing result bit-identical.
        "monochromator_resolution_nm": (
            host._get_float_safe("monochromator_resolution_nm", 0.0)
            or config_float(getattr(host, "_loaded_config", {}), "monochromator_resolution_nm")
            or 2.0
        ),
        # ── 👤 RATE MODE: allowed or refused, from the final table ─────────
        #
        # "The user must be able, in the final table, to allow or refuse the rate.
        # Then the best strategies appear." Rate is therefore not a fallback the
        # machine trips into: switching it on ADDS candidate strategies carrying one
        # Rate layer each, which then stand or fall on the same statistics.
        #
        # 🔴 Default FALSE. With the key absent the candidate list is untouched and
        # every downstream bit is what it was -- constraint C1.
        # 🔴 THE WIDGET FIRST, like the other error sources. This line read ONLY the
        # design file: the interface field showed 1, the run went with False, and the
        # status banner said "ACTIVE". Found on 2026-08-12 while checking that the display
        # matches what `collect_params` returns -- a banner that lies is worse than no
        # banner at all.
        "allow_rate": bool(host._get_float_safe(
            "allow_rate",
            config_float(getattr(host, "_loaded_config", {}), "allow_rate", 1.0),
        ) > 0.5),
        # ── Index corridor uncertainty delta_max (T5) ──────────────────────
        "index_corridor": float(host._get_float_safe(
            "index_corridor",
            config_float(getattr(host, "_loaded_config", {}), "index_corridor",
                         index_corridor_default),
        )),
        # ── The four remaining error sources, 👤 2026-08-12 ─────────────────
        #
        # 🔴 THESE FOUR WERE ONLY REACHABLE FROM CODE DEFAULTS. Writing them into a
        # design file did nothing, so a configuration could not describe the machine
        # it was run on -- which is 17-7 in another form: a run whose settings cannot
        # be recovered is comparable to nothing.
        #
        # ⚠️ `None` means "not stated, take the code default", and that is deliberate:
        # an absent key must not read as "off". The defaults themselves changed on
        # 2026-08-12 to describe the real machine (bias on, Rate on, corridor on,
        # curvature on), so silence now means the realistic setting, not the empty one.
        # 🔴 THE WIDGET WINS WHEN IT EXISTS. Otherwise the user sets a field in the
        # interface, the run ignores it, and nothing says so -- exactly the failure mode
        # this repository documents. `_get_float_safe` returns the default when the
        # widget is absent (headless path), and the design file stays the source then.
        "slit_bias_enabled": bool(host._get_float_safe(
            "slit_bias_enabled",
            1.0 if config_flag_default(
                getattr(host, "_loaded_config", {}), "slit_bias_enabled", True) else 0.0,
        ) > 0.5),
        "search_resolution": bool(host._get_float_safe(
            "search_resolution",
            1.0 if config_flag_default(
                getattr(host, "_loaded_config", {}), "search_resolution", True) else 0.0,
        ) > 0.5),
        "photometric_curvature_amp": float(host._get_float_safe(
            "photometric_curvature_amp",
            config_float(getattr(host, "_loaded_config", {}),
                         "photometric_curvature_amp", photometric_curvature_amp),
        )),
        # Crash gate: 0 = historical comparison of the ESTIMATED rate with the fixed
        # threshold, bit for bit. A value in (0, 1) replaces it by a Clopper-Pearson
        # confidence bound at that level -- see `_crash_gate_rejects`. Inactive by
        # default, constraint C1: the fix changes every result, so it must be ARMED
        # explicitly and measured alone.
        "crash_gate_confidence": config_float(
            getattr(host, "_loaded_config", {}), "crash_gate_confidence", 0.0
        ),
    }
