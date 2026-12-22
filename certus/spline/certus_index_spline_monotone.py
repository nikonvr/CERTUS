"""Nodes of the index spline: monotone coding of n, floor on k, minimum separation of the knots."""

from __future__ import annotations

import numpy as np

from certus.core.certus_array_utils import as_float64_1d, sorted_float64
from certus.core.certus_core import N_MAX_LIMIT, N_MIN_LIMIT
from certus.spline.certus_index_spline_config import SplineOptConfig

# k floor consistent with SplineOptConfig.k_clip_lo (default 1e-5).
K_FLOOR_DEFAULT: float = 1e-5


# Minimum relative separation between consecutive sigma nodes (log-softmax codec).
SIGMA_KNOTS_MIN_SEP_REL: float = 0.005


def _enforce_sigma_min_sep(sk: np.ndarray, s_lo: float, s_hi: float) -> np.ndarray:
    """Forward sweep enforcing SIGMA_KNOTS_MIN_SEP_REL between consecutive knots.

    Same eps_s as ``sigma_knots_decode`` so that encode→decode is a no-op on
    a mesh that already satisfies the constraint.
    """
    sk = sorted_float64(sk)
    if sk.size < 2:
        return sk
    eps_s = max(1e-10, SIGMA_KNOTS_MIN_SEP_REL * max(s_hi - s_lo, 1e-12))
    for i in range(1, sk.size):
        sk[i] = max(sk[i], sk[i - 1] + eps_s)
    # Preserve exact upper boundary.
    sk[-1] = max(s_hi, sk[-1])
    return sk


