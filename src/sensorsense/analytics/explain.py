"""Explainable behaviour output: what changed, where, since when, how sure, how reliable.

Embeddings and cluster ids do not tell an engineer anything they can act on. This module turns
the behaviour pipeline (``behaviour.assess``) into engineering statements (analytics-methods 7):

    physics features  per (instrument, window), in the instrument's own units:
                        level               mean load-corrected residual (HST baseline, after
                                            PCA reconstruction of faulty values), 14 d
                        trend               slope of that residual, unit / month, 28 d
                        noise               short-term scatter, std of daily changes / sqrt 2, 14 d
                        autocorrelation     lag-1 autocorrelation of the residual, 28 d
                        driver_sensitivity  regression slope of the reading on its main driver
                                            (lagged by the reference response delay), e.g. kPa
                                            per m of reservoir, 56 d
                        driver_correlation  Pearson correlation with that driver, 56 d
                        response_lag        delay of the best cross-correlation with the driver
                                            (0-30 d, daily changes), 90 d; a cheap
                                            daily estimate, not the hourly lag-consensus module
                                            (that one takes seconds per pair and would put a
                                            cold assessment well over budget)
                      The main driver of an instrument is the one of its drivers whose reference
                      correlation with the readings is strongest (rainfall as a 7-day sum).
                      Driver features are left out of windows where the driver barely moves
                      (std < 30 % of its typical 56-day std), where a slope means nothing.
    departure score   per (instrument, window): robust z of every feature against the
                      instrument's *own* reference windows (median; spread = max(1.4826 MAD,
                      central 95 % range / 3.92, a per-feature floor)), clipped to +-25,
                      combined as the geometric mean of the two largest |z| (a physical change
                      moves at least two features; one unstable feature is damped). Chosen on
                      the dev seed over the RMS of the top two, the second-largest |z|, a
                      level/trend-weighted max and a 97.5 % threshold (same detections, fewer
                      unaffected instruments flagged). Windows that are mostly reconstructed
                      or missing are not scored (None).
    reference policy  the behaviour model's rolling guarded reference, applied per instrument:
                      reference windows end inside [t - G - W, t - G) (W 365 d, G 60 d, refit
                      every 30 d), and the guard drops windows with a health-check ALERT, a
                      quality fault, a reconstruction, missing data or an early warning known by
                      the refit day. Fewer than MIN_REF_WINDOWS clean windows -> the previous
                      reference is kept. Windows inside the first-year reference are scored
                      out-of-sample (16 time blocks of ~4 weeks, 2-window buffers), as the MSPC
                      limits are; 4 blocks left whole seasons out and gave thresholds of 9-15.
    threshold         99th percentile of those out-of-sample reference scores, pooled over
                      instruments (one number for the heat map).
    findings          an instrument departs when its score is above the threshold for >= 2
                      consecutive windows. A departure seen only in the short-term scatter
                      (noise / autocorrelation) within 30 days of rainfall beyond the reference
                      maximum is a likely storm response: grouped apart, WATCH, low confidence.
                      A renewed departure continues the instrument's finding within 90 days;
                      coupled departures join a finding only within 45 days of its start.
                      Departures of physically coupled instruments (same
                      zone or coupled kinds within 80 m, ``behaviour.coupled``) starting within
                      30 days of each other form one finding; a lone instrument is a finding of
                      its own with an instrument-check caveat, unless it is coupled with (or
                      named in one early warning with) the instruments of a multi-instrument
                      finding that started at most 60 days later or was active: then it is the
                      early sign of that change and is merged into it. A departure whose
                      instrument has a quality fault (spikes, step, flatline) in its span is
                      not evidence: it is listed as a caveat of a coupled finding, or forms a
                      WATCH / low data-quality finding not counted in the summary. Headline
                      from the strongest changes; confidence from the agreement of
                      independent evidence.
    verdict target    each early-warning episode (warnings naming the same instruments) is
                      assigned to one finding only (most shared instruments, then the closer
                      start); its source == "behaviour" AlertEpisode is that finding's verdict
                      target, so no two findings share one.
    summary           led by the top-ranked open finding (ALERT, then confidence, then
                      instrument count); ``since`` is that finding's start. A finding stays
                      open until it has been below the threshold for 4 windows.
    track record      replay of the early-warning episodes on the asset's own history against
                      the ground truth (synthetic assets) or the analysts' verdicts.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..contracts.catalog import RCA_HYPOTHESES
from ._json import iso, rnd
from .accessor import AssetData

LEVEL_DAYS = 14
TREND_DAYS = 28
DRIVER_DAYS = 56
LAG_DAYS = 90
MAX_LAG_DAYS = 30
MIN_FINITE = 0.6              # share of finite days a feature span needs
DRIVER_STD_MIN = 0.3          # driver std in the span vs its typical std (else no slope)
Z_CLIP = 25.0
SCORE_QUANTILE = 0.99
PERSISTENCE = 2               # consecutive windows above the threshold
COUPLING_DAYS = 30
FINDING_SPAN_DAYS = 45        # coupled departures join a finding only this long after it began
CONTINUE_DAYS = 90            # a renewed departure continues the instrument's earlier finding
MIN_REF_WINDOWS = 20
CV_BLOCKS = 16                # ~4-week blocks: 4 blocks left whole seasons out of the
CV_BUFFER_WINDOWS = 2         # training and gave thresholds of 9-15 (dev seed)
GUARD_OK_SHARE = 0.8          # share of clean days a reference window needs
CHANGE_Z = 2.0                # a feature change worth reporting
MAX_CHANGES = 4
RECON_MAX = 0.2             # windows with more reconstructed / missing days are not scored
MERGE_LEAD_DAYS = 60          # a lone coupled precursor this long before a finding is merged
RETURN_WINDOWS = 4            # windows below the threshold before a finding counts as closed
TAINT_KINDS = {"spikes", "step", "flatline"}   # quality faults that void a departure

FEATURES = ("level", "trend", "driver_sensitivity", "response_lag", "noise",
            "autocorrelation", "driver_correlation")
DRIVER_FEATURES = {"driver_sensitivity", "driver_correlation", "response_lag"}
# absolute spread floors (feature units); level / trend / noise floors scale with sigma
ABS_FLOOR = {"response_lag": 1.0, "autocorrelation": 0.05, "driver_correlation": 0.05}

NOUN = {"piezometer": "pore pressure", "standpipe": "groundwater level",
        "seepage_weir": "seepage flow", "soil_moisture": "soil moisture",
        "inclinometer": "inclinometer displacement", "gnss": "GNSS displacement",
        "prism": "prism displacement", "extensometer": "extensometer opening",
        "settlement_point": "settlement", "convergence": "tunnel convergence",
        "tiltmeter": "tilt", "joint_meter": "joint opening", "strain_gauge": "strain",
        "vibration": "vibration", "vw_piezometer": "pore pressure",
        "inclinometer_profile": "shear-zone displacement"}
DRIVER_LABEL = {"rainfall": "rainfall", "water_level": "water level",
                "temperature": "temperature", "excavation": "excavation",
                "traffic": "traffic"}
HYDRAULIC = {"piezometer", "standpipe", "vw_piezometer"}
SEEPAGE = {"seepage_weir"}
MOISTURE = {"soil_moisture"}
DEFORMATION = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point",
               "convergence", "tiltmeter", "inclinometer_profile"}
SETTLEMENT = {"settlement_point", "tiltmeter", "gnss", "extensometer"}
STRUCTURAL = {"strain_gauge", "joint_meter"}


# =========================================================================== context
@dataclass
class Context:
    """What the behaviour pipeline already computed (daily, rows = days, cols = codes)."""
    ad: AssetData
    codes: list[str]
    days: pd.DatetimeIndex
    ends: list[pd.Timestamp]
    window_days: int
    ref_end: pd.Timestamp
    start: int                    # first day index after the first-year reference
    residual: np.ndarray          # load-corrected residual in engineering units (corrected)
    sigma: np.ndarray             # residual sigma per instrument (units)
    recon: np.ndarray             # reconstructed / missing cell
    cell_ok: np.ndarray           # guard: no health ALERT, fault, correction, missing
    day_known: np.ndarray         # day index from which a warning covering the day is known
    mspc_out: np.ndarray          # MSPC EWMA out of control (asset level)
    rbc_share: np.ndarray         # reconstruction-based contribution shares
    alert_cells: np.ndarray       # health-check ALERT
    fault_cells: np.ndarray       # quality fault or correction
    refit_every: int
    guard_days: int
    window_days_ref: int


# =========================================================================== features
def _main_driver(ad: AssetData, code: str, raw: np.ndarray, drv: dict[str, np.ndarray],
                 ref: np.ndarray) -> tuple[str | None, float]:
    best, best_r = None, 0.0
    for d in ad.drivers_of(code):
        x = drv.get(d)
        if x is None:
            continue
        ok = ref & np.isfinite(raw) & np.isfinite(x)
        if ok.sum() < 60 or np.std(x[ok]) == 0 or np.std(raw[ok]) == 0:
            continue
        r = float(np.corrcoef(x[ok], raw[ok])[0, 1])
        if np.isfinite(r) and abs(r) > abs(best_r):
            best, best_r = d, r
    return best, best_r


def _lag_series(y: np.ndarray, x: np.ndarray, sign: float, span: int, impulse: bool
                ) -> np.ndarray:
    """Per day t: the delay k (0..MAX_LAG_DAYS days) maximising the same-sign correlation of
    daily changes of the response, dy[s], with the driver change (or, for an impulse driver
    such as rainfall, the driver itself) at s - k, over the ``span`` days ending at t. NaN
    where fewer than MIN_FINITE of the pairs exist. Vectorised with cumulative sums."""
    n = len(y)
    dy = np.diff(y, prepend=np.nan)
    dx = x.copy() if impulse else np.diff(x, prepend=np.nan)
    best = np.full(n, -np.inf)
    lag = np.full(n, np.nan)

    def roll(v: np.ndarray) -> np.ndarray:
        c = np.concatenate([[0.0], np.cumsum(v)])
        lo = np.maximum(np.arange(n) - span + 1, 0)
        return c[np.arange(n) + 1] - c[lo]

    for k in range(MAX_LAG_DAYS + 1):
        xs = np.concatenate([np.full(k, np.nan), dx[: n - k]])
        ok = np.isfinite(dy) & np.isfinite(xs)
        a, b = np.where(ok, xs, 0.0), np.where(ok, dy, 0.0)
        cnt = roll(ok.astype(float))
        sa, sb, sab = roll(a), roll(b), roll(a * b)
        saa, sbb = roll(a * a), roll(b * b)
        with np.errstate(invalid="ignore", divide="ignore"):
            cov = sab - sa * sb / cnt
            den = np.sqrt((saa - sa ** 2 / cnt) * (sbb - sb ** 2 / cnt))
            r = sign * cov / den
        r = np.where((cnt >= MIN_FINITE * span) & (den > 0), r, -np.inf)
        better = r > best
        best = np.where(better, r, best)
        lag = np.where(better, float(k), lag)
    return lag


def _ccf_lag(y: np.ndarray, x: np.ndarray, sign: float) -> float | None:
    """Delay (days) of the strongest same-sign cross-correlation of detrended series."""
    ok = np.isfinite(y) & np.isfinite(x)
    if ok.mean() < MIN_FINITE:
        return None
    t = np.arange(len(y), dtype=float)
    yd = np.where(ok, y - np.polyval(np.polyfit(t[ok], y[ok], 1), t), np.nan)
    xd = np.where(np.isfinite(x), x - np.polyval(np.polyfit(t[ok], x[ok], 1), t), np.nan)
    best, best_r = None, -np.inf
    for k in range(0, MAX_LAG_DAYS + 1):
        a, b = xd[: len(xd) - k], yd[k:]
        good = np.isfinite(a) & np.isfinite(b)
        if good.sum() < 20:
            break
        sa, sb = np.std(a[good]), np.std(b[good])
        if sa == 0 or sb == 0:
            continue
        r = sign * float(np.mean((a[good] - a[good].mean()) * (b[good] - b[good].mean()))
                         / (sa * sb))
        if r > best_r:
            best, best_r = float(k), r
    return best


def _roll(v: np.ndarray, span: int) -> np.ndarray:
    """Trailing sum over ``span`` days (shorter at the start), NaN treated as 0."""
    c = np.concatenate([[0.0], np.cumsum(np.where(np.isfinite(v), v, 0.0))])
    idx = np.arange(len(v))
    return c[idx + 1] - c[np.maximum(idx - span + 1, 0)]


def _pair_stats(a: np.ndarray, b: np.ndarray, span: int) -> dict[str, np.ndarray]:
    """Trailing count, means, variances and covariance of the pairs (a, b) both finite."""
    ok = np.isfinite(a) & np.isfinite(b)
    a0, b0 = np.where(ok, a, 0.0), np.where(ok, b, 0.0)
    n = _roll(ok.astype(float), span)
    with np.errstate(invalid="ignore", divide="ignore"):
        ma, mb = _roll(a0, span) / n, _roll(b0, span) / n
        vaa = _roll(a0 * a0, span) / n - ma ** 2
        vbb = _roll(b0 * b0, span) / n - mb ** 2
        vab = _roll(a0 * b0, span) / n - ma * mb
    return {"n": n, "vaa": np.maximum(vaa, 0.0), "vbb": np.maximum(vbb, 0.0), "vab": vab}


def physics_features(ctx: Context) -> tuple[np.ndarray, dict]:
    """F[sensor, window, feature] (NaN = not available) and per-sensor metadata
    (main driver, driver unit, reference lag). Trailing-window statistics from cumulative
    sums (vectorised over days), sampled at the window ends."""
    ad, days, codes = ctx.ad, ctx.days, ctx.codes
    n, p = len(days), len(codes)
    ref = np.asarray(days <= ctx.ref_end)
    pos = days.get_indexer(pd.DatetimeIndex(ctx.ends))
    drv: dict[str, np.ndarray] = {}
    dframe = ad.driver_frame("D").reindex(days) if ad.driver_sensors else pd.DataFrame()
    for d in dframe.columns:
        s = dframe[d]
        if d == "rainfall":
            s = s.fillna(0.0).rolling(7, min_periods=1).sum()
        drv[d] = s.to_numpy(dtype=float)
    # typical driver variability over a driver span (reference period)
    typical = {}
    for d, x in drv.items():
        sd = pd.Series(x[ref]).rolling(DRIVER_DAYS, min_periods=DRIVER_DAYS // 2).std()
        typical[d] = float(np.nanmedian(sd)) if sd.notna().any() else 0.0
    F = np.full((p, len(pos), len(FEATURES)), np.nan)
    meta: dict[str, dict] = {}
    t = np.arange(n, dtype=float)
    full = {span: np.arange(n) + 1 >= span for span in (LEVEL_DAYS, TREND_DAYS, DRIVER_DAYS,
                                                       LAG_DAYS)}
    for j, code in enumerate(codes):
        raw = ad.as_series(code, "D").reindex(days).to_numpy(dtype=float)
        raw = np.where(ctx.recon[:, j], np.nan, raw)
        res = np.where(ctx.recon[:, j], np.nan, ctx.residual[:, j])
        out = np.full((n, len(FEATURES)), np.nan)
        # level and noise (14 d)
        ok = np.isfinite(res).astype(float)
        cnt = _roll(ok, LEVEL_DAYS)
        good = full[LEVEL_DAYS] & (cnt >= MIN_FINITE * LEVEL_DAYS)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:, 0] = np.where(good, _roll(res, LEVEL_DAYS) / cnt, np.nan)
            d1 = np.diff(res, prepend=np.nan)
            nd = _roll(np.isfinite(d1).astype(float), LEVEL_DAYS - 1)
            md = _roll(d1, LEVEL_DAYS - 1) / nd
            vd = np.maximum(_roll(d1 * d1, LEVEL_DAYS - 1) / nd - md ** 2, 0.0)
            out[:, 4] = np.where(good & (nd >= 5), np.sqrt(vd / 2.0), np.nan)
        # trend (unit / month) and lag-1 autocorrelation (28 d)
        st = _pair_stats(t, res, TREND_DAYS)
        good = full[TREND_DAYS] & (st["n"] >= MIN_FINITE * TREND_DAYS)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:, 1] = np.where(good & (st["vaa"] > 0), 30.0 * st["vab"] / st["vaa"], np.nan)
            ac = _pair_stats(np.concatenate([[np.nan], res[:-1]]), res, TREND_DAYS)
            r1 = ac["vab"] / np.sqrt(ac["vaa"] * ac["vbb"])
        out[:, 5] = np.where(good & (ac["vaa"] > 0) & (ac["vbb"] > 0), np.clip(r1, -1, 1),
                             np.nan)
        d, r_ref = _main_driver(ad, code, raw, drv, ref)
        x = drv.get(d) if d else None
        ref_lag = 0
        if x is not None:
            ok_r = np.flatnonzero(ref)
            lag = _ccf_lag(raw[ok_r], x[ok_r], np.sign(r_ref) or 1.0)
            ref_lag = int(lag or 0)
            x_lag = np.concatenate([np.full(ref_lag, np.nan), x[: n - ref_lag]])
            impulse = d == "rainfall"
            x_imp = dframe[d].fillna(0.0).to_numpy(dtype=float) if impulse else x
            # driver response (56 d): slope and correlation of the reading on the lagged driver
            ds = _pair_stats(x_lag, raw, DRIVER_DAYS)
            moving = (np.sqrt(ds["vaa"]) >= DRIVER_STD_MIN * typical[d]) & (ds["vaa"] > 0)
            good = full[DRIVER_DAYS] & (ds["n"] >= MIN_FINITE * DRIVER_DAYS) & moving
            with np.errstate(invalid="ignore", divide="ignore"):
                out[:, 2] = np.where(good, ds["vab"] / ds["vaa"], np.nan)
                rr = ds["vab"] / np.sqrt(ds["vaa"] * ds["vbb"])
            out[:, 6] = np.where(good & (ds["vbb"] > 0), np.clip(rr, -1, 1), np.nan)
            lags = _lag_series(raw, x_imp, np.sign(r_ref) or 1.0, LAG_DAYS, impulse)
            out[:, 3] = np.where(good & full[LAG_DAYS], lags, np.nan)
        meta[code] = {"driver": d, "driver_r": r_ref, "lag": ref_lag,
                      "driver_unit": ad.spec(ad.driver_sensors[d]).unit if d else "",
                      "unit": ad.spec(code).unit}
        F[j] = out[pos]
    return F, meta


# =========================================================================== departure
def _ref_stats(vals: np.ndarray, floors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median and robust spread per feature of reference windows (rows)."""
    med = np.nanmedian(vals, axis=0)
    mad = 1.4826 * np.nanmedian(np.abs(vals - med), axis=0)
    q = np.nanquantile(vals, [0.025, 0.975], axis=0)
    spread = np.fmax(np.fmax(mad, (q[1] - q[0]) / 3.92), floors)
    return med, spread


