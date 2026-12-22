"""Live workers of STRAT: statistics consumer, live feed, plot rendering, and the choices published while a run goes on."""

import logging
import queue
import time
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot


def _resolve_injected_strategies(params: Any) -> list[dict[str, Any]]:
    """Plans handed to the search from outside, poured into `inherited_strategies`.

    WHY THIS EXISTS, AND WHAT IT DECIDES. On `r75x2` at 2 nm, seed 77 finds 547 depositable
    strategies and seed 42 finds none on 1617. Four search levers have been tried against that
    zero -- ELITE cap raised to 480, five-seed screening union, the confidence-bounded crash
    gate, the Rate tail -- and all four returned zero. One question has therefore not moved for
    two days, and no search lever can answer it:

        DOES THE HEALTHY REGION EXIST AT SEED 42 AT ALL?

    The 12 best plans of seed 77 are on disk with their wavelengths, and their export is
    verified exact -- 12/12 matched to the reference artifact by block signature. Handing them
    to seed 42 and letting the PRODUCTION path score them answers it directly:

        they hold      ->  the region exists, and what is missing is the SEARCH
        they crash     ->  the 0.5692 is proper to its own realisation, and chasing it at
                           seed 42 is chasing a mirage. Better to know than to keep paying.

    HOW, AND WHY NOT A RECONSTRUCTED CONTEXT. `probe_renoter.py` tried to answer this by
    capturing a pre-calculation context and calling the kernel again. It has never reproduced
    its own fixed point, and its failure is still unlocated -- six candidate causes eliminated
    on 2026-08-20 and none found. So this takes the opposite route: the plans enter through
    `inherited_strategies`, a channel that already exists, is already tested, and is already
    the one the pipeline uses to carry strategies from one block count to the next. They are
    filtered on `n_blocks == n_blk`, contract-checked, screened and scored by exactly the code
    every other candidate goes through. There is no second path to be wrong about.

    ACCEPTS a list of plans, or a PATH to a JSON file holding one -- the artefacts of this
    repository already carry that shape (`reports/plans/*.json`, a list of `{nom, blocs}`).
    Both `blocs` and `blocks` are read, and `n_blocks` is derived rather than trusted: a plan
    whose declared count disagrees with its block list would be silently dropped by the
    contract check downstream, which is the hardest kind of loss to notice.

    INERT BY DEFAULT: absent or empty gives an empty list, so the caller adds nothing and the
    path is the one from before, bit for bit.
    """
    try:
        raw = params.get("injected_strategies")
    except AttributeError:
        return []
    if raw is None or raw == "" or raw == []:
        return []

    plans: Any = raw
    if isinstance(raw, str):
        chemin = Path(raw)
        if not chemin.is_absolute():
            chemin = Path(__file__).resolve().parents[2] / raw
        if not chemin.is_file():
            # 🔴 A MISSING FILE RAISES, it does not keep quiet. A silently empty injection
            # would return a run that looks exactly like a run without injection, and one
            # would conclude "the plans crash" while none was evaluated.
            raise FileNotFoundError(f"injected_strategies : {chemin} est introuvable")
        import json

        brut = json.loads(chemin.read_text(encoding="utf-8"))
        plans = brut.get("plans", brut) if isinstance(brut, dict) else brut

    if not isinstance(plans, (list, tuple)):
        raise TypeError(f"injected_strategies : attendu une liste, vu {type(plans).__name__}")

    from certus.core.certus_strat_consensus import _inherited_by_children  # the keys the children of ELITE keep
    out: list[dict[str, Any]] = []
    for i, plan in enumerate(plans):
        if not isinstance(plan, dict):
            continue
        blocs = plan.get("blocks") or plan.get("blocs") or []
        propres = []
        for b in blocs:
            if not isinstance(b, dict):
                continue
            wl = b.get("wavelength", b.get("wl"))
            if wl is None or "start" not in b or "end" not in b:
                continue
            propres.append({"start": int(b["start"]), "end": int(b["end"]), "wavelength": float(wl)})
        if not propres:
            continue
        nom = str(plan.get("nom") or plan.get("origin") or f"plan_{i}")
        out.append({
            "strategy_id": 9_500_000 + i,
            "n_blocks": len(propres),          # derived, never taken from the file
            "blocks": propres,
            "origin": f"INJECTED({nom})",
            "avg_cost": float("inf"),
            "total_cost": float("inf"),
            **_inherited_by_children(plan),  # Rate layers, slit, testglass swaps: scored as handed over, not as pure optics
        })
    return out


