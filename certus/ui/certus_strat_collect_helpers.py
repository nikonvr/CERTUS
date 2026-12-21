from __future__ import annotations

from collections.abc import Callable
from typing import Any

from certus.core.certus_strat_rate_rules import rate_rules_params


def collect_strat_search_levers(
    host: Any,
    config_flag: Callable[..., bool],
    config_float: Callable[..., float],
    config_list_int: Callable[[object, str], list[int]],
    config_list_of_list_int: Callable[[object, str], list[list[int]]],
    config_flag_default: Callable[[object, str, bool], bool],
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