def _score(z: np.ndarray) -> float | None:
    """Geometric mean of the two largest |z|: a physical change moves at least two features
    (e.g. level and trend, or level and driver response), while a single unstable feature
    (a seasonal noise burst, a jump of the lag estimate) is damped. Chosen on the dev seed
    over the RMS of the top two and the second largest |z| (fewer departures of unaffected
    instruments at the same detections)."""
    a = np.abs(z[np.isfinite(z)])
    if len(a) < 3:
        return None
    top = np.sort(a)[-2:]
    return float(np.sqrt(top[0] * top[1]))


# =========================================================================== departure state
SCHEMA_VERSION = 1


@dataclass
class DepartureState:
    """Fitted departure reference (model store kind ``departure_reference``): out-of-sample
    scores of the first-year windows, the threshold, and the per-instrument reference
    (median, spread) after each scheduled refit."""
    codes: list[str]
    n_ref_windows: int
    threshold: float
    n_reference_scores: int
    ref_z: np.ndarray                 # p x n_ref x nf
    ref_before: np.ndarray            # p x n_ref x nf
    ref_scores: np.ndarray            # p x n_ref
    init_med: np.ndarray              # p x nf (NaN where init_has is False)
    init_spread: np.ndarray
    init_has: np.ndarray              # p (bool)
    refit_days: list[int]             # day index of each stored refit
    refit_med: np.ndarray             # R x p x nf: the reference in force after refit r
    refit_spread: np.ndarray
    refit_has: np.ndarray             # R x p
    refit_kept: list[int]             # instruments that kept their previous reference
    history: list[dict]
    train_end: pd.Timestamp | None = None