def enforce_k_floor_on_nodes(
    sigma_knots: np.ndarray,
    L_nodes: np.ndarray,
    k_floor: float = K_FLOOR_DEFAULT,
    *,
    eps_rel: float = 0.05,
    allow_insert: bool = True,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """Enforce k >= k_floor on L = ln(k) nodes of a PWL spline.

    1. Clamp: L_j = max(L_j, ln(k_floor)) for all j.

    2. Flat: if both nodes of a segment are <= k_floor*(1+eps),

               set them exactly to ln(k_floor) (removes micro-slopes).

    3. Insert: if a segment crosses the threshold (one node above, one below

               *before* clamp), insert an intermediate knot sigma* at intersection

               point to keep the sub-threshold side perfectly flat.

    Returns (sigma_knots_new, L_nodes_new, modified).

    ``sigma_knots_new`` may be larger than input if nodes are inserted

    (disabled if ``allow_insert=False``, e.g. intermediate packing without resizing x).

    """

    sk = as_float64_1d(sigma_knots, copy=True)

    LL = as_float64_1d(L_nodes, copy=True)

    if sk.size < 2 or LL.size != sk.size:
        return sk, LL, False

    L_floor = float(np.log(max(k_floor, 1e-30)))

    L_near = float(np.log(max(k_floor * (1.0 + eps_rel), 1e-30)))

    modified = False

    # --- Step 3: insertion of intermediate nodes (BEFORE clamp) ---

    if allow_insert:
        inserts: list[tuple[float, float]] = []  # (sigma_star, L_floor)

        for j in range(sk.size - 1):
            L_a, L_b = float(LL[j]), float(LL[j + 1])

            if (L_a < L_floor and L_b > L_near) or (L_b < L_floor and L_a > L_near):
                s_a, s_b = float(sk[j]), float(sk[j + 1])

                dL = L_b - L_a

                if abs(dL) > 1e-30:
                    t = (L_floor - L_a) / dL

                    t = float(np.clip(t, 0.01, 0.99))

                    sigma_star = s_a + t * (s_b - s_a)

                    inserts.append((sigma_star, L_floor))

        if inserts:
            for s_ins, L_ins in inserts:
                sk = np.append(sk, s_ins)

                LL = np.append(LL, L_ins)

            order = np.argsort(sk)

            sk = sk[order]

            LL = LL[order]

            modified = True

    # --- Step 1: individual clamp ---

    below = LL < L_floor

    if np.any(below):
        LL[below] = L_floor

        modified = True

    # --- Step 2: flattening of segments close to the floor (vectorized) ---
    mask = (LL[:-1] <= L_near) & (LL[1:] <= L_near)
    if np.any(mask):
        set_floor = np.zeros_like(LL, dtype=bool)
        set_floor[:-1] |= mask
        set_floor[1:] |= mask
        
        to_modify = set_floor & (LL != L_floor)
        if np.any(to_modify):
            LL[to_modify] = L_floor
            modified = True

    return sk, LL, modified


N_MONO_BAND_HI_CAP_NM: float = 2000.0


N_MONO_XI_BOUNDS: tuple[float, float] = (-14.0, 14.0)


def default_n_mono_band_nm_from_spectrum(
    lam_nm: np.ndarray,
    *,
    hi_cap_nm: float = N_MONO_BAND_HI_CAP_NM,
) -> tuple[float, float] | None:
    """Band [lambda_min, min(lambda_max, hi_cap)] for ξ reparameterization (n non-decreasing in sigma on segments overlapping the band).

    Returns ``None`` if spectrum is empty or if min(lambda_max, hi_cap) <= lambda_min.

    """

    lam = np.asarray(lam_nm, dtype=np.float64).ravel()

    lam = lam[np.isfinite(lam)]

    if lam.size == 0:
        return None

    lo = float(np.min(lam))

    hi = min(float(np.max(lam)), float(hi_cap_nm))

    if hi <= lo + 1e-9:
        return None

    return (lo, hi)


def _mono_sigmoid(z: float | np.ndarray) -> np.ndarray:

    z = np.asarray(z, dtype=np.float64)

    return 1.0 / (1.0 + np.exp(-np.clip(z, -60.0, 60.0)))


def _mono_logit(p: float) -> float:

    p = float(np.clip(p, 1e-9, 1.0 - 1e-9))

    return float(np.log(p / (1.0 - p)))


def n_mono_segment_flags(sigma_knots: np.ndarray, lam_lo_nm: float, lam_hi_nm: float) -> np.ndarray:
    """True on segment [sigma_j,sigma_{j+1}] when the corresponding lambda interval intersects [lam_lo, lam_hi] (nm)."""

    sk = np.asarray(sigma_knots, dtype=np.float64).ravel()

    K = int(sk.size)

    if K < 2:
        return np.zeros(0, dtype=bool)

    lam_a = float(min(lam_lo_nm, lam_hi_nm))

    lam_b = float(max(lam_lo_nm, lam_hi_nm))

    if lam_b <= 0.0:
        return np.zeros(max(0, K - 1), dtype=bool)

    lam_a = max(0.0, lam_a)

    s0, s1 = sk[:-1], sk[1:]
    slo, shi = np.minimum(s0, s1), np.maximum(s0, s1)
    
    lam_max_seg = 1.0 / np.maximum(slo, 1e-18)
    lam_min_seg = 1.0 / np.maximum(shi, 1e-18)
    
    true_min = np.minimum(lam_min_seg, lam_max_seg)
    true_max = np.maximum(lam_min_seg, lam_max_seg)
    
    out = (true_max >= lam_a) & (true_min <= lam_b)
    return out


def n_lambda_rising_with_wavelength_penalty(
    cfg: SplineOptConfig,
    sigma_knots_n: np.ndarray,
    n_nodes: np.ndarray,
) -> float:
    """

    Penalty: n increasing with lambda (typical "impossible" dispersion) on PWL

    segments whose lambda interval overlaps ``n_lambda_rising_penalty_band_nm``.

    On a segment sigma_j->sigma_{j+1} (sigma increasing, lambda decreasing along the index), if n_j > n_{j+1},

    then n increases when lambda increases along the segment; we accumulate

    relu(n_j - n_{j+1} - slack)^2 if ``n_lambda_rising_penalty_slack`` > 0.

    """

    w = float(getattr(cfg, "n_lambda_rising_penalty_weight", 0.0) or 0.0)

    band = getattr(cfg, "n_lambda_rising_penalty_band_nm", None)

    slack = float(getattr(cfg, "n_lambda_rising_penalty_slack", 0.0) or 0.0)

    if slack < 0.0:
        slack = 0.0

    if w <= 0.0 or band is None:
        return 0.0

    lam_lo = float(min(float(band[0]), float(band[1])))

    lam_hi = float(max(float(band[0]), float(band[1])))

    sk = np.asarray(sigma_knots_n, dtype=np.float64).ravel()

    nn = np.asarray(n_nodes, dtype=np.float64).ravel()

    if sk.size < 2 or nn.size != sk.size:
        return 0.0

    eps = 1e-12
    s0 = sk[:-1]
    s1 = sk[1:]
    valid = s1 > (s0 + eps)
    if not np.any(valid):
        return 0.0

    lam_min_seg = 1.0 / np.maximum(s1, 1e-30)
    lam_max_seg = 1.0 / np.maximum(s0, 1e-30)
    seg_lo = np.minimum(lam_min_seg, lam_max_seg)
    seg_hi = np.maximum(lam_min_seg, lam_max_seg)

    in_band = (seg_hi >= lam_lo) & (seg_lo <= lam_hi) & valid
    if not np.any(in_band):
        return 0.0

    viol = nn[:-1] - nn[1:]
    ve = np.maximum(viol - slack, 0.0)
    active = in_band & (viol > eps) & (ve > 0.0)
    if not np.any(active):
        return 0.0

    acc = float(np.dot(ve[active], ve[active]))
    return w * acc


def n_mono_knot_chains(seg_mono: np.ndarray) -> list[tuple[int, int]]:
    """Partition knot indices 0..K-1 into chains where n is non-decreasing along sigma."""

    K = int(seg_mono.size) + 1

    chains: list[tuple[int, int]] = []

    start = 0

    for j in range(len(seg_mono)):
        if not seg_mono[j]:
            chains.append((start, j))

            start = j + 1

    chains.append((start, K - 1))

    return chains


def decode_xi_n_to_physical_n(
    xi_n: np.ndarray,
    chains: list[tuple[int, int]],
    n_min: float,
    n_max: float,
) -> np.ndarray:
    """Map  to physical n: within each chain, n_{i+1} = n_i + (n_max-n_i)*sigmoid(_{i+1})."""

    xi_n = np.asarray(xi_n, dtype=np.float64).ravel()

    K = int(xi_n.size)

    n_out = np.zeros(K, dtype=np.float64)

    lo, hi = float(n_min), float(n_max)
    span0 = hi - lo
    
    # Pre-compute all sigmoids to avoid function call overhead in loop
    sigmoids = _mono_sigmoid(xi_n)

    for a, b in chains:
        n_out[a] = lo + span0 * float(sigmoids[a])
        prev = float(n_out[a])

        for idx in range(a + 1, b + 1):
            span = hi - prev

            if span < 1e-14:
                n_out[idx] = prev
            else:
                prev = prev + span * float(sigmoids[idx])
                n_out[idx] = prev

    np.clip(n_out, lo, hi, out=n_out)

    return n_out


def project_n_pwl_monotone_chains(n: np.ndarray, chains: list[tuple[int, int]]) -> np.ndarray:

    n = np.asarray(n, dtype=np.float64).ravel().copy()

    for a, b in chains:
        for idx in range(a + 1, b + 1):
            n[idx] = max(n[idx], n[idx - 1])

    return n


def encode_physical_n_to_xi_n(
    n_phys: np.ndarray,
    chains: list[tuple[int, int]],
    n_min: float,
    n_max: float,
) -> np.ndarray:
    """Apply per-chain isotonic projection, then inverse sigmoid reparameterization."""

    n_phys = project_n_pwl_monotone_chains(np.clip(np.asarray(n_phys, dtype=np.float64).ravel(), n_min, n_max), chains)

    K = int(n_phys.size)

    xi = np.zeros(K, dtype=np.float64)

    lo, hi = float(n_min), float(n_max)

    span0 = hi - lo

    for a, b in chains:
        ra = (float(n_phys[a]) - lo) / max(span0, 1e-30)

        xi[a] = _mono_logit(float(np.clip(ra, 1e-6, 1.0 - 1e-6)))

        prev = float(n_phys[a])

        for idx in range(a + 1, b + 1):
            span = hi - prev

            if span < 1e-14:
                xi[idx] = float(N_MONO_XI_BOUNDS[0])

            else:
                r = (float(n_phys[idx]) - prev) / span

                r = float(np.clip(r, 1e-8, 1.0 - 1e-8))

                xi[idx] = _mono_logit(r)

            prev = float(n_phys[idx])

    return xi


def x_slice_n_to_physical_nodes(
    x_n: np.ndarray,
    sigma_knots: np.ndarray,
    n_mono_band_nm: tuple[float, float] | None,
) -> np.ndarray:
    """Decode x slice (physical n or ξ) to physical n at sigma knots."""

    if n_mono_band_nm is None:
        return np.asarray(x_n, dtype=np.float64).ravel().copy()

    lam_lo, lam_hi = float(n_mono_band_nm[0]), float(n_mono_band_nm[1])

    seg = n_mono_segment_flags(sigma_knots, lam_lo, lam_hi)

    chains = n_mono_knot_chains(seg)

    return decode_xi_n_to_physical_n(x_n, chains, float(N_MIN_LIMIT), float(N_MAX_LIMIT))


def physical_nodes_to_x_slice_n(
    n_phys: np.ndarray,
    sigma_knots: np.ndarray,
    n_mono_band_nm: tuple[float, float] | None,
) -> np.ndarray:
    """Encode physical n nodes to x slice (physical n or ξ) for optimization bounds."""

    if n_mono_band_nm is None:
        return np.clip(
            np.asarray(n_phys, dtype=np.float64).ravel(),
            float(N_MIN_LIMIT),
            float(N_MAX_LIMIT),
        )

    lam_lo, lam_hi = float(n_mono_band_nm[0]), float(n_mono_band_nm[1])

    seg = n_mono_segment_flags(sigma_knots, lam_lo, lam_hi)

    chains = n_mono_knot_chains(seg)

    return encode_physical_n_to_xi_n(
        np.asarray(n_phys, dtype=np.float64).ravel(),
        chains,
        float(N_MIN_LIMIT),
        float(N_MAX_LIMIT),
    )