def _resolve_screen_seeds(params: Any) -> list[int]:
    """The seeds the SCREENING runs at. Absent or single -> the historical path, bit for bit.

    WHY THE SCREENING AND NOT SOMEWHERE ELSE. Measured 2026-08-21 on `r75x2` at 2 nm, `deep`:
    comparing the two seeds' populations by exact plan signature, block count by block count,
    there is NO common prefix at all --

        n_blocks      1      2-6     7-10    11-15
        in common  46.7 %   7.4 %   ~1 %      0 %

    At block count 1, where no strategy is inherited yet, HALF the population already differs.
    Walking the pipeline, only one stage upstream of that is stochastic: this screening, whose
    survivors become the next block count's `inherited_strategies` and ELITE's parents. Phase A
    is measured identical across seeds, the DP and the mining are deterministic given the cost
    map, and ELITE's own generation is deterministic too -- it enumerates a sorted neighbourhood.

        The realisation decides WHICH STRATEGIES EXIST, and it decides it here.

    SO THE UNION OF K SCREENINGS IS NOT A SHORTCUT, IT IS THE REPAIR. The project owner,
    2026-08-21: "even if the production code is slowed down, it will be a huge gain to include
    diverse strategies coming from several seeds."

    AND IT NEVER COMPARES SCORES ACROSS SEEDS. The union carries PLANS; the mandatory full pass
    downstream rescores every one of them on the run's own seed. This is the project's invariant
    -- the realisation serves to SCORE, never to CHOOSE -- applied to the seed axis.

    Accepts `screen_seed_list` as a list, or as a comma-separated string, which is how the JSON
    configurations already carry `consensus_seed_list`. Duplicates are dropped and order is
    preserved: it is the order the log reports, and a reader must be able to follow it.
    """
    try:
        raw = params.get("screen_seed_list")
    except AttributeError:
        raw = None
    if raw is None or raw == "" or raw == []:
        return []
    if isinstance(raw, str):
        morceaux = [m.strip() for m in raw.replace(";", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        morceaux = [str(m).strip() for m in raw]
    else:
        morceaux = [str(raw).strip()]
    out: list[int] = []
    for m in morceaux:
        if not m:
            continue
        try:
            v = int(float(m))
        except (TypeError, ValueError):
            continue
        if v not in out:
            out.append(v)
    return out


def _publish_best_strategy(n_blk, logger, live_queue, final_results):
    """Find the most robust of the final results, log it, and put it on the live queue so the window can show it before the block count is finished; return it."""
    best_final = None
    if final_results:
        best_final = min(final_results, key=lambda x: x["robustness_score"])
        logger.info(
            f"[Block {n_blk}] Best strategy ready: RMSE={best_final['robustness_score']:.5f} "
                f"blocks={len(best_final.get('strategy', {}).get('blocks', []))}"
        )

    if live_queue and best_final:
        try:
            logger.debug(
                f"[DEBUG-WORKER] [Block {n_blk}] Putting best strategy into live_queue. Robustness: {best_final['robustness_score']:.5f}"
            )
            live_queue.put(
                {
                    "strategy": best_final["strategy"],
                    "robustness_score": best_final["robustness_score"],
                    "n_blk": n_blk,
                    "block_number": n_blk,
                }
            )
            logger.debug(f"[DEBUG-WORKER] [Block {n_blk}] Successfully put strategy into live_queue.")

        except Exception as e:
            logger.error(f"[Worker {n_blk}] Failed to put into live_queue: {e}", exc_info=True)
    else:
        logger.debug(
            f"[DEBUG-WORKER] [Block {n_blk}] Skipped putting into live_queue. live_queue exists: {live_queue is not None}, final_results length: {len(final_results) if final_results else 0}"
        )
    return best_final


class StatsConsumerWorker(QObject):
    """Asynchronous stats queue consumer to avoid raw threading signal emission"""

    finished = pyqtSignal()  # type: ignore[call-arg]
    update_stats = pyqtSignal(str, int)  # type: ignore[call-arg]

    def __init__(self, stats_queue) -> None:
        super().__init__()
        self.stats_queue = stats_queue
        self.is_running = True

    def run(self) -> None:
        import queue

        while self.is_running:
            try:
                item = self.stats_queue.get(timeout=0.1)
                if item is None:
                    break
                counter_type, increment = item
                self.update_stats.emit(counter_type, increment)
            except queue.Empty:
                continue
            except BrokenPipeError, OSError, ValueError:
                break
        self.finished.emit()


class LiveFeedMonitor(QObject):
    """Qt-backed monitor that polls ``live_preview_queue`` for live preview updates.

    Thread model
    ------------
    This object is created on the **main/worker thread**, then moved to its own
    ``QThread`` via ``moveToThread`` before ``start()`` is called::

        self.monitor_thread = QThread()
        self.monitor_worker = LiveFeedMonitor(...)
        self.monitor_worker.moveToThread(self.monitor_thread)
        self.monitor_thread.started.connect(self.monitor_worker.start)
        self.monitor_thread.start()

    Critical invariant — QTimer must be created in ``start()``, NOT ``__init__``
    ---------------------------------------------------------------------------
    BUG HISTORY: When ``QTimer(self)`` was instantiated inside ``__init__``, it
    was created in the calling (main) thread's event loop.  After ``moveToThread``
    the object lives in ``monitor_thread`` but the timer kept dispatching to the
    wrong event loop, causing silent mis-firing and Qt thread-affinity warnings.
    RULE: Always create ``QTimer`` (and any other Qt event-loop objects) **inside
    the slot/method that runs in the target thread** — here ``start()``.
    ``__init__`` must only set ``self._timer = None`` as a sentinel.

    Object lifetime — strong reference on the parent
    ------------------------------------------------
    BUG HISTORY: Assigning the monitor to a local variable instead of
    ``self.monitor_worker`` let Python's garbage collector destroy it while the
    QThread was still running, crashing Qt.
    RULE: Always store as ``self.monitor_worker = LiveFeedMonitor(...)`` on the
    owning ``WorkerThread``.  The companion ``self.monitor_thread`` must be stored
    the same way.

    Queue type — ``queue.Queue``, NOT ``multiprocessing.Queue``
    -----------------------------------------------------------
    BUG HISTORY: Using ``multiprocessing.Queue`` with a ``ThreadPoolExecutor``
    caused hangs because ``multiprocessing.Queue.get_nowait`` uses OS-level pipes
    that behave differently inside threads versus processes.
    RULE: Use ``queue.Queue`` (stdlib threading queue) whenever workers run as
    **threads** (``ThreadPoolExecutor``).  Only switch to ``multiprocessing.Queue``
    if the pool is ``ProcessPoolExecutor``.
    """

    finished = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, live_preview_queue, signals, p_thick_nominal, clues_at_wl) -> None:
        super().__init__()
        self.live_preview_queue = live_preview_queue
        self.signals = signals
        self.p_thick_nominal = p_thick_nominal
        self.clues_at_wl = clues_at_wl
        self._timer: QTimer | None = None
        self._last_update = 0.0
        self._last_full_package = None
        self._latest_item = None

    def start(self) -> None:
        logging.getLogger("CERTUS").debug("[DEBUG-MONITOR] LiveFeedMonitor started.")
        # GUARD RAIL — QTimer must only be instantiated in the target QThread context (here start()),
        # never in __init__, otherwise it maps to the spawning main GUI thread's event loop.
        # Ensure thread affinity of self matches the executing thread.
        assert self.thread() == QThread.currentThread(), (
            "CERTUS-STRAT-E-THREAD-AFFINITY: LiveFeedMonitor must be started within its own thread context. "
            "Verify that moveToThread(monitor_thread) was called before invoking start()."
        )
        # SAFETY — QTimer created here, in the thread that owns self (post-moveToThread)
        # Creating QTimer in __init__ would bind it to the spawning thread's event loop,
        # not to monitor_thread, causing silent mis-firing (bug fixed 2026-05-27).
        if self._timer is None:
            self._timer = QTimer(self)
            self._timer.setInterval(50)
            self._timer.timeout.connect(self._poll)
        self._timer.start()

    @pyqtSlot()
    def stop(self) -> None:
        logging.getLogger("CERTUS").debug("[DEBUG-MONITOR] LiveFeedMonitor stop requested.")
        if self._timer is not None:
            self._timer.stop()
        self.finished.emit()

    def _poll(self) -> None:
        try:
            try:
                while True:
                    got = self.live_preview_queue.get_nowait()
                    if got is not None:
                        if got == "STOP":
                            logging.getLogger("CERTUS").debug("[DEBUG-MONITOR] LiveFeedMonitor poll received STOP.")
                            self.stop()
                            return
                        self._latest_item = got
            except queue.Empty, IndexError, AttributeError:
                pass
            except BrokenPipeError, OSError:
                logging.getLogger("CERTUS").debug("Silenced exception in %s", __name__, exc_info=True)

            now = time.time()
            if self._latest_item is not None and (now - self._last_update > 0.4):
                item = self._latest_item
                full_package = {
                    "strategy": item["strategy"],
                    "robustness_score": item["robustness_score"],
                    "n_blk": item.get("n_blk"),
                    "block_number": item.get("block_number"),
                    "p_thick_nominal": self.p_thick_nominal,
                    "clues_at_wl": self.clues_at_wl,
                }
                logging.getLogger("CERTUS").debug(
                    f"[DEBUG-MONITOR] Emitting update_live_growth for block {full_package.get('n_blk')}. robustness: {item['robustness_score']:.5f}"
                )
                self.signals.update_live_growth.emit(full_package)
                self._last_update = now
                self._latest_item = None
        except Exception as e:
            logging.error(f"[MonitorThread] Error: {e}", exc_info=True)
            self.stop()


class PlotRenderWorker(QObject):
    finished = pyqtSignal(bytes, str)  # type: ignore[call-arg]

    error = pyqtSignal(str)  # type: ignore[call-arg]

    def __init__(self, fig, width, height, plot_hash) -> None:

        super().__init__()

        self.fig = fig

        self.width = width

        self.height = height

        self.plot_hash = plot_hash

    def run(self) -> None:

        try:
            img_bytes = self.fig.to_image(format="png", scale=2.0, width=self.width, height=self.height)

            self.finished.emit(img_bytes, self.plot_hash)

        except Exception as e:
            self.error.emit(str(e))
