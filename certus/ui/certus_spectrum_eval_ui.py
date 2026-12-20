# =============================================================================

# Shared spectral evaluation UI  CERTUS_DESIGN + CERTUS_RE

# =============================================================================

from __future__ import annotations

import logging
import time
from typing import Any, Literal

import numpy as np
import pyqtgraph as pg

from certus.core.certus_design_immersion import immersed_cfg_for
from certus.core.certus_design_worker_utils import design_substrate_thickness_nm
from certus.physics.certus_substrate_absorption import DEFAULT_SUBSTRATE_THICKNESS_NM
from certus.ui.certus_engine_messages import ENGINE_WAITING
from certus.ui.certus_ui import CertusTheme
from certus.utils.certus_copy_utils import copy_optimization_result

SpectrumEvalVariant = Literal["design", "re"]


#: Replaced `EvalWorker` threads, held until their native `finished` fires.
#:
#: 🔴 WHY A MODULE-LEVEL LIST AND NOT AN ATTRIBUTE. `spectrum_eval_start_worker` overwrites
#: `app.eval_worker`. If the previous evaluation is still running, that assignment drops its
#: last Python reference: the QThread is destroyed while running, and Qt answers with a
#: qFatal -- the process dies, the user loses the session without a message. Measured
#: 2026-09-26 on a minimal QThread: exit code 127. A list held by `app` would not help on the
#: `closeEvent` path, where `app` itself is destroyed. Same remedy as the spline mixin's
#: `_ORPHAN_WORKERS`.
_ORPHAN_EVAL_WORKERS: list = []


def _retain_until_finished(worker: Any) -> bool:
    """Keep `worker` alive until it finishes. Returns True if it was retained.

    🔑 THE RELEASE IS DRIVEN BY THE NATIVE `QThread.finished`, never by a custom signal: the
    thread's affinity is the GUI thread, so the connection is queued and `deleteLater` is only
    processed once `isFinished()` is true. A worker already finished needs nothing.
    """
    if worker is None:
        return False
    try:
        if not worker.isRunning():
            return False
    except RuntimeError:  # already destroyed on the C++ side
        return False

    _ORPHAN_EVAL_WORKERS.append(worker)
    worker.finished.connect(worker.deleteLater)
    worker.finished.connect(
        lambda w=worker: _ORPHAN_EVAL_WORKERS.remove(w) if w in _ORPHAN_EVAL_WORKERS else None
    )
    logging.warning(
        "[SPECTRUM_EVAL.start_worker] previous evaluation still running: it is retained until "
        "its finished() (%d retained). Its result is dropped -- the generation id filters it.",
        len(_ORPHAN_EVAL_WORKERS),
    )
    return True


def spectrum_eval_feedback(app: Any, message: str, level: str = "info") -> None:
    """Best-effort premium feedback for spectrum evaluation workflows."""
    try:
        from certus.ui.certus_ui_utils import show_status_feedback

        show_status_feedback(app, message, level, duration_ms=1200)
    except RuntimeError, AttributeError, TypeError, ValueError, ImportError:
        try:
            if hasattr(app, "status_label"):
                app.status_label.setText(message)
            if hasattr(app, "lbl_status"):
                app.lbl_status.setText(message)
        except RuntimeError, AttributeError, TypeError, ValueError:
            pass


def spectrum_eval_substrate_key(variant: SpectrumEvalVariant) -> str:

    return "Substrate"


def spectrum_eval_n_vis_points(app: Any, variant: SpectrumEvalVariant) -> int:

    if variant == "re" and getattr(app, "_re_loaded", False) and app.oblique_mode:
        return 1000

    return 2000


