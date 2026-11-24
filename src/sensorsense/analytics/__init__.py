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
"""
