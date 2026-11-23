"""Engineering analytics for dam monitoring.

  lag.py          how long an instrument takes to respond to rain / reservoir / temperature
                  (CCF, DTW, Granger, LightGBM; only accepted when the methods agree)
  baseline.py     driver-corrected baseline model (HST-style regression on lagged drivers)
  changepoint.py  PELT changepoint detection with BIC-scaled penalties
  hysteresis.py   loop metrics for load-response cycles (energy, stiffness, damping, ...)
  conformal.py    conformalized quantile regression (CQR) forecast intervals
  quality.py      instrument / telemetry data-quality checks
  rca.py          root cause analysis that combines all of the above
"""