def spectrum_eval_settings_signature(cfg: dict[str, Any]) -> tuple:
    """Everything an evaluation depends on, except the thicknesses of the design being evaluated.

    Two evaluations with the same signature differ by their design only: their RMSE compare, and the better spectrum may
    be kept on screen. With another signature (backside, substrate or material index, targets, wavelength grid, back
    coating, RE index model) the previous "best" answers another question.
    """

    def _array(values: Any) -> tuple:
        arr = np.asarray(values if values is not None else [], dtype=np.float64).ravel()
        return (int(arr.size), arr.tobytes())

    def _target(tgt: Any) -> tuple:
        slots = getattr(type(tgt), "__slots__", None) or tuple(getattr(tgt, "__dict__", {}))
        return tuple((name, repr(getattr(tgt, name, None))) for name in slots)

    probe = np.asarray(cfg.get("wls_optim", []), dtype=np.float64).ravel()
    if probe.size == 0:
        probe = np.asarray(cfg.get("wls_vis", []), dtype=np.float64).ravel()

    def _material(mat: Any) -> tuple:
        if getattr(mat, "_is_tabular", False):
            return ("tabular", _array(np.asarray(mat.get_nk(probe)).view(np.float64)))
        return ("cauchy", repr(getattr(mat, "n4", None)), repr(getattr(mat, "n7", None)))

    return (
        str(cfg.get("variant", "")),
        bool(cfg.get("back", False)),
        bool(cfg.get("use_back_coat", False)),
        float(cfg.get("substrate_thickness_nm", DEFAULT_SUBSTRATE_THICKNESS_NM)),
        tuple(str(getattr(layer, "mat", "")) for layer in cfg.get("stack_back", []) or []),
        _array(cfg.get("ep_back")),
        tuple((str(name), _material(mat)) for name, mat in sorted(cfg.get("mats", {}).items())),
        bool(cfg.get("oblique_mode", False)),
        tuple(_target(t) for t in cfg.get("tgts", []) or []),
        tuple(_target(t) for t in cfg.get("oblique_tgts", []) or []),
        _array(cfg.get("wls_optim")),
        tuple(
            (key, _array(cfg[key]) if isinstance(cfg[key], np.ndarray) else repr(cfg[key]))
            for key in sorted(cfg)
            if key.startswith(("re_", "spline_")) or key in ("a_pct", "b_pct", "f_pct")
        ),
    )


def spectrum_eval_on_finished_prepare_display(
    app: Any,
    data: dict[str, Any],
    generation_id: int | None,
) -> dict[str, Any] | None:
    """

    Generation control (stale), RMSE snapshot, monotonic display policy.

    Returns ``None`` if the callback is obsolete (``_set_busy(False)`` already called).

    Otherwise returns ``data_for_display`` for the rest of ``_on_eval_finished``.

    """

    logging.info(
        "[SPECTRUM_EVAL._on_eval_finished] callback received | oblique=%s | generation_id=%s | current_generation=%s",
        data.get("oblique_mode", False),
        generation_id,
        getattr(app, "_current_eval_generation", None),
    )

    result_generation = data.get("eval_generation_id", generation_id)

    if result_generation != app._current_eval_generation:
        logging.debug(
            "[SPECTRUM_EVAL._on_eval_finished] ignored stale callback | result_gen=%s | current_gen=%s",
            result_generation,
            app._current_eval_generation,
        )

        app._set_busy(False)

        return None

    # The "best" spectrum belongs to the settings that produced it: it was shown again, with its RMSE, after the
    # backside, the substrate or the targets had changed (audit 2026-11-15, C-L6a). Other settings: start again.
    settings = getattr(app, "_current_eval_settings", None)
    if settings != getattr(app, "_best_eval_settings", None):
        app._best_eval_result = None
        app._best_eval_rmse = float("inf")
        app._best_eval_settings = settings

    incoming_rmse = data.get("rmse")

    incoming_rmse_valid = app._is_valid_rmse_value(incoming_rmse)

    if incoming_rmse_valid:
        app._store_best_eval_snapshot(data)

    data_for_display = data

    if (
        app._monotonic_visual_mode_enabled()
        and incoming_rmse_valid
        and app._best_eval_result is not None
        and incoming_rmse > app._best_eval_rmse + 1e-12
    ):
        ep_best_len = len(app._best_eval_result.get("ep", []))
        ep_incoming_len = len(data.get("ep", []))

        if ep_best_len != ep_incoming_len:
            logging.info(
                "[SPECTRUM_EVAL._on_eval_finished] skipped monotonic visual rollback due to architecture mismatch | "
                "incoming_layers=%d | best_layers=%d",
                ep_incoming_len,
                ep_best_len,
            )
        else:
            data_for_display = copy_optimization_result(app._best_eval_result)

            data_for_display["eval_generation_id"] = result_generation

            logging.info(
                "[SPECTRUM_EVAL._on_eval_finished] keeping best visual spectrum | incoming_rmse=%.6f | best_rmse=%.6f",
                incoming_rmse,
                app._best_eval_rmse,
            )

            try:
                ep_best = np.asarray(data_for_display.get("ep", []), dtype=float).flatten()

                if ep_best.size > 0:
                    app._update_qwot_from_ep(ep_best)

                    app._update_thickness_display()

                    app.ep_current = ep_best.copy()

                    app._use_exact_ep = True

            except (
                ValueError,
                TypeError,
                RuntimeError,
                AttributeError,
                KeyError,
                IndexError,
                FileNotFoundError,
            ) as _e_best_sync:
                logging.debug(
                    "[SPECTRUM_EVAL._on_eval_finished] silent failure syncing best_ep to UI: %s",
                    str(_e_best_sync),
                )

    return data_for_display


