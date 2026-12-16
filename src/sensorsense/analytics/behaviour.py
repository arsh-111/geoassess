"""Asset-wide behavioural assessment and early warning.

Question answered: "is the asset as a whole still behaving the way it did in the reference
period, which instruments changed behaviour, and is that a coherent (physical) change or an
instrument fault?"

Pipeline (daily data; first-year reference = the baseline reference year + 90 days):
    1. inputs        driver-corrected residuals of every response instrument (HST baseline).
                     Inside the baseline reference year they are cross-validated
                     (``baseline.cv_residuals``): in-sample residuals were 1.5-2.4x smaller
                     (RMS) than the live ones, which put most later days outside any reference
                     fitted on them. Standardised by the robust out-of-sample sigma.
    2. self-correct  instruments with a fault period (step / flatline / spikes / gap, see
                     ``faults``) whose SPE contribution dominates are reconstructed from the
                     PCA model along their own direction (Dunia & Qin 1996/1998) - for analytics
                     only, raw readings are never modified. Control limits are recomputed for
                     each set of reconstructed sensors.
    3. MSPC          PCA of the reference residuals (~90 % variance); daily Hotelling T2
                     (principal subspace) and SPE/Q (residual subspace) with empirical 99th
                     percentile limits from *cross-validated* reference statistics (6 time
                     blocks, 15-day buffers: with autocorrelated residuals the in-sample
                     statistics are optimistic); EWMA (lambda 0.2) of both for early warning;
                     reconstruction-based contributions (RBC, Alcala & Qin 2009) on the
                     combined index phi = D / T2lim + C~ / SPElim
    3b. reference    rolling guarded reference (moving-window PCA, Wang, Kruger & Irwin 2005;
                     periodic refits as in recursive PCA, Li et al. 2000): every U = 30 days
                     the model is refitted on the last W = 365 days ending G = 60 days before
                     the refit. The guard drops days inside an early warning known by then and
                     sensor-days at health-check ALERT, in a quality fault, reconstructed or
                     missing (never MSPC itself); with < 120 usable days the previous model is
                     kept (``retrain_recommended``). ``reference="frozen"`` keeps the first-year
                     model (comparison).
    4. features      per (instrument, window): residual mean, slope, std, lag-1 autocorrelation,
                     mean absolute daily change, mean RBC (frozen model, so a feature means the
                     same before and after a refit), correlation with each driver;
                     standardised with reference-window statistics
    5. embeddings    PCA (fitted on reference windows, ~90 % variance) and an approximate UMAP
                     (n_neighbors 15, min_dist 0.1, random_state 0; simplified numpy
                     implementation in ``umap_lite``, see its docstring for the differences; fitted
                     on reference windows, ``transform`` for later windows; display only, because
                     UMAP cannot extrapolate)
    6. clustering    Gaussian mixture on the reference PCA embedding, components by BIC (2-8).
                     A later window whose log-likelihood is below the reference 1st percentile is
                     *novel* (causal: only the reference model decides); novel windows are
                     grouped by a second mixture for display. Clusters get plain-language labels
                     from their centroid features. Embeddings and clusters stay on the frozen
                     first-year reference: they define what a "transition" is (a rolling
                     cluster reference would relabel a persistent change as normal after W days),
                     and their warnings feed the MSPC guard, which must not depend on the model
                     it guards.
    7. transitions   an instrument transitions when its windows leave its reference clusters for
                     >= 2 consecutive windows (time = when that is confirmed)
    8. warnings      >= 2 significant transitions within 30 days among physically coupled
                     instruments (same zone, or coupled kinds within 80 m) -> WATCH; escalated
                     to ALERT when an MSPC EWMA exceedance *starts* between 14 days before the
                     members' departure and 14 days after the warning with one of those
                     instruments among the top-2 contributors (an exceedance that has been on
                     for months is not evidence for this change)
    9. slow drift    per instrument, the 30-day mean residual vs the frozen first-year reference
                     at every scheduled refit; >= 4 reference sigmas and moving away over 3
                     refits -> ``slow_drift`` (evidence line on warnings naming it, model-health
                     note), so adaptation cannot hide a slow failure
   10. model health  explained variance, in-sample rate beyond the CV limits, post-reference and
                     guard-clean exceedance shares (> 20 % of guard-clean days -> degraded),
                     refit status (last refit kept the previous model -> retrain_recommended),
                     drift of in-control instruments (-> retrain_recommended); window dates,
                     refit history and guard exclusions in the ``reference_policy`` extra
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import store as ms
from ._json import iso, rnd
from .accessor import AssetData
from .baseline import cv_residuals
from .explain import Context as ExplainContext
from .explain import explain, track_record
from .faults import FaultPeriod, fault_periods
from .health import try_baseline

WINDOW_STRIDE_DAYS = 7
EWMA_LAMBDA = 0.2
LIMIT_QUANTILE = 0.99
VARIANCE_TARGET = 0.90
PERSISTENCE_WINDOWS = 2
COUPLING_DAYS = 30
COUPLING_RADIUS_M = 80.0
NOVELTY_QUANTILE = 0.01
CALIBRATION_DAYS = 90         # out-of-sample residual days added to the reference (Phase I-b)
SIGNIFICANT_Z = 3.0           # departure also large in engineering terms (out-of-sample
                              # residual sigmas; was 4.0 on the in-sample scale)
ESCALATION_SPAN = True        # MSPC run may start anywhere in the warning departure span
DOMINANT_SHARE = 0.5
REG_COVAR = 1e-2
MAX_EMBED_DIMS = 5
REFERENCE_SHARE = 0.10        # a cluster belongs to a sensor's reference set above this share
IN_CONTROL_DAYS = 60
ESCALATION_ONSET_DAYS = 14    # MSPC exceedance must start this near a warning to confirm it
POST_EXCEEDANCE_MAX = 0.20    # post-reference share of days beyond a daily limit -> degraded
UMAP_NEIGHBORS = 15
CV_FOLDS = 6                  # contiguous reference blocks for cross-validated MSPC limits
CV_BUFFER_DAYS = 15           # days either side of a held-out block left out of its fit
# Rolling guarded reference (moving-window PCA with periodic refits; analytics-methods 6.9).
# Chosen on the development seed only (eval/analytics_report.md lists the values tried).
REFERENCE_WINDOW_DAYS = 365   # W: a full seasonal cycle
REFIT_EVERY_DAYS = 30         # U
GUARD_BAND_DAYS = 60          # G: the reference ends this long before the evaluated day
MIN_REFERENCE_DAYS = 120      # fewer guard-clean days in the window -> keep the previous model
MIN_VARIABLE_DAYS = 60        # fewer clean days of an instrument -> its covariance kept
DRIFT_SIGMAS = 4.0            # slow drift vs the frozen first-year reference ...
DRIFT_REFITS = 3              # ... moving away over this many consecutive refits
REFERENCE_POLICIES = ("rolling", "frozen")
FAULT_KINDS_CORRECTED = {"step", "flatline", "spikes", "gap"}

# Kinds that respond to the same physical process.
KIND_GROUP = {"piezometer": "hydraulic", "standpipe": "hydraulic", "seepage_weir": "hydraulic",
              "soil_moisture": "hydraulic",
              "inclinometer": "deformation", "gnss": "deformation", "prism": "deformation",
              "extensometer": "deformation", "settlement_point": "deformation",
              "convergence": "deformation", "tiltmeter": "deformation",
              "joint_meter": "structural", "strain_gauge": "structural",
              "vibration": "dynamic",
              # v0.6 reduced instruments (analysed on their reduced series)
              "vw_piezometer": "hydraulic", "inclinometer_profile": "deformation"}
# Group pairs that are physically coupled (pore pressure drives movement).
COUPLED_GROUPS = {frozenset({"hydraulic"}), frozenset({"deformation"}),
                  frozenset({"structural"}), frozenset({"hydraulic", "deformation"}),
                  frozenset({"deformation", "structural"})}

FEATURES = ("mean", "slope", "std", "ac1", "roc", "contribution")


# =========================================================================== MSPC model
@dataclass
class Mspc:
    codes: list[str]
    loadings: np.ndarray          # p x k
    eigvals: np.ndarray           # k
    explained: np.ndarray         # all component variance ratios
    t2_limit: float
    spe_limit: float
    limits: dict[frozenset, tuple[float, float]] = field(default_factory=dict)
    cov: np.ndarray | None = None
    # cross-validation folds: (fold model, held-out reference rows with guarded cells imputed)
    folds: list[tuple[Mspc, np.ndarray]] = field(default_factory=list)
    ew_limits: tuple[float, float] = (1.0, 1.0)   # 99th pct of the EWMA of T2 / SPE ratios
    in_sample_rate: float = 0.0   # reference rows beyond the limits (in-sample statistics)

    @property
    def k(self) -> int:
        return self.loadings.shape[1]

    def residual_projector(self) -> np.ndarray:
        p = len(self.codes)
        return np.eye(p) - self.loadings @ self.loadings.T

    def d_matrix(self) -> np.ndarray:
        return self.loadings @ np.diag(1.0 / self.eigvals) @ self.loadings.T

    def stats(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        scores = X @ self.loadings
        t2 = np.sum(scores ** 2 / self.eigvals, axis=1)
        resid = X - scores @ self.loadings.T
        return t2, np.sum(resid ** 2, axis=1)

    def rbc(self, X: np.ndarray) -> np.ndarray:
        """Reconstruction-based contributions on the combined index (n x p)."""
        phi = self.d_matrix() / self.t2_limit + self.residual_projector() / self.spe_limit
        diag = np.clip(np.diag(phi), 1e-12, None)
        return (X @ phi) ** 2 / diag

    def reconstruct(self, X: np.ndarray, idx: list[int]) -> np.ndarray:
        """Replace variables ``idx`` by their reconstruction along their own directions
        (minimises SPE; Dunia & Qin)."""
        if not idx:
            return X
        C = self.residual_projector()
        Xi = np.eye(len(self.codes))[:, idx]
        A = Xi.T @ C @ Xi
        f = np.linalg.pinv(A) @ (Xi.T @ C @ X.T)          # |idx| x n
        return X - (Xi @ f).T

    def limits_for(self, corrected: frozenset, X_ref: np.ndarray | None = None
                   ) -> tuple[float, float]:
        """Limits when the variables in ``corrected`` are reconstructed, from the same
        cross-validated reference statistics as the plain limits (in-sample without folds)."""
        if not corrected:
            return self.t2_limit, self.spe_limit
        if corrected not in self.limits:
            idx = [self.codes.index(c) for c in corrected]
            if self.folds:
                parts = [f.stats(f.reconstruct(Xt, idx)) for f, Xt in self.folds]
                t2 = np.concatenate([p[0] for p in parts])
                spe = np.concatenate([p[1] for p in parts])
            else:
                t2, spe = self.stats(self.reconstruct(X_ref, idx))
            self.limits[corrected] = (float(np.quantile(t2, LIMIT_QUANTILE)),
                                      max(float(np.quantile(spe, LIMIT_QUANTILE)), 1e-9))
        return self.limits[corrected]


def _pairwise_cov(X: np.ndarray, mask: np.ndarray, prior: np.ndarray | None) -> np.ndarray:
    """Covariance from the unmasked cells only (pairwise deletion). Entries with fewer than
    MIN_VARIABLE_DAYS common clean days come from ``prior`` (the previous model)."""
    if mask.all():
        C = np.atleast_2d(np.cov(X, rowvar=False))
    else:
        C = pd.DataFrame(np.where(mask, X, np.nan)).cov(
            min_periods=MIN_VARIABLE_DAYS).to_numpy()
    if np.isfinite(C).all():
        return C
    if prior is None:
        d = np.diag(C)
        prior = np.diag(np.where(np.isfinite(d), d, 1.0))
    return np.where(np.isfinite(C), C, prior)


def _eig(cov: np.ndarray, k: int | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vals, vecs = np.linalg.eigh((cov + cov.T) / 2)
    order = np.argsort(vals)[::-1]
    vals, vecs = np.clip(vals[order], 1e-9, None), vecs[:, order]
    ratio = vals / vals.sum()
    p = len(vals)
    if k is None:
        k = int(np.searchsorted(np.cumsum(ratio), VARIANCE_TARGET) + 1)
        k = max(1, min(k, p - 1)) if p > 1 else 1
    return vecs[:, :k], vals[:k], ratio


def _impute(X: np.ndarray, mask: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Guarded cells replaced by their conditional mean given the clean cells of the row."""
    out = X.copy()
    if mask.all():
        return out
    patterns: dict[bytes, list[int]] = {}
    for i in np.flatnonzero(~mask.all(axis=1)):
        patterns.setdefault(mask[i].tobytes(), []).append(i)
    for rows in patterns.values():
        m = mask[rows[0]]
        if not m.any():
            out[rows] = 0.0
            continue
        coef = cov[np.ix_(~m, m)] @ np.linalg.pinv(cov[np.ix_(m, m)])
        out[np.ix_(rows, ~m)] = X[np.ix_(rows, m)] @ coef.T
    return out


