"""Joint paired local search over (monitoring mode, wavelength), layer by layer, on a finished STRAT plan.

WHY THIS EXISTS. The Bonne Mere study, then r75 / r75x0.5 / r75x2 (reports/STRAT_r75_leviers_bonne_mere_2026-10-20):
every lever that generalises is LOCAL and PAIRED -- change the wavelength of one layer, or its mode (Rate <-> optical),
keep the change when the paired mean RMSE^2 at the nominal noise drops and no stop is added. Searched jointly, they
beat the STRAT winner on all three designs (holdout SEEL 0.2455 -> 0.2132, 0.4376 -> 0.3467, 0.5411 -> 0.4729 nm) and
every lever taken alone. Global rules (thin layers in Rate, all-optical, a common head wavelength, a projected target)
lose.

THE STAGE. Starting from the winner, `passes` sweeps from the substrate to the air; for each layer the candidates are
  optical layer: its wavelength +- span_nm on the control grid, step step_nm, or monitored by Rate;
  Rate layer:    monitored optically at every step_nm of the control grid.
The best candidate is kept at once when, on the search seed, it adds no stop over the noise levels and lowers the
paired mean RMSE^2 at the nominal level. Draws are a pure function of the seed (C2): every candidate sees the same
realisation, so the comparison is paired.

THE HARDENED CHECK. The search seed is small (300 draws) and visited thousands of times; on r75x2 the plan it froze
showed 2 stops in 9 000 holdout draws for 0 at the search. So the frozen plan is judged once against the start on
`check_seeds` it never saw (check_runs draws each): it is kept only with no more stops, a paired gain beyond two
standard errors and a P95 score (max over levels) not above the start's.

THE FALLBACK. All or nothing threw good searches away: r75x0.5, bench seed 101 (A5, 2026-10-21), check at +-0.010:
RMSE^2 -62 %, P95 0.0503 -> 0.0358, but 19 stops in 6 000 draws for 0, so the winner came back unchanged. Stops that
rare are invisible at 300 draws and usually enter with a few late changes. When the final plan is refused, up to
MAX_FALLBACK_PLANS intermediate plans of the search (the plan after k kept changes) are judged on the same check
draws; the best admissible one must pass the same rule again on `confirm_seeds`, because choosing among several on
the check draws tunes the choice to them. Otherwise the start is returned unchanged.

THE RANGE AND THE STOPS (both on by default since 2026-12-23, owner decision; reports validation_strat_2026-12-23). An
optical layer moved by +-60 nm at most while a Rate layer was tried on the whole control grid, so a search explored widely
or narrowly according to the Rate layers of its start, and its result with it. Every layer now sees the whole grid
(`strat_local_search_span_nm`: 0, the default; 60 gives the former range back). The plans so found often stop once or
twice in a thousand draws, which the rule "no more stops" refused: `strat_local_search_accept_stops` counts nothing up to
FREE_STOP_RATE, raises the score progressively up to MAX_STOP_RATE and forbids what is beyond; false gives the rule back.

THE ROUNDS (`strat_local_search_rounds`, 1 by default: the single search). Two passes do not exhaust the search: run
again from the plan it accepted, on seeds of its own, it still finds changes that fresh draws confirm. `further_rounds`
does that until a round is refused.

ON BY DEFAULT since 2026-10-20 (`strat_local_search`, owner decision after the deep benches): a deliberate C1 break,
like the slit bias; `strat_local_search: false` in the configuration gives the former path back.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, cast

import numpy as np


def is_armed(params: dict[str, Any]) -> bool:
    """Whether the pipeline runs the stage. On by default (owner, 2026-10-20)."""
    return bool(params.get("strat_local_search", True))


def presel_settings(params: dict[str, Any]) -> tuple[int, int]:
    """(`strat_local_search_presel_runs`, `strat_local_search_presel_keep`): off by default (0 draws); keep 0 means 3."""
    return int(params.get("strat_local_search_presel_runs", 0) or 0), int(params.get("strat_local_search_presel_keep", 0) or 0) or 3


def index_guided_settings(params: dict[str, Any]) -> tuple[int, int]:
    """(`strat_local_search_index_guided_layers`, `strat_local_search_index_guided_group`): off by default; group 0 means 3."""
    return (int(params.get("strat_local_search_index_guided_layers", 0) or 0),
            int(params.get("strat_local_search_index_guided_group", 0) or 0) or 3)


def guard_is_armed(params: dict[str, Any]) -> bool:
    """Whether the check also judges under the configured corridor. On by default (owner, 2026-10-22, after ten benches)."""
    return bool(params.get("strat_local_search_guard", True))


def span_setting(params: dict[str, Any]) -> float:
    """`strat_local_search_span_nm`: how far an optical layer moves, in nm; 0, the default, is the whole control grid."""
    try:
        span = float(params.get("strat_local_search_span_nm", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return span if np.isfinite(span) and span > 0.0 else 0.0


def accepts_stops(params: dict[str, Any]) -> bool:
    """Whether a small rate of stopped draws is accepted. On by default (owner, 2026-12-23)."""
    return bool(params.get("strat_local_search_accept_stops", True))


#: Stopped draws, as the rate of the worst noise level: nothing is counted up to the first, nothing accepted beyond the
#: second (the 5 % of the ranking); in between the score is multiplied by up to 1 + STOP_PENALTY.
FREE_STOP_RATE: float = 0.01
MAX_STOP_RATE: float = 0.05
STOP_PENALTY: float = 0.25


def rounds_setting(params: dict[str, Any]) -> int:
    """`strat_local_search_rounds`: how many times the stage runs, each round from the plan the one before accepted.
    1 by default, the single search."""
    try:
        return max(1, int(params.get("strat_local_search_rounds", 1)))
    except (TypeError, ValueError, OverflowError):
        return 1


#: Seeds of the stage, offsets of `robustness_seed`: disjoint from the ranking seed, so the stage neither reuses nor
#: biases the draws the winner was ranked on.
SEARCH_SEED_OFFSET: int = 7_000_003
CHECK_SEED_OFFSETS: tuple[int, ...] = (7_100_003, 7_100_011)
#: Seeds that confirm an intermediate plan chosen on the check seeds (the choice is tuned to those draws).
CONFIRM_SEED_OFFSETS: tuple[int, ...] = (7_200_003, 7_200_011)


def check_seed_offsets(count: int) -> tuple[int, ...]:
    """Offsets of the fresh seeds that judge the frozen plan: the two of before, then the same sequence (step 8)."""
    if count < 1:
        raise ValueError(f"a check needs at least one seed, got {count}")
    return tuple(CHECK_SEED_OFFSETS[0] + 8 * i for i in range(count))


def check_seeds_setting(params: dict[str, Any]) -> int:
    """`strat_local_search_check_seeds`: how many fresh seeds judge the frozen plan (chantier 7, 2026-11-20).

    2 by default, the check of before. On two seeds the verdict flipped between versions of the code and alone moved
    the 35c and 36c benchmarks by -29 % and +12 % (reports/nuit_2026-11-19/bilan_6_ecarts_35c_36c.md). At least 1.
    """
    try:
        return max(1, int(params.get("strat_local_search_check_seeds", 2)))
    except (TypeError, ValueError, OverflowError):
        return 2


def check_seeds_for(params: dict[str, Any], base_seed: int) -> tuple[int, ...]:
    """The fresh check seeds of the stage, offsets of `robustness_seed` = `base_seed`."""
    return tuple(base_seed + offset for offset in check_seed_offsets(check_seeds_setting(params)))

#: At most this many intermediate plans are re-judged when the check refuses the final one.
MAX_FALLBACK_PLANS: int = 12
#: Every further round (`strat_local_search_rounds`) shifts its search, check and confirmation seeds by this much, so a
#: round is never judged on draws an earlier one was chosen on.
ROUND_SEED_STEP: int = 16

#: Index uncertainty the stage searches and checks under: twice the nominal +-0.005 (decided 2026-10-20). Measured on
#: 75c / r75x0.5 / r75x2: plans searched at +-0.005 stop at +-0.010 (175 and 230 stops in 9 000 on 75c and r75x2);
#: searched at +-0.010 they stop 0 and 10 times, for a SEEL cost at +-0.005 of +1.0 %, +11.4 % and -3.5 %. Never below
#: the configured corridor. The winner is still ranked and reported under the configured corridor.
SEARCH_INDEX_CORRIDOR: float = 0.010


def search_params(params: dict[str, Any]) -> dict[str, Any]:
    """The parameters the stage searches and checks with: the configured ones under the search index uncertainty."""
    out = dict(params)
    out["index_corridor"] = max(SEARCH_INDEX_CORRIDOR, float(params.get("index_corridor", 0.0) or 0.0))
    return out

#: One evaluation: per noise level, (rmse per draw, stopped per draw).
#: Per noise level: (RMSE per draw, deposited flags) and, when thicknesses are asked, the thicknesses per draw.
Evaluation = list[tuple[np.ndarray, ...]]


@dataclass(frozen=True)
class LocalSearchConfig:
    """Settings of the stage. The defaults are the measured protocol."""

    grid: tuple[float, ...]
    nominal_level: int = 1
    passes: int = 2
    search_runs: int = 300
    check_runs: int = 1000
    span_nm: float = 60.0  # 0: the whole grid
    step_nm: float = 10.0
    accept_stops: bool = False
    allow_rate: bool = True
    rate_min_layer: int = 2
    #: The operator's Rate rules (certus_strat_rate_rules): layers allowed in Rate (None: all), largest Rate count (None: no
    #: cap), and the layers the rules laid optically, whose whole wavelength grid is scanned.
    rate_allowed: frozenset[int] | None = None
    rate_cap: int | None = None
    repair_layers: frozenset[int] = frozenset()
    #: Pre-selection (`strat_local_search_presel_runs`, 0 = off, the former path): every candidate of a layer is first ranked
    #: on this many draws of the search seed, and only the `presel_keep` best go to the `search_runs` evaluation and its rule.
    presel_runs: int = 0
    presel_keep: int = 3
    #: Index-guided pass (`strat_local_search_index_guided_layers`, 0 = off, A12): after the passes, groups of 2 to
    #: `index_guided_group` neighbouring layers starting at each of the layers that pass on the most index error are moved
    #: together (one wavelength shift, all to Rate, all optical), under the same rule as the single-layer moves.
    index_guided_layers: int = 0
    index_guided_group: int = 3


def wavelength_of(plan: dict[str, Any], layer: int) -> float | None:
    """The wavelength of the block that holds the layer, or None outside every block."""
    for blk in plan.get("blocks") or []:
        if int(blk["start"]) <= layer < int(blk["end"]):
            return float(blk["wavelength"])
    return None


def with_wavelength(plan: dict[str, Any], layer: int, wavelength: float) -> dict[str, Any]:
    """A copy of the plan where the layer is a block of its own at `wavelength`; its neighbours keep theirs."""
    blocks = []
    for blk in plan.get("blocks") or []:
        start, end, wl = int(blk["start"]), int(blk["end"]), float(blk["wavelength"])
        if start <= layer < end:
            if start < layer:
                blocks.append({"start": start, "end": layer, "wavelength": wl})
            blocks.append({"start": layer, "end": layer + 1, "wavelength": float(wavelength)})
            if layer + 1 < end:
                blocks.append({"start": layer + 1, "end": end, "wavelength": wl})
        else:
            blocks.append({"start": start, "end": end, "wavelength": wl})
    out = dict(plan)
    out["blocks"] = blocks
    return out


def _snap(grid: np.ndarray, values: np.ndarray) -> list[float]:
    """Nearest control-grid wavelength of each value, without duplicates, in increasing order."""
    idx = np.abs(grid[np.newaxis, :] - values[:, np.newaxis]).argmin(axis=1)
    return sorted({float(grid[i]) for i in idx})


def candidates(plan: dict[str, Any], layer: int, cfg: LocalSearchConfig) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every (label, plan) the stage tries for one layer."""
    grid = np.asarray(cfg.grid, dtype=np.float64)
    rate = set(int(r) for r in plan.get("rate_layers") or [])
    if layer in rate or layer in cfg.repair_layers:
        targets = np.arange(grid[0], grid[-1] + 1e-9, cfg.step_nm)
        wl0 = None if layer in rate else wavelength_of(plan, layer)
        for wl in _snap(grid, targets):
            if wl == wl0:
                continue
            out = with_wavelength(plan, layer, wl)
            out["rate_layers"] = sorted(rate - {layer})
            yield f"L{layer} optical@{wl:g}", out
        if layer in rate:
            return
    wl0 = wavelength_of(plan, layer)
    if wl0 is None:
        return
    if layer not in cfg.repair_layers:
        span = cfg.span_nm if cfg.span_nm > 0.0 else cfg.step_nm * np.ceil((grid[-1] - grid[0]) / cfg.step_nm)
        offsets = np.arange(-span, span + 1e-9, cfg.step_nm)
        for wl in _snap(grid, wl0 + offsets):
            if wl != wl0:
                yield f"L{layer} {wl0:g}->{wl:g}", with_wavelength(plan, layer, wl)
    if (cfg.allow_rate and layer >= cfg.rate_min_layer and (cfg.rate_allowed is None or layer in cfg.rate_allowed)
            and (cfg.rate_cap is None or len(rate) < cfg.rate_cap)):
        out = dict(plan)
        out["rate_layers"] = sorted(rate | {layer})
        yield f"L{layer} Rate", out