def spectrum_eval_run_preamble(app: Any, run_eval_cb: Any) -> bool:
    """

    Warmup gate + viz_stack. Returns False if caller must return (possibly rescheduled).

    """

    if not app._warmup_done:
        # Avoids double message if multiple evals are scheduled before warmup ends.

        if not getattr(app, "_spectrum_eval_jit_wait_logged", False):
            app.log(ENGINE_WAITING, "WARNING")

            app._spectrum_eval_jit_wait_logged = True

        from PyQt6.QtCore import QTimer

        QTimer.singleShot(500, run_eval_cb)

        return False

    if app.viz_stack.currentIndex() == 0:
        app.viz_stack.setCurrentIndex(1)

    return True


def overlapping_target_ranges(tgts: list[Any]) -> list[tuple[int, int, float, float]]:
    """Pairs of targets (row i, row j, from, to in nm) whose wavelength ranges overlap."""
    out = []
    for i, a in enumerate(tgts):
        for j in range(i + 1, len(tgts)):
            lo, hi = max(a.lmin, tgts[j].lmin), min(a.lmax, tgts[j].lmax)
            if lo <= hi:
                out.append((i + 1, j + 1, float(lo), float(hi)))
    return out


def _warn_overlapping_targets(app: Any, tgts: list[Any]) -> None:
    """In normal incidence, where two targets overlap the last row replaces the other, silently; the oblique path sums
    them. Said once per set of overlaps, as the owner decided (audit 2026-11-15, L1-m3); the cost is unchanged."""
    overlaps = overlapping_target_ranges(tgts)
    if overlaps and overlaps != getattr(app, "_warned_target_overlaps", None):
        detail = "; ".join(f"rows {i} and {j} on {lo:g}-{hi:g} nm" for i, j, lo, hi in overlaps)
        app.log(f"Targets overlap ({detail}): there, only the last row counts.", "WARNING")
    app._warned_target_overlaps = overlaps