def _usable(ctx: Context, F: np.ndarray):
    days, ends = ctx.days, ctx.ends
    p, nw, nf = F.shape
    pos = days.get_indexer(pd.DatetimeIndex(ends))
    ref_w = np.array([e <= ctx.ref_end for e in ends])
    # usable windows: not mostly reconstructed / missing
    cum_r = np.vstack([np.zeros((1, p)), np.cumsum(ctx.recon, axis=0, dtype=float)])
    cum_ok = np.vstack([np.zeros((1, p)), np.cumsum(ctx.cell_ok, axis=0, dtype=float)])
    lo = np.maximum(pos - ctx.window_days + 1, 0)
    span = (pos - lo + 1)[:, None]
    recon_share = ((cum_r[pos + 1] - cum_r[lo]) / span).T          # p x nw
    ok_share = ((cum_ok[pos + 1] - cum_ok[lo]) / span).T
    known = np.array([float(np.min(ctx.day_known[a: b + 1])) for a, b in zip(lo, pos,
                                                                           strict=True)])
    usable = recon_share <= RECON_MAX
    floors = np.zeros((p, nf))
    for j in range(p):
        s = ctx.sigma[j]
        floors[j] = [0.25 * s, 0.25 * s, 0.0, ABS_FLOOR["response_lag"], 0.1 * s,
                     ABS_FLOOR["autocorrelation"], ABS_FLOOR["driver_correlation"]]
    return pos, ref_w, ok_share, known, usable, floors


def _refit_schedule(ctx: Context) -> list[int]:
    return list(range(ctx.start, len(ctx.days), ctx.refit_every))


def _refit_stats(ctx: Context, F: np.ndarray, t: int, stats: list, usable: np.ndarray,
                 ok_share: np.ndarray, known: np.ndarray, floors: np.ndarray
                 ) -> tuple[list, int, dict]:
    """Per-instrument reference after the scheduled refit on day index ``t``."""
    days, ends = ctx.days, ctx.ends
    hi = days[max(0, t - ctx.guard_days)]
    lo_t = days[max(0, t - ctx.guard_days - ctx.window_days_ref)]
    cand = np.flatnonzero(np.array([lo_t <= e < hi for e in ends]))
    kept = 0
    stats = list(stats)
    for j in range(F.shape[0]):
        clean = cand[usable[j, cand] & (ok_share[j, cand] >= GUARD_OK_SHARE)
                     & (known[cand] > t)]
        if len(clean) >= MIN_REF_WINDOWS:
            stats[j] = _ref_stats(F[j, clean], floors[j])
        else:
            kept += 1
    return stats, kept, {"refit": iso(days[t]), "window_start": iso(lo_t),
                         "window_end": iso(hi), "instruments_kept_previous": kept}


