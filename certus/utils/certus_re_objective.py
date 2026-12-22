"""RE: spectrum of a measurement configuration, index correction, objective and its diagnostics (moved out of certus_re_helpers.py)."""

from __future__ import annotations

from certus.core.certus_core import NUMERICAL_FAULT_EXCEPTIONS
from certus.core.certus_re_worker_utils import re_objective_wls_weight_log_trap, re_ranking_combined_rmse
from certus.physics.certus_substrate_absorption import DEFAULT_SUBSTRATE_THICKNESS_NM
from certus.utils.certus_re_config import RE_GUI_DEFAULT_BEAM_APERTURE_DEG, RE_SPLINE_CORREC_KINDS
from certus.utils.certus_re_math import (
    RE_SPLINE_KNOTS_NM,
    RE_SPLINE_N_KNOTS,
    RE_SPLINE_NODE2_DEFAULT_NM,
    Any,
    _re_deadzone_excess_abs,
    _re_p4_band_ap_deg,
    _re_p4_chromatic_band_masks,
    _re_p4_effective_half_width_deg,
    logging,
    np,
    re,
    re_apply_re_index_model,
    re_interp_delta_knots_clamped,
    re_knots_wavelengths,
)
from certus_physics import calc_spectrum_oblique_backside_vectorized, calc_spectrum_oblique_vectorized