def spectrum_eval_build_worker_cfg(
    app: Any,
    variant: SpectrumEvalVariant,
) -> dict[str, Any] | None:
    """

    Prepares the cfg dict for EvalWorker. Returns None if aborted (materials / targets).

    """

    from certus_physics import init_thickness

    mats = app._get_materials()

    sk = spectrum_eval_substrate_key(variant)

    if not mats:
        return None

    if sk not in mats:
        sk = "Substrate" if sk == "substrate" else "substrate"

    if sk not in mats:
        return None

    stack = app._get_front_stack()

    if app.oblique_mode:
        tgts = app._get_oblique_tgts()

    else:
        tgts = app._get_tgts()

    active = [t for t in tgts if t.valid()]

    if not active:
        return None

    if not app.oblique_mode:
        _warn_overlapping_targets(app, active)

    if getattr(app, "_use_exact_ep", False) and app.ep_current is not None and len(app.ep_current) == len(stack):
        ep = app.ep_current

        app._use_exact_ep = False

    else:
        ep = init_thickness(stack, app.l0_spin.value(), mats)

    lmin_display = app._calculate_wls_min_with_margin(active)

    lmax_display = app._calculate_wls_max_with_margin(active)

    n_vis = spectrum_eval_n_vis_points(app, variant)

    wls_vis = np.linspace(lmin_display, lmax_display, n_vis)

    wls_optim: Any = getattr(app, "_get_optim_wls", lambda: [])()
    n_optim = len(wls_optim) if wls_optim is not None else 0

    app.log(
        "[SPECTRUM_EVAL.build_worker_cfg] spectral evaluation prepared | "
        f"display_pts={n_vis:d} | display_range_nm=[{lmin_display:.0f},{lmax_display:.0f}] | "
        f"optim_pts={n_optim:d} | active_targets={len(active):d} | variant={variant}",
        "INFO",
    )
    spectrum_eval_feedback(
        app,
        f"[{variant.upper()}] evaluation prepared: {len(active)} active target(s)",
        "info",
    )

    cfg: dict[str, Any] = {
        "variant": variant,
        "mats": mats,
        "stack": stack,
        "ep": ep,
        "tgts": tgts if not app.oblique_mode else [],
        "oblique_mode": app.oblique_mode,
        "oblique_tgts": tgts if app.oblique_mode else [],
        "wls_vis": wls_vis,
        "wls_optim": wls_optim,
        "back": app.back_check.isChecked(),
        "l0": app.l0_spin.value(),
    }

    # Chantier 47: the displayed spectrum sees the substrate thickness of the window, as its runs do (its spin in mm;
    # a window without one: 1 mm).
    cfg["substrate_thickness_nm"] = design_substrate_thickness_nm(app)

    if variant == "design":
        from certus_physics import calc_spectrum_oblique_vectorized

        sb = app._get_back_stack()

        epb = init_thickness(sb, app.l0_spin.value(), mats) if sb else np.array([])

        cfg["stack_back"] = sb

        cfg["ep_back"] = epb

        cfg["use_back_coat"] = app.back_coat_check.isChecked()

        cfg["calc_oblique_func"] = calc_spectrum_oblique_vectorized if app.oblique_mode else None

    else:
        cfg["re_loaded"] = getattr(app, "_re_loaded", False)

        cfg["a_pct"] = getattr(app, "_re_opt_a_pct", 0.0)

        cfg["b_pct"] = getattr(app, "_re_opt_b_pct", 0.0)

        cfg["f_pct"] = getattr(app, "_re_opt_f_pct", 0.0)

        cfg["spline_dH"] = getattr(app, "_re_spline_dH", None)

        cfg["spline_dL"] = getattr(app, "_re_spline_dL", None)

        cfg["spline_lam2"] = getattr(app, "_re_spline_lam2_nm", None)

        cfg["re_envelope_scale"] = app._re_envelope_scale_from_gui()

        cfg["re_sub_cauchy_a0"] = getattr(app, "_re_sub_cauchy_a0", None)

        cfg["re_sub_cauchy_a1"] = getattr(app, "_re_sub_cauchy_a1", None)

        cfg["re_sub_cauchy_a2"] = getattr(app, "_re_sub_cauchy_a2", None)

        if getattr(app, "_re_p4_display_beam_active", False):
            ak = getattr(app, "_re_p4_display_ap_knots_deg", None)

            al = getattr(app, "_re_p4_display_ap_knots_nm", None)

            if ak is not None and al is not None:
                cfg["re_p4_display_beam"] = True

                cfg["re_p4_ap_knots_deg"] = np.asarray(ak, dtype=np.float64)

                cfg["re_p4_ap_knots_lam_nm"] = np.asarray(al, dtype=np.float64)

                cfg["re_beam_aperture_deg"] = float(app.cfg.get("re_beam_aperture_deg", 1.0))

    return cfg