def _pack_stats(stats: list, nf: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    p = len(stats)
    med, spread = np.full((p, nf), np.nan), np.full((p, nf), np.nan)
    has = np.zeros(p, dtype=bool)
    for j, s in enumerate(stats):
        if s is not None:
            med[j], spread[j], has[j] = s[0], s[1], True
    return med, spread, has


def _unpack_stats(med: np.ndarray, spread: np.ndarray, has: np.ndarray) -> list:
    return [(med[j].copy(), spread[j].copy()) if has[j] else None for j in range(len(has))]


def fit_departure(ctx: Context, F: np.ndarray) -> DepartureState:
    """Fit the departure reference on the current record (first-year out-of-sample scores,
    threshold, and the rolling reference at every scheduled refit so far)."""
    p, nw, nf = F.shape
    pos, ref_w, ok_share, known, usable, floors = _usable(ctx, F)
    Z = np.full_like(F, np.nan)
    scores = np.full((p, nw), np.nan)
    before = np.full_like(F, np.nan)
    # (1) first-year reference windows: out-of-sample, time blocks with buffers
    ref_idx = np.flatnonzero(ref_w)
    oos = []
    if len(ref_idx) >= 2 * CV_BLOCKS:
        blocks = np.array_split(ref_idx, CV_BLOCKS)
        for blk in blocks:
            a, b = blk[0] - CV_BUFFER_WINDOWS, blk[-1] + CV_BUFFER_WINDOWS
            train = ref_idx[(ref_idx < a) | (ref_idx > b)]
            for j in range(p):
                tr = train[usable[j, train]]
                if len(tr) < 8:
                    continue
                med, spread = _ref_stats(F[j, tr], floors[j])
                for w in blk:
                    if not usable[j, w]:
                        continue
                    Z[j, w] = np.clip((F[j, w] - med) / spread, -Z_CLIP, Z_CLIP)
                    before[j, w] = med
                    sc = _score(Z[j, w])
                    if sc is not None:
                        scores[j, w] = sc
                        oos.append(sc)
    threshold = float(np.quantile(oos, SCORE_QUANTILE)) if len(oos) >= 30 else 3.0
    # (2) later windows: rolling guarded reference, refitted every U days
    stats: list[tuple[np.ndarray, np.ndarray] | None] = [None] * p
    for j in range(p):
        tr = ref_idx[usable[j, ref_idx]]
        if len(tr) >= 8:
            stats[j] = _ref_stats(F[j, tr], floors[j])
    init = _pack_stats(stats, nf)
    days_r, snaps, kept_l, history = [], [], [], []
    if (~ref_w).any():
        for t in _refit_schedule(ctx):
            stats, kept, hist = _refit_stats(ctx, F, t, stats, usable, ok_share, known, floors)
            days_r.append(t)
            snaps.append(_pack_stats(stats, nf))
            kept_l.append(kept)
            history.append(hist)

    def stack(i: int, shape: tuple) -> np.ndarray:
        if snaps:
            return np.stack([s[i] for s in snaps])
        return np.zeros(shape, dtype=bool) if i == 2 else np.zeros(shape)

    return DepartureState(
        list(ctx.codes), len(ref_idx), threshold, len(oos), Z[:, ref_idx], before[:, ref_idx],
        scores[:, ref_idx], *init, days_r, stack(0, (0, p, nf)), stack(1, (0, p, nf)),
        stack(2, (0, p)), kept_l, history,
        ctx.days[days_r[-1]] if days_r else pd.Timestamp(ctx.ref_end))


def departure(ctx: Context, F: np.ndarray, state: DepartureState | None = None) -> dict:
    """Departure scores, robust z per feature, the reference used, and the threshold. With
    ``state`` (a stored fit) the reference comes from it; refits scheduled after its training
    window are fitted on the fly from the stored reference."""
    days, ends = ctx.days, ctx.ends
    p, nw, nf = F.shape
    pos, ref_w, ok_share, known, usable, floors = _usable(ctx, F)
    ref_idx = np.flatnonzero(ref_w)
    if state is None or not compatible(state, ctx, F):
        state = fit_departure(ctx, F)
    Z = np.full_like(F, np.nan)
    scores = np.full((p, nw), np.nan)
    before = np.full_like(F, np.nan)
    Z[:, ref_idx], before[:, ref_idx] = state.ref_z, state.ref_before
    scores[:, ref_idx] = state.ref_scores
    post = np.flatnonzero(~ref_w)
    history = []
    stats = _unpack_stats(state.init_med, state.init_spread, state.init_has)
    kept_total = 0
    clean_post: list[float] = []
    if len(post):
        refit_days = _refit_schedule(ctx)
        for k, t in enumerate(refit_days):
            t_end = refit_days[k + 1] if k + 1 < len(refit_days) else len(days)
            if k < len(state.refit_days) and state.refit_days[k] == t:
                stats = _unpack_stats(state.refit_med[k], state.refit_spread[k],
                                      state.refit_has[k])
                kept, hist = state.refit_kept[k], dict(state.history[k])
            else:
                stats, kept, hist = _refit_stats(ctx, F, t, stats, usable, ok_share, known,
                                                 floors)
            kept_total += kept
            history.append(hist)
            for w in post:
                if not days[t] <= ends[w] < (days[t_end] if t_end < len(days)
                                             else days[-1] + pd.Timedelta(days=1)):
                    continue
                for j in range(p):
                    if not usable[j, w] or stats[j] is None:
                        continue
                    med, spread = stats[j]
                    Z[j, w] = np.clip((F[j, w] - med) / spread, -Z_CLIP, Z_CLIP)
                    before[j, w] = med
                    sc = _score(Z[j, w])
                    if sc is not None:
                        scores[j, w] = sc
                        if ok_share[j, w] >= GUARD_OK_SHARE and known[w] > pos[w]:
                            clean_post.append(sc)
    return {"scores": scores, "clean_post": clean_post, "z": Z, "before": before,
            "threshold": state.threshold,
            "n_reference_scores": state.n_reference_scores, "history": history,
            "kept_previous": kept_total, "usable": usable, "state": state}


def compatible(state: DepartureState, ctx: Context, F: np.ndarray) -> bool:
    """A stored state applies to this record: same instruments, features and first-year
    windows, and its refits are a prefix of the current schedule."""
    sched = _refit_schedule(ctx)
    n_ref = int(sum(e <= ctx.ref_end for e in ctx.ends))
    return (state.codes == list(ctx.codes) and state.n_ref_windows == n_ref
            and state.ref_z.shape[0] == F.shape[0] and state.ref_z.shape[2:] == F.shape[2:]
            and state.refit_days == sched[:len(state.refit_days)])


def validate_state(state: DepartureState) -> None:
    """Raise ``store.InvalidState`` unless ``state`` is complete and its arrays have matching
    shapes (p instruments, n_ref first-year windows, nf features, R refits)."""
    from . import store as ms

    ms.need(isinstance(state, DepartureState), "not a DepartureState")
    p = len(ms.need_codes(state.codes, "codes"))
    ms.need(p > 0, "no instruments")
    ms.need_float(state.threshold, "threshold")
    ms.need(isinstance(state.n_ref_windows, int) and state.n_ref_windows >= 0, "n_ref_windows")
    z = ms.need_array(state.ref_z, "ref_z", 3, "f", (p, state.n_ref_windows, None))
    nf = z.shape[2]
    ms.need_array(state.ref_before, "ref_before", 3, "f", z.shape)
    ms.need_array(state.ref_scores, "ref_scores", 2, "f", (p, state.n_ref_windows))
    ms.need_array(state.init_med, "init_med", 2, "f", (p, nf))
    ms.need_array(state.init_spread, "init_spread", 2, "f", (p, nf))
    ms.need_array(state.init_has, "init_has", 1, "b", (p,))
    R = len(state.refit_days)
    ms.need(all(isinstance(t, int) for t in state.refit_days), "refit_days")
    ms.need_array(state.refit_med, "refit_med", 3, "f", (R, p, nf))
    ms.need_array(state.refit_spread, "refit_spread", 3, "f", (R, p, nf))
    ms.need_array(state.refit_has, "refit_has", 2, "b", (R, p))
    ms.need(isinstance(state.history, list) and all(isinstance(h, dict)
                                                    for h in state.history), "history")


def state_to_payload(state: DepartureState) -> tuple[dict, dict[str, np.ndarray]]:
    body = {"codes": state.codes, "n_ref_windows": state.n_ref_windows,
            "threshold": state.threshold, "n_reference_scores": state.n_reference_scores,
            "refit_days": [int(t) for t in state.refit_days],
            "refit_kept": [int(k) for k in state.refit_kept], "history": state.history,
            "train_end": None if state.train_end is None else int(state.train_end.value)}
    arrays = {"ref_z": state.ref_z, "ref_before": state.ref_before,
              "ref_scores": state.ref_scores, "init_med": state.init_med,
              "init_spread": state.init_spread, "init_has": state.init_has,
              "refit_med": state.refit_med, "refit_spread": state.refit_spread,
              "refit_has": state.refit_has}
    return body, arrays


def state_from_payload(meta: dict, arrays: dict[str, np.ndarray]) -> DepartureState:
    a = {k: np.asarray(arrays[k]) for k in ("ref_z", "ref_before", "ref_scores", "init_med",
                                            "init_spread", "init_has", "refit_med",
                                            "refit_spread", "refit_has")}
    return DepartureState(
        list(meta["codes"]), int(meta["n_ref_windows"]), float(meta["threshold"]),
        int(meta["n_reference_scores"]), a["ref_z"], a["ref_before"], a["ref_scores"],
        a["init_med"], a["init_spread"], a["init_has"].astype(bool),
        [int(t) for t in meta["refit_days"]], a["refit_med"], a["refit_spread"],
        a["refit_has"].astype(bool), [int(k) for k in meta["refit_kept"]],
        [dict(h) for h in meta["history"]],
        None if meta["train_end"] is None else pd.Timestamp(int(meta["train_end"])))


def departure_inputs(ad: AssetData, window_days: int) -> dict:
    """``fingerprint_inputs`` of the departure reference of the asset."""
    from . import store as ms

    return ms.fingerprint_inputs(
        ad, "departure_reference", ms.asset_subject(window_days), SCHEMA_VERSION,
        {"window_days": int(window_days), "cv_blocks": CV_BLOCKS,
         "cv_buffer_windows": CV_BUFFER_WINDOWS, "score_quantile": SCORE_QUANTILE,
         "min_ref_windows": MIN_REF_WINDOWS, "guard_ok_share": GUARD_OK_SHARE,
         "recon_max": RECON_MAX, "z_clip": Z_CLIP})


def departure_window(ctx: Context, state: DepartureState, inputs: list[str]) -> dict:
    """Training window: from the first reading to the day of the last stored refit (the
    first-year reference end without refits)."""
    from . import store as ms

    end = state.train_end if state.train_end is not None else ctx.ref_end
    return ms.make_train_window(ctx.ad, inputs, ms.first_reading(ctx.ad, inputs), end,
                                int(ctx.days.searchsorted(end, "right")))


# =========================================================================== changes
def _feature_label(feature: str, driver: str | None, lag: int) -> str:
    dl = DRIVER_LABEL.get(driver or "", driver or "driver")
    if driver == "rainfall":
        dl = "7-day rainfall"
    return {"level": "Level vs load-based expectation",
            "trend": "Trend of the unexplained part",
            "driver_sensitivity": f"Response to {dl}" + (f" ({lag} d later)" if lag else ""),
            "response_lag": f"Response delay after {dl}",
            "noise": "Short-term scatter (noise)",
            "autocorrelation": "Day-to-day persistence (autocorrelation)",
            "driver_correlation": f"Correlation with {dl}"}[feature]


def _unit(feature: str, m: dict) -> str:
    u = m["unit"]
    if feature in ("level", "noise"):
        return u
    if feature == "trend":
        return f"{u}/month"
    if feature == "driver_sensitivity":
        du = "mm (7-day rain)" if m["driver"] == "rainfall" else m["driver_unit"]
        return f"{u}/{du}" if du else u
    if feature == "response_lag":
        return "days"
    return ""


def feature_changes(code: str, w: int, dep: dict, F: np.ndarray, j: int, meta: dict
                    ) -> list[dict]:
    m = meta[code]
    out = []
    for f, name in enumerate(FEATURES):
        z = dep["z"][j, w, f]
        if not np.isfinite(z):
            continue
        drv = m["driver"] if name in DRIVER_FEATURES else None
        digits = 2 if name in ("autocorrelation", "driver_correlation") else 4
        out.append({"sensor_code": code, "feature": name, "driver": drv,
                    "label": _feature_label(name, m["driver"], m["lag"]),
                    "before": rnd(dep["before"][j, w, f], digits),
                    "after": rnd(F[j, w, f], digits), "unit": _unit(name, m),
                    "z": round(float(z), 2)})
    return sorted(out, key=lambda c: -abs(c["z"]))


def _fmt(v: float | None, unit: str) -> str:
    if v is None:
        return "?"
    a = abs(v)
    s = f"{v:+.0f}" if a >= 100 else f"{v:+.1f}" if a >= 1 else f"{v:+.2f}"
    return f"{s} {unit}".strip()


def phrase(ch: dict, kind: str) -> str:
    """Plain-language statement of one feature change."""
    noun = NOUN.get(kind, kind.replace("_", " "))
    up = ch["z"] > 0
    f, d = ch["feature"], DRIVER_LABEL.get(ch["driver"] or "", "its driver")
    b, a, u = ch["before"], ch["after"], ch["unit"]
    code = ch["sensor_code"]
    if f == "level":
        return f"{noun} {'above' if up else 'below'} the load-based expectation " \
               f"({_fmt(a, u)}, {code})"
    if f == "trend":
        return f"{noun} {'rising' if up else 'falling'} without a load cause " \
               f"({_fmt(a, u)}, {code})"
    if f == "driver_sensitivity":
        weaker = abs(a or 0) < abs(b or 0)
        return f"{noun} responding {'less' if weaker else 'more'} to {d} " \
               f"({_fmt(b, '')} -> {_fmt(a, u)}, {code})"
    if f == "driver_correlation":
        weaker = abs(a or 0) < abs(b or 0)
        return (f"{noun} no longer following {d}" if weaker
                else f"{noun} following {d} more closely") + f" (r {b:.2f} -> {a:.2f}, {code})"
    if f == "response_lag":
        return f"{noun} reacting {'later' if up else 'sooner'} to {d} " \
               f"({b:.0f} -> {a:.0f} days, {code})"
    if f == "noise":
        return (f"{noun} noisier ({code})" if up
                else f"{noun} unusually quiet, possible stuck reading ({code})")
    return f"{noun} {'smoother' if up else 'more erratic'} day to day ({code})"


def _headline_parts(changes: list[dict], kind_of: dict[str, str], n_sensors: int
                    ) -> list[str]:
    """The two strongest statements; the same statement on several instruments of one kind
    is merged ("pore pressure above ... (+18 kPa, PZ-01; +33 kPa, PZ-03)")."""
    parts: list[tuple[tuple, list[dict]]] = []
    seen: set[str] = set()
    for ch in changes:
        key = (NOUN.get(kind_of[ch["sensor_code"]]), ch["feature"], ch["z"] > 0)
        same = next((p for p in parts if p[0] == key), None)
        if same is not None:
            same[1].append(ch)
            continue
        if ch["sensor_code"] in seen and len(seen) < n_sensors:
            continue
        if len(parts) == 2:
            continue
        seen.add(ch["sensor_code"])
        parts.append((key, [ch]))
    out = []
    for _, chs in parts:
        text = phrase(chs[0], kind_of[chs[0]["sensor_code"]])
        if len(chs) > 1 and text.endswith(")") and "(" in text:
            head, inner = text[: text.rindex("(")], text[text.rindex("(") + 1: -1]
            if ", " in inner:
                items = [inner]
                for c in chs[1:]:
                    t = phrase(c, kind_of[c["sensor_code"]])
                    items.append(t[t.rindex("(") + 1: -1])
                text = f"{head}({'; '.join(items)})"
            else:
                text = f"{head}({', '.join(c['sensor_code'] for c in chs)})"
        out.append(text)
    return out


def _select_changes(per_sensor: dict[str, list[dict]]) -> list[dict]:
    """Strongest changes, at least the best one of each instrument first (max 4)."""
    best = sorted((chs[0] for chs in per_sensor.values() if chs and abs(chs[0]["z"]) >= CHANGE_Z),
                  key=lambda c: -abs(c["z"]))
    picked = best[:MAX_CHANGES]
    rest = sorted((c for chs in per_sensor.values() for c in chs[1:]
                   if abs(c["z"]) >= CHANGE_Z), key=lambda c: -abs(c["z"]))
    for c in rest:
        if len(picked) >= MAX_CHANGES:
            break
        if sum(x["sensor_code"] == c["sensor_code"] for x in picked) < 2:
            picked.append(c)
    if not picked:          # nothing above CHANGE_Z: still report the strongest one
        picked = sorted((c for chs in per_sensor.values() for c in chs[:1]),
                        key=lambda c: -abs(c["z"]))[:1]
    return sorted(picked, key=lambda c: -abs(c["z"]))


def _zone_label(zones: list[str]) -> str:
    names = [z.replace("_", " ") for z in zones if z] or ["asset"]
    text = " / ".join(names)
    return text[0].upper() + text[1:]


# =========================================================================== RCA checks
def suggested_checks(ad: AssetData, sensors: list[str], changes: list[dict]) -> list[str]:
    """RCA hypotheses of the asset type that fit the changed kinds and directions, then
    generic field checks."""
    from .rca import HYPOTHESES, hypotheses_for

    kinds = {ad.spec(s).kind for s in sensors}

    def moved(kset: set[str], sign: int | None = None, feats=("level", "trend")) -> bool:
        return any(ad.spec(c["sensor_code"]).kind in kset and c["feature"] in feats
                   and (sign is None or np.sign(c["z"]) == sign) for c in changes)

    weaker_seepage = any(ad.spec(c["sensor_code"]).kind in SEEPAGE and c["feature"] in
                         ("driver_sensitivity", "driver_correlation")
                         and abs(c["after"] or 0) < abs(c["before"] or 0) for c in changes)
    fit = {"drain_blockage": 2 * moved(HYDRAULIC, 1) + 2 * (moved(SEEPAGE, -1) or weaker_seepage),
           "internal_erosion": 2 * moved(SEEPAGE, 1) + moved(MOISTURE, 1) + moved(HYDRAULIC, 1),
           "pore_pressure_driven_movement": (moved(HYDRAULIC, 1) and moved(DEFORMATION)) * 3,
           "progressive_slope_failure": 2 * moved(DEFORMATION, None, ("trend",))
           + moved(HYDRAULIC, 1),
           "dewatering_failure": 2 * moved(HYDRAULIC, 1),
           "excavation_induced_movement": 2 * moved(DEFORMATION) + moved(STRUCTURAL),
           "groundwater_drawdown_settlement": 2 * moved(HYDRAULIC, -1) + moved(SETTLEMENT),
           "subgrade_settlement": 2 * moved(SETTLEMENT) + moved(HYDRAULIC, 1)}
    applicable = set(hypotheses_for(ad.asset_type))
    ranked = sorted((h for h, s in fit.items() if s > 0 and h in applicable
                     and RCA_HYPOTHESES[h]["category"] == "structural"),
                    key=lambda h: -fit[h])
    out = [f"{h}: {HYPOTHESES[h].title}. {HYPOTHESES[h].actions[0]}" if HYPOTHESES[h].actions
           else f"{h}: {HYPOTHESES[h].title}" for h in ranked[:3]]
    if len(sensors) == 1:
        out.insert(0, "instrument_drift: a lone instrument changed; rule out the instrument "
                      "first (calibration, logger, cable) before a physical cause")
    zones = sorted({ad.spec(s).zone for s in sensors if ad.spec(s).zone})
    out += [f"Take manual readings of {', '.join(sensors[:6])} to confirm the instrument "
            "values.",
            f"Visual inspection of the {', '.join(z.replace('_', ' ') for z in zones) or 'area'}"
            " (wet patches, cracks, turbid seepage, deformation).",
            "Check the maintenance and site-works log for the start date."]
    if kinds & (HYDRAULIC | SEEPAGE):
        out.append("Check the drain outlets and the seepage measuring weir for blockage or "
                   "debris.")
    return out


# =========================================================================== findings
def _runs(above: np.ndarray) -> list[tuple[int, int]]:
    out, w, n = [], 0, len(above)
    while w < n:
        if not above[w]:
            w += 1
            continue
        e = w
        while e + 1 < n and above[e + 1]:
            e += 1
        if e - w + 1 >= PERSISTENCE:
            out.append((w, e))
        w = e + 1
    return out


def _confidence(points: int, reasons_neg: int, n_sensors: int) -> str:
    if n_sensors == 1:
        return "medium" if points >= 4 and reasons_neg == 0 else "low"
    if points >= 5 and reasons_neg <= 1:
        return "high"
    if points >= 3:
        return "medium"
    return "low"


def _run_faults(ad: AssetData, code: str) -> list:
    from .faults import fault_periods

    return [p for p in fault_periods(ad, code) if p.kind in TAINT_KINDS]


def _span_fault(periods: list, lo: pd.Timestamp, hi: pd.Timestamp):
    """First quality-fault period of the instrument overlapping [lo, hi], else None."""
    for p in periods:
        start = pd.Timestamp(p.start).tz_localize(None) if pd.Timestamp(p.start).tzinfo \
            else pd.Timestamp(p.start)
        end = None if p.end is None else (pd.Timestamp(p.end).tz_localize(None)
                                          if pd.Timestamp(p.end).tzinfo else pd.Timestamp(p.end))
        if start <= hi and (end is None or end >= lo):
            return {"kind": p.kind, "start": start.normalize()}
    return None


def _group_runs(ad: AssetData, runs: list[dict]) -> list[dict]:
    """Group departure runs into findings. Clean runs form findings of coupled instruments;
    a run whose instrument has a quality fault in its span ("tainted") never seeds or bridges
    a clean finding: it is attached to a coupled clean finding as a caveat, or forms a
    data-quality finding of its own."""
    from .behaviour import coupled

    groups: list[dict] = []
    window = pd.Timedelta(days=COUPLING_DAYS)
    span_window = pd.Timedelta(days=FINDING_SPAN_DAYS)
    continue_window = pd.Timedelta(days=CONTINUE_DAYS)
    for r in runs:
        tainted = r["fault"] is not None
        storm = r["storm"] is not None
        fit = [g for g in groups if _fits(g, tainted, storm)]
        # a renewed departure continues the instrument's finding (CONTINUE_DAYS); otherwise
        # it joins a finding of coupled instruments whose latest departure started within
        # COUPLING_DAYS and that began at most FINDING_SPAN_DAYS ago
        target = next((g for g in fit if any(m["code"] == r["code"] for m in g["members"])
                       and r["at"] - g["last_end"] <= continue_window), None)
        if target is None:
            target = next((g for g in fit if r["at"] - g["last"] <= window
                           and r["at"] - g["first"] <= span_window
                           and any(coupled(ad, r["code"], m["code"]) for m in _pool(g))),
                          None)
        if target is None:
            groups.append({"members": [r], "first": r["at"], "last": r["at"],
                           "last_end": r["end"], "storm": storm, "quality": tainted,
                           "merged": []})
            continue
        target["members"].append(r)
        if not tainted or target["quality"]:
            target["first"] = min(target["first"], r["at"])
            target["last"] = max(target["last"], r["at"])
            target["last_end"] = max(target["last_end"], r["end"])
    return groups


def _fits(g: dict, tainted: bool, storm: bool) -> bool:
    """A tainted run may join any non-storm finding (as a caveat); a clean run only a clean
    finding of the same storm / non-storm kind."""
    if tainted:
        return not g["storm"]
    return g["storm"] == storm and not g["quality"]


def _pool(g: dict) -> list[dict]:
    """Members a new run may couple to: never a tainted member of a clean finding."""
    return g["members"] if g["quality"] else [m for m in g["members"] if m["fault"] is None]


def _clean_codes(g: dict) -> list[str]:
    return sorted({m["code"] for m in g["members"] if m["fault"] is None})


def _merge_lone(ad: AssetData, groups: list[dict], warnings: list) -> list[dict]:
    """A finding of one (clean) instrument is the same change as a multi-instrument finding
    when an early warning names it together with its instruments, or it shares their zone,
    or it is a coupled kind within the coupling radius (links in that order of strength;
    ties go to the closer start), and it started at most MERGE_LEAD_DAYS before that finding
    (an early sign) or while it was active. It is merged, so the first sign of an event is
    not left on its own as "instrument fault as likely". Chosen on the dev seed (dam SM-03
    35 d and metro SP-01 49 d before their coupled findings)."""
    from .behaviour import coupled

    lead = pd.Timedelta(days=MERGE_LEAD_DAYS)
    window = pd.Timedelta(days=COUPLING_DAYS)
    multi = [g for g in groups if not g["storm"] and not g["quality"]
             and len(_clean_codes(g)) >= 2]
    lone = sorted((g for g in groups if not g["storm"] and not g["quality"]
                   and len(_clean_codes(g)) == 1), key=lambda g: g["first"])
    merged_away = []
    for g in lone:
        code = _clean_codes(g)[0]
        cands = [m for m in multi
                 if m["first"] - lead <= g["first"] <= m["last_end"] + window]
        if not cands:
            continue

        # strongest link first: named together in one early warning (they moved together in
        # the data), then the same zone, then coupled kinds within the coupling radius
        links = []
        for m in cands:
            mc = _clean_codes(m)
            lo = min(g["first"], m["first"]) - window
            hi = max(g["last_end"], m["last_end"]) + window
            if any(code in w["sensors"] and set(w["sensors"]) & set(mc) and lo <= t <= hi
                   for t, w in warnings):
                links.append((0, m, "warning"))
            elif any(ad.spec(c).zone and ad.spec(c).zone == ad.spec(code).zone for c in mc):
                links.append((1, m, "zone"))
            elif any(coupled(ad, code, c) for c in mc):
                links.append((2, m, "coupled"))
        if not links:
            continue
        _, m, how = min(links, key=lambda x: (x[0], abs((x[1]["first"] - g["first"]).days)))
        m["members"] += g["members"]
        m["first"] = min(m["first"], g["first"])
        m["last"] = max(m["last"], g["last"])
        m["last_end"] = max(m["last_end"], g["last_end"])
        m["merged"].append((code, how, g["first"]))
        merged_away.append(id(g))
    return [g for g in groups if id(g) not in merged_away]


def findings(ctx: Context, F: np.ndarray, dep: dict, meta: dict, result: dict) -> list[dict]:
    ad, codes, ends, days = ctx.ad, ctx.codes, ctx.ends, ctx.days
    from . import alerts

    thr = dep["threshold"]
    scores = dep["scores"]
    ref_w = np.array([e <= ctx.ref_end for e in ends])
    storms = _storms(ctx)
    scatter = [FEATURES.index("noise"), FEATURES.index("autocorrelation")]
    win = pd.Timedelta(days=ctx.window_days)
    runs = []
    for j, code in enumerate(codes):
        above = np.nan_to_num(scores[j], nan=0.0) > thr
        above &= ~ref_w
        periods = None
        for a, b in _runs(above):
            peak = a + int(np.nanargmax(scores[j, a: b + 1]))
            zp = np.abs(np.nan_to_num(dep["z"][j, peak]))
            top2 = set(np.argsort(zp)[::-1][:2].tolist())
            lo_d = ends[a] - pd.Timedelta(days=ctx.window_days + 30)
            storm = [s for s in storms if lo_d <= s["start"] <= ends[a]]
            if periods is None:
                periods = _run_faults(ad, code)
            fault = _span_fault(periods, ends[a] - win - pd.Timedelta(days=14),
                                ends[b] + pd.Timedelta(days=1))
            runs.append({"code": code, "j": j, "a": a, "b": b, "peak": peak,
                         "at": ends[a + PERSISTENCE - 1], "end": ends[b],
                         "peak_score": float(scores[j, peak]), "fault": fault,
                         # departure only in scatter right after rainfall beyond the
                         # reference maximum: a storm response, not a structural change
                         "storm": storm[0] if storm and top2 <= set(scatter)
                         and fault is None else None})
    runs.sort(key=lambda r: r["at"])
    warnings = [(pd.Timestamp(w["raised_at"]).tz_convert(None), w)
                for w in result.get("warnings", [])]
    groups = _merge_lone(ad, _group_runs(ad, runs), warnings)

    transitions = result.get("transitions", [])
    try:
        asset_eps = alerts.asset_episodes(ad, result)
    except Exception:  # noqa: BLE001 - alert ids are a convenience, never fail the assessment
        asset_eps = []
    sensor_eps: dict[str, list[dict]] = {}
    mh = (result.get("model_health") or {}).get("status", "healthy")
    out = []
    for g in groups:
        quality = g["quality"]
        members = g["members"] if quality else [m for m in g["members"] if m["fault"] is None]
        tainted = [] if quality else [m for m in g["members"] if m["fault"] is not None]
        # one entry per instrument: its earliest run start, latest run end, strongest window
        by = _by_instrument(members)
        sensors = sorted(by, key=lambda c: by[c]["at"])
        started = min(by[c]["at"] for c in sensors)
        last_w = max(by[c]["b"] for c in sensors)
        ended = ends[last_w]
        per_sensor = {c: feature_changes(c, by[c]["peak"], dep, F, by[c]["j"], meta)
                      for c in sensors}
        changes = _select_changes(per_sensor)
        zones_count: dict[str, int] = {}
        for c in sensors:
            zones_count[ad.spec(c).zone] = zones_count.get(ad.spec(c).zone, 0) + 1
        zones = sorted(zones_count, key=lambda z: (-zones_count[z],
                                                   min(by[c]["at"] for c in sensors
                                                       if ad.spec(c).zone == z)))
        kinds = sorted({ad.spec(c).kind for c in sensors})

        # ---- evidence agreement
        lo_day = started - pd.Timedelta(days=ctx.window_days + 14)
        hi_day = ended + pd.Timedelta(days=1)
        sel = np.asarray((days >= lo_day) & (days < hi_day))
        idx = [codes.index(c) for c in sensors]
        pos_r, neg_r, pts, neg = [], [], 0, 0
        if quality:
            neg += 2
            neg_r.append("the quality checks flag a fault on "
                         + ", ".join(f"{c} ({by[c]['fault']['kind']}, from "
                                     f"{by[c]['fault']['start'].date()})" for c in sensors)
                         + " during this departure: a data-quality problem is the likely "
                           "cause; " + DATA_QUALITY_MARK)
        elif len(sensors) >= 2:
            pts += 2 if len(kinds) >= 2 else 1
            last_start = max(by[c]["at"] for c in sensors)
            when = (f"on {started.date()}" if last_start == started
                    else f"between {started.date()} and {last_start.date()}")
            pos_r.append(f"{len(sensors)} instruments of {len(kinds)} kind(s) "
                         f"({', '.join(kinds)}) departed {when}")
            for code, how, when in g["merged"]:
                why = {"warning": "is named with them in the same early warning",
                       "zone": "is in the same zone",
                       "coupled": "is a coupled kind within the coupling radius"}[how]
                pos_r.append(f"{code} departed on its own ({when.date()}) and {why}: treated "
                             f"as part of the same change and merged into this finding")
        else:
            neg += 1
            neg_r.append("only one instrument changed: an instrument fault is as likely as a "
                         "physical change")
        n_win = last_w - min(by[c]["a"] for c in sensors) + 1
        if n_win >= 4:
            pts += 1
            pos_r.append(f"persistent: {n_win} consecutive weekly windows "
                         f"(~{n_win * 7} days)")
        else:
            neg_r.append(f"short: {n_win} windows so far")
        out_days = np.flatnonzero(sel & ctx.mspc_out)
        mspc_hit = [i for i in out_days if set(np.argsort(ctx.rbc_share[i])[::-1][:2]) & set(idx)]
        if mspc_hit:
            pts += 1
            tops = np.argsort(ctx.rbc_share[mspc_hit[0]])[::-1][:2]
            pos_r.append(f"MSPC (asset-level PCA) out of control from "
                         f"{days[mspc_hit[0]].date()} with "
                         f"{', '.join(codes[t] for t in tops)} as top contributors")
        else:
            neg_r.append("MSPC (asset-level PCA) does not single these instruments out")
        al = [codes[j] for j in idx if ctx.alert_cells[sel, j].any()]
        if al:
            pts += 1
            first = min(days[sel][ctx.alert_cells[sel, codes.index(c)]][0] for c in al)
            pos_r.append(f"health check ALERT on {', '.join(al)} (first {first.date()})")
        else:
            neg_r.append("health check (load-corrected residual) shows no ALERT for these "
                         "instruments")
        trs = [t for t in transitions if t["sensor_code"] in sensors
               and lo_day <= pd.Timestamp(t["at"]).tz_convert(None) < hi_day]
        if trs:
            pts += 1
            pos_r.append("behaviour-cluster transition of "
                         + ", ".join(sorted({t["sensor_code"] for t in trs})))
        else:
            neg_r.append("no behaviour-cluster transition")
        if not quality:
            q_lo = np.asarray((days >= started - pd.Timedelta(days=30)) & (days < hi_day))
            faulty = [codes[j] for j in idx if ctx.fault_cells[q_lo, j].any()]
            if faulty:
                neg += 1
                neg_r.append(f"data quality: fault, gap or reconstruction on "
                             f"{', '.join(faulty)} within 30 days (reconstructed windows are "
                             f"not scored)")
            else:
                pos_r.append("no data-quality fault or correction on these instruments")
        for code in sorted({m["code"] for m in tainted}):
            f0 = next(m["fault"] for m in tainted if m["code"] == code)
            neg_r.append(f"{code} also departed, but the quality checks flag a fault on it "
                         f"({f0['kind']}, from {f0['start'].date()}): not counted as "
                         f"evidence")
        if mh != "healthy":
            neg += 1
            neg_r.append(f"behaviour model health is {mh.replace('_', ' ')}")
        else:
            pos_r.append("behaviour model healthy")
        storm_at = next((m["storm"] for m in members if m["storm"] is not None), None)
        if storm_at is not None:
            neg += 2
            neg_r.append(f"only the short-term scatter changed, after rainfall beyond anything "
                         f"in the reference (7-day total above the reference maximum from "
                         f"{storm_at['start'].date()}, peak day {storm_at['peak'].date()} with "
                         f"{storm_at['peak_mm']:.0f} mm): most likely a storm response")
        confidence = ("low" if storm_at is not None or quality
                      else _confidence(pts, neg, len(sensors)))

        # ---- related alert episodes (health / MSPC); behaviour episodes assigned below
        related = []
        for c in sensors:
            if c not in sensor_eps:
                sensor_eps[c] = alerts.sensor_episodes(ad, c)
            for e in sensor_eps[c]:
                es = pd.Timestamp(e["start"]).tz_convert(None)
                ee = pd.Timestamp(e["end"]).tz_convert(None) if e["end"] else days[-1]
                if e["source"] in ("health", "quality") and es < hi_day and ee >= lo_day \
                        and (quality or e["source"] == "health"):
                    related.append((es, e["id"]))
        for e in asset_eps:
            es = pd.Timestamp(e["start"]).tz_convert(None)
            if e["source"] == "mspc" and lo_day <= es < hi_day and mspc_hit and not quality:
                related.append((es, e["id"]))

        kind_of = {c: ad.spec(c).kind for c in sensors}
        heads = _headline_parts(changes, kind_of, len(sensors))
        lone = "" if len(sensors) > 1 else " (single instrument)"
        if storm_at is not None:
            lone += (f" after the {storm_at['peak'].strftime('%d %b')} storm (likely storm "
                     f"response)")
        if quality:
            lone += " with a data-quality fault flagged (likely an instrument or telemetry " \
                    "problem)"
        headline = (f"{_zone_label(zones)}: {' and '.join(heads)}{lone} since "
                    f"{started.strftime('%d %b %Y')}")
        fid = "bf-" + _hid_short(ad.asset_id, ",".join(sensors), started.isoformat())
        out.append({"id": fid, "level": "WATCH", "zone": zones[0] if zones else "",
                    "sensors": sensors, "started": iso(started), "headline": headline,
                    "changes": changes, "confidence": confidence,
                    "warning_id": None, "related_alert_ids": [],
                    "suggested_checks": suggested_checks(ad, sensors, changes),
                    # extras (BehaviourFinding is strict, so they are stripped by finalise())
                    "_pos": pos_r, "_neg": neg_r, "_related": related, "_al": bool(al),
                    "_mspc": bool(mspc_hit), "_storm": storm_at is not None,
                    "_quality": quality, "_last_w": last_w, "_ended": ended,
                    "_zones": zones, "_lo": lo_day, "_hi": hi_day,
                    "_peak": max(by[c]["peak_score"] for c in sensors)})
    _related_lone(ctx, out)
    _assign_warnings(ad, out, warnings, asset_eps)
    for f in out:
        f["confidence_reasons"] = [f"+ {r}" for r in f["_pos"]] + [f"- {r}" for r in f["_neg"]]
    return sorted(out, key=rank_key)


DATA_QUALITY_MARK = "not counted as a behaviour change"


def is_data_quality(finding: dict) -> bool:
    """True for a finding whose only departures coincide with quality faults (its reasons
    carry DATA_QUALITY_MARK); it is not evidence of a behaviour change."""
    return any(DATA_QUALITY_MARK in r for r in finding.get("confidence_reasons", []))


def _by_instrument(members: list[dict]) -> dict[str, dict]:
    by: dict[str, dict] = {}
    for r in members:
        cur = by.get(r["code"])
        if cur is None:
            by[r["code"]] = dict(r)
        else:
            cur["a"], cur["b"] = min(cur["a"], r["a"]), max(cur["b"], r["b"])
            if r["peak_score"] > cur["peak_score"]:
                cur["peak"], cur["peak_score"] = r["peak"], r["peak_score"]
            cur["at"] = min(cur["at"], r["at"])
    return by


def _related_lone(ctx: Context, finds: list[dict]) -> None:
    """A single-instrument finding that the asset-level MSPC singles out together with an
    instrument of a concurrent multi-instrument finding (both among the top two
    reconstruction-based contributors on an out-of-control day) is reported as related to
    it instead of "instrument fault as likely". Weaker than coupling, so it is not merged."""
    codes, days = ctx.codes, ctx.days
    multi = [f for f in finds if len(f["sensors"]) >= 2 and not f["_storm"]
             and not f["_quality"]]
    for f in finds:
        if len(f["sensors"]) != 1 or f["_storm"] or f["_quality"]:
            continue
        j = codes.index(f["sensors"][0])
        sel = np.asarray((days >= f["_lo"]) & (days < f["_hi"]))
        for i in np.flatnonzero(sel & ctx.mspc_out):
            tops = [codes[t] for t in np.argsort(ctx.rbc_share[i])[::-1][:2]]
            if codes[j] not in tops:
                continue
            other = next((m for m in multi if set(tops) & set(m["sensors"])
                          and m["_lo"] <= days[i] < m["_hi"]), None)
            if other is None:
                continue
            partner = next(c for c in tops if c in other["sensors"])
            f["_neg"] = [r for r in f["_neg"] if not r.startswith("only one instrument")]
            f["_neg"].insert(0, f"only one instrument here, but the asset-level MSPC names it "
                                f"together with {partner} of finding {other['id']} "
                                f"({_zone_label(other['_zones'])}) as top contributors on "
                                f"{days[i].date()}: probably related to that change")
            break


def _assign_warnings(ad: AssetData, finds: list[dict], warnings: list, asset_eps: list
                     ) -> None:
    """One verdict target per finding. Early warnings naming the same instruments (a WATCH
    and its MSPC-confirmed ALERT) are one episode, the unit the track record counts. Each
    episode is assigned to exactly one finding: among the (non-storm, non-data-quality)
    findings overlapping it in time (finding span +- COUPLING_DAYS), the one sharing the
    most instruments with it, then the closer start. A finding's warning_id and its
    source == "behaviour" AlertEpisode ids come only from the episodes assigned to it, so
    no two findings share a behaviour episode; health and MSPC episodes are context only."""
    from . import alerts

    window = pd.Timedelta(days=COUPLING_DAYS)
    episodes: dict[frozenset, list] = {}
    for t, w in sorted(warnings, key=lambda x: x[0]):
        episodes.setdefault(frozenset(w["sensors"]), []).append((t, w))
    assigned: dict[int, list] = {id(f): [] for f in finds}
    for key, eps in episodes.items():
        best, best_key = None, None
        for f in finds:
            if f["_storm"] or f["_quality"]:
                continue
            start = pd.Timestamp(f["started"]).tz_convert(None)
            overlap = len(key & set(f["sensors"]))
            if not overlap or not any(start - window <= t <= f["_ended"] + window
                                      for t, _ in eps):
                continue
            k = (overlap, -min(abs((t - start).days) for t, _ in eps))
            if best_key is None or k > best_key:
                best, best_key = f, k
        if best is not None:
            assigned[id(best)] += eps
    behaviour_ep = {e["id"]: pd.Timestamp(e["start"]).tz_convert(None)
                    for e in asset_eps if e["source"] == "behaviour"}
    for f in finds:
        eps = assigned[id(f)]
        alert_w = [w for _, w in eps if w["level"] == "ALERT"]
        f["warning_id"] = (alert_w or [w for _, w in eps] or [{"id": None}])[0]["id"]
        related = list(f["_related"])
        for _, w in eps:
            eid = alerts._hid("asset", "behaviour", w["id"])
            if eid in behaviour_ep:
                related.append((behaviour_ep[eid], eid))
        f["related_alert_ids"] = [i for _, i in sorted(set(related))][:12]
        if f["_storm"] or f["_quality"]:
            f["level"], f["warning_id"] = "WATCH", None
        else:
            f["level"] = "ALERT" if alert_w or (len(f["sensors"]) >= 2 and f["_al"]
                                                and f["_mspc"]) else "WATCH"


def _storms(ctx: Context) -> list[dict]:
    """Storms: runs of days whose 7-day rainfall exceeds the largest 7-day rainfall of the
    first-year reference. ``start`` = first such day (used for matching departures), ``peak``
    = the day of most rain inside the run and the 7 days before it (used to name the storm:
    the 7-day sum crosses the reference maximum days before the heaviest rain)."""
    ad, days = ctx.ad, ctx.days
    if "rainfall" not in ad.driver_sensors:
        return []
    rain = ad.driver_frame("D").reindex(days)["rainfall"].fillna(0.0)
    r = rain.to_numpy()
    r7 = rain.rolling(7, min_periods=1).sum().to_numpy()
    ref = np.asarray(days <= ctx.ref_end)
    if not ref.any():
        return []
    over = (r7 > r7[ref].max()) & ~ref
    out = []
    for s in np.flatnonzero(over & ~np.concatenate([[False], over[:-1]])):
        e = s
        while e + 1 < len(over) and over[e + 1]:
            e += 1
        lo = max(0, s - 6)
        p = lo + int(np.argmax(r[lo: e + 1]))
        out.append({"start": days[s], "end": days[e], "peak": days[p],
                    "peak_mm": float(r[p])})
    return out


def rank_key(f: dict):
    conf = {"high": 0, "medium": 1, "low": 2}[f["confidence"]]
    return (f.get("_quality", False), f["level"] != "ALERT", conf, -len(f["sensors"]),
            -f.get("_peak", 0.0))


def _hid_short(*parts) -> str:
    import hashlib

    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


# =========================================================================== summary
def summary(ctx: Context, dep: dict, finds: list[dict]) -> dict:
    """Asset sentence. A finding is open while any of its instruments was above the threshold
    within the last RETURN_WINDOWS windows (one window below is not "back to normal").
    Data-quality findings are not counted. The headline is the top-ranked open finding (ALERT
    first, then confidence, then instrument count) and ``since`` is that finding's start, so
    the date in the sentence and ``since`` agree."""
    total = len(ctx.codes)
    if not np.isfinite(dep["scores"]).any():
        return {"status": "unknown", "since": None, "headline":
                "Not enough data to compare behaviour with a reference period.",
                "sensors_departed": 0, "sensors_total": total}
    n_w = len(ctx.ends)
    is_open = [f for f in finds if n_w - 1 - f["_last_w"] < RETURN_WINDOWS]
    active = sorted((f for f in is_open if not f["_quality"]), key=rank_key)
    quality = [f for f in is_open if f["_quality"]]
    q_note = (f" Not counted: {', '.join(s for f in quality for s in f['sensors'])} "
              f"(departure with a data-quality fault flagged)." if quality else "")
    departed = sorted({s for f in active for s in f["sensors"]})
    last = ctx.ends[-1].strftime("%d %b %Y")
    if not active:
        past = [f for f in finds if not f["_quality"]]
        tail = (f" {len(past)} earlier departure(s) have returned to normal." if past else "")
        return {"status": "normal", "since": None,
                "headline": f"All {total} instruments behave as in their reference period "
                            f"(last window to {last})." + tail + q_note,
                "sensors_departed": 0, "sensors_total": total}
    status = "abnormal" if any(f["level"] == "ALERT" for f in active) else "changing"
    top = active[0]
    since = pd.Timestamp(top["started"])
    below = n_w - 1 - top["_last_w"]
    quiet = (f" (below the threshold in the last {below} window(s); not yet back to normal)"
             if below else "")
    more = f" (+{len(active) - 1} more finding(s))" if len(active) > 1 else ""
    return {"status": status, "since": iso(since),
            "headline": f"{len(departed)} of {total} instruments behave differently from their "
                        f"reference. {top['headline']}{quiet}{more}.{q_note}",
            "sensors_departed": len(departed), "sensors_total": total}


# =========================================================================== track record
def _onset(e) -> pd.Timestamp:
    return min([e.start, *e.sensor_onsets.values()]) if e.sensor_onsets else e.start


def track_record(ad: AssetData, result: dict, verdicts: dict[str, str] | None = None) -> dict:
    """How the early-warning episodes of this assessment did on the asset's own history.

    An episode = the warnings naming the same instruments (a WATCH and its MSPC-confirmed
    ALERT). Basis ``ground_truth`` when the asset has synthetic incidents (structural events),
    else ``analyst_verdicts`` when any are given (keyed by the behaviour AlertEpisode id or the
    EarlyWarning id), else ``none``."""
    from . import alerts

    ws = sorted(((pd.Timestamp(w["raised_at"]).tz_convert(None), w)
                 for w in result.get("warnings", [])), key=lambda x: x[0])
    episodes: dict[frozenset, list] = {}
    for t, w in ws:
        episodes.setdefault(frozenset(w["sensors"]), []).append((t, w))
    days = result.get("mspc", {}).get("timestamps") or []
    p_start = result.get("reference_end")
    p_end = days[-1] if days else None
    base = {"period_start": p_start, "period_end": p_end, "warnings": len(episodes)}
    notes = ["counts early-warning episodes (a WATCH and its MSPC-confirmed ALERT on the same "
             "instruments are one episode) after the first-year reference"]
    if ad.events:
        events = [e for e in ad.events if e.category == "structural" and e.expected_cause]
        matched, leads_alert, leads_onset, missed_ids = set(), [], [], []
        for e in events:
            onset = _onset(e)
            affected = set(e.expected_cause)
            hits = [(t, w) for t, w in ws if t >= onset and affected & set(w["sensors"])]
            if not hits:
                missed_ids.append(e.event_id)
                continue
            matched.update(w["id"] for _, w in hits)
            t = hits[0][0]
            fa = alerts.first_alert(ad, sorted(affected), after=onset)
            if fa is not None:
                leads_alert.append((fa - t).days)
            leads_onset.append((onset - t).days)
        confirmed = sum(any(w["id"] in matched for _, w in eps) for eps in episodes.values())
        notes.append(f"ground truth: {len(events)} structural incident(s) in the synthetic "
                     f"record; {len(events) - len(missed_ids)} warned")
        if missed_ids:
            notes.append(f"missed: {', '.join(missed_ids)}")
        notes.append("lead vs onset is <= 0 by construction (a warning needs data after the "
                     "onset); it is the detection delay with a minus sign")
        return {"basis": "ground_truth", **base, "confirmed": confirmed,
                "false_alarms": len(episodes) - confirmed, "missed": len(missed_ids),
                "median_lead_days_vs_health_alert":
                    float(np.median(leads_alert)) if leads_alert else None,
                "median_lead_days_vs_onset":
                    float(np.median(leads_onset)) if leads_onset else None, "notes": notes}
    v = dict(verdicts or {})
    if v:
        confirmed = false_alarms = known = unreviewed = 0
        leads = []
        for eps in episodes.values():
            keys = []
            for _, w in eps:
                keys += [alerts._hid("asset", "behaviour", w["id"]), w["id"]]
            vs = {v[k] for k in keys if k in v}
            if "confirmed" in vs:
                confirmed += 1
                t, w = eps[0]
                fa = alerts.first_alert(ad, w["sensors"], after=t - pd.Timedelta(days=90))
                if fa is not None:
                    leads.append((fa - t).days)
            elif "false_alarm" in vs:
                false_alarms += 1
            elif "known_cause" in vs:
                known += 1
            else:
                unreviewed += 1
        notes += [f"analyst verdicts: {confirmed} confirmed, {false_alarms} false alarm(s), "
                  f"{known} known cause, {unreviewed} not reviewed",
                  "missed incidents cannot be counted from verdicts on raised warnings; "
                  "'missed' is 0 by construction"]
        return {"basis": "analyst_verdicts", **base, "confirmed": confirmed,
                "false_alarms": false_alarms, "missed": 0,
                "median_lead_days_vs_health_alert": float(np.median(leads)) if leads else None,
                "median_lead_days_vs_onset": None, "notes": notes}
    notes.append("no ground truth and no analyst verdicts yet: acknowledge behaviour alerts "
                 "with a verdict (confirmed / false_alarm / known_cause) to build a track "
                 "record")
    return {"basis": "none", **base, "confirmed": 0, "false_alarms": 0, "missed": 0,
            "median_lead_days_vs_health_alert": None, "median_lead_days_vs_onset": None,
            "notes": notes}


# =========================================================================== entry
SCORE_COMBINER = "geometric mean of the two largest |z|"
POLICY_TEXT = ("departure = " + SCORE_COMBINER + " (robust z) of seven physics features against "
               "the instrument's own reference windows; rolling guarded reference (windows "
               "ending in [t - {G} - {W} d, t - {G} d), refit every {U} d, guard drops windows "
               "with a health ALERT, quality fault, reconstruction, missing data or a known "
               "early warning; < {M} clean windows keeps the previous reference); first-year "
               "windows scored out-of-sample ({B} time blocks); threshold = 99th percentile of "
               "out-of-sample reference scores pooled over instruments")


def explain(ctx: Context, result: dict, store=None) -> dict:
    """summary, findings, departure (contract fields) + extras for ``result``.

    ``store`` (``store.ModelStoreProtocol``): the departure reference is loaded from it when
    valid, else fitted and put (kind ``departure_reference``, subject ``asset`` / ``asset@wN``)."""
    F, meta = physics_features(ctx)
    state = None
    if store is not None:
        from . import store as ms

        inputs = departure_inputs(ctx.ad, ctx.window_days)
        state = ms.load(store, ctx.ad, "departure_reference", inputs["subject"], inputs,
                        state_from_payload, validate_state)
        try:
            if state is not None and not compatible(state, ctx, F):
                state = None
        except Exception:  # noqa: BLE001 - an unusable stored state is a miss
            state = None
    try:
        dep = departure(ctx, F, state)
    except Exception:
        if state is None:
            raise
        state = None                              # stored state cannot be applied: refit
        dep = departure(ctx, F, None)
    if store is not None and state is None:
        fitted = dep["state"]
        body, arrays = state_to_payload(fitted)
        ms.save(store, "departure_reference", inputs["subject"], inputs, body, arrays,
                departure_window(ctx, fitted, inputs["inputs"]),
                {"threshold": fitted.threshold,
                 "n_reference_scores": fitted.n_reference_scores,
                 "refits": len(fitted.refit_days)})
    finds = findings(ctx, F, dep, meta, result)
    summ = summary(ctx, dep, finds)
    order = sorted(range(len(ctx.codes)), key=lambda j: (ctx.ad.spec(ctx.codes[j]).zone,
                                                        ctx.codes[j]))
    departure_out = {"sensors": [ctx.codes[j] for j in order],
                     "zones": [ctx.ad.spec(ctx.codes[j]).zone for j in order],
                     "scores": [[rnd(v, 2) for v in dep["scores"][j]] for j in order],
                     "threshold": round(dep["threshold"], 3)}
    policy = {"text": POLICY_TEXT.format(G=ctx.guard_days, W=ctx.window_days_ref,
                                         U=ctx.refit_every, M=MIN_REF_WINDOWS, B=CV_BLOCKS),
              "reference_scores": dep["n_reference_scores"], "refits": len(dep["history"]),
              "instrument_refits_kept_previous": dep["kept_previous"],
              "main_driver": {c: {"driver": m["driver"], "reference_r": rnd(m["driver_r"], 3),
                                  "reference_lag_days": m["lag"]} for c, m in meta.items()}}
    return {"summary": summ,
            "findings": [{k: v for k, v in f.items() if not k.startswith("_")} for f in finds],
            "departure": departure_out, "departure_policy": policy}