def group_candidates(plan: dict[str, Any], layers: list[int], cfg: LocalSearchConfig) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every (label, plan) the index-guided pass tries for a group of neighbouring layers moved together."""
    grid = np.asarray(cfg.grid, dtype=np.float64)
    rate = set(int(r) for r in plan.get("rate_layers") or [])
    name = f"L{layers[0]}-L{layers[-1]}"
    if not rate.intersection(layers):
        wl0 = [wavelength_of(plan, k) for k in layers]
        if all(w is not None for w in wl0):
            span = cfg.span_nm if cfg.span_nm > 0.0 else cfg.step_nm * np.ceil((grid[-1] - grid[0]) / cfg.step_nm)
            for off in np.arange(-span, span + 1e-9, cfg.step_nm):
                if off == 0.0:
                    continue
                out = plan
                for k, w in zip(layers, wl0, strict=True):
                    out = with_wavelength(out, k, _snap(grid, np.asarray([cast(float, w) + off]))[0])
                yield f"{name} {off:+g}nm", out
        if cfg.allow_rate and layers[0] >= cfg.rate_min_layer:
            out = dict(plan)
            out["rate_layers"] = sorted(rate | set(layers))
            yield f"{name} Rate", out
    elif rate.issuperset(layers):
        for wl in _snap(grid, np.arange(grid[0], grid[-1] + 1e-9, cfg.step_nm)):
            out = plan
            for k in layers:
                out = with_wavelength(out, k, wl)
            out = dict(out)
            out["rate_layers"] = sorted(rate - set(layers))
            yield f"{name} optical@{wl:g}", out


def index_sensitivity_by_layer(on: Callable[[dict[str, Any], int, int], Any], off: Callable[[dict[str, Any], int, int], Any],
                               nominal: list[float], seed: int, runs: int, level: int) -> Callable[[dict[str, Any]], np.ndarray]:
    """sensitivity(plan): per layer, mean squared thickness error with the index corridor minus without, same draws (A12).

    `on` and `off` are `native_evaluator(..., thickness=True)` under the two corridors; draws that stop under either are left out.
    """
    nominal_arr = np.asarray(nominal, dtype=np.float64)

    def sensitivity(plan: dict[str, Any]) -> np.ndarray:
        _r_on, s_on, th_on = on(plan, seed, runs)[level]
        _r_off, s_off, th_off = off(plan, seed, runs)[level]
        both = ~s_on & ~s_off
        if not np.any(both):
            return np.zeros(nominal_arr.size)
        e_on = th_on[both] - nominal_arr
        e_off = th_off[both] - nominal_arr
        return np.mean(e_on ** 2 - e_off ** 2, axis=0)

    return sensitivity


def stops(ev: Evaluation) -> int:
    """Stopped draws over every noise level."""
    return int(sum(int(np.count_nonzero(stopped)) for _rmse, stopped in ev))


def stop_rate(ev: Evaluation) -> float:
    """Rate of stopped draws, worst noise level."""
    return max(float(np.mean(stopped)) for _rmse, stopped in ev)


def stop_excess(ev: Evaluation, cfg: LocalSearchConfig) -> int:
    """The stopped draws the rule counts: all of them, or with `accept_stops` those beyond MAX_STOP_RATE of the worst level."""
    if not cfg.accept_stops:
        return stops(ev)
    return max(max(0, int(np.count_nonzero(stopped)) - int(MAX_STOP_RATE * len(stopped))) for _rmse, stopped in ev)


def stop_factor(ev: Evaluation, cfg: LocalSearchConfig) -> float:
    """What the stopped draws multiply the score by: 1 up to FREE_STOP_RATE, then linearly up to 1 + STOP_PENALTY."""
    if not cfg.accept_stops:
        return 1.0
    beyond = (stop_rate(ev) - FREE_STOP_RATE) / (MAX_STOP_RATE - FREE_STOP_RATE)
    return 1.0 + STOP_PENALTY * min(1.0, max(0.0, beyond))


def penalised_delta(ref: Evaluation, new: Evaluation, cfg: LocalSearchConfig) -> tuple[float, float]:
    """`paired_delta` at the nominal level, each rmse multiplied by the stop factor of its plan."""
    f_ref, f_new = stop_factor(ref, cfg), stop_factor(new, cfg)
    if f_ref == 1.0 and f_new == 1.0:
        return paired_delta(ref, new, cfg.nominal_level)
    return paired_delta([(f_ref * r, s) for r, s in ref], [(f_new * r, s) for r, s in new], cfg.nominal_level)


def paired_delta(ref: Evaluation, new: Evaluation, level: int) -> tuple[float, float]:
    """Mean and standard error of rmse^2(new) - rmse^2(ref) at one level, over the draws both complete."""
    (r_ref, s_ref), (r_new, s_new) = ref[level], new[level]
    both = ~s_ref & ~s_new
    if not np.any(both):
        return float("inf"), float("inf")
    d = r_new[both] ** 2 - r_ref[both] ** 2
    se = float(d.std(ddof=1) / np.sqrt(d.size)) if d.size > 1 else float("inf")
    return float(d.mean()), se


def p95_score(ev: Evaluation) -> float:
    """STRAT's score functional: P95 of the rmse, max over the noise levels."""
    return max(float(np.percentile(rmse, 95)) for rmse, _stopped in ev)