def spectrum_eval_start_worker(app: Any, cfg: dict[str, Any], eval_start: float) -> None:

    from certus.workers.certus_spectral_workers import EvalWorker

    immersed_cfg = immersed_cfg_for(app, cfg)  # immersed medium: shown at the true wavelengths
    if immersed_cfg is None:
        return
    cfg = immersed_cfg

    app._current_eval_generation += 1

    eval_generation_id = app._current_eval_generation

    cfg["eval_generation_id"] = eval_generation_id

    app._current_eval_settings = spectrum_eval_settings_signature(cfg)
    variant = cfg.get("variant", "design")

    logging.info(
        "[SPECTRUM_EVAL.start_worker] creating EvalWorker | setup_ms=%.1f | variant=%s | generation_id=%s",
        (time.time() - eval_start) * 1000,
        variant,
        eval_generation_id,
    )

    app._set_busy(True)

    # The previous evaluation may still be running: retain it before the assignment below
    # drops its last reference (see `_retain_until_finished`).
    _retain_until_finished(getattr(app, "eval_worker", None))

    app.eval_worker = EvalWorker(cfg)

    def _on_eval_done(data: object, gen: int = eval_generation_id) -> None:
        app._on_eval_finished(data, gen)

    def _on_eval_err(e: object, gen: int = eval_generation_id) -> None:
        app._on_error(e, gen)

    app.eval_worker.signals.finished.connect(_on_eval_done)
    spectrum_eval_feedback(app, f"Evaluation running ({variant})…", "info")

    app.eval_worker.signals.error.connect(_on_eval_err)

    logging.info(
        "[SPECTRUM_EVAL.start_worker] starting EvalWorker thread | variant=%s | generation_id=%s",
        variant,
        eval_generation_id,
    )

    app.eval_worker.start()

    logging.info(
        "[SPECTRUM_EVAL.start_worker] EvalWorker started | variant=%s | generation_id=%s",
        variant,
        eval_generation_id,
    )


