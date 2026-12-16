"""Engineering analytics for geotechnical monitoring (dams, mines, lakes, metro stations,
airports). Every analysis takes an ``accessor.AssetData`` - one asset's instruments and
readings - as its first argument; there is no module-level data.

  accessor.py     per-asset data accessor (series, drivers, neighbours, memoised results)
  lag.py          how long an instrument takes to respond to each driver
                  (CCF, DTW, Granger, LightGBM; only accepted when the methods agree)
  baseline.py     driver-corrected baseline model (HST-style regression on lagged drivers)
  changepoint.py  PELT changepoint detection with BIC-scaled penalties
  hysteresis.py   loop metrics for load-response cycles (energy, stiffness, damping, ...)
  conformal.py    conformalized quantile regression (CQR) forecast intervals
  quality.py      instrument / telemetry data-quality checks
  health.py       OK / WATCH / ALERT / UNKNOWN status
  rca.py          root cause analysis that combines all of the above
  qra.py          probabilistic forecast: quantile regression averaging of four members +
                  conformal calibration and held-out evaluation (``conformal.forecast``)
  synthesis.py    cross-feature consistency checks (lag vs hysteresis vs forecast vs baseline)
  faults.py       instrument / telemetry fault periods over the whole record
  alerts.py       alert history: daily replay of the health check into WATCH / ALERT episodes
  behaviour.py    asset-wide early warning: MSPC (T2/SPE, RBC), PCA + approx. UMAP, GMM
                  clusters, coupled transitions, PCA reconstruction of faulty sensors, model health
  umap_lite.py    approximate numpy UMAP, not umap-learn (avoids its per-process numba JIT)
  store.py        model-store protocol (get / put of fitted states as JSON meta + numeric
                  arrays), fingerprint and training-window helpers, in-memory test store;
                  fitted kinds: baseline (baseline.py), behaviour_reference (behaviour.py),
                  departure_reference (explain.py), lag (lag.py), forecast (qra.py);
                  KIND_MODULES (code each kind depends on); results-cache hook for replays

Entry points used by the backend (asset accessor in, contract-shaped JSON dict out):
  lag.analyze_lag, hysteresis.analyze_hysteresis, conformal.forecast, synthesis.synthesize,
  alerts.alert_history, behaviour.assess
"""