def fit_mspc(codes: list[str], X_ref: np.ndarray, mask: np.ndarray | None = None,
             prior_cov: np.ndarray | None = None, folds: int | None = None) -> Mspc:
    """PCA model with empirical 99 % limits.

    The limits come from *cross-validated* statistics: the reference rows are split into
    ``folds`` contiguous blocks, and each block is scored by a PCA fitted on the other blocks
    (leaving out CV_BUFFER_DAYS either side, because the residuals are autocorrelated). With
    strongly autocorrelated residuals a year holds few independent samples, so the smallest
    principal directions of an in-sample fit are underestimated and in-sample SPE limits are
    far too tight. ``mask`` marks guarded cells: they are left out of the covariance (pairwise
    deletion, ``prior_cov`` where too few remain) and imputed when held-out rows are scored."""
    folds = CV_FOLDS if folds is None else folds
    mask = np.ones(X_ref.shape, dtype=bool) if mask is None else mask
    cov = _pairwise_cov(X_ref, mask, prior_cov)
    loadings, eigvals, ratio = _eig(cov)
    model = Mspc(codes, loadings, eigvals, ratio, 1.0, 1.0, cov=cov)
    t2_in, spe_in = model.stats(_impute(X_ref, mask, cov))
    n = len(X_ref)
    if folds >= 2 and n >= folds * 10:
        edges = np.linspace(0, n, folds + 1).astype(int)
        t2_cv, spe_cv = [], []
        for a, b in zip(edges[:-1], edges[1:], strict=True):
            train = np.ones(n, dtype=bool)
            train[max(0, a - CV_BUFFER_DAYS):min(n, b + CV_BUFFER_DAYS)] = False
            if train.sum() < max(30, 2 * len(codes)):
                train = np.ones(n, dtype=bool)
                train[a:b] = False
            c_f = _pairwise_cov(X_ref[train], mask[train], cov)
            l_f, e_f, r_f = _eig(c_f, model.k)
            fold = Mspc(codes, l_f, e_f, r_f, 1.0, 1.0, cov=c_f)
            X_test = _impute(X_ref[a:b], mask[a:b], c_f)
            model.folds.append((fold, X_test))
            t2, spe = fold.stats(X_test)
            t2_cv.append(t2)
            spe_cv.append(spe)
        t2_s, spe_s = np.concatenate(t2_cv), np.concatenate(spe_cv)
    else:
        t2_s, spe_s = t2_in, spe_in
    model.t2_limit = float(np.quantile(t2_s, LIMIT_QUANTILE))
    model.spe_limit = max(float(np.quantile(spe_s, LIMIT_QUANTILE)), 1e-9)
    model.ew_limits = (float(np.quantile(ewma(t2_s / model.t2_limit), LIMIT_QUANTILE)),
                       float(np.quantile(ewma(spe_s / model.spe_limit), LIMIT_QUANTILE)))
    model.in_sample_rate = float(np.mean((t2_in > model.t2_limit)
                                         | (spe_in > model.spe_limit)))
    return model


def ewma(x: np.ndarray, lam: float = EWMA_LAMBDA) -> np.ndarray:
    out = np.empty_like(x, dtype=float)
    acc = float(np.nanmean(x[: min(len(x), 30)])) if len(x) else 0.0
    for i, v in enumerate(x):
        acc = acc if not np.isfinite(v) else lam * v + (1 - lam) * acc
        out[i] = acc
    return out


# =========================================================================== inputs
def residual_matrix(ad: AssetData) -> tuple[pd.DataFrame, pd.Timestamp] | None:
    """Daily residual z (columns = response instruments with a baseline) and reference end.

    Inside the baseline reference period the residuals are *cross-validated* (out-of-sample,
    ``baseline.cv_residuals``), and every instrument is standardised by the robust sigma of
    those out-of-sample residuals. In-sample residuals were 1.5-2x smaller (RMS) than the live
    ones the model is applied to, which put most later days outside an MSPC reference fitted
    on them."""
    cols, ref_ends, sigmas = {}, [], {}
    for code in ad.list_codes(include_drivers=False):
        if getattr(ad, "is_sparse", None) and ad.is_sparse(code):
            continue        # surveyed / manual instruments (v0.6): no daily residual
        fit = try_baseline(ad, code)
        if fit is None:
            continue
        resid = cv_residuals(ad, code)
        ref = resid.loc[:fit.reference_end]
        sigma = max(float(1.4826 * np.median(np.abs(ref - ref.median()))), fit.residual_sigma,
                    1e-6)
        cols[code] = resid / sigma
        sigmas[code] = sigma
        ref_ends.append(fit.reference_end)
    if len(cols) < 3:
        return None
    Z = pd.DataFrame(cols).sort_index()
    Z = Z.reindex(pd.date_range(Z.index[0], Z.index[-1], freq="D"))
    Z.attrs["sigma"] = sigmas            # residual sigma per instrument (engineering units)
    return Z, min(ref_ends)


def _faulty_days(ad: AssetData, Z: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, list]]:
    """Boolean frame: day is inside a fault period of the instrument (or missing)."""
    mask = Z.isna()
    periods: dict[str, list[FaultPeriod]] = {}
    for code in Z.columns:
        ps = [p for p in fault_periods(ad, code) if p.kind in FAULT_KINDS_CORRECTED]
        periods[code] = ps
        for p in ps:
            end = Z.index[-1] if p.end is None else p.end.normalize()
            mask.loc[p.start.normalize():end, code] = True
    return mask, periods


def _health_alert_cells(ad: AssetData, Z: pd.DataFrame) -> np.ndarray:
    """n x p: the instrument is at health-check ALERT that day (causal alert replay)."""
    from .alerts import daily_status

    out = np.zeros(Z.shape, dtype=bool)
    for j, code in enumerate(Z.columns):
        st = daily_status(ad, code)
        if not st.empty:
            out[:, j] = st["level"].reindex(Z.index).fillna(0).to_numpy() >= 2
    return out


# =========================================================================== features
def _ac1(v: np.ndarray) -> float:
    if len(v) < 3 or np.std(v) == 0:
        return 0.0
    return float(np.nan_to_num(np.corrcoef(v[:-1], v[1:])[0, 1]))