def _re_apply_correc(
    n_layers_nominal: np.ndarray,
    n_sub_nominal: np.ndarray,
    *,
    is_H: np.ndarray,
    is_L: np.ndarray,
    wls: np.ndarray,
    lambda_ref: float,
    correc: tuple,
    re_env_s: float = 1.0,
    env_cache: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Dispatch a correc-tuple to `re_apply_re_index_model`.

    *correc* is either ``("pct", a, b, f)`` for legacy drift-percent model,

    or ``("spline", dH_knots, dL_knots, lam_node2_nm)`` for cubic-spline DeltaRe,

    or ``("spline_cached", dH_knots, dL_knots, lam_node2_nm, B_matrix, env_wls)``

    for zero-allocation vectorised B-spline mapping,

    or ``("spline_cached_sub3", ..., tk_w, a0, a1, a2)`` / ``("spline_sub3", ..., a0, a1, a2)``

    for phase 2b (Cauchy substrate + tube; see RE_SUB_CAUCHY_* constants).

    """

    if correc[0] == "pct":
        return re_apply_re_index_model(
            n_layers_nominal,
            n_sub_nominal,
            is_H=is_H,
            is_L=is_L,
            wls_nm=wls,
            lambda_ref_nm=lambda_ref,
            a_pct=float(correc[1]),
            b_pct=float(correc[2]),
            f_pct=float(correc[3]),
            spline_dH=None,
            spline_dL=None,
            re_envelope_scale=re_env_s,
        )

    # Spline variants

    dh = np.asarray(correc[1], dtype=np.float64).ravel()

    dl = np.asarray(correc[2], dtype=np.float64).ravel()

    lam_spl = float(correc[3]) if len(correc) > 3 else float(RE_SPLINE_NODE2_DEFAULT_NM)

    B_mat = None

    env_wls_cached = env_cache

    sub_c = None

    if correc[0] in ("spline_cached", "spline_cached_sub3"):
        B_mat = correc[4]

        env_wls_cached = correc[5]

    if correc[0] == "spline_cached_sub3":
        sub_c = (float(correc[7]), float(correc[8]), float(correc[9]))

    elif correc[0] == "spline_sub3":
        if len(correc) >= 8 and isinstance(correc[4], np.ndarray):
            sub_c = (float(correc[5]), float(correc[6]), float(correc[7]))

        else:
            sub_c = (float(correc[4]), float(correc[5]), float(correc[6]))

    return re_apply_re_index_model(
        n_layers_nominal,
        n_sub_nominal,
        is_H=is_H,
        is_L=is_L,
        wls_nm=wls,
        lambda_ref_nm=lambda_ref,
        a_pct=0.0,
        b_pct=0.0,
        f_pct=0.0,
        spline_dH=dh,
        spline_dL=dl,
        spline_lam_node2_nm=lam_spl,
        re_envelope_scale=re_env_s,
        re_envelope_at_wls=env_wls_cached,
        spline_basis_matrix=B_mat,
        sub_cauchy_theta=sub_c,
    )


def _re_correc_to_nk_preview_payload(correc: tuple) -> dict[str, Any]:
    """Extract DeltaRe (knots), lambda₂ and Cauchy substrate from *correc* for the live n(lambda) tab."""

    out: dict[str, Any] = {
        "re_nk_preview_dH": None,
        "re_nk_preview_dL": None,
        "re_nk_preview_lam2": None,
        "re_nk_preview_sub012": None,
    }

    if not correc:
        return out

    tag = correc[0]

    if tag == "pct":
        return out

    if tag not in (
        "spline",
        "spline_cached",
        "spline_sub3",
        "spline_cached_sub3",
    ):
        return out

    dh = np.asarray(correc[1], dtype=np.float64).ravel()

    dl = np.asarray(correc[2], dtype=np.float64).ravel()

    lam = float(correc[3]) if len(correc) > 3 else float(RE_SPLINE_NODE2_DEFAULT_NM)

    out["re_nk_preview_dH"] = dh.tolist()

    out["re_nk_preview_dL"] = dl.tolist()

    out["re_nk_preview_lam2"] = lam

    if tag == "spline_cached_sub3" and len(correc) >= 10:
        out["re_nk_preview_sub012"] = [
            float(correc[7]),
            float(correc[8]),
            float(correc[9]),
        ]

    elif tag == "spline_sub3":
        if len(correc) >= 8 and isinstance(correc[4], np.ndarray):
            out["re_nk_preview_sub012"] = [
                float(correc[5]),
                float(correc[6]),
                float(correc[7]),
            ]

        elif len(correc) >= 7:
            out["re_nk_preview_sub012"] = [
                float(correc[4]),
                float(correc[5]),
                float(correc[6]),
            ]

    return out


def _re_calc_spectrum_for_config(
    wls: np.ndarray,
    n_layers_T: np.ndarray,
    ep: np.ndarray,
    n_sub: np.ndarray,
    angle: float,
    pol: str,
    include_backside: bool,
    phase4_average: bool = False,
    beam_aperture: float = 1.0,
    beam_aperture_knots_deg: np.ndarray | None = None,
    beam_aperture_knots_lam_nm: np.ndarray | None = None,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute (R, T) for one physical config (angle × pol × backside model).

    RE does not model a rear stack: plate with or without a substrate rear-face

    (Fresnel) model, never an explicit rear coating.

    * ``include_backside``  semi-infinite (front only) vs inconsistent plate,

    * ``pol``  ``"s"`` / ``"p"`` / ``"Avg"`` (mean of s and p).

     * Phase 4 (``phase4_average``) - for incidence >= 10 deg: average of two angles

      ``theta +/- h`` with ``h`` = effective half-width from total beam width ``ap`` (deg);

      ``h`` is reduced so ``theta +/- h`` stays inside (0, 90) deg. If ``beam_aperture_knots_*``

      are set, ``ap(lambda)`` is **stepwise constant** between lambda knots (midpoints between

      consecutive sorted lambda); the ap per knot are independent (no monotonicity enforced).

      The fast path groups lambda by band and takes the knot ap value at the **mean lambda** of the band.

    """

    def _one_w(wl_s: np.ndarray, nlay_s: np.ndarray, nsub_s: np.ndarray, is_s: bool, a: float):

        p = "s" if is_s else "p"

        if not include_backside:
            return calc_spectrum_oblique_vectorized(wl_s, nlay_s, ep, nsub_s, a, p)

        return calc_spectrum_oblique_backside_vectorized(wl_s, nlay_s, ep, nsub_s, a, p, substrate_thickness_nm)

    def _one(is_s: bool, a: float) -> tuple[np.ndarray, np.ndarray]:

        return _one_w(wls, n_layers_T, n_sub, is_s, a)

    def _eval_angle_w(wl_s, nlay_s, nsub_s, a: float):

        pl = str(pol).lower()

        if pl == "avg":
            Rs, Ts = _one_w(wl_s, nlay_s, nsub_s, True, a)

            Rp, Tp = _one_w(wl_s, nlay_s, nsub_s, False, a)

            return (Rs + Rp) * 0.5, (Ts + Tp) * 0.5

        return _one_w(wl_s, nlay_s, nsub_s, pl == "s", a)

    def _eval_angle(a: float):

        return _eval_angle_w(wls, n_layers_T, n_sub, a)

    if phase4_average and angle >= 10.0:
        ak = None if beam_aperture_knots_deg is None else np.asarray(beam_aperture_knots_deg, dtype=np.float64).ravel()

        lk = (
            None
            if beam_aperture_knots_lam_nm is None
            else np.asarray(beam_aperture_knots_lam_nm, dtype=np.float64).ravel()
        )

        if ak is not None and lk is not None and ak.size >= 2 and lk.size >= 2 and ak.size == lk.size:
            n = int(wls.size)

            R_acc = np.zeros(n, dtype=np.float64)

            T_acc = np.zeros(n, dtype=np.float64)

            masks = _re_p4_chromatic_band_masks(wls, lk)

            for m in masks:
                if not np.any(m):
                    continue

                lam_c = float(np.mean(wls[m]))

                ap_b = _re_p4_band_ap_deg(lk, ak, lam_c)

                h = _re_p4_effective_half_width_deg(angle, ap_b)

                nl = n_layers_T[m, :]

                ns = n_sub[m]

                ws = wls[m]

                if h <= 0.0:
                    R0, T0 = _eval_angle_w(ws, nl, ns, angle)

                    R_acc[m] = R0

                    T_acc[m] = T0

                else:
                    R1, T1 = _eval_angle_w(ws, nl, ns, angle - h)

                    R2, T2 = _eval_angle_w(ws, nl, ns, angle + h)

                    R_acc[m] = 0.5 * (R1 + R2)

                    T_acc[m] = 0.5 * (T1 + T2)

            return R_acc, T_acc

        h = _re_p4_effective_half_width_deg(angle, beam_aperture)

        if h <= 0.0:
            return _eval_angle(angle)

        R1, T1 = _eval_angle(angle - h)

        R2, T2 = _eval_angle(angle + h)

        return 0.5 * (R1 + R2), 0.5 * (T1 + T2)

    return _eval_angle(angle)


def _re_p4_kwargs_from_opt_result(best_r: dict, cfg: dict) -> dict[str, Any]:
    """If *best_r* contains phase-4 knots, returns kwargs to align theory/RMSE with the beam fit."""

    _ak = best_r.get("re_p4_beam_ap_knots_deg")

    _nm = best_r.get("re_p4_beam_ap_knots_nm")

    if _ak is None or _nm is None:
        return {}

    ak = np.asarray(_ak, dtype=np.float64).ravel()

    nm = np.asarray(_nm, dtype=np.float64).ravel()

    n = int(min(ak.size, nm.size))

    if n < 2:
        return {}

    ap = float(
        best_r.get(
            "re_p4_aperture_deg",
            cfg.get("re_beam_aperture_deg", RE_GUI_DEFAULT_BEAM_APERTURE_DEG),
        )
    )

    return {
        "phase4_average": True,
        "beam_aperture": ap,
        "beam_aperture_knots_deg": np.ascontiguousarray(ak[:n]),
        "beam_aperture_knots_lam_nm": np.ascontiguousarray(nm[:n]),
    }


def _re_oblique_config_groups(tgts: list) -> dict:

    from collections import defaultdict

    g: dict = defaultdict(list)

    for tgt in tgts:
        if not getattr(tgt, "on", True):
            continue

        g[(tgt.angle, tgt.pol, tgt.include_backside)].append(tgt)

    return g


def _re_rmse_oblique_weighted(
    ep: np.ndarray,
    n_layers_T: np.ndarray,
    n_sub: np.ndarray,
    wls: np.ndarray,
    tgts: list,
    *,
    phase4_average: bool = False,
    beam_aperture: float = 1.0,
    beam_aperture_knots_deg: np.ndarray | None = None,
    beam_aperture_knots_lam_nm: np.ndarray | None = None,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> float:
    """RE RMSE (Deltaln(lambda) trapezoidal weighting, same aggregation as the TRF least-squares objective)."""

    wt_lambda = re_objective_wls_weight_log_trap(wls)

    total_err = 0.0

    total_w = 0.0

    for (angle, pol, include_backside), tgt_list in _re_oblique_config_groups(tgts).items():
        R_c, T_c = _re_calc_spectrum_for_config(
            wls,
            n_layers_T,
            ep,
            n_sub,
            angle,
            pol,
            include_backside,
            phase4_average=phase4_average,
            beam_aperture=beam_aperture,
            beam_aperture_knots_deg=beam_aperture_knots_deg,
            beam_aperture_knots_lam_nm=beam_aperture_knots_lam_nm,
            substrate_thickness_nm=substrate_thickness_nm,
        )

        for tgt in tgt_list:
            mask = (wls >= tgt.lmin) & (wls <= tgt.lmax)

            pos = np.where(mask)[0]

            if pos.size == 0:
                continue

            tgt_val = (tgt.tmin + tgt.tmax) / 2.0

            vals = R_c[pos] if tgt.target_type == "R" else T_c[pos]

            wt = wt_lambda[pos]

            ws = float(tgt.w)

            wt_sum = float(np.sum(wt))

            wy = wt * vals

            wy2_sum = float(np.dot(wy, vals))

            wy_sum = float(np.sum(wy))

            w_tgt_sum = ws * tgt_val

            w_tgt2_sum = ws * tgt_val * tgt_val

            total_err += (ws * wy2_sum) - (2.0 * w_tgt_sum * wy_sum) + (w_tgt2_sum * wt_sum)

            total_w += ws * wt_sum

    if total_w <= 1e-18:
        return float("nan")

    return float(np.sqrt(total_err / total_w))


def _re_rmse_combined_spectral_qwot(rmse_spectral: float, rmse_qwot: float, alpha_qwot: float) -> float:
    """Combined RMSE matching REWorker: √(RMSE_sp2 + RMSE_QWOT2). =0 -> spectral only."""

    return re_ranking_combined_rmse(rmse_spectral, rmse_qwot, alpha_qwot)


def _re_sort_results_best_for_table_and_apply(results: list) -> None:
    """In-place sort: ``results[0]`` = best ``rmse_combined`` (user objective), with spectral RMSE as a tie-break."""

    if len(results) < 2:
        return

    results.sort(
        key=lambda r: (
            float(r.get("rmse_combined", r.get("rmse", float("inf")))),
            float(r.get("rmse", float("inf"))),
        )
    )


def _re_objective_variance_fractions(
    rmse_spectral: float, rmse_qwot: float, alpha_qwot: float
) -> tuple[float, float, float]:
    """Fractions of sp2 and QWOT2 in RMSE2 = sp2 + QWOT2 (same convention as the objective)."""

    sp = max(float(rmse_spectral), 0.0)

    qw = max(float(rmse_qwot), 0.0)

    a = max(float(alpha_qwot), 0.0)

    sp2 = sp * sp

    qw_t = a * qw * qw

    den = sp2 + qw_t

    if den < 1e-30:
        return (0.5, 0.5, 0.0)

    comb = re_ranking_combined_rmse(rmse_spectral, rmse_qwot, alpha_qwot)

    return (sp2 / den, qw_t / den, comb)


def _re_diagnostic_action_hints(
    frac_sp: float,
    frac_qw_weighted: float,
    rmse_sp: float,
    rmse_qw: float,
    alpha: float,
) -> list[str]:
    """Short hints to tune settings (, splines, Excel design) after a real run."""

    hints: list[str] = []

    if frac_qw_weighted > 0.55:
        hints.append(
            "Objective dominated by the QWOT term (weighted by ) -> increase QWOT weight, "
            "or review QWOT / lambda₀ in the Excel design sheet."
        )

    if frac_sp > 0.55:
        hints.append(
            "Objective dominated by spectral error (Deltaln(lambda) trap) -> adjust DeltaRe envelope, splines, "
            "thicknesses (phase 1 radius), or weighting / quality of measurement channels."
        )

    if rmse_sp < 0.03 and rmse_qw > 0.12 and frac_sp > 0.35:
        hints.append(
            "Spectrum already low but QWOT still high -> risk of spectral fit at the expense of "
            "optical thickness at lambda₀; strengthen  in phase 2b or check design consistency."
        )

    if alpha < 0.04 and rmse_qw > 0.1:
        hints.append(
            f"={alpha:g} is modest for RMSE_QWOT{rmse_qw:.3f} -> QWOT penalty may stay secondary "
            "in TRF (residual  √DeltaQ2)."
        )

    if not hints:
        hints.append(
            "Spectral and QWOT terms comparable in RMSE: refine according to metrology priority "
            "(spectrum vs QWOT anchoring)."
        )

    return hints


def _re_log_objective_diagnostic(
    tag: str,
    rmse_spectral: float,
    rmse_qwot: float,
    alpha_qwot: float,
) -> None:
    """Structured log: RMSE breakdown and hints (same log file as a reverse_sample.xlsx run)."""

    fs, fq, comb = _re_objective_variance_fractions(rmse_spectral, rmse_qwot, alpha_qwot)

    hints = _re_diagnostic_action_hints(fs, fq, float(rmse_spectral), float(rmse_qwot), float(alpha_qwot))

    logging.info(
        "RE diag [%s] RMSE_sp=%.6f | RMSE_QWOT=%.6f | =%.4f -> RMSE=%.6f | "
        "shares in RMSE2 (sp2 vs QWOT2): %.0f%% / %.0f%%",
        tag,
        float(rmse_spectral),
        float(rmse_qwot),
        float(alpha_qwot),
        comb,
        100.0 * fs,
        100.0 * fq,
    )

    for h in hints:
        logging.info("RE diag [%s] -> %s", tag, h)


def _parse_re_rmse_combined_from_progress_message(msg: str) -> float | None:
    """Reads RMSE_facade / RMSE_combined / RMSE(curr) from REWorker messages (backup if signal is delayed)."""

    if not msg:
        return None

    #  in RE f-strings is often U+2211 (n-ary summation), not Greek  U+03A3.

    for pat in (
        r"RMSE_facade\(curr\)=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
        r"RMSE_facade=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
        r"RMSE[\u2211\u03A3]=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
        r"RMSE_combined=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
        r"RMSE\(curr\)=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
        r"(?<![\w(])RMSE=\s*([0-9]+(?:\.[0-9]*)?(?:[eE][+-]?\d+)?)",
    ):
        m = re.search(pat, msg)

        if m:
            try:
                x = float(m.group(1))

            except ValueError:
                continue

            if np.isfinite(x) and x >= 0.0:
                return x

    return None


def re_n_corr_at_lambda_ref(
    n_ref_nom_per_layer: np.ndarray,
    is_H: np.ndarray,
    is_L: np.ndarray,
    lref_arr: np.ndarray,
    re_envelope_scale: float,
    *,
    correc: tuple | None = None,
    spline_dH: np.ndarray | None = None,
    spline_dL: np.ndarray | None = None,
    spline_lam2_nm: float | None = None,
) -> np.ndarray:
    """Re(n) per layer at lambda_ref: tabulated + DeltaRe H/L - **unique** source for the QWOT term (TRF + RMSE).

    Priority: if ``correc`` is a spline tuple (worker), it takes precedence; otherwise ``spline_dH`` /

    ``spline_dL`` arrays (UI / export).

    """

    out = np.asarray(n_ref_nom_per_layer, dtype=np.float64).ravel().copy()

    _nk = int(RE_SPLINE_N_KNOTS)

    lr = np.asarray(lref_arr, dtype=np.float64).ravel()

    if lr.size == 0:
        lr = np.array([500.0], dtype=np.float64)

    esc = float(re_envelope_scale)

    iH = np.asarray(is_H, dtype=bool)

    iL = np.asarray(is_L, dtype=bool)

    if correc is not None and len(correc) > 0 and correc[0] in RE_SPLINE_CORREC_KINDS:
        dH = np.asarray(correc[1], dtype=np.float64).ravel()

        dL = np.asarray(correc[2], dtype=np.float64).ravel()

        lam2 = float(correc[3]) if len(correc) > 3 else float(RE_SPLINE_NODE2_DEFAULT_NM)

        kn = re_knots_wavelengths(lam2)

        dn_h = float(re_interp_delta_knots_clamped(kn, dH, lr, envelope_scale=esc)[0])

        dn_l = float(re_interp_delta_knots_clamped(kn, dL, lr, envelope_scale=esc)[0])

        out[iH] += dn_h

        out[iL] += dn_l

        return out

    if spline_dH is not None and spline_dL is not None:
        dh = np.asarray(spline_dH, dtype=np.float64).ravel()

        dl = np.asarray(spline_dL, dtype=np.float64).ravel()

        if dh.size == _nk and dl.size == _nk:
            lam2 = float(spline_lam2_nm) if spline_lam2_nm is not None else float(RE_SPLINE_NODE2_DEFAULT_NM)

            kn = re_knots_wavelengths(lam2)

            dn_h = float(re_interp_delta_knots_clamped(kn, dh, lr, envelope_scale=esc)[0])

            dn_l = float(re_interp_delta_knots_clamped(kn, dl, lr, envelope_scale=esc)[0])

            out[iH] += dn_h

            out[iL] += dn_l

    return out


def re_delta_qwot_per_layer(
    ep: np.ndarray,
    ep0: np.ndarray,
    n_ref_nom_per_layer: np.ndarray,
    is_H: np.ndarray,
    is_L: np.ndarray,
    lambda_ref: float,
    re_envelope_scale: float,
    lref_arr: np.ndarray,
    *,
    correc: tuple | None = None,
    spline_dH: np.ndarray | None = None,
    spline_dL: np.ndarray | None = None,
    spline_lam2_nm: float | None = None,
) -> np.ndarray:
    """Q_i = (4/lambda_ref)(n_corr_iep_i - n_tab_iep0_i) - identical to the TRF QWOT residual."""

    ep = np.asarray(ep, dtype=np.float64).ravel()

    ep0 = np.asarray(ep0, dtype=np.float64).ravel()

    nref = np.asarray(n_ref_nom_per_layer, dtype=np.float64).ravel()

    if ep.size != ep0.size or ep.size != nref.size or ep.size == 0:
        return np.zeros(0, dtype=np.float64)

    l0 = float(max(float(lambda_ref), 1e-9))

    kq = 4.0 / l0

    n_corr = re_n_corr_at_lambda_ref(
        nref,
        is_H,
        is_L,
        lref_arr,
        re_envelope_scale,
        correc=correc,
        spline_dH=spline_dH,
        spline_dL=spline_dL,
        spline_lam2_nm=spline_lam2_nm,
    )

    return kq * (n_corr * ep - nref * ep0)


def _re_qwot_rmse_abs_delta_at_l0(
    ep: np.ndarray,
    ep0: np.ndarray,
    stack: list,
    mats: dict,
    lambda_ref: float,
    is_H: np.ndarray,
    is_L: np.ndarray,
    *,
    spline_dH: np.ndarray | None,
    spline_dL: np.ndarray | None,
    spline_lam2_nm: float | None,
    re_envelope_scale: float,
    deadzone_abs: float = 0.0,
) -> float:
    """QWOT-related RMS at lambda₀: if deadzone_abs>0, RMS(max(0,|DeltaQ|)); else RMS(|DeltaQ|). DeltaQ = QQ_init."""

    ep = np.asarray(ep, dtype=np.float64).ravel()

    ep0 = np.asarray(ep0, dtype=np.float64).ravel()

    if ep.size != ep0.size or ep.size == 0:
        return 0.0

    n_lay = int(ep.size)

    l0 = float(max(float(lambda_ref), 1e-9))

    _lref = np.array([float(lambda_ref)], dtype=np.float64)

    n_ref_nom = np.array(
        [float(mats[stack[i].mat].get_nk(_lref).real[0]) for i in range(n_lay)],
        dtype=np.float64,
    )

    delta_q = re_delta_qwot_per_layer(
        ep,
        ep0,
        n_ref_nom,
        is_H,
        is_L,
        l0,
        float(re_envelope_scale),
        _lref,
        spline_dH=spline_dH,
        spline_dL=spline_dL,
        spline_lam2_nm=spline_lam2_nm,
    )

    if delta_q.size == 0:
        return 0.0

    ex = _re_deadzone_excess_abs(delta_q, float(deadzone_abs))

    return float(np.sqrt(np.mean(ex**2)))


def format_re_spline_knots_log(knot_wl: np.ndarray, dh: np.ndarray, dl: np.ndarray) -> str:

    parts = [
        f"lambda{float(knot_wl[i]):.0f}nm DeltaRe[H]={float(dh[i]):+.5f} DeltaRe[L]={float(dl[i]):+.5f}"
        for i in range(min(len(knot_wl), len(dh), len(dl)))
    ]

    return " | ".join(parts)


def re_drift_result_log_suffix(r: dict) -> str:
    """Concatenated optional drift fragments (leading space each) for one RE result dict row."""

    if r.get("re_dH_knots") is not None and r.get("re_dL_knots") is not None:
        try:
            kw = np.asarray(r.get("re_knots_nm", RE_SPLINE_KNOTS_NM), dtype=np.float64)

            dh = np.asarray(r["re_dH_knots"], dtype=np.float64)

            dl = np.asarray(r["re_dL_knots"], dtype=np.float64)

            _s = " " + format_re_spline_knots_log(kw, dh, dl)

            if r.get("re_sub_cauchy_a0") is not None:
                _s += (
                    f" | sub_Cauchy=({float(r['re_sub_cauchy_a0']):.5f},"
                    f"{float(r['re_sub_cauchy_a1']):.5f},{float(r['re_sub_cauchy_a2']):.5f})"
                )

            return _s

        except NUMERICAL_FAULT_EXCEPTIONS :
            pass

    parts: list[str] = []

    if "a" in r:
        parts.append(f" drift_Re[H]={r.get('a', 0):+.3f}%")

    if "b" in r:
        parts.append(f" drift_Re[L]={r.get('b', 0):+.3f}%")

    if "f" in r:
        parts.append(f" drift_Re[sub]={r.get('f', 0):+.3f}%")

    return "".join(parts)


def _re_trf_residual_rms(residual: np.ndarray | None) -> float:
    """RMS of the residual vector as minimized by least_squares: sqrt(mean(r_i^2))."""

    if residual is None:
        return float("nan")

    v = np.asarray(residual, dtype=np.float64).ravel()

    if v.size == 0:
        return 0.0

    return float(np.sqrt(np.mean(v * v)))


def _re_backside_bundle_fixed(
    ep_local, n_layers_sel, n_sub_sel, wls_sel, var_idx, angle, is_s_pol,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> Any:

    from certus_physics import compute_oblique_backside_bundle_analytic

    return compute_oblique_backside_bundle_analytic(
        ep_local, n_layers_sel, n_sub_sel, wls_sel, var_idx, angle, is_s_pol, None, None, float(substrate_thickness_nm)
    )


def _re_eval_angle_physics_for(
    sub, angle, pl, inc_back, ep_use, n_layers_all, n_sub_all, wls_all, pos_all, var_idx,
    substrate_thickness_nm: float = DEFAULT_SUBSTRATE_THICKNESS_NM,
) -> tuple:

    from certus_physics import compute_oblique_rt_and_grads_analytic

    if sub is None:
        wls_s = wls_all
        n_lay_s = n_layers_all
        n_sub_s = n_sub_all

    else:
        wls_s = wls_all[sub]
        n_lay_s = n_layers_all[sub, :]
        n_sub_s = n_sub_all[sub]

    if pl == "avg":
        if not inc_back:
            Rs, Ts, dRs, dTs = compute_oblique_rt_and_grads_analytic(
                ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, True, False
            )
            Rp, Tp, dRp, dTp = compute_oblique_rt_and_grads_analytic(
                ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, False, False
            )
            return 0.5 * (Rs + Rp), 0.5 * (dRs + dRp), 0.5 * (Ts + Tp), 0.5 * (dTs + dTp)
        else:
            yRs, dRs, yTs, dTs = _re_backside_bundle_fixed(ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, True, substrate_thickness_nm)
            yRp, dRp, yTp, dTp = _re_backside_bundle_fixed(ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, False, substrate_thickness_nm)

            return 0.5 * (yRs + yRp), 0.5 * (dRs + dRp), 0.5 * (yTs + yTp), 0.5 * (dTs + dTp)

    else:
        is_s_pol = pl != "p"

        if not inc_back:
            rR, rT, rdR, rdT = compute_oblique_rt_and_grads_analytic(
                ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, is_s_pol, False
            )

            return rR, rdR, rT, rdT

        else:
            rR, rdR, rT, rdT = _re_backside_bundle_fixed(ep_use, n_lay_s, n_sub_s, wls_s, var_idx, angle, is_s_pol, substrate_thickness_nm)

            return rR, rdR, rT, rdT