def _concat(evs: list[Evaluation]) -> Evaluation:
    return [(np.concatenate([e[i][0] for e in evs]), np.concatenate([e[i][1] for e in evs])) for i in range(len(evs[0]))]


def joint_local_search(
    start: dict[str, Any],
    evaluate: Callable[[dict[str, Any], int, int], Evaluation],
    n_layers: int,
    cfg: LocalSearchConfig,
    search_seed: int,
    check_seeds: tuple[int, ...],
    log: Callable[[str], None] = lambda _msg: None,
    confirm_seeds: tuple[int, ...] = (),
    evaluate_guard: Callable[[dict[str, Any], int, int], Evaluation] | None = None,
    layer_sensitivity: Callable[[dict[str, Any]], np.ndarray] | None = None,
    convert: tuple[int, ...] = (),
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the stage; return (plan, report). The plan is `start` itself when the check refuses the search.

    `evaluate_guard` (`strat_local_search_guard`, on by default since 2026-10-22, owner decision after ten benches): the same evaluator under the CONFIGURED index
    corridor, the one the winner is reported under. When given, every check and confirmation also requires, under it,
    no more stops and a P95 score not above the start's. Measured 2026-10-22 (reports/ANALYSE_claude_2026-10-22): on
    r75x2, bench seed 101, the plan accepted at +-0.010 was 10.7 % worse in SEEL at +-0.005, unseen by the check.

    `convert`: Rate layers the operator's rules forbid (certus_strat_rate_rules, `rate_rules_final_only`). Before the passes
    each goes optical, from the substrate up, at the wavelength of the whole grid that adds the fewest stops and lowers the
    paired mean RMSE^2 most; the plan so converted then stands for `start`, the reference of the check.
    """
    current = copy.deepcopy(start)
    cur_ev = evaluate(current, search_seed, cfg.search_runs)
    n_eval = 1
    conversions: list[str] = []
    for layer in convert:
        trials = []
        for label, plan in candidates(current, layer, cfg):
            ev = evaluate(plan, search_seed, cfg.search_runs)
            n_eval += 1
            trials.append((stops(ev), paired_delta(cur_ev, ev, cfg.nominal_level)[0], label, plan, ev))
        if trials:
            _s, _d, label, current, cur_ev = min(trials, key=lambda t: (t[0], t[1]))
            conversions.append(label)
    if convert:
        start = copy.deepcopy(current)
        log(f"[LOCAL-SEARCH] {len(conversions)} Rate layers laid optically by the operator's rules, "
            f"{len(current.get('rate_layers') or [])} Rate layers left, search stops {stops(cur_ev)}")
    kept: list[str] = []
    history: list[dict[str, Any]] = []  # the plan after each kept change
    n_presel = 0
    for pass_no in range(1, cfg.passes + 1):
        for layer in range(n_layers):
            best: tuple[float, str, dict[str, Any], Evaluation] | None = None
            layer_candidates = list(candidates(current, layer, cfg))
            if cfg.presel_runs > 0 and len(layer_candidates) > cfg.presel_keep:
                layer_candidates, n_more = _preselect(current, layer_candidates, evaluate, cfg, search_seed)
                n_presel += n_more
            for label, plan in layer_candidates:
                ev = evaluate(plan, search_seed, cfg.search_runs)
                n_eval += 1
                if stop_excess(ev, cfg) > stop_excess(cur_ev, cfg):
                    continue
                d, _se = penalised_delta(cur_ev, ev, cfg)
                if d < 0.0 and (best is None or d < best[0]):
                    best = (d, label, plan, ev)
            if best is not None:
                current, cur_ev = best[2], best[3]
                kept.append(best[1])
                history.append(current)
        log(f"[LOCAL-SEARCH] pass {pass_no}: {len(kept)} changes, {len(current.get('rate_layers') or [])} Rate layers, "
            f"{n_eval} evaluations")
    n_guided = 0
    if cfg.index_guided_layers > 0 and layer_sensitivity is not None:
        sensitivity = np.asarray(layer_sensitivity(current), dtype=np.float64)
        for first in [int(i) for i in np.argsort(-sensitivity)[:cfg.index_guided_layers]]:
            for size in range(2, cfg.index_guided_group + 1):
                layers = list(range(first, first + size))
                if layers[-1] >= n_layers:
                    continue
                best = None
                for label, plan in group_candidates(current, layers, cfg):
                    ev = evaluate(plan, search_seed, cfg.search_runs)
                    n_eval += 1
                    if stop_excess(ev, cfg) > stop_excess(cur_ev, cfg):
                        continue
                    d, _se = penalised_delta(cur_ev, ev, cfg)
                    if d < 0.0 and (best is None or d < best[0]):
                        best = (d, label, plan, ev)
                if best is not None:
                    current, cur_ev = best[2], best[3]
                    kept.append(best[1])
                    history.append(current)
                    n_guided += 1
        log(f"[LOCAL-SEARCH] index-guided pass: {n_guided} group changes, {n_eval} evaluations")
    report: dict[str, Any] = {"changes": kept, "evaluations": n_eval, "search_seed": search_seed,
                              "check_seeds": list(check_seeds), "accepted": False}
    if convert:
        report["rule_conversions"] = conversions
    if cfg.index_guided_layers > 0:
        report.update(index_guided_layers=cfg.index_guided_layers, index_guided_group=cfg.index_guided_group,
                      index_guided_changes=n_guided)
    if cfg.presel_runs > 0:
        report.update(presel_runs=cfg.presel_runs, presel_keep=cfg.presel_keep, presel_evaluations=n_presel)
    if not kept:
        log("[LOCAL-SEARCH] no change kept: the winner is already a local optimum")
        return start, report
    def guarded(plan: dict[str, Any], seeds: tuple[int, ...]) -> Evaluation | None:
        return None if evaluate_guard is None else _concat([evaluate_guard(plan, s, cfg.check_runs) for s in seeds])

    ref = _concat([evaluate(start, s, cfg.check_runs) for s in check_seeds])
    new = _concat([evaluate(current, s, cfg.check_runs) for s in check_seeds])
    ref_g = guarded(start, check_seeds)
    ok, verdict = _judge(ref, new, cfg, ref_g, guarded(current, check_seeds))
    report.update(verdict)
    report["accepted"] = ok
    log(f"[LOCAL-SEARCH] check on {len(check_seeds)} fresh seeds: dRMSE2 {100 * verdict['check_relative_gain']:+.1f} % "
        f"(SE {100 * verdict['check_relative_se']:.1f} %), stops {stops(ref)} -> {stops(new)}, "
        f"P95 {p95_score(ref):.5f} -> {p95_score(new):.5f}: {'kept' if ok else 'refused'}")
    if ok:
        return current, report
    if not confirm_seeds or len(history) < 2:
        log("[LOCAL-SEARCH] winner unchanged")
        return start, report
    picks = sorted({round(i * (len(history) - 1) / (MAX_FALLBACK_PLANS - 1)) for i in range(MAX_FALLBACK_PLANS)} - {len(history) - 1})
    best_k: tuple[float, int] | None = None
    for k in picks:
        ok_k, v_k = _judge(ref, _concat([evaluate(history[k], s, cfg.check_runs) for s in check_seeds]), cfg,
                           ref_g, guarded(history[k], check_seeds))
        if ok_k and (best_k is None or v_k["check_relative_gain"] < best_k[0]):
            best_k = (v_k["check_relative_gain"], k)
    report["fallback_tried"] = len(picks)
    if best_k is None:
        log(f"[LOCAL-SEARCH] none of {len(picks)} intermediate plans passes the check: winner unchanged")
        return start, report
    k = best_k[1]
    ref_c = _concat([evaluate(start, s, cfg.check_runs) for s in confirm_seeds])
    ok_c, v_c = _judge(ref_c, _concat([evaluate(history[k], s, cfg.check_runs) for s in confirm_seeds]), cfg,
                       guarded(start, confirm_seeds), guarded(history[k], confirm_seeds))
    report.update(fallback_changes=k + 1, confirm_seeds=list(confirm_seeds),
                  confirm={key.replace("check_", ""): val for key, val in v_c.items()}, accepted=ok_c)
    log(f"[LOCAL-SEARCH] fallback: the plan after {k + 1} of {len(history)} changes, check dRMSE2 {100 * best_k[0]:+.1f} %; "
        f"confirmation dRMSE2 {100 * v_c['check_relative_gain']:+.1f} %, stops {v_c['check_stops'][0]} -> {v_c['check_stops'][1]}: "
        f"{'kept' if ok_c else 'refused, winner unchanged'}")
    return (history[k], report) if ok_c else (start, report)


def further_rounds(
    plan: dict[str, Any],
    report: dict[str, Any],
    rounds: int,
    evaluate: Callable[[dict[str, Any], int, int], Evaluation],
    n_layers: int,
    cfg: LocalSearchConfig,
    search_seed: int,
    check_seeds: tuple[int, ...],
    log: Callable[[str], None] = lambda _msg: None,
    confirm_seeds: tuple[int, ...] = (),
    evaluate_guard: Callable[[dict[str, Any], int, int], Evaluation] | None = None,
    layer_sensitivity: Callable[[dict[str, Any]], np.ndarray] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the stage again from the plan it accepted, up to `rounds` rounds in all; return (plan, report).

    `rounds` is `strat_local_search_rounds`; 1, the default, returns `plan` and `report` untouched. Round r searches,
    checks and confirms on seeds ROUND_SEED_STEP * (r - 1) further, so it is never judged on draws an earlier round was
    chosen on, and the chain stops at the first round the check refuses. `report` stays the first round's; the further
    ones are listed under its `rounds` key.

    Measured 2026-11-10 on the 48-layer dichroic, base seed 42 (reports/AUDIT_STRAT_top8_apparie_2026-11-10): rounds 2
    and 3 are kept, round 4 is refused; on 4 000 holdout draws per level the SEEL at +-0.005 goes 0.1556 -> 0.1522 ->
    0.1506 nm (paired z = -4.7 against the single search), no stop in 12 000 draws, about nine minutes a round.
    """
    current, last = plan, report
    for round_no in range(2, int(rounds) + 1):
        if not last["accepted"]:
            break
        shift = ROUND_SEED_STEP * (round_no - 1)
        log(f"[LOCAL-SEARCH] round {round_no}: from the accepted plan, seeds {shift} further")
        nxt, last = joint_local_search(current, evaluate, n_layers, cfg, search_seed + shift,
                                       tuple(s + shift for s in check_seeds), log,
                                       tuple(s + shift for s in confirm_seeds), evaluate_guard, layer_sensitivity)
        report.setdefault("rounds", []).append(last)
        if last["accepted"]:
            current = nxt
    return current, report


def _preselect(current: dict[str, Any], layer_candidates: list[tuple[str, dict[str, Any]]],
               evaluate: Callable[[dict[str, Any], int, int], Evaluation], cfg: LocalSearchConfig,
               search_seed: int) -> tuple[list[tuple[str, dict[str, Any]]], int]:
    """The `presel_keep` candidates with the lowest paired mean RMSE^2 at the nominal level on `presel_runs` draws, among those
    that add no stop there; (kept, evaluations spent). The full rule still decides on `search_runs` draws."""
    ref = evaluate(current, search_seed, cfg.presel_runs)
    scored = []
    for k, (_label, plan) in enumerate(layer_candidates):
        ev = evaluate(plan, search_seed, cfg.presel_runs)
        if stop_excess(ev, cfg) <= stop_excess(ref, cfg):
            scored.append((penalised_delta(ref, ev, cfg)[0], k))
    keep = sorted(k for _d, k in sorted(scored)[:cfg.presel_keep])
    return [layer_candidates[k] for k in keep], len(layer_candidates) + 1


def _judge(ref: Evaluation, new: Evaluation, cfg: LocalSearchConfig,
           ref_g: Evaluation | None = None, new_g: Evaluation | None = None) -> tuple[bool, dict[str, Any]]:
    """The check rule: no more stops, a paired gain beyond two standard errors, a P95 score not above the reference;
    with the guard evaluations, also no more stops and no higher P95 score under the configured corridor.
    With `accept_stops`, stops are counted beyond MAX_STOP_RATE only and the scores carry the stop factor."""
    def score(ev: Evaluation) -> float:
        return stop_factor(ev, cfg) * p95_score(ev)

    d, se = penalised_delta(ref, new, cfg)
    base = float(np.mean(ref[cfg.nominal_level][0][~ref[cfg.nominal_level][1]] ** 2))
    verdict = {"check_relative_gain": d / base if base > 0 else float("nan"),
               "check_relative_se": se / base if base > 0 else float("nan"),
               "check_stops": (stops(ref), stops(new)), "check_p95": (p95_score(ref), p95_score(new))}
    ok = bool(stop_excess(new, cfg) <= stop_excess(ref, cfg) and d < -2.0 * se and score(new) <= score(ref))
    if ref_g is not None and new_g is not None:
        verdict.update(check_guard_stops=(stops(ref_g), stops(new_g)), check_guard_p95=(p95_score(ref_g), p95_score(new_g)))
        ok = ok and stop_excess(new_g, cfg) <= stop_excess(ref_g, cfg) and score(new_g) <= score(ref_g)
    return ok, verdict


def nominal_level_index(params: dict[str, Any]) -> int:
    """Index of the nominal noise level (factor 1) in `robustness_noise_factors`, else the middle level."""
    from certus.core.certus_strat_robustness_noise import _parse_noise_factors

    factors = list(_parse_noise_factors(params.get("robustness_noise_factors", [0.5, 1.0, 2.0])))
    return factors.index(1.0) if 1.0 in factors else len(factors) // 2


def native_evaluator(
    params: dict[str, Any], p_thick_nominal: list[float], clues_at_wl: Any, full_dyn_grid: dict[str, Any], thickness: bool = False
) -> Callable[[dict[str, Any], int, int], Evaluation]:
    """evaluate(plan, seed, runs) through STRAT's own robustness task, set up as `run_final_simulation_block` does.

    With `thickness`, each level also carries the deposited thicknesses (draws x layers), for the index-guided pass."""
    from certus.core.certus_strat_robustness import (
        _attach_slit_profiles,
        _precompute_layer_index_matrix,
        _prepare_robustness_nominal_optics,
    )
    from certus.core.certus_strat_robustness_noise import _resolve_robustness_noise_levels
    from certus.core.certus_strat_robustness_task import _test_strategy_robustness_task
    from certus.utils.certus_exclusions import filter_params_for_gui
    from certus_physics import CRASH_SENTINEL_MIN

    nominal = list(p_thick_nominal)
    wl_arr, nH_arr, nL_arr, nSub_arr, T_nom = _prepare_robustness_nominal_optics(
        params=params, p_thick_nominal=nominal, opti_results={"clues_at_wl": clues_at_wl})
    matrix = _precompute_layer_index_matrix(nH_arr, nL_arr, len(nominal))
    levels = _resolve_robustness_noise_levels(params)
    logger = params["logger"]

    def evaluate(plan: dict[str, Any], seed: int, runs: int) -> Evaluation:
        seeded = dict(params)
        seeded["robustness_seed"] = int(seed)
        strategy = copy.deepcopy(plan)
        _attach_slit_profiles([strategy], nominal, seeded, logger)
        res = _test_strategy_robustness_task(strategy, 0, levels, int(runs), nominal, clues_at_wl, filter_params_for_gui(seeded),
                                             wl_arr, nH_arr, nL_arr, nSub_arr, T_nom, full_dyn_grid,
                                             compute_layer_profile=False, n_layers_matrix_precomp=matrix)
        if thickness:
            out: Evaluation = []
            for lv in res["results_per_noise"]:
                th = np.asarray(lv["thicknesses_all"], dtype=np.float64)
                out.append((np.asarray(lv["rmse_all"], dtype=np.float64), np.any(th > CRASH_SENTINEL_MIN, axis=1), th))
            return out
        return [(np.asarray(lv["rmse_all"], dtype=np.float64),
                 np.any(np.asarray(lv["thicknesses_all"], dtype=np.float64) > CRASH_SENTINEL_MIN, axis=1))
                for lv in res["results_per_noise"]]

    return evaluate