def _pearson_cols(x: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Pearson correlation of vector ``x`` with every column of ``Y`` (0 where undefined,
    like ``nan_to_num(corrcoef)``)."""
    xc = x - x.mean()
    Yc = Y - Y.mean(axis=0)
    den = np.sqrt((xc @ xc) * np.sum(Yc ** 2, axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        r = (xc @ Yc) / den
    return np.where(den > 0, np.clip(np.nan_to_num(r), -1.0, 1.0), 0.0)


def _sensor_row(v: np.ndarray, c: np.ndarray, dmat: np.ndarray, dnames: list[str],
                t: np.ndarray) -> dict:
    """Features of one window of one instrument with missing values (scalar path)."""
    ok = np.isfinite(v)
    vv = v[ok]
    row = {"mean": float(vv.mean()), "slope": float(np.polyfit(t[ok], vv, 1)[0]),
           "std": float(vv.std()), "ac1": _ac1(vv),
           "roc": float(np.mean(np.abs(np.diff(vv)))) if len(vv) > 1 else 0.0,
           "contribution": float(np.nanmean(c))}
    for j, d in enumerate(dnames):
        x = dmat[ok, j]
        good = np.isfinite(x)
        row[f"corr_{d}"] = float(np.nan_to_num(np.corrcoef(x[good], vv[good])[0, 1])) \
            if good.sum() > 3 and np.std(x[good]) > 0 and np.std(vv[good]) > 0 else 0.0
    return row


def window_features(Z: pd.DataFrame, rbc: pd.DataFrame, drivers: pd.DataFrame,
                    ends: list[pd.Timestamp], window_days: int) -> pd.DataFrame:
    """Per (instrument, window) features. Vectorised over instruments with numpy (the
    pandas-per-cell version dominated the assessment runtime); windows with missing values
    use the scalar path, so the definitions are identical."""
    codes = list(Z.columns)
    dnames = list(drivers.columns) if not drivers.empty else []
    zv, cv = Z.to_numpy(dtype=float), rbc.reindex(Z.index).to_numpy(dtype=float)
    dv = drivers.reindex(Z.index).to_numpy(dtype=float) if dnames else np.empty((len(Z), 0))
    pos = Z.index.get_indexer(pd.DatetimeIndex(ends))
    t = np.arange(window_days, dtype=float)
    tc = t - t.mean()
    min_ok = max(4, window_days // 2)
    rows = []
    for w, e in enumerate(pos):
        lo = max(0, e - window_days + 1)
        zw, cw, dw = zv[lo:e + 1], cv[lo:e + 1], dv[lo:e + 1]
        tw, tcw = t[: len(zw)], tc[: len(zw)] - tc[: len(zw)].mean()
        finite = np.isfinite(zw)
        full = finite.all(axis=0)
        if full.any():
            Zf = zw[:, full]
            mean = Zf.mean(axis=0)
            std = Zf.std(axis=0)
            slope = (tcw @ (Zf - mean)) / (tcw @ tcw)
            a, b = Zf[:-1], Zf[1:]
            ac1 = _pearson_cols_pairwise(a, b) if len(Zf) >= 3 else np.zeros(Zf.shape[1])
            ac1 = np.where(std == 0, 0.0, ac1)
            roc = np.mean(np.abs(np.diff(Zf, axis=0)), axis=0) if len(Zf) > 1 \
                else np.zeros(Zf.shape[1])
            with np.errstate(invalid="ignore"):
                contrib = np.nanmean(cw[:, full], axis=0)
            dcorr = {}
            for j, d in enumerate(dnames):
                x = dw[:, j]
                good = np.isfinite(x)
                if good.sum() > 3 and np.std(x[good]) > 0:
                    dcorr[d] = _pearson_cols(x[good], Zf[good])
                else:
                    dcorr[d] = np.zeros(Zf.shape[1])
            full_idx = {j: i for i, j in enumerate(np.flatnonzero(full))}
        for j, code in enumerate(codes):
            if full[j]:
                i = full_idx[j]
                row = {"sensor": code, "window": w, "mean": float(mean[i]),
                       "slope": float(slope[i]), "std": float(std[i]), "ac1": float(ac1[i]),
                       "roc": float(roc[i]), "contribution": float(contrib[i])}
                for d in dnames:
                    row[f"corr_{d}"] = float(dcorr[d][i])
            else:
                if finite[:, j].sum() < min_ok:
                    continue
                row = {"sensor": code, "window": w,
                       **_sensor_row(zw[:, j], cw[:, j], dw, dnames, tw)}
            rows.append(row)
    return pd.DataFrame(rows)


def _pearson_cols_pairwise(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Column-wise Pearson correlation of A[:, j] with B[:, j] (0 where undefined)."""
    Ac, Bc = A - A.mean(axis=0), B - B.mean(axis=0)
    den = np.sqrt(np.sum(Ac ** 2, axis=0) * np.sum(Bc ** 2, axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.sum(Ac * Bc, axis=0) / den
    return np.where(den > 0, np.clip(np.nan_to_num(r), -1.0, 1.0), 0.0)


def _standardise(F: pd.DataFrame, cols: list[str], ref: np.ndarray) -> np.ndarray:
    """Robust z-scores of the features against each sensor's *own* reference windows, so a
    window is judged against how that instrument normally behaves."""
    return _scaling_apply(F, cols, _scaling_fit(F, cols, ref))


def _scaling_fit(F: pd.DataFrame, cols: list[str], ref: np.ndarray) -> dict:
    """Per-sensor median and spread of the reference windows (pooled reference for sensors
    with fewer than 5 of them, ``fb_*``)."""
    values = F[cols].to_numpy(dtype=float)
    sensors = F["sensor"].to_numpy()
    pooled_scale = _robust_scale(values[ref])

    def stats(r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        med = np.nanmedian(r, axis=0)
        scale = np.where(np.isfinite(_robust_scale(r)), _robust_scale(r), pooled_scale)
        return med, np.maximum(scale, 0.25 * pooled_scale)

    fb_med, fb_denom = stats(values[ref])
    table = {}
    for code in np.unique(sensors):
        r = values[(sensors == code) & ref]
        if len(r) >= 5:
            table[str(code)] = stats(r)
    codes = sorted(table)
    nf = len(cols)
    return {"codes": codes,
            "med": np.array([table[c][0] for c in codes], dtype=float).reshape(len(codes), nf),
            "denom": np.array([table[c][1] for c in codes],
                              dtype=float).reshape(len(codes), nf),
            "fb_med": np.asarray(fb_med, dtype=float),
            "fb_denom": np.asarray(fb_denom, dtype=float)}


def _scaling_apply(F: pd.DataFrame, cols: list[str], sc: dict) -> np.ndarray:
    out = np.zeros((len(F), len(cols)))
    values = F[cols].to_numpy(dtype=float)
    sensors = F["sensor"].to_numpy()
    index = {c: i for i, c in enumerate(sc["codes"])}
    for code in np.unique(sensors):
        rows = sensors == code
        i = index.get(str(code))
        med, denom = (sc["fb_med"], sc["fb_denom"]) if i is None \
            else (sc["med"][i], sc["denom"][i])
        out[rows] = (values[rows] - med) / denom
    return np.clip(np.nan_to_num(out), -50, 50)


def _robust_scale(r: np.ndarray) -> np.ndarray:
    q75, q25 = np.nanpercentile(r, [75, 25], axis=0)
    scale = (q75 - q25) / 1.349
    fallback = np.nanstd(r, axis=0)
    scale = np.where(scale > 1e-9, scale, fallback)
    return np.where(scale > 1e-9, scale, 1.0)


def _pca_fit(X: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    mean = X.mean(axis=0)
    _, s, vt = np.linalg.svd(X - mean, full_matrices=False)
    ratio = s ** 2 / np.sum(s ** 2)
    k = max(2, int(np.searchsorted(np.cumsum(ratio), VARIANCE_TARGET) + 1))
    k = min(k, MAX_EMBED_DIMS, len(ratio))
    return mean, vt[:k].T, k


def _gmm(X: np.ndarray, kmax: int = 8, kmin: int = 2):
    from sklearn.mixture import GaussianMixture

    best, best_bic = None, np.inf
    for k in range(kmin, min(kmax, max(kmin, len(X) // 10)) + 1):
        g = GaussianMixture(k, covariance_type="full", reg_covar=REG_COVAR,
                            random_state=0).fit(X)
        bic = g.bic(X)
        if bic < best_bic:
            best, best_bic = g, bic
    return best


def _umap(X_ref: np.ndarray, X_all: np.ndarray) -> np.ndarray | None:
    """UMAP fitted on reference windows, later windows placed with ``transform``."""
    reducer = _umap_fit(X_ref)
    return None if reducer is None else reducer.transform(X_all)


def _umap_fit(X_ref: np.ndarray):
    from .umap_lite import UMAPLite

    if len(X_ref) < 5:
        return None
    return UMAPLite(n_neighbors=min(UMAP_NEIGHBORS, len(X_ref) - 1), min_dist=0.1,
                    random_state=0).fit(X_ref)


def _label(centroid: dict[str, float], novel: bool) -> str:
    mean, slope, std, roc = (centroid.get(k, 0.0) for k in ("mean", "slope", "std", "roc"))
    parts = []
    if mean >= 2.5 or slope * 14 >= 2.5:
        parts.append("rising residual")
    elif mean <= -2.5 or slope * 14 <= -2.5:
        parts.append("falling residual")
    if std >= 2.0 or roc >= 2.0:
        parts.append("erratic")
    if not parts:
        parts.append("stable" if abs(mean) < 1.5 else "offset residual")
    return ("novel: " if novel else "normal: ") + ", ".join(parts)


# =========================================================================== coupling
def coupled(ad: AssetData, a: str, b: str) -> bool:
    sa, sb = ad.spec(a), ad.spec(b)
    if sa.zone and sa.zone == sb.zone:
        return True
    ga, gb = KIND_GROUP.get(sa.kind), KIND_GROUP.get(sb.kind)
    if ga is None or gb is None:
        return False
    dist = float(np.linalg.norm(np.subtract(sa.position, sb.position)))
    return dist <= COUPLING_RADIUS_M and frozenset({ga, gb}) in COUPLED_GROUPS


def _hid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


# =========================================================================== reference policy
@dataclass
class Refit:
    """One MSPC model of the reference schedule and the days it applies to."""
    at: int                       # first day index the model applies to
    model: Mspc
    status: str                   # initial | refit | kept_previous
    window: tuple[int, int]       # [lo, hi) day indices of the reference window
    days_used: int = 0
    days_excluded: int = 0        # window days dropped by the guard
    cells_excluded: int = 0       # sensor-days of used days left out by the guard
    kept_variables: list[str] = field(default_factory=list)   # covariance from previous model
    rows: np.ndarray | None = None  # day indices of the reference actually used


def rolling_reference(codes: list[str], X: np.ndarray, cell_ok: np.ndarray,
                      day_known: np.ndarray, initial: Mspc, start: int, *,
                      window: int = REFERENCE_WINDOW_DAYS, every: int = REFIT_EVERY_DAYS,
                      guard: int = GUARD_BAND_DAYS,
                      min_days: int = MIN_REFERENCE_DAYS,
                      previous: list[Refit] | None = None) -> list[Refit]:
    """Moving-window PCA (Wang, Kruger & Irwin 2005) refitted every ``every`` days from day
    index ``start`` (Li et al. 2000 update the model recursively; with p <= 20 variables a
    refit of the window covariance is exact and cheap).

    A refit on day t uses the window [t - guard - window, t - guard): the guard band keeps
    the last ``guard`` days out, so a slow precursor is not learnt before it can be flagged.
    The exclusion guard never looks at MSPC itself:
        day level    days inside an early warning known by day t (``day_known[i] <= t``)
        cell level   sensor-days at health-check ALERT, inside a quality fault, reconstructed
                     or missing (``cell_ok`` False); left out of the covariance (pairwise
                     deletion; an instrument with < MIN_VARIABLE_DAYS clean days keeps its
                     covariance from the previous model). Days with fewer than half of their
                     cells clean are dropped.
    With fewer than ``min_days`` usable days the previous model is kept.

    ``previous``: refits of a stored state (first item = the initial model); those scheduled
    on the same days are reused as they are, later ones are fitted from the last of them."""
    n = len(X)
    refits = [Refit(0, initial, "initial", (0, start))]
    prev = initial
    stored = list(previous[1:]) if previous else []
    for k, t in enumerate(range(start, n, every)):
        if k < len(stored) and stored[k].at == t:
            refits.append(stored[k])
            if stored[k].status == "refit":
                prev = stored[k].model
            continue
        stored = []                      # schedule differs: fit from here on
        hi = max(0, t - guard)
        lo = max(0, hi - window)
        rows = np.arange(lo, hi)
        rows = rows[day_known[rows] > t]
        rows = rows[cell_ok[rows].mean(axis=1) >= 0.5]
        excluded = (hi - lo) - len(rows)
        if len(rows) < min_days:
            refits.append(Refit(t, prev, "kept_previous", (lo, hi), len(rows), excluded,
                                rows=rows))
            continue
        mask = cell_ok[rows]
        model = fit_mspc(codes, X[rows], mask=mask, prior_cov=prev.cov)
        kept = [codes[j] for j in range(len(codes)) if mask[:, j].sum() < MIN_VARIABLE_DAYS]
        refits.append(Refit(t, model, "refit", (lo, hi), len(rows), excluded,
                            int((~mask).sum()), kept, rows))
        prev = model
    return refits


def _track(refits: list[Refit], X_filled: np.ndarray, row_sets: list[frozenset],
           codes: list[str]) -> dict:
    """Daily T2 / SPE / RBC, each day scored by the model in force that day (faulty values
    reconstructed with that model), and the EWMA ratios to that model's limits."""
    n, p = X_filled.shape
    X_corr = X_filled.copy()
    t2, spe = np.zeros(n), np.zeros(n)
    t2_lim, spe_lim = np.ones(n), np.ones(n)
    ew_lim = np.ones((n, 2))
    rbc = np.zeros((n, p))
    bounds = [r.at for r in refits] + [n]
    for r, a, b in zip(refits, bounds[:-1], bounds[1:], strict=True):
        if b <= a:
            continue
        m = r.model
        for s in set(row_sets[a:b]):
            if not s or len(s) >= p - 1:
                continue
            rows = a + np.flatnonzero([rs == s for rs in row_sets[a:b]])
            X_corr[rows] = m.reconstruct(X_filled[rows], [codes.index(c) for c in s])
        t2[a:b], spe[a:b] = m.stats(X_corr[a:b])
        for i in range(a, b):
            t2_lim[i], spe_lim[i] = m.limits_for(row_sets[i])
        ew_lim[a:b] = m.ew_limits
        rbc[a:b] = m.rbc(X_corr[a:b])
    t2_r = ewma(t2 / t2_lim) / ew_lim[:, 0]
    spe_r = ewma(spe / spe_lim) / ew_lim[:, 1]
    return {"t2": t2, "spe": spe, "t2_lim": t2_lim, "spe_lim": spe_lim, "t2_r": t2_r,
            "spe_r": spe_r, "out": (t2_r > 1.0) | (spe_r > 1.0), "rbc": rbc,
            "X_corr": X_corr}


def slow_drift(codes: list[str], days: pd.DatetimeIndex, Z: np.ndarray, ok: np.ndarray,
               ref_rows: np.ndarray, check_at: list[int], every: int = REFIT_EVERY_DAYS
               ) -> list[dict]:
    """Instruments that keep moving away from the frozen first-year reference.

    At every scheduled refit the mean residual of the last ``every`` days is expressed in
    reference units (mean and sd of ``every``-day means over the frozen reference). A sensor
    drifts when that value is >= DRIFT_SIGMAS and has kept the same sign with a non-decreasing
    magnitude over DRIFT_REFITS consecutive refits. This does not adapt, so a slow failure that
    the rolling reference starts to absorb still shows up here."""
    S = pd.DataFrame(np.where(ok, Z, np.nan)).rolling(every, min_periods=every // 2).mean()
    S = S.to_numpy()
    ref = S[ref_rows]
    with np.errstate(all="ignore"):
        mu = np.nanmean(ref, axis=0)
        sd = np.clip(np.nan_to_num(np.nanstd(ref, axis=0), nan=1.0), 0.25, None)
    D = (S - mu) / sd
    out = []
    for j, code in enumerate(codes):
        traj = [(t - 1, float(D[t - 1, j])) for t in check_at
                if 0 < t <= len(days) and np.isfinite(D[t - 1, j])]
        for i in range(DRIFT_REFITS - 1, len(traj)):
            last = [v for _, v in traj[i - DRIFT_REFITS + 1:i + 1]]
            mags = np.abs(last)
            if mags[-1] >= DRIFT_SIGMAS and len({np.sign(v) for v in last}) == 1 \
                    and np.all(np.diff(mags) >= 0):
                out.append({"sensor_code": code, "since": iso(days[traj[i][0]]),
                            "drift_sigma": rnd(last[-1], 2),
                            "latest_sigma": rnd(traj[-1][1], 2),
                            "trajectory": [rnd(v, 2) for _, v in traj[-6:]]})
                break
    return out


# =========================================================================== main
def assess(ad: AssetData, window_days: int = 14, reference: str = "rolling",
           verdicts: dict[str, str] | None = None, store=None, results_cache=None) -> dict:
    """schemas.BehaviourAssessment for the asset (memoised per data version).

    ``reference`` = "rolling" (guarded moving-window MSPC reference, default) or "frozen"
    (first-year reference only; for comparison). ``verdicts`` = analyst verdicts
    {alert_id: confirmed | false_alarm | known_cause} for the track record when the asset has
    no ground truth (alert_id = the behaviour AlertEpisode id or the EarlyWarning id); they
    change only ``track_record`` and are applied to the memoised result (cheap).

    ``store`` (``store.ModelStoreProtocol``, default ``ad.model_store``): fitted models are
    loaded from it when valid, else fitted and put - ``baseline`` per instrument,
    ``behaviour_reference`` and ``departure_reference`` per asset (rolling reference only;
    ``reference="frozen"`` always fits). An explicit store is attached to the accessor when it
    has none, so every baseline of this data version uses it. Results are the same with or
    without a store (tests/ml/test_model_store.py).

    ``results_cache`` (``get(key)`` / ``put(key, value)``, JSON-safe values; the backend's
    persisted results cache): derived replays (``alerts.daily_status`` per instrument) are read
    from / written to it; it is attached to the accessor. Without it nothing changes."""
    ms.attach_results_cache(ad, results_cache)
    window_days = int(window_days)
    if not 7 <= window_days <= 90:
        raise ValueError("window_days must be between 7 and 90")
    if reference not in REFERENCE_POLICIES:
        raise ValueError(f"reference must be one of {REFERENCE_POLICIES}")
    key = ("behaviour", window_days) if reference == "rolling" \
        else ("behaviour", window_days, reference)
    if store is not None and getattr(ad, "model_store", None) is None:
        ad.model_store = store
    store = ms.resolve(ad, store)
    result = ad.memo(key, lambda: _assess_with_store(ad, window_days, reference,
                                                     store if reference == "rolling" else None))
    if verdicts and not ad.events and result.get("windows"):
        from .explain import track_record

        result = {**result, "track_record": track_record(ad, result, verdicts)}
    return result


def _empty(ad: AssetData, window_days: int, note: str) -> dict:
    start, end = ad.data_range()
    start = start if start is not None else pd.Timestamp("1970-01-01")
    end = end if end is not None else start
    return {"asset_id": ad.asset_id, "method": "not enough data", "window_days": window_days,
            "windows": [],
            "mspc": {"variables": [], "n_components": 0, "explained_variance": [],
                     "timestamps": [], "t2": [], "spe": [], "t2_limit": 0.0,
                     "spe_limit": 0.0, "contributions": {}},
            "embeddings": {"pca": [], "umap": []}, "clusters": [], "tracks": [],
            "transitions": [], "warnings": [], "corrections": [],
            "model_health": {"status": "degraded", "reference_start": iso(start),
                             "reference_end": iso(end), "explained_variance_ratio": 0.0,
                             "reference_false_alarm_rate": 0.0, "last_updated": iso(end),
                             "notes": [note]},
            "summary": {"status": "unknown", "since": None,
                        "headline": f"Behaviour cannot be assessed: {note}.",
                        "sensors_departed": 0,
                        "sensors_total": len(ad.list_codes(include_drivers=False))},
            "findings": [], "departure": None,
            "track_record": {"basis": "none", "warnings": 0, "confirmed": 0,
                             "false_alarms": 0, "missed": 0, "notes": [note]}}


def _assess(ad: AssetData, window_days: int, reference: str = "rolling",
            state: BehaviourState | None = None, store=None
            ) -> tuple[dict, BehaviourState | None]:
    """(result, state). ``state``: a stored behaviour reference to apply instead of fitting
    (raises ``_Incompatible`` when it does not fit this record); the returned state is that
    one or the newly fitted one (None without enough data). ``store`` is passed on to the
    departure reference (``explain``)."""
    built = residual_matrix(ad)
    if built is None:
        return _empty(ad, window_days,
                      "fewer than 3 response instruments with a baseline"), None
    Z, base_ref_end = built
    codes = list(Z.columns)
    days = Z.index
    st = state
    if st is not None and (st.codes != codes or st.window_days != window_days
                           or st.ref_end > days[-1]):
        raise _Incompatible("instruments, window or record changed")
    # Phase I = baseline reference year + a calibration period whose residuals are already
    # out-of-sample for the baseline.
    span = days[-1] - days[0]
    ref_end = st.ref_end if st is not None else \
        min(base_ref_end + pd.Timedelta(days=CALIBRATION_DAYS), days[0] + 0.75 * span)
    ref = np.asarray(days <= ref_end)
    faulty, periods = _faulty_days(ad, Z)

    # ---- 1. frozen first-year MSPC model, fitted on clean reference days. It defines the
    # behaviour features (and so the clusters) and is the long-term drift indicator.
    clean_ref = ref & ~faulty.any(axis=1).to_numpy()
    X_ref = Z.loc[clean_ref].to_numpy()
    frozen = st.frozen if st is not None else fit_mspc(codes, X_ref)

    # ---- 2. self-correction: reconstruct faulty / missing values (data level only)
    X = Z.to_numpy().copy()
    X_filled = np.where(np.isfinite(X), X, 0.0)
    rbc_raw = frozen.rbc(X_filled)
    corrections = []
    corr_mask = ~np.isfinite(X)
    for j, code in enumerate(codes):
        for p in periods[code]:
            start = p.start.normalize()
            end = days[-1] if p.end is None else p.end.normalize()
            sel = np.asarray((days >= start) & (days <= end))
            if not sel.any():
                continue
            if p.kind == "gap":
                corr_mask[sel, j] = True
                continue
            share = rbc_raw[sel, j] / np.clip(rbc_raw[sel].sum(axis=1), 1e-12, None)
            # a persistent offset / frozen value is unambiguous; spikes must dominate SPE
            if p.kind == "spikes" and float(np.max(share)) < DOMINANT_SHARE:
                continue
            corr_mask[sel, j] = True
            corrections.append((code, p, sel))
    row_sets = [frozenset(codes[j] for j in np.flatnonzero(corr_mask[i]))
                for i in range(len(days))]
    fz = _track([Refit(0, frozen, "initial", (0, int(ref.sum())))], X_filled, row_sets, codes)
    X_corr = fz["X_corr"]
    rbc_frame = pd.DataFrame(fz["rbc"], index=days, columns=codes)

    validity = []
    for code, p, sel in corrections:
        j = codes.index(code)
        _, spe_rec = frozen.stats(frozen.reconstruct(X_filled[sel], [j]))
        _, spe_raw = frozen.stats(X_filled[sel])
        # sensor validity index (Dunia et al. 1996): SPE after / before reconstructing the
        # sensor; near 0 = the sensor alone explains the abnormality (faulty), near 1 = valid
        svi = float(np.median(spe_rec / np.clip(spe_raw, 1e-12, None)))
        validity.append({"sensor_code": code, "start": iso(p.start),
                         "end": None if p.end is None else iso(p.end),
                         "reason": f"{p.kind}: {p.detail}; values reconstructed from the PCA "
                                   f"model for behaviour analytics (raw readings unchanged)",
                         "method": "pca_reconstruction",
                         "validity_index": round(min(max(svi, 0.0), 1.0), 4)})

    # ---- 3. windows and features on the corrected residuals (frozen model contributions,
    # so a feature means the same thing before and after a refit)
    Zc = pd.DataFrame(X_corr, index=days, columns=codes)
    first_end = days[0] + pd.Timedelta(days=window_days - 1)
    ends = list(pd.date_range(first_end, days[-1], freq=f"{WINDOW_STRIDE_DAYS}D"))
    if ends and ends[-1] != days[-1]:
        ends.append(days[-1])
    drivers = ad.driver_frame("D").reindex(days) if ad.driver_sensors else pd.DataFrame()
    F = window_features(Zc, rbc_frame, drivers, ends, window_days)
    if F.empty:
        return _empty(ad, window_days, "no complete windows"), None
    feat_cols = [c for c in F.columns if c not in ("sensor", "window")]
    if st is not None and st.feat_cols != feat_cols:
        raise _Incompatible("window features changed")
    # share of reconstructed days per (window, instrument), from cumulative sums
    cum = np.vstack([np.zeros((1, len(codes))), np.cumsum(corr_mask, axis=0, dtype=float)])
    end_pos = days.get_indexer(pd.DatetimeIndex(ends))
    start_pos = np.maximum(end_pos - window_days + 1, 0)
    share = (cum[end_pos + 1] - cum[start_pos]) / (end_pos - start_pos + 1)[:, None]
    F["reconstructed"] = share[F["window"].to_numpy(), [codes.index(c) for c in F["sensor"]]]
    is_ref = F["window"].map(lambda w: ends[w] <= ref_end).to_numpy()
    scaling = st.scaling if st is not None else _scaling_fit(F, feat_cols, is_ref)
    S = _scaling_apply(F, feat_cols, scaling)

    # ---- 4. embeddings (fitted on reference windows)
    mean, comps, k = st.pca if st is not None else _pca_fit(S[is_ref])
    E = (S - mean) @ comps
    reducer = st.umap if st is not None else _umap_fit(S[is_ref])
    U = None if reducer is None else reducer.transform(S)

    # ---- 5. clustering: reference mixture + cross-validated novelty threshold
    gmm = st.gmm if st is not None else _gmm(E[is_ref])
    threshold = st.novelty_threshold if st is not None else \
        _novelty_threshold(E, is_ref, F["window"].to_numpy(), gmm.n_components)
    loglik = gmm.score_samples(E)
    labels = gmm.predict(E).copy()
    novel = (loglik < threshold) & ~is_ref
    n_ref_clusters = gmm.n_components
    if novel.sum() >= 10:
        g2 = _gmm(E[novel], kmax=4, kmin=1)
        labels[novel] = n_ref_clusters + g2.predict(E[novel])
    elif novel.any():
        labels[novel] = n_ref_clusters
    F["cluster"] = labels
    F["novel"] = novel
    F["significant"] = ((F["mean"].abs() >= SIGNIFICANT_Z)
                        | ((F["slope"] * window_days).abs() >= SIGNIFICANT_Z)
                        | (F["std"] >= SIGNIFICANT_Z))

    clusters = []
    for cid in sorted(set(labels.tolist())):
        members = F[F["cluster"] == cid]
        centroid = members[list(FEATURES)].median().to_dict()
        clusters.append({"id": int(cid), "size": int(len(members)),
                         "label": _label(centroid, cid >= n_ref_clusters)})

    # ---- 6. tracks and transitions
    tracks, transitions = [], []
    by_sensor = {c: g.set_index("window") for c, g in F.groupby("sensor")}
    win = pd.Timedelta(days=window_days - 1)
    for code in codes:
        g = by_sensor.get(code)
        per_window: list[int | None] = [None] * len(ends)
        departed = [False] * len(ends)
        significant = [False] * len(ends)
        ref_cluster, ref_set = None, set()
        if g is not None:
            gref = g[[ends[w] <= ref_end for w in g.index]]
            shares = gref["cluster"].value_counts(normalize=True)
            if len(shares):
                ref_cluster = int(shares.index[0])
                ref_set = {int(c) for c, s in shares.items() if s >= REFERENCE_SHARE}
            for w, row in g.iterrows():
                w = int(w)
                per_window[w] = int(row["cluster"])
                # a window mostly made of reconstructed values says nothing about the
                # instrument's own behaviour, so it cannot count as a departure
                departed[w] = ends[w] > ref_end and row["reconstructed"] < 0.5 and (
                    bool(row["novel"]) or int(row["cluster"]) not in ref_set)
                significant[w] = departed[w] and bool(row["significant"])
        sensor_transitioned = False
        w = 0
        while w < len(ends):
            if not departed[w]:
                w += 1
                continue
            run_end = w
            while run_end + 1 < len(ends) and departed[run_end + 1]:
                run_end += 1
            length = run_end - w + 1
            if length >= PERSISTENCE_WINDOWS:
                seq = [per_window[i] for i in range(w, run_end + 1)]
                # significant = the departure is also large in engineering terms
                sig_at = next((ends[i] for i in range(w + 1, run_end + 1)
                               if significant[i] and significant[i - 1]), None)
                transitions.append({"sensor_code": code, "zone": ad.spec(code).zone,
                                    "from_cluster": ref_cluster,
                                    "to_cluster": max(set(seq), key=seq.count),
                                    "at": ends[w + PERSISTENCE_WINDOWS - 1],
                                    "persistence_windows": int(length),
                                    "_significant_at": sig_at,
                                    "_from": ends[w] - win, "_to": ends[run_end]})
                sensor_transitioned = True
            w = run_end + 1
        tracks.append({"sensor_code": code, "zone": ad.spec(code).zone,
                       "reference_cluster": ref_cluster, "clusters": per_window,
                       "transitioned": sensor_transitioned})

    # ---- 7. early warnings (WATCH) from coupled transitions; independent of the MSPC model
    cluster_label = {c["id"]: c["label"] for c in clusters}
    watches = _watch(ad, transitions, cluster_label)

    # ---- 8. MSPC reference: guarded rolling refits (or the frozen model)
    n = len(days)
    start = int(np.searchsorted(days, ref_end, side="right"))
    alert_cells = _health_alert_cells(ad, Z)
    fault_cells = faulty.to_numpy() | corr_mask
    cell_ok = ~(alert_cells | fault_cells)
    day_known = np.full(n, np.inf)
    for wv in watches:
        lo_i = int(days.searchsorted(wv["_span"][0]))
        hi_i = int(days.searchsorted(wv["_span"][1], side="right"))
        r_i = int(days.searchsorted(pd.Timestamp(wv["raised_at"]).tz_convert(None)))
        day_known[lo_i:hi_i] = np.minimum(day_known[lo_i:hi_i], r_i)
    if reference == "rolling":
        refits = rolling_reference(codes, X_filled, cell_ok, day_known, frozen, start,
                                   window=REFERENCE_WINDOW_DAYS, every=REFIT_EVERY_DAYS,
                                   guard=GUARD_BAND_DAYS, min_days=MIN_REFERENCE_DAYS,
                                   previous=st.refits if st is not None else None)
        tr = _track(refits, X_filled, row_sets, codes)
    else:
        refits = [Refit(0, frozen, "initial", (0, start))]
        tr = fz
    rbc = tr["rbc"]
    rbc_share = rbc / np.clip(rbc.sum(axis=1, keepdims=True), 1e-12, None)
    warnings = _escalate(ad, watches, days, tr["out"], rbc_share, codes, tr["t2_r"],
                         tr["spe_r"])

    # ---- 9. slow drift against the frozen first-year reference
    check_at = list(range(start, n, REFIT_EVERY_DAYS))
    drift_ok = ~(fault_cells | ~np.isfinite(X))
    drifts = slow_drift(codes, days, X_filled, drift_ok, np.flatnonzero(clean_ref), check_at,
                        every=REFIT_EVERY_DAYS)
    drift_by = {d["sensor_code"]: d for d in drifts}
    for wv in warnings:
        for s in wv["sensors"]:
            d = drift_by.get(s)
            if d is not None and pd.Timestamp(d["since"]) <= pd.Timestamp(wv["raised_at"]):
                wv["evidence"].append(
                    f"slow_drift: {s} {REFIT_EVERY_DAYS}-day mean residual "
                    f"{d['drift_sigma']:+.1f} sigma from the frozen first-year reference, "
                    f"moving away over {DRIFT_REFITS} refits (since {d['since'][:10]})")

    # ---- 10. model health and self-monitoring of the reference
    post = np.asarray(days > ref_end)
    clean_day = post & cell_ok.all(axis=1) & ~np.isfinite(day_known)
    shares = exceedance_shares(tr["t2"], tr["spe"], tr["t2_lim"], tr["spe_lim"], tr["out"],
                               post, clean_day)
    frozen_shares = exceedance_shares(fz["t2"], fz["spe"], fz["t2_lim"], fz["spe_lim"],
                                      fz["out"], post, clean_day)
    policy = _policy_summary(reference, refits, days, post, cell_ok, alert_cells,
                             fault_cells, day_known)
    health = _model_health(refits, reference, days, Zc, warnings, corrections, shares,
                           frozen_shares, policy, drifts, clean_ref, frozen)

    latest = refits[-1].model
    t2_chart = tr["t2"] * latest.t2_limit / tr["t2_lim"]
    spe_chart = tr["spe"] * latest.spe_limit / tr["spe_lim"]
    out_days = [iso(d) for d in days]
    embeddings: dict[str, list] = {"pca": [], "umap": []}
    for i, row in enumerate(F.itertuples(index=False)):
        cl = int(row.cluster)
        embeddings["pca"].append({"sensor_code": row.sensor, "window": int(row.window),
                                  "x": rnd(E[i, 0]), "y": rnd(E[i, 1]), "cluster": cl})
        if U is not None:
            embeddings["umap"].append({"sensor_code": row.sensor, "window": int(row.window),
                                       "x": rnd(U[i, 0]), "y": rnd(U[i, 1]), "cluster": cl})
    out_transitions = [{**{k_: v for k_, v in t.items() if not k_.startswith("_")},
                        "at": iso(t["at"])} for t in transitions]
    ctx = ExplainContext(
        ad=ad, codes=codes, days=days, ends=ends, window_days=window_days, ref_end=ref_end,
        start=start, residual=X_corr * np.array([Z.attrs["sigma"][c] for c in codes]),
        sigma=np.array([Z.attrs["sigma"][c] for c in codes]), recon=corr_mask,
        cell_ok=cell_ok, day_known=day_known, mspc_out=np.asarray(tr["out"], dtype=bool),
        rbc_share=rbc_share, alert_cells=alert_cells, fault_cells=fault_cells,
        refit_every=REFIT_EVERY_DAYS, guard_days=GUARD_BAND_DAYS,
        window_days_ref=REFERENCE_WINDOW_DAYS)
    ref_text = (f"rolling guarded reference (window {REFERENCE_WINDOW_DAYS} d, refit every "
                f"{REFIT_EVERY_DAYS} d, guard band {GUARD_BAND_DAYS} d)"
                if reference == "rolling" else "frozen first-year reference")
    result = {
        "asset_id": ad.asset_id,
        "method": "MSPC (PCA T2/SPE, cross-validated empirical 99 % limits, EWMA 0.2, RBC) on "
                  "cross-validated HST residuals, " + ref_text + "; "
                  "PCA + UMAP (approximate numpy implementation, umap_lite) embeddings of "
                  "window features; Gaussian-mixture clusters (BIC) "
                  "with cross-validated novelty; coupled transitions; PCA reconstruction of "
                  "faulty sensors; slow drift vs the frozen first-year reference",
        "window_days": window_days,
        "window_stride_days": WINDOW_STRIDE_DAYS,
        "windows": [iso(e) for e in ends],
        "reference_end": iso(ref_end),
        "baseline_reference_end": iso(base_ref_end),
        "mspc": {"variables": codes, "n_components": latest.k,
                 "explained_variance": [rnd(v) for v in latest.explained[: latest.k]],
                 "timestamps": out_days,
                 "t2": [rnd(v, 3) for v in t2_chart], "spe": [rnd(v, 3) for v in spe_chart],
                 "t2_limit": rnd(latest.t2_limit, 3), "spe_limit": rnd(latest.spe_limit, 3),
                 "contributions": {c: [rnd(v, 3) for v in rbc[:, j]]
                                   for j, c in enumerate(codes)}},
        "mspc_exceedance": {**shares, "max_share_healthy": POST_EXCEEDANCE_MAX,
                            "frozen": frozen_shares,
                            "note": "share of days after reference_end beyond the daily "
                                    "T2 / SPE 99 % limits of the model in force that day and "
                                    "beyond the EWMA limit; clean_* = days with no early "
                                    "warning, health ALERT, quality fault or correction; "
                                    "frozen = the same for the frozen first-year model. Chart "
                                    "values are scaled to the latest model's limits"},
        "mspc_ewma": {"t2_ratio": [rnd(v, 3) for v in tr["t2_r"]],
                      "spe_ratio": [rnd(v, 3) for v in tr["spe_r"]], "limit": 1.0,
                      "note": "EWMA of T2 / SPE over their applicable daily limits, scaled so "
                              "1.0 is the 99th percentile of the cross-validated reference "
                              "EWMA of the model in force"},
        "reference_policy": policy,
        "slow_drift": drifts,
        "embeddings": embeddings,
        "embedding_dims": {"pca": int(k), "features": feat_cols},
        "clusters": clusters,
        "tracks": tracks,
        "transitions": out_transitions,
        "warnings": warnings,
        "corrections": validity,
        "model_health": health,
    }
    # ---- 11. explainable output: departures, findings, summary, track record (explain.py)
    result.update(explain(ctx, result, store=store))
    result["track_record"] = track_record(ad, result)
    if st is None:
        last = refits[-1].at if len(refits) > 1 else None
        train_end = days[min(last, n - 1)] if last is not None else pd.Timestamp(ref_end)
        st = BehaviourState(codes, window_days, pd.Timestamp(ref_end), feat_cols, frozen,
                            refits, scaling, (mean, comps, k), reducer, gmm,
                            float(threshold), pd.Timestamp(train_end))
    return result, st


def _novelty_threshold(E: np.ndarray, is_ref: np.ndarray, window: np.ndarray,
                       n_components: int) -> float:
    """1st percentile of *out-of-sample* reference log-likelihoods (time-blocked 3-fold CV),
    because in-sample likelihoods of a fitted mixture are optimistic."""
    from sklearn.mixture import GaussianMixture

    idx = np.flatnonzero(is_ref)
    wins = window[idx]
    edges = np.quantile(wins, [0, 1 / 3, 2 / 3, 1])
    held = []
    for i, (a, b) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
        test = (wins >= a) & ((wins <= b) if i == 2 else (wins < b))
        if test.all() or not test.any():
            continue
        g = GaussianMixture(n_components, covariance_type="full", reg_covar=REG_COVAR,
                            random_state=0).fit(E[idx[~test]])
        held.append(g.score_samples(E[idx[test]]))
    pooled = np.concatenate(held) if held else np.array([-np.inf])
    return float(np.quantile(pooled, NOVELTY_QUANTILE))


def _watch(ad: AssetData, transitions: list[dict], cluster_label: dict[int, str]
           ) -> list[dict]:
    """WATCH warnings: >= 2 significant transitions of coupled instruments within
    COUPLING_DAYS. ``_span`` = from the first member's departure to the last one's return."""
    # only transitions that are also significant in engineering terms raise warnings; they
    # count from the time the departure became significant
    trs = sorted((dict(t, at=t["_significant_at"]) for t in transitions
                  if t["_significant_at"] is not None), key=lambda t: t["at"])
    groups: list[dict] = []
    window = pd.Timedelta(days=COUPLING_DAYS)
    for tr in trs:
        placed = False
        for g in groups:
            if tr["at"] - g["last"] <= window and any(
                    coupled(ad, tr["sensor_code"], o["sensor_code"]) for o in g["members"]):
                if tr["sensor_code"] not in {m["sensor_code"] for m in g["members"]}:
                    g["members"].append(tr)
                    g["last"] = tr["at"]
                placed = True
                break
        if not placed:
            groups.append({"members": [tr], "last": tr["at"]})

    out = []
    for g in groups:
        members = g["members"]
        if len(members) < 2:
            continue
        raised = members[1]["at"]
        sensors = [m["sensor_code"] for m in members]
        zones = sorted({ad.spec(s).zone for s in sensors if ad.spec(s).zone})
        evidence = [f"{m['sensor_code']} ({ad.spec(m['sensor_code']).kind}, "
                    f"{ad.spec(m['sensor_code']).zone}) left reference cluster "
                    f"{m['from_cluster']} for {m['to_cluster']} "
                    f"({cluster_label.get(m['to_cluster'], '?')}), confirmed "
                    f"{m['at'].date()} after {m['persistence_windows']} windows"
                    for m in members]
        title = f"Coupled behaviour change in {', '.join(zones) or 'the asset'}"
        detail = (f"{len(sensors)} physically coupled instruments ({', '.join(sensors)}) changed "
                  f"behaviour within {COUPLING_DAYS} days of each other; a single faulty "
                  f"instrument cannot explain that.")
        span = (min(m.get("_from", m["at"]) for m in members),
                max(m.get("_to", m["at"]) for m in members))
        out.append({"id": "ew-" + _hid(ad.asset_id, "WATCH", ",".join(sorted(sensors[:2])),
                                       raised.isoformat()),
                    "level": "WATCH", "raised_at": iso(raised), "title": title,
                    "detail": detail, "sensors": sensors, "evidence": evidence,
                    "_raised": raised, "_span": span})
    return out


def _escalate(ad: AssetData, watches: list[dict], days: pd.DatetimeIndex,
              mspc_out: np.ndarray, rbc_share: np.ndarray, codes: list[str],
              t2_r: np.ndarray, spe_r: np.ndarray) -> list[dict]:
    """WATCH -> ALERT: an MSPC EWMA exceedance that *starts* near the warning (within
    ESCALATION_ONSET_DAYS either side) with a member among the top-2 contributors. An
    exceedance that has been on for months is not evidence for this change."""
    out = []
    run_start = _run_starts(mspc_out)
    near = pd.Timedelta(days=ESCALATION_ONSET_DAYS)
    for wv in watches:
        raised, sensors = wv["_raised"], wv["sensors"]
        out.append({k: v for k, v in wv.items() if not k.startswith("_")})
        idx = [codes.index(s) for s in sensors if s in codes]
        lo_i, hi_i = days.searchsorted(raised - near), days.searchsorted(raised + near, "right")
        if ESCALATION_SPAN and "_span" in wv:
            lo_i = min(lo_i, days.searchsorted(wv["_span"][0] - near))
        for i in range(lo_i, len(days)):
            if not mspc_out[i] or not lo_i <= run_start[i] < hi_i:
                continue
            top = np.argsort(rbc_share[i])[::-1][:2]
            if set(top.tolist()) & set(idx):
                at = max(days[i], raised)
                tops = ", ".join(f"{codes[t]} {100 * rbc_share[i, t]:.0f} %" for t in top)
                out.append({
                    "id": "ew-" + _hid(ad.asset_id, "ALERT", ",".join(sorted(sensors[:2])),
                                       at.isoformat()),
                    "level": "ALERT", "raised_at": iso(at),
                    "title": wv["title"] + " (MSPC confirmed)",
                    "detail": wv["detail"] + " The asset-level MSPC statistic is out of control "
                                             "and these instruments drive it.",
                    "sensors": sensors,
                    "evidence": list(wv["evidence"]) + [
                        f"MSPC EWMA T2 {t2_r[i]:.2f} / SPE {spe_r[i]:.2f} x limit on "
                        f"{days[i].date()}; top reconstruction-based contributions: {tops}"]})
                break
    return sorted(out, key=lambda w: w["raised_at"])


def _warnings(ad: AssetData, transitions: list[dict], days: pd.DatetimeIndex,
              mspc_out: np.ndarray, rbc_share: np.ndarray, codes: list[str],
              cluster_label: dict[int, str], t2_r: np.ndarray, spe_r: np.ndarray) -> list[dict]:
    """WATCH warnings from coupled transitions, escalated by MSPC (``_watch`` + ``_escalate``)."""
    return _escalate(ad, _watch(ad, transitions, cluster_label), days, mspc_out, rbc_share,
                     codes, t2_r, spe_r)


def _run_starts(flag: np.ndarray) -> np.ndarray:
    """For each day, the index where its current run of ``True`` began (-1 outside runs)."""
    out = np.full(len(flag), -1)
    start = -1
    for i, f in enumerate(flag):
        start = (start if start >= 0 else i) if f else -1
        out[i] = start
    return out


def exceedance_shares(t2: np.ndarray, spe: np.ndarray, t2_lim: np.ndarray,
                      spe_lim: np.ndarray, mspc_out: np.ndarray, post: np.ndarray,
                      clean: np.ndarray | None = None) -> dict:
    """Share of post-reference days beyond the daily T2 / SPE limits and the EWMA limit
    (all post-reference days, and the guard-clean ones)."""
    def part(sel: np.ndarray, prefix: str) -> dict:
        n = int(sel.sum())
        if n == 0:
            return {f"{prefix}days": 0, f"{prefix}t2_share": 0.0,
                    f"{prefix}spe_share": 0.0, f"{prefix}ewma_share": 0.0}
        return {f"{prefix}days": n,
                f"{prefix}t2_share": round(float(np.mean(t2[sel] > t2_lim[sel])), 4),
                f"{prefix}spe_share": round(float(np.mean(spe[sel] > spe_lim[sel])), 4),
                f"{prefix}ewma_share": round(float(np.mean(mspc_out[sel])), 4)}
    out = part(post, "")
    out["post_reference_days"] = out.pop("days")
    if clean is not None:
        out.update(part(clean, "clean_"))
    return out


def _policy_summary(reference: str, refits: list[Refit], days: pd.DatetimeIndex,
                    post: np.ndarray, cell_ok: np.ndarray, alert_cells: np.ndarray,
                    fault_cells: np.ndarray, day_known: np.ndarray) -> dict:
    """Self-monitoring of the reference: window, refits, what the guard excluded."""
    last = refits[-1]
    done = [r for r in refits if r.status == "refit"]
    active = next((r for r in reversed(refits) if r.status != "kept_previous"), refits[0])
    warn_day = np.isfinite(day_known)
    return {
        "policy": reference,
        "window_days": REFERENCE_WINDOW_DAYS, "refit_every_days": REFIT_EVERY_DAYS,
        "guard_band_days": GUARD_BAND_DAYS, "min_reference_days": MIN_REFERENCE_DAYS,
        "reference_start": iso(days[active.window[0]]),
        "reference_end": iso(days[max(active.window[1] - 1, 0)]),
        "reference_days_used": int(active.days_used) if active.status == "refit"
        else int(active.window[1] - active.window[0]),
        "refits": len(done),
        "refits_kept_previous": sum(r.status == "kept_previous" for r in refits),
        "last_refit": iso(days[done[-1].at]) if done else None,
        "last_scheduled_status": last.status,
        "excluded_post_reference_days": {
            "early_warning": int((post & warn_day).sum()),
            "health_alert": int((post & alert_cells.any(axis=1)).sum()),
            "quality_or_correction": int((post & fault_cells.any(axis=1)).sum()),
            "any": int((post & (warn_day | ~cell_ok.all(axis=1))).sum()),
            "post_reference_days": int(post.sum())},
        "excluded_sensor_days": int((post[:, None] & ~cell_ok).sum()),
        "history": [{"at": iso(days[min(r.at, len(days) - 1)]), "status": r.status,
                     "reference_start": iso(days[r.window[0]]),
                     "reference_end": iso(days[max(r.window[1] - 1, 0)]),
                     "days_used": int(r.days_used), "days_excluded": int(r.days_excluded),
                     "sensor_days_excluded": int(r.cells_excluded),
                     "covariance_kept_for": r.kept_variables,
                     "t2_limit": rnd(r.model.t2_limit, 3),
                     "spe_limit": rnd(r.model.spe_limit, 3)} for r in refits[1:]],
    }


def _model_health(refits: list[Refit], reference: str, days, Zc: pd.DataFrame, warnings,
                  corrections, shares: dict, frozen_shares: dict, policy: dict,
                  drifts: list[dict], clean_ref: np.ndarray, frozen: Mspc) -> dict:
    model = refits[-1].model
    ev = float(np.sum(model.explained[: model.k]))
    far = model.in_sample_rate
    pct = lambda v: f"{100 * v:.1f} %"  # noqa: E731
    notes = [f"PCA reference model: {model.k} components explain {100 * ev:.0f} % of the "
             f"residual variance of {len(model.codes)} instruments",
             f"reference {policy['reference_start'][:10]} to {policy['reference_end'][:10]} "
             f"({policy['policy']}); {policy['refits']} refits, "
             f"{policy['refits_kept_previous']} kept the previous model (guard)",
             f"guard excluded {policy['excluded_post_reference_days']['any']} of "
             f"{policy['excluded_post_reference_days']['post_reference_days']} post-reference "
             f"days at least partly (warnings "
             f"{policy['excluded_post_reference_days']['early_warning']}, health ALERT "
             f"{policy['excluded_post_reference_days']['health_alert']}, quality/correction "
             f"{policy['excluded_post_reference_days']['quality_or_correction']})",
             f"reference days beyond the cross-validated 99 % limits (in-sample): {pct(far)}",
             f"after the first-year reference ({shares['post_reference_days']} days): daily "
             f"T2 beyond its limit on {pct(shares['t2_share'])}, SPE on "
             f"{pct(shares['spe_share'])}, EWMA on {pct(shares['ewma_share'])}; on the "
             f"{shares.get('clean_days', 0)} guard-clean days T2 "
             f"{pct(shares.get('clean_t2_share', 0))}, SPE "
             f"{pct(shares.get('clean_spe_share', 0))}",
             f"frozen first-year model for comparison: T2 {pct(frozen_shares['t2_share'])}, SPE "
             f"{pct(frozen_shares['spe_share'])} of post-reference days (guard-clean days "
             f"{pct(frozen_shares.get('clean_t2_share', 0))} / "
             f"{pct(frozen_shares.get('clean_spe_share', 0))})"]
    clean_out = max(shares.get("clean_t2_share", 0.0), shares.get("clean_spe_share", 0.0))
    status = "healthy"
    if ev < 0.5 or far > 0.05:
        status = "degraded"
        notes.append("reference model is weak (low explained variance or many reference "
                     "exceedances)")
    if shares.get("clean_days", 0) >= 30 and clean_out > POST_EXCEEDANCE_MAX:
        status = "degraded"
        notes.append(f"MSPC is out of control on more than {100 * POST_EXCEEDANCE_MAX:.0f} % "
                     f"of guard-clean post-reference days: the reference does not describe "
                     f"normal behaviour, so T2/SPE exceedances carry little information")
    if reference == "rolling" and policy["last_scheduled_status"] == "kept_previous":
        status = "retrain_recommended"
        notes.append(f"the last scheduled refit kept the previous model: fewer than "
                     f"{MIN_REFERENCE_DAYS} guard-clean days in the reference window")
    # drift of in-control instruments: recent 60-day mean |z| of sensors not in warnings and
    # not corrected, against their reference behaviour
    flagged = {s for w in warnings for s in w["sensors"]} | {c[0] for c in corrections}
    recent = Zc.iloc[-IN_CONTROL_DAYS:]
    calm = [c for c in Zc.columns if c not in flagged]
    drift = {c: float(recent[c].mean()) for c in calm if recent[c].notna().any()}
    drifting = sorted(c for c, v in drift.items() if abs(v) >= 3.0)
    if drifting:
        status = "retrain_recommended"
        notes.append(f"in-control instruments drift from the HST baseline (|mean z| >= 3 over "
                     f"the last {IN_CONTROL_DAYS} days): {', '.join(drifting)}")
    if drifts:
        unexplained = [d["sensor_code"] for d in drifts if d["sensor_code"] not in flagged]
        notes.append("slow drift vs the frozen first-year reference: "
                     + ", ".join(f"{d['sensor_code']} {d['drift_sigma']:+.1f} sigma since "
                                 f"{d['since'][:10]}" for d in drifts)
                     + (f" (not in any warning: {', '.join(unexplained)})"
                        if unexplained else ""))
    start = pd.Timestamp(policy["reference_start"])
    end = pd.Timestamp(policy["reference_end"])
    return {"status": status, "reference_start": iso(start), "reference_end": iso(end),
            "explained_variance_ratio": round(ev, 4),
            "reference_false_alarm_rate": round(far, 4), "last_updated": iso(days[-1]),
            "notes": notes}


# =========================================================================== fitted state
SCHEMA_VERSION = 1
HYPER = {"window_stride_days": WINDOW_STRIDE_DAYS, "ewma_lambda": EWMA_LAMBDA,
         "limit_quantile": LIMIT_QUANTILE, "variance_target": VARIANCE_TARGET,
         "calibration_days": CALIBRATION_DAYS, "novelty_quantile": NOVELTY_QUANTILE,
         "reg_covar": REG_COVAR, "max_embed_dims": MAX_EMBED_DIMS,
         "umap_neighbors": UMAP_NEIGHBORS, "cv_folds": CV_FOLDS,
         "cv_buffer_days": CV_BUFFER_DAYS, "reference_window_days": REFERENCE_WINDOW_DAYS,
         "refit_every_days": REFIT_EVERY_DAYS, "guard_band_days": GUARD_BAND_DAYS,
         "min_reference_days": MIN_REFERENCE_DAYS, "min_variable_days": MIN_VARIABLE_DAYS}


class _Incompatible(Exception):
    """A stored behaviour reference does not apply to the current record."""


@dataclass
class BehaviourState:
    """Fitted behaviour reference of an asset (model store kind ``behaviour_reference``):
    frozen first-year MSPC model, rolling refits so far, window-feature scaling, PCA
    embedding, UMAP-lite training state, reference Gaussian mixture and novelty threshold."""
    codes: list[str]
    window_days: int
    ref_end: pd.Timestamp
    feat_cols: list[str]
    frozen: Mspc
    refits: list[Refit]               # [initial, refit / kept_previous ...]
    scaling: dict                     # codes, med, denom, fb_med, fb_denom
    pca: tuple                        # (mean, components, k)
    umap: object | None               # umap_lite.UMAPLite
    gmm: object                       # sklearn GaussianMixture (parameters only)
    novelty_threshold: float
    train_end: pd.Timestamp


def _assess_with_store(ad: AssetData, window_days: int, reference: str, store) -> dict:
    """``_assess`` with the behaviour reference loaded from / put to ``store``."""
    if store is None:
        return _assess(ad, window_days, reference)[0]
    inputs = behaviour_inputs(ad, window_days)
    state = ms.load(store, ad, "behaviour_reference", inputs["subject"], inputs,
                    state_from_payload, validate_state)
    try:
        result, fitted = _assess(ad, window_days, reference, state, store)
    except Exception:
        if state is None:
            raise
        # a stored reference that does not fit this record (or cannot be applied at all)
        # counts as a miss: refit and put, never fail the request because of it
        state = None
        result, fitted = _assess(ad, window_days, reference, None, store)
    if state is None and fitted is not None:
        body, arrays = state_to_payload(fitted)
        ms.save(store, "behaviour_reference", inputs["subject"], inputs, body, arrays,
                behaviour_window(ad, fitted, inputs["inputs"]), _metrics(fitted))
    return result


def behaviour_inputs(ad: AssetData, window_days: int = 14) -> dict:
    """``fingerprint_inputs`` of the behaviour reference of the asset."""
    return ms.fingerprint_inputs(ad, "behaviour_reference", ms.asset_subject(window_days),
                                 SCHEMA_VERSION, {**HYPER, "window_days": int(window_days)})


def behaviour_window(ad: AssetData, state: BehaviourState, inputs: list[str]) -> dict:
    """Training window: first reading to the day of the last scheduled refit (a refit on day
    t reads the guard information known by t), the first-year reference end without refits."""
    start = ms.first_reading(ad, inputs)
    n = 0
    if start is not None:
        n = int((state.train_end.normalize() - pd.Timestamp(start).normalize()).days) + 1
    return ms.make_train_window(ad, inputs, start, state.train_end, n)


def _metrics(state: BehaviourState) -> dict:
    latest = state.refits[-1].model if state.refits else state.frozen
    return {"explained_variance": float(np.sum(state.frozen.explained[: state.frozen.k])),
            "reference_false_alarm_rate": state.frozen.in_sample_rate,
            "refits": float(sum(r.status == "refit" for r in state.refits)),
            "refits_kept_previous": float(sum(r.status == "kept_previous"
                                              for r in state.refits)),
            "gmm_components": float(state.gmm.n_components),
            "novelty_threshold": state.novelty_threshold,
            "latest_t2_limit": latest.t2_limit, "latest_spe_limit": latest.spe_limit}


# --------------------------------------------------------------------------- serialisation
def _mspc_put(m: Mspc, prefix: str, arrays: dict[str, np.ndarray]) -> dict:
    arrays[f"{prefix}.loadings"] = np.asarray(m.loadings, dtype=float)
    arrays[f"{prefix}.eigvals"] = np.asarray(m.eigvals, dtype=float)
    arrays[f"{prefix}.explained"] = np.asarray(m.explained, dtype=float)
    if m.cov is not None:
        arrays[f"{prefix}.cov"] = np.asarray(m.cov, dtype=float)
    meta = {"t2_limit": float(m.t2_limit), "spe_limit": float(m.spe_limit),
            "ew_limits": [float(v) for v in m.ew_limits],
            "in_sample_rate": float(m.in_sample_rate), "has_cov": m.cov is not None,
            "limits": [[sorted(k), float(v[0]), float(v[1])] for k, v in m.limits.items()],
            "n_folds": len(m.folds)}
    if m.folds:
        arrays[f"{prefix}.fold_loadings"] = np.stack([f.loadings for f, _ in m.folds])
        arrays[f"{prefix}.fold_eigvals"] = np.stack([f.eigvals for f, _ in m.folds])
        arrays[f"{prefix}.fold_explained"] = np.stack([f.explained for f, _ in m.folds])
        arrays[f"{prefix}.fold_cov"] = np.stack([f.cov for f, _ in m.folds])
        arrays[f"{prefix}.fold_X"] = np.concatenate([x for _, x in m.folds], axis=0)
        arrays[f"{prefix}.fold_rows"] = np.array([len(x) for _, x in m.folds], dtype=np.int64)
        meta["fold_meta"] = [[float(f.t2_limit), float(f.spe_limit)] for f, _ in m.folds]
    return meta


def _mspc_get(meta: dict, prefix: str, arrays: dict[str, np.ndarray],
              codes: list[str]) -> Mspc:
    m = Mspc(list(codes), np.asarray(arrays[f"{prefix}.loadings"]),
             np.asarray(arrays[f"{prefix}.eigvals"]), np.asarray(arrays[f"{prefix}.explained"]),
             float(meta["t2_limit"]), float(meta["spe_limit"]),
             cov=np.asarray(arrays[f"{prefix}.cov"]) if meta["has_cov"] else None,
             ew_limits=(float(meta["ew_limits"][0]), float(meta["ew_limits"][1])),
             in_sample_rate=float(meta["in_sample_rate"]))
    m.limits = {frozenset(k): (float(a), float(b)) for k, a, b in meta["limits"]}
    if meta["n_folds"]:
        L = arrays[f"{prefix}.fold_loadings"]
        E = arrays[f"{prefix}.fold_eigvals"]
        R = arrays[f"{prefix}.fold_explained"]
        C = arrays[f"{prefix}.fold_cov"]
        X = arrays[f"{prefix}.fold_X"]
        edges = np.concatenate([[0], np.cumsum(arrays[f"{prefix}.fold_rows"])])
        for i in range(int(meta["n_folds"])):
            t2l, spel = meta["fold_meta"][i]
            fold = Mspc(list(codes), np.asarray(L[i]), np.asarray(E[i]), np.asarray(R[i]),
                        float(t2l), float(spel), cov=np.asarray(C[i]))
            m.folds.append((fold, np.asarray(X[edges[i]:edges[i + 1]])))
    return m


def _gmm_put(g, arrays: dict[str, np.ndarray]) -> dict:
    for name in ("weights_", "means_", "covariances_", "precisions_cholesky_", "precisions_"):
        arrays[f"gmm.{name.rstrip('_')}"] = np.asarray(getattr(g, name), dtype=float)
    arrays["gmm.lower_bound"] = np.array([float(g.lower_bound_)])
    return {"n_components": int(g.n_components), "covariance_type": g.covariance_type,
            "reg_covar": float(g.reg_covar), "converged": bool(g.converged_),
            "n_iter": int(g.n_iter_), "random_state": 0}


def _gmm_get(meta: dict, arrays: dict[str, np.ndarray]):
    """A fitted GaussianMixture from its parameters (no refit; scores are exact)."""
    from sklearn.mixture import GaussianMixture

    g = GaussianMixture(int(meta["n_components"]), covariance_type=meta["covariance_type"],
                        reg_covar=float(meta["reg_covar"]), random_state=meta["random_state"])
    for name in ("weights_", "means_", "covariances_", "precisions_cholesky_", "precisions_"):
        setattr(g, name, np.asarray(arrays[f"gmm.{name.rstrip('_')}"], dtype=float))
    g.converged_ = bool(meta["converged"])
    g.n_iter_ = int(meta["n_iter"])
    g.lower_bound_ = float(arrays["gmm.lower_bound"][0])
    g.n_features_in_ = int(g.means_.shape[1])
    return g


def _validate_mspc(m: Mspc, p: int, name: str) -> None:
    ms.need(isinstance(m, Mspc) and len(m.codes) == p, f"{name}: codes")
    L = ms.need_array(m.loadings, f"{name}.loadings", 2, "f", (p, None), finite=True)
    k = L.shape[1]
    ev = ms.need_array(m.eigvals, f"{name}.eigvals", 1, "f", (k,), finite=True)
    ms.need(bool((ev > 0).all()), f"{name}.eigvals <= 0")
    ms.need_array(m.explained, f"{name}.explained", 1, "f", finite=True)
    ms.need_float(m.t2_limit, f"{name}.t2_limit")
    ms.need_float(m.spe_limit, f"{name}.spe_limit")
    if m.cov is not None:
        ms.need_array(m.cov, f"{name}.cov", 2, "f", (p, p), finite=True)
    for i, (f, x) in enumerate(m.folds):
        _validate_mspc(f, p, f"{name}.fold{i}")
        ms.need_array(x, f"{name}.fold{i}.X", 2, "f", (None, p))


def validate_state(state: BehaviourState) -> None:
    """Raise ``store.InvalidState`` unless ``state`` is complete and consistent: MSPC models
    over the stored instruments, scaling / PCA / UMAP-lite / GMM arrays of matching shapes and
    finite values, a finite novelty threshold."""
    ms.need(isinstance(state, BehaviourState), "not a BehaviourState")
    p = len(ms.need_codes(state.codes, "codes"))
    ms.need(p >= 3, "fewer than 3 instruments")
    ms.need(isinstance(state.window_days, int) and 7 <= state.window_days <= 90, "window")
    ms.need(isinstance(state.ref_end, pd.Timestamp)
            and isinstance(state.train_end, pd.Timestamp), "timestamps")
    nf = len(ms.need_codes(state.feat_cols, "feat_cols"))
    ms.need(nf > 0, "no feature columns")
    _validate_mspc(state.frozen, p, "frozen")
    ms.need(isinstance(state.refits, list) and len(state.refits) > 0, "refits")
    for i, r in enumerate(state.refits):
        ms.need(isinstance(r, Refit) and isinstance(r.at, int | np.integer), f"refit{i}")
        _validate_mspc(r.model, p, f"refit{i}")
        if r.rows is not None:
            ms.need_array(r.rows, f"refit{i}.rows", 1, "iu")
    sc = state.scaling
    ms.need(isinstance(sc, dict), "scaling")
    n_sc = len(ms.need_codes(sc.get("codes"), "scaling.codes"))
    ms.need_array(sc.get("med"), "scaling.med", 2, "f", (n_sc, nf))
    ms.need_array(sc.get("denom"), "scaling.denom", 2, "f", (n_sc, nf))
    ms.need_array(sc.get("fb_med"), "scaling.fb_med", 1, "f", (nf,))
    ms.need_array(sc.get("fb_denom"), "scaling.fb_denom", 1, "f", (nf,))
    mean, comps, k = state.pca
    ms.need_array(mean, "pca.mean", 1, "f", finite=True, min_size=1)
    C = ms.need_array(comps, "pca.components", 2, "f", (len(mean), None), finite=True)
    ms.need(isinstance(k, int) and 1 <= k <= C.shape[1], "pca.k")
    if state.umap is not None:
        X = ms.need_array(getattr(state.umap, "X_", None), "umap.X", 2, "f", finite=True,
                          min_size=1)
        ms.need_array(getattr(state.umap, "embedding_", None), "umap.embedding", 2, "f",
                      (X.shape[0], None), finite=True)
    g = state.gmm
    means = ms.need_array(getattr(g, "means_", None), "gmm.means", 2, "f", finite=True,
                          min_size=1)
    ms.need_array(getattr(g, "weights_", None), "gmm.weights", 1, "f", (means.shape[0],),
                  finite=True)
    for name in ("covariances_", "precisions_cholesky_", "precisions_"):
        ms.need_array(getattr(g, name, None), f"gmm.{name}", None, "f", finite=True,
                      min_size=1)
    ms.need_float(state.novelty_threshold, "novelty_threshold")


def state_to_payload(state: BehaviourState) -> tuple[dict, dict[str, np.ndarray]]:
    arrays: dict[str, np.ndarray] = {}
    models: list[Mspc] = []
    index: dict[int, int] = {}
    for m in [state.frozen] + [r.model for r in state.refits]:
        if id(m) not in index:
            index[id(m)] = len(models)
            models.append(m)
    model_meta = [_mspc_put(m, f"m{i}", arrays) for i, m in enumerate(models)]
    rows = [r.rows for r in state.refits]
    arrays["refit_rows"] = np.concatenate([np.asarray(r, dtype=np.int64) for r in rows
                                           if r is not None] or [np.zeros(0, np.int64)])
    arrays["refit_rows_len"] = np.array([-1 if r is None else len(r) for r in rows],
                                        dtype=np.int64)
    refits = [{"at": int(r.at), "model": index[id(r.model)], "status": r.status,
               "window": [int(r.window[0]), int(r.window[1])], "days_used": int(r.days_used),
               "days_excluded": int(r.days_excluded), "cells_excluded": int(r.cells_excluded),
               "kept_variables": list(r.kept_variables)} for r in state.refits]
    sc = state.scaling
    arrays["scaling.med"] = np.asarray(sc["med"], dtype=float)
    arrays["scaling.denom"] = np.asarray(sc["denom"], dtype=float)
    arrays["scaling.fb_med"] = np.asarray(sc["fb_med"], dtype=float)
    arrays["scaling.fb_denom"] = np.asarray(sc["fb_denom"], dtype=float)
    mean, comps, k = state.pca
    arrays["pca.mean"] = np.asarray(mean, dtype=float)
    arrays["pca.components"] = np.asarray(comps, dtype=float)
    umap_meta = None
    if state.umap is not None:
        umap_meta, ua = state.umap.to_state()
        arrays.update({f"umap.{k_}": v for k_, v in ua.items()})
    body = {"codes": list(state.codes), "window_days": int(state.window_days),
            "ref_end": int(state.ref_end.value), "train_end": int(state.train_end.value),
            "feat_cols": list(state.feat_cols), "models": model_meta,
            "frozen_model": index[id(state.frozen)], "refits": refits,
            "scaling_codes": list(sc["codes"]), "pca_k": int(k), "umap": umap_meta,
            "gmm": _gmm_put(state.gmm, arrays),
            "novelty_threshold": float(state.novelty_threshold)}
    return body, arrays


def state_from_payload(meta: dict, arrays: dict[str, np.ndarray]) -> BehaviourState:
    from .umap_lite import UMAPLite

    codes = list(meta["codes"])
    models = [_mspc_get(mm, f"m{i}", arrays, codes) for i, mm in enumerate(meta["models"])]
    lens = np.asarray(arrays["refit_rows_len"])
    flat = np.asarray(arrays["refit_rows"], dtype=np.int64)
    offs = np.concatenate([[0], np.cumsum(np.maximum(lens, 0))])
    refits = []
    for i, r in enumerate(meta["refits"]):
        rows = None if lens[i] < 0 else flat[offs[i]:offs[i + 1]].copy()
        refits.append(Refit(int(r["at"]), models[int(r["model"])], r["status"],
                            (int(r["window"][0]), int(r["window"][1])), int(r["days_used"]),
                            int(r["days_excluded"]), int(r["cells_excluded"]),
                            list(r["kept_variables"]), rows))
    scaling = {"codes": list(meta["scaling_codes"]),
               "med": np.asarray(arrays["scaling.med"], dtype=float),
               "denom": np.asarray(arrays["scaling.denom"], dtype=float),
               "fb_med": np.asarray(arrays["scaling.fb_med"], dtype=float),
               "fb_denom": np.asarray(arrays["scaling.fb_denom"], dtype=float)}
    pca = (np.asarray(arrays["pca.mean"], dtype=float),
           np.asarray(arrays["pca.components"], dtype=float), int(meta["pca_k"]))
    umap = None
    if meta["umap"] is not None:
        umap = UMAPLite.from_state(meta["umap"], {"X": arrays["umap.X"],
                                                  "embedding": arrays["umap.embedding"]})
    return BehaviourState(codes, int(meta["window_days"]), pd.Timestamp(int(meta["ref_end"])),
                          list(meta["feat_cols"]), models[int(meta["frozen_model"])], refits,
                          scaling, pca, umap, _gmm_get(meta["gmm"], arrays),
                          float(meta["novelty_threshold"]),
                          pd.Timestamp(int(meta["train_end"])))