def spectrum_eval_plot_curves(
    app: Any,
    *,
    data_for_display: dict[str, Any],
    plot_targets: list,
    res_vis: dict,
    res_optim: dict,
    oblique_mode: bool,
) -> None:
    """Cleans up spectrum widgets and plots oblique curves or transmission + optimization points."""

    for plot_widget in plot_targets:
        items_to_keep = [
            getattr(plot_widget, attr) for attr in ["vLine", "hLine", "info_label"] if hasattr(plot_widget, attr)
        ]

        for item in plot_widget.plotItem.items[:]:
            if item not in items_to_keep:
                plot_widget.removeItem(item)

    if oblique_mode:
        spectra_vis = data_for_display.get("spectra_vis", {})

        oblique_tgts = app._get_oblique_tgts()

        if not hasattr(app, "_oblique_spectrum_colors"):
            app._oblique_spectrum_colors = {}

        else:
            app._oblique_spectrum_colors.clear()

        _seen_spec = set()

        _tgts_for_curves = []

        for _t in oblique_tgts:
            if not _t.valid():
                continue

            _k = (round(_t.angle, 3), _t.pol, _t.target_type)

            if _k not in _seen_spec:
                _seen_spec.add(_k)

                _tgts_for_curves.append(_t)

        for tgt in _tgts_for_curves:
            if not tgt.valid():
                continue

            spec_key = (tgt.angle, tgt.pol, bool(getattr(tgt, "include_backside", True)))

            if spec_key in spectra_vis:
                if tgt.target_type not in spectra_vis[spec_key]:
                    app.log(
                        f"Error: Target type {tgt.target_type} not found in spectrum for angle={tgt.angle}, pol={tgt.pol}",
                        "ERROR",
                    )

                    continue

                spectrum = spectra_vis[spec_key][tgt.target_type]

                if tgt.target_type == "R":
                    color = "#dc2626"

                else:
                    color = "#2563eb"

                tgt_id = (tgt.angle, tgt.pol, tgt.target_type, tgt.lmin, tgt.lmax)

                app._oblique_spectrum_colors[tgt_id] = color

                label = f"{tgt.target_type}{tgt.pol} ({tgt.angle})"

                assert tgt.target_type in ("R", "T"), f"Invalid target type: {tgt.target_type}"

                assert tgt.pol in ("s", "p"), f"Invalid polarization: {tgt.pol}"

                assert 0 <= tgt.angle <= 90, f"Invalid angle: {tgt.angle}"

                for plot_widget in plot_targets:
                    plot_widget.plot(
                        res_vis["l"],
                        spectrum,
                        pen=pg.mkPen(color, width=2.5),
                        name=label,
                    )

            else:
                app.log(
                    f"Error: No spectrum calculated for angle={tgt.angle}, pol={tgt.pol}. Target: {tgt.target_type}{tgt.pol}. Cannot display.",
                    "ERROR",
                )

    else:
        for plot_widget in plot_targets:
            plot_widget.plot(
                res_vis["l"],
                res_vis["Ts"],
                pen=pg.mkPen(CertusTheme.PRIMARY, width=2.5),
                name="Transmission",
            )

        if len(res_optim["l"]) > 0 and not oblique_mode:
            wls_optim = res_optim["l"]

            Ts_optim = res_optim["Ts"]

            active_tgts = [t for t in app._get_tgts() if t.valid()]

            if active_tgts:
                mask = np.zeros(len(wls_optim), dtype=bool)

                for t in active_tgts:
                    mask |= (wls_optim >= t.lmin) & (wls_optim <= t.lmax)

                wls_filtered = wls_optim[mask]

                Ts_filtered = Ts_optim[mask]

                if len(wls_filtered) > 0:
                    for plot_widget in plot_targets:
                        plot_widget.plot(
                            wls_filtered,
                            Ts_filtered,
                            pen=None,
                            symbol="o",
                            symbolSize=5,
                            symbolBrush=CertusTheme.ERROR,
                            name="Optim Points",
                        )

    wls_for_targets = res_optim["l"] if len(res_optim["l"]) > 0 else res_vis["l"]

    app._rebuild_target_scatter(wls_for_targets, oblique_mode)


def spectrum_eval_apply_axes_legend_scale(
    app: Any,
    *,
    res_vis: dict,
    oblique_mode: bool,
) -> None:
    """Legend, Y/X scales of the main spectrum plot."""

    if oblique_mode:
        app.spectrum_plot.plotItem.setLabel("left", "R / T", color="black", size="12pt")

    else:
        app.spectrum_plot.plotItem.setLabel("left", "Transmission", color="black", size="12pt")

    if not hasattr(app.spectrum_plot.plotItem, "_legend"):
        app.spectrum_plot.plotItem.addLegend(offset=(10, 10))

    elif not app.spectrum_plot.plotItem._legend.isVisible():
        app.spectrum_plot.plotItem._legend.setVisible(True)

    app._update_spectrum_y_scale()

    if len(res_vis.get("l", [])) == 0:
        app.spectrum_plot.setXRange(200, 3000, 0)
