---
name: model-store
description: How SensorSense persists fitted ML models (model store) - what is stored, safe serialisation, validity rules, refit policy, and the split between ml-engineer (fit/apply state) and backend-engineer (storage, registry, API, scheduler). Load before touching model persistence.
---

# Model store

Goal: fit once, reuse many times. Requests load fitted parameters instead of refitting; fitting
happens on schedule, on data/code change, or on manual retrain. Results caches stay as they are
(they sit on top of the store).

## What is a model artifact
Fitted *parameters* of one model for one subject, e.g.
- `baseline` per sensor: HST regression coefficients, design spec (lags, harmonics), residual
  sigma (in-sample and cross-validated), training window.
- `behaviour_reference` per asset: PCA loadings/means/scales, T2/SPE/EWMA limits (cross-validated),
  rolling-reference history, frozen first-year model, GMM parameters, UMAP-lite training
  embedding + kNN graph params, cluster labels.
- `departure_reference` per asset: per-sensor reference feature medians/MADs, threshold.
- `lag` per sensor|driver and `forecast` per sensor: only if cheap to store; optional.

## Serialisation (security rule)
Never pickle/joblib (loading a pickle executes code). Use:
- `meta.json`: kind, subject, schema_version, code fingerprint, data fingerprint, training window,
  metrics, hyper-parameters, array manifest.
- `arrays.npz`: numeric arrays, loaded with `np.load(..., allow_pickle=False)`.
- LightGBM: `booster.model_to_string()` text if ever stored.
Each artifact directory is content-addressed; sha256 over meta.json+arrays.npz is recorded and
verified on load (mismatch -> treat as missing, mark `failed`, refit).

## Ownership split
- **ml-engineer** (`analytics/**`): pure functions, no I/O. For each model kind a
  `fit_state(...) -> State` and `apply(state, ...)`, plus `state_to_payload(state) -> (meta: dict,
  arrays: dict[str, np.ndarray])` and `state_from_payload(meta, arrays) -> State` with a
  `SCHEMA_VERSION`. Round trip must be exact (tests). Entry points accept an optional
  `store: ModelStoreProtocol` (get/put by (kind, subject, fingerprints)); with `store=None`
  behaviour is unchanged (fit in memory).
- **backend-engineer** (`modelstore/**`, `services/**`, `db/**`, migrations): filesystem layout
  `data/models/<asset>/<kind>/<subject>/v<N>-<hash12>/`, registry table `model_artifact`
  (migration 0005), the `ModelStoreProtocol` implementation, validity checks, retention (keep
  active + 2 superseded per subject), endpoints `GET /assets/{id}/models` and
  `POST /assets/{id}/models/retrain` (202, background), scheduler refit, metrics (hit ratio).
- **frontend-engineer**: "Models" section (Investigate -> More analysis, and asset settings):
  active models, age, metrics, stale reasons, a Retrain button.

## Validity (when a stored model may be reused)
Reuse when ALL hold: same code fingerprint (analytics source hash) and `SCHEMA_VERSION`; same
sensor set for asset-level kinds; same data fingerprint of the *training window* (readings
inside it unchanged); not past its refit due date (rolling cadence, e.g. 30 d of new data).
New readings after the training window do NOT invalidate a model - that is the point.
Otherwise mark `stale` with a reason and refit (in the background when possible; a request may
fit synchronously only when no usable model exists).

## Verification
- Loaded-model results equal freshly fitted results (exact or within 1e-9) on all demo assets.
- Cold start with a warm store is much faster than without (report numbers).
- Tampered artifact (bytes changed) is rejected and refit.
- Changing code fingerprint, sensor set or training-window readings invalidates; appending later
  readings does not.

## Round 2 of the store (limitations closed)
- **Per-kind code fingerprint**: each kind declares the analytics modules its fit depends on
  (`analytics/store.py: KIND_MODULES`, e.g. baseline -> baseline.py, accessor.py; behaviour_reference
  -> behaviour.py, baseline.py, umap_lite.py, ...). The backend hashes only those files +
  SCHEMA_VERSION. Editing explain.py must not invalidate baselines. Keep the lists honest: a
  test asserts every module imported by a kind's fit path is listed.
- **lag** (per `SENSOR|driver`) and **forecast** (per sensor) are stored. Lag: per-method
  estimates + bootstrap resamples + LightGBM boosters as text (`model_to_string`), never pickle.
  Forecast: QRA weights per quantile, member parameters, conformal calibration scores; refit due
  after 7 new days of data (forecasts must use recent data) - apply on the latest data otherwise.
- **Derived replays** (e.g. `alerts.daily_status`) are results, not models: cache them in the
  persisted results cache keyed by data version + active model ids, not in the model store.
- **Counters** (hits/misses) persist in the DB and survive restarts.
