---
name: analytics-methods
description: Proven methods SensorSense uses for lag consensus with uncertainty, hysteresis indices, probabilistic forecast combination (QRA + conformal), cross-feature synthesis, alert history, and the asset-wide behavioural early-warning system (MSPC PCA T2/SPE, PCA + UMAP, clustering, transitions, PCA sensor reconstruction, self-monitoring). Load before writing or reviewing analytics code.
---

# Analytics methods (with sources)

General rules: every analysis states its uncertainty, abstains when evidence is weak, and is
validated against the synthetic ground truth. Environmental effects are removed first (the HST
baseline residual), because PCA/MSPC control limits assume behaviour under comparable conditions.
Tune on seed 7 only; held-out seeds are for reporting.

## 1. Lag consensus
- Keep the four estimators (CCF, constrained DTW, Granger single-lag F, LightGBM importance).
- Uncertainty: **moving-block bootstrap** of the aligned (x, y) pairs (block length ~ 2× the
  driver's decorrelation time, ≥ 100 resamples, cap runtime) gives a 90 % interval per method.
  This mirrors the bootstrap lag-CI practice in hydrology (sieve/block bootstrap on lag estimates).
- Consensus: accept when ≥ 3 methods agree within tolerance (unchanged). The consensus interval is
  the union of the agreeing methods' bootstrap intervals clipped to their median ± tolerance.
  Confidence: high = 4/4 agree and CI width ≤ 2 steps; medium = 3/4; low = agreement but wide CI;
  none = not accepted.
- Return the CCF correlogram (lags in hours, values, significance ≈ 2/√n) for plotting.
- Visual: forest plot (one row per method, point + CI, consensus band shaded) beside the
  correlogram with the significance band.

## 2. Hysteresis indices and consensus
- Indices per cycle, aggregated as the median:
  - **Lloyd et al. (2016)** HI: normalise load and response to [0, 1] within the event/cycle,
    take the difference between the rising- and falling-branch responses at several load
    percentiles (e.g. 5 % steps), average → HI in [-1, 1] (sign = direction).
  - **Zuecco et al. (2016)**: ratio of areas between branches on normalised axes (the published
    descriptions differ — implement from the area-difference definition and document the scale you
    used; H≈1 weak, >1 clockwise, <1 anticlockwise in the ratio form).
  - Normalised loop area (existing) with orientation sign.
- Consensus: hysteretic = |HI| above threshold AND normalised area above threshold AND
  Zuecco departs from 1; direction from the majority sign; `mixed` if indices disagree.
  Phase lag (hours) = median load-peak → response-peak delay, to compare with the lag analysis.
- Note the known limitation (2025–26 HESS work): different loop shapes can share an index value,
  so always show the loop itself.
- Visual: loop plot coloured old→new with arrows for direction, an index table, a consensus chip.

## 3. Probabilistic forecast combination
- Members (point forecasts per horizon): HST baseline extrapolation, LightGBM (existing features),
  persistence, seasonal-naive (same hour last day / week).
- **Quantile Regression Averaging (Nowotarski & Weron 2015)**: for each quantile τ in
  {0.05, 0.25, 0.5, 0.75, 0.95} and each horizon, fit a linear quantile regression of the observed
  target on the member point forecasts on a training window; enforce non-crossing (sort).
  Implement linear quantile regression with scipy `linprog` (HiGHS) or iteratively reweighted
  least squares — sklearn's QuantileRegressor is blocked here.
- Calibration: apply conformal calibration on top (existing adaptive CQR scores per horizon)
  so the outer interval keeps its coverage under shift.
- Evaluate on held-out data: empirical coverage, pinball loss, Winkler score, CRPS (approximated
  from the quantiles), PIT histogram (10 bins), reliability pairs (nominal vs observed).
- Visual: fan chart (nested bands 5–95 / 25–75, median line, latest observations), PIT histogram,
  reliability diagram, member weights bar.

## 4. Cross-feature synthesis (consensus between features)
Checks, each `passed / failed / not applicable` with a sentence:
- lag vs hysteresis: phase lag ≈ accepted lag for the same driver (within tolerance).
- lag confidence vs forecast: when the lag is high-confidence, members that use the lagged driver
  should outperform persistence at horizons ≥ the lag.
- residual whiteness: Ljung–Box on baseline residuals (strong autocorrelation = missing driver).
- forecast calibration: PIT roughly uniform (chi-square p > 0.01) and coverage within ±5 %.
- hysteresis presence vs model: strong hysteresis but linear baseline → flag model inadequacy.
Overall confidence: high if no failed check, medium if one, low otherwise.

## 5. Alert history
Replay the health assessment day by day (residual z over a trailing 30-day mean, residual
trend, quality findings, alert levels) using only data available up to that day. Merge
consecutive WATCH/ALERT days into episodes (gap tolerance 2 days), keep peak z and reasons.
Add asset-level episodes from the behaviour pipeline (warnings), MSPC exceedances and
model-health degradations. Deterministic IDs (hash of sensor, source and start).

## 6. Behavioural assessment and early warning
Pipeline (daily data, window_days default 14, reference = first year):
1. **Inputs**: driver-corrected residuals per response sensor (HST baseline), standardised by the
   reference residual sigma. If a sensor is flagged faulty (step/stuck/spikes), see step 6.
2. **MSPC (linear, asset level)**: PCA on the reference residual matrix (sensors = variables),
   components for ~90 % variance. Daily **Hotelling T²** (in the principal subspace) and
   **SPE / Q** (residual subspace) with control limits from the reference period's empirical
   99th percentile (dam data are autocorrelated, so do not rely on the F / chi-square limits
   alone). Smooth with EWMA (λ ≈ 0.2) for early warning. Per-sensor **reconstruction-based
   contributions** (RBC; Alcala & Qin) isolate which sensors drive an exceedance — RBC avoids the
   smearing of classic contribution plots.
3. **Behaviour features per (sensor, window)**: residual mean, slope, std, lag-1 autocorrelation,
   correlation with each driver, rate of change, plus the sensor's MSPC contribution. Standardise
   with reference statistics.
4. **Embeddings**: PCA (linear) and UMAP (non-linear; n_neighbors ~15, min_dist 0.1, fixed
   random_state) fitted on reference windows and applied to later windows (UMAP `transform`).
5. **Clustering**: Gaussian mixture on the embedding, number of components by BIC (2–8);
   `sklearn.cluster` is blocked, so no HDBSCAN/KMeans from sklearn. Each sensor's reference
   cluster = its modal cluster in the reference period. Label clusters in plain language from
   centroid feature values (e.g. "stable", "rising residual", "erratic").
6. **Transitions**: a sensor transitions when it leaves its reference cluster for ≥ 2 consecutive
   windows. A **zone-correlated transition** (≥ 2 sensors of the same zone, or physically coupled
   kinds such as piezometer + seepage + soil moisture, within 30 days) raises an EarlyWarning;
   combine with MSPC EWMA exceedance for ALERT level. Report evidence lines.
7. **Self-correction (data level only, never actuation)**: when a sensor is flagged faulty by
   quality checks and its SPE contribution dominates, reconstruct its values from the PCA model
   (Dunia & Qin reconstruction along the sensor direction; sensor validity index), use the
   reconstruction in downstream behaviour analytics, and report a SensorCorrection. Raw readings
   are never modified. Recompute control limits accounting for reconstruction (otherwise false
   alarms rise).
8. **Self-monitoring**: ModelHealth = explained variance of the reference PCA, false-alarm rate
   on the reference period, drift of the reference statistics. Guarded adaptation: the reference
   may be extended only with windows that are in control (no warnings, no corrections) for 60
   days; otherwise status `retrain_recommended`. Alerts on degraded model health go to the alert
   history as `self_check`.
9. **Rolling guarded reference (round 3, approved by the user)**. With a frozen first-year reference,
   MSPC drifted out of control on 89-100 % of later days, so the reference must adapt. The
   method is moving-window PCA (Wang, Kruger & Irwin 2005) with recursive updates (Li et al. 2000),
   updated only with data that passed a guard:
   - **Diagnose first.** Find out why SPE drifts (unmodelled season, a correlation change, or residual
     trends) before adapting; fix the input if the cause is there.
   - **Window and cadence.** The reference is the last W days (e.g. 365, so a full seasonal cycle).
     Refit every U days (e.g. 30). Limits are recomputed from the in-sample reference only.
   - **Guard band.** The reference ends G days before the evaluated day (e.g. G >= 60), so a slow
     precursor is not absorbed before it can be flagged.
   - **Exclusion guard.** Drop days that carry an active warning, a health ALERT, a quality fault or
     a correction. The guard must not depend only on MSPC itself, which would be circular. If too
     few days remain, keep the previous model and report `retrain_recommended`.
   - **Drift check.** Keep the frozen first-year model as a long-term drift indicator. A sensor whose
     behaviour keeps moving relative to it over several refits gets a separate `slow_drift` evidence
     line, so adaptation cannot hide a slow failure.
   - **Validation.** Set W, U and G on the dev seed only. Report on held-out seeds: the false-alarm
     rate on unaffected periods, detection, lead time vs health ALERT and vs onset, and the
     exceedance share. Compare against the frozen reference, and report regressions.
Scoring: early-warning lead time vs the first health-check ALERT and vs the ground-truth onset
(`GroundTruthEvent.sensor_onsets`), detection rate, false warnings on unaffected sensors.

## 7. Explainable, trustworthy behaviour output (round 4)
Users could not act on embeddings and cluster ids. Every behaviour result must answer: *is the
asset behaving as usual; if not, where, since when, what changed physically, how sure are we, how
has this model done before, and what should I check?* Contract: `BehaviourSummary`,
`BehaviourFinding` + `FeatureChange`, `DepartureMatrix`, `TrackRecord`, `AlertAck.verdict`.
- **Departure score** per (sensor, window): robust distance of the sensor's window features from its
  own reference windows (median/MAD-scaled, combined e.g. as RMS or Mahalanobis on the few
  physical features); threshold calibrated on reference windows (e.g. 99th pct). This, not the
  embedding, is the primary visual (sensor x time heatmap grouped by zone).
- **FeatureChange in physics terms** (reference vs current window, z = change / reference spread):
  level (residual mean), trend (residual slope, unit/month), driver_sensitivity (regression
  coefficient on the driver, e.g. kPa per m of reservoir), response_lag (days, from the lag
  module), noise (residual std), autocorrelation, driver_correlation. Report the 2-4 strongest.
- **Findings** group departed sensors by zone / coupled kinds (same rule as transitions), headline
  generated from the strongest changes ("Toe zone: seepage and piezometers rising, no longer
  following reservoir level since 12 Jun"). Suggested checks: RCA hypotheses that apply to the
  asset type and match the changed kinds, plus generic field checks (inspect instrument, manual
  reading, visual inspection of zone).
- **Confidence** from evidence agreement, never from a single score: number of sensors and kinds,
  persistence (windows), agreement with MSPC / health check / cluster transition, data quality
  (faults, corrections nearby), model health. List the reasons.
- **Track record**: replay on the asset's own history. Basis `ground_truth` for synthetic demo
  assets (AssetData.events), else `analyst_verdicts` (AlertAck.verdict), else `none`. Show it next
  to the findings; never hide misses or false alarms.
- Embeddings (PCA/UMAP) and MSPC charts stay available as "advanced" evidence.

## Sources
- Li, Yue, Valle-Cervantes & Qin (2000) Recursive PCA for adaptive process monitoring, J. Process
  Control 10; Wang, Kruger & Irwin (2005) Process monitoring approach using fast moving window PCA,
  Ind. Eng. Chem. Res. 44.
- MSPC with PCA, T² and SPE/Q for dam / SHM monitoring (dam context, autocorrelation caveat):
  redalyc.org/pdf/4495/449544488003.pdf
- Dunia, Qin et al. (1996) sensor validity index / reconstruction; Dunia & Qin (1998) unified
  geometric approach; reconstruction-based contribution (Alcala & Qin, UT Austin).
- Nowotarski & Weron (2015) Quantile Regression Averaging, Computational Statistics.
- Lloyd et al. (2016) HESS 20, 625 (hysteresis index); Zuecco et al. (2016) Hydrological Processes.
- UMAP + clustering of multisensor degradation trajectories (arXiv 2402.19294); manifold-learning
  clustering for early damage warning (Entezami et al., 2025).
