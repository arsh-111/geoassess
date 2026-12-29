# SensorSense: project overview

> Geotechnical and structural monitoring for dams, open-pit mines, lake embankments, metro stations
> and airports. SensorSense combines a 3D BIM view, sensor analytics, root-cause analysis and an
> asset-wide behavioural early-warning system, and it explains its findings in plain engineering
> language.

Version **0.5.0** · Python 3.11/3.12 + FastAPI backend · React + CesiumJS frontend · local,
single-repository application built as modular services.

---

## 1. Goal

Help monitoring engineers answer five questions quickly and with evidence:

1. **Is the asset behaving as usual?**
2. **If not: where, since when, and what changed physically?**
3. **Is it the structure, the environment (rain, reservoir level, excavation, traffic) or a faulty
   instrument?**
4. **How sure is the system, and how has it performed before?**
5. **What should I check in the field?**

## 2. The problem it solves

Large civil and geotechnical assets carry hundreds of instruments: piezometers, inclinometers,
seepage weirs, GNSS, extensometers, settlement points, tiltmeters, strain gauges and others. In
practice:

- **Readings are dominated by loads.** Most of a sensor's movement comes from reservoir level,
  rainfall, temperature, excavation or traffic. A fixed threshold either fires all the time or
  misses real change.
- **Responses are delayed and hysteretic.** A piezometer can follow rainfall days later, and loading
  and unloading follow different paths.
- **Instrument faults look like incidents.** Drift, steps, spikes, flat-lines and gaps cause false
  alarms.
- **Failures develop across several sensors.** Internal erosion in a dam first shows as soil moisture,
  then seepage, then pore pressure, then displacement. No single-sensor rule sees the pattern.
- **Dashboards show data, not answers.** Engineers spend their time plotting rather than deciding.

SensorSense removes the load effect from each reading and checks the data quality. It then looks for
consistent change across sensors and zones, and reports a ranked, evidence-backed explanation
alongside the 3D model of the asset.

## 3. Who it helps and how

| User | How SensorSense helps |
|---|---|
| Monitoring / geotechnical engineer | One calm status per asset, plain-language findings, root-cause ranking, suggested field checks |
| Asset owner / dam safety manager | Alert history with acknowledgements, analyst verdicts and an honest track record of the warning system |
| Instrumentation technician | Data-quality faults per instrument; faulty sensors are reconstructed for analytics only (raw data is never changed) |
| Data scientist | Reproducible, validated analytics with held-out evaluation, plus a model store with versioned, inspectable models |

## 4. Features

### 4.1 Asset portfolio and 3D workspace
- **Asset gallery:** five asset types (dam, open-pit mine, lake site, metro station, airport). Each
  tile shows name, type, status and a one-line reason. You can create, update and delete assets.
- **BIM-style 3D model** in CesiumJS: IFC-classed elements, water surfaces driven by level sensors,
  and terrain.
- **Inspection along x, y and z:**
  - orbit around the asset;
  - view cube and presets (top, front, side, iso, below);
  - axis section (clipping) planes;
  - underground and see-through ground;
  - vertical exaggeration.
- **Free open-licence 3D models** (CC0 / CC-BY, each with recorded licence, attribution and sha256)
  can be placed on any asset.
- **Instruments:** add sensors (placed by clicking on the 3D surface), edit them and delete them.
  Readings can be ingested through the API.
- **Smooth rendering:** request-render mode (zero redraws while idle), point and label collections,
  and throttled hover picking.

### 4.2 Three work modes (UI overhaul, ISA-101 / progressive disclosure)
- **Monitor:** the current state of the asset with one status card ("1 instrument needs attention")
  and the top items.
- **Investigate:** a single focused side panel per sensor or finding. It opens in this order:
  1. a status sentence;
  2. **Why**;
  3. **What to check**;
  4. a zoomable chart;
  5. **More analysis** on demand (root cause, lag, hysteresis, forecast, data quality, models).
- **Replay (simulation):**
  - play, pause and step;
  - speed 1× / 4× / 16×;
  - loop or stop at end;
  - date range;
  - jump to alerts and incidents;
  - **Back to now**.
- **Design rules:**
  - Normal states are neutral grey; only WATCH (amber) and ALERT (red) use colour, always with an
    icon and text.
  - Shareable URL state (mode, sensor, date).
  - Keyboard access and live regions.

### 4.3 Sensor analytics (per instrument)
| Feature | What it tells you | Method |
|---|---|---|
| **Expected value / residual** | What the loads explain vs what is unexplained | HST-style regression on lagged drivers (hydrostatic, seasonal, time), cross-validated residuals |
| **Health status** | OK / WATCH / ALERT / UNKNOWN | Residual z-scores, trend tests with long-run variance, changepoints |
| **Data quality** | Instrument or telemetry faults | Gap, spike, step, flat-line and drift checks |
| **Changepoints** | When behaviour changed | PELT with BIC-scaled penalty and over-segmentation guards |
| **Lag (consensus)** | How long the sensor takes to respond to each driver | CCF, constrained DTW, Granger and LightGBM; accepted only when ≥ 3 of 4 agree; bootstrap confidence intervals |
| **Hysteresis (consensus)** | Loop behaviour between loading and unloading | Lloyd (2016) HI, Zuecco (2016) index and loop-area metrics, combined into a consensus |
| **Probabilistic forecast** | The next 12 steps with calibrated uncertainty | Quantile Regression Averaging of 4 members, plus conformal calibration; scored with pinball, Winkler, CRPS, PIT and reliability |
| **Cross-feature synthesis** | Whether lag, hysteresis, forecast and baseline agree | Five consistency checks |
| **Root-cause analysis** | The most likely cause, with evidence | Evidence scoring (load attribution, onset, quality, spatial corroboration, physical signatures) over a catalogue of hypotheses per asset type |

### 4.4 Asset-wide behavioural early warning
- **MSPC:** PCA on driver-corrected residuals, with Hotelling T² and SPE limits taken from
  cross-validated statistics, EWMA smoothing and reconstruction-based contributions.
- **Rolling guarded reference:**
  - The model adapts to slow seasonal change, but it never learns from periods with warnings,
    alerts, faults or corrections.
  - A 60-day guard band protects slow precursors.
  - A frozen first-year model provides a **slow-drift** indicator.
- **Embeddings and clusters:** PCA and an approximate UMAP (numpy `umap_lite`), Gaussian-mixture
  clusters chosen by BIC, and coupled cluster transitions by zone or physically linked instrument
  kinds.
- **Explainable output:**
  - **Status summary:** normal / changing / abnormal, since when, and how many sensors have
    departed.
  - **Findings:** plain-language headlines, e.g. *"Downstream toe: seepage below expectation
    (−5.4 L/s, SW-01) and pore pressure above (+28.2 kPa, PZ-03) since 22 Jun"*. Each finding has
    before → after feature changes in engineering units, a confidence level with reasons, and
    suggested checks.
  - **Departure heatmap:** sensor × time, grouped by zone; click a cell to jump the 3D view to that
    sensor and date.
  - **Track record:** confirmed warnings, false alarms, misses and lead time, scored against
    simulated incidents or your own verdicts.
- **Self-monitoring:** model health (healthy / degraded / retrain_recommended) and exceedance shares.
- **Self-correction, at data level only:** a faulty sensor's values are reconstructed from the PCA
  model for the analytics. Raw readings are never modified and no equipment is actuated.
- **Human in the loop:** analysts acknowledge alerts and give verdicts (confirmed / false alarm /
  known cause). Each verdict is recorded with its author and time, and never overwrites another
  person's acknowledgement.

### 4.5 Alerts
- An alert timeline of WATCH and ALERT episodes from health checks, behaviour, MSPC and model
  self-checks, with ground-truth incident markers on the demo assets.
- Acknowledgements with notes and verdicts, and field verification: the cause found on site and
  the inspection date, audited and exportable as a per-asset field report (v0.7).
- TARP design levels with escalations and an append-only audit log, shown beside (never merged
  with) the statistical status (v0.6 Phase 2).
- A background evaluator re-checks every asset every 15 minutes (configurable).

### 4.6 Model store (fit once, reuse many times)
- **What is stored:** the fitted parameters of five model kinds: `baseline` (per sensor), `lag`
  (per sensor and driver), `forecast` (per sensor), `behaviour_reference` and `departure_reference`
  (per asset).
- **Safe formats:** `meta.json` plus `arrays.npz`. LightGBM models are saved as text. Pickle is never
  used. A sha256 is checked on every load, and a damaged model counts as missing and is refitted.
- **Location and history:** files live in `data/models/<asset>/<kind>/<subject>/v<N>-<hash>/`, with
  a registry table. The active version and the 2 before it are kept.
- **Validity rules:**
  - A model is reused only while its own code dependencies (per-kind fingerprint), the sensor set
    and its training-window readings are unchanged.
  - New readings after the training window do not invalidate it.
  - Forecasts refit after 7 days of new data.
- **API and UI:** you can list models and retrain in the background. Retrain progress shows in the
  header and survives navigation. Hit and miss counters persist across restarts.
- **Effect:** a sensor's full analysis takes about 15 s cold and about 0.3 s after a restart with a
  warm store. Asset-wide behaviour is about 2–3× faster.

### 4.7 Reusable visualisation library
A D3/SVG component library is used across the app and catalogued at `/dev/components`:
- zoomable **TimeSeriesChart** (drag to zoom, reset, presets, crosshair, band shading, linked zoom);
- forest plot, correlogram, hysteresis loop and fan chart;
- PIT histogram and reliability diagram;
- MSPC control chart and contribution bars;
- embedding scatter and cluster swimlane;
- alert timeline and consistency panel;
- departure heatmap, finding card and track-record card.

### 4.8 Assistant, knowledge and integrations
- **Ask about this asset:** a question-answering agent that calls the analytics as tools. It runs in
  offline mode by default and can use an LLM when configured.
- **RAG knowledge base** (`knowledge/`): runbooks and guides for dams, mines, lakes, metro
  excavations, airports, instruments and calibration.
- **MCP server** (`sensorsense.assistant.mcp_server`): exposes the analytics as tools to MCP clients.

### 4.9 Synthetic data that mimics real sites
- **Process-based drivers:**
  - Poisson storms;
  - reservoir and lake water balance with irrigation campaigns;
  - seasonal and AR temperature;
  - staged excavation and blasting;
  - daily and weekly traffic.
- **Instruments:** physical responses with true lags, creep, noise and play-operator hysteresis.
- **Incidents with ground truth:**
  - structural incidents with **staggered precursors** across sensors, e.g. dam internal erosion,
    drain blockage, mine dewatering failure, metro leak and over-excavation, airport subgrade
    settlement;
  - instrument faults;
  - environmental extremes that must *not* be flagged.

## 5. Architecture

```
frontend/ (React + TS + Vite + Resium/Cesium)
   │  typed client generated from contracts/openapi.json (openapi-fetch)
   ▼
FastAPI gateway  ──  /api/v1/…  (RFC 7807 problem+json errors)
   ├── catalog service     asset types, sensor kinds
   ├── assets service      assets, BIM model, model library, external models
   ├── sensors service     sensors, readings (ingest + query)
   ├── analytics service   status, health, quality, RCA, lag, changepoints, hysteresis,
   │                       forecast, synthesis, alerts + acks, behaviour, model store
   └── agent service       ask / research (tools + RAG)
        │
        ├── analytics/      pure-function ML and statistics (no I/O)
        ├── modelstore/     model files + registry + validity + background jobs
        ├── db/             SQLAlchemy 2.0 models; Alembic migrations 0001–0006
        └── scenario/ bim/  synthetic multi-asset simulators + IFC-style BIM generators
```

- **Contract-first:** pydantic schemas in `src/sensorsense/contracts` →
  `contracts/openapi.json` → frontend TypeScript types. A contract test checks that the running API
  matches the contract exactly.
- **Caching:** results are memoised per asset data version and persisted in the database. They are
  keyed by the analytics code fingerprint, the active model ids and the analyst verdicts, so they
  are never stale.
- **Storage:** SQLite by default (`data/sensorsense.db`); PostgreSQL through `DATABASE_URL`.

### API surface (73 operations)
| Area | Endpoints |
|---|---|
| Catalog | `GET /asset-types`, `GET /sensor-kinds` |
| Assets | list, create, get, update, delete; `GET …/model` (BIM); model library; add/remove external models |
| Sensors | list, create, get, update, delete; `GET`/`POST …/readings` |
| Analytics | `…/status`, `…/timeline`, `…/health`, `…/quality`, `…/rca`, `…/lag`, `…/changepoints`, `…/hysteresis`, `…/forecast`, `…/synthesis` |
| Alerts | `GET …/alerts`, `POST …/alerts/{id}/ack` (with verdict) |
| Behaviour | `GET …/behaviour?window_days=` |
| Model store | `GET …/models`, `POST …/models/retrain` (202) |
| Agent | `POST …/ask`, `POST /research` |
| Data reduction (v0.6) | profiles, calibrations, manual readings |
| TARP (v0.6) | TARP status, escalations, audit |
| Digital twin (v0.7) | `GET …/zones`, `GET …/field-report`, `POST …/sensors/{code}/what-if` |
| v0.8 | `GET …/insar`, `GET …/sensors/{code}/tof`, report narrative/PDF/schedules, reading flags, inspections + photos, `GET /auth/config` |

Interactive API docs are at `/docs` when the backend is running.

## 6. Technology

| Layer | Technology |
|---|---|
| Backend | Python 3.11/3.12, FastAPI, Uvicorn, Pydantic 2 |
| Data and ML | pandas, NumPy, SciPy, scikit-learn, LightGBM, numpy UMAP-lite (umap-learn only for a comparison test), HiGHS LP (via SciPy) for QRA |
| Persistence | SQLAlchemy 2.0, Alembic, SQLite / PostgreSQL; model files in JSON + NPZ |
| Agent and knowledge | LangGraph, Qdrant client (RAG), optional Anthropic API, MCP server |
| Frontend | React 18.3, TypeScript 5.7, Vite 6, CesiumJS 1.124 + Resium 1.18, TanStack Query 5, Zustand 5, D3 |
| API client and mocks | openapi-typescript + openapi-fetch, MSW 2 (mock mode with no backend) |
| Quality | pytest, ruff, Vitest + Testing Library, ESLint, Prettier, contract tests, ownership checks |
| Packaging | Dockerfile / docker compose |

## 7. How well it works (honest numbers)

Measured on synthetic data with known incidents. Settings were chosen on seed 7 and the held-out
results use seeds 11 and 23. The numbers below come from a fresh run on 2026-11-30. Full report:
`eval/analytics_report.md` (`python -m sensorsense.validation`).

**Demo instruments:**

| Asset | Instruments | Response | Drivers |
|---|---|---|---|
| Dam | 18 | 15 | 3 |
| Mine | 18 | 14 | 4 |
| Lake | 16 | 13 | 3 |
| Metro station | 17 | 13 | 4 |
| Airport | 16 | 12 | 4 |

Each asset has 6–7 injected events.

**Tests:** 409 Python tests pass (plus 1 known xfail), and 123 frontend tests pass.

| Asset | RCA correct (dev / held-out) | Forecast 90 % interval coverage |
|---|---|---|
| Dam | 15/15 · 15/15, 14/15 | 0.91 |
| Mine | 13/14 · 13/14, 13/14 | 0.90 |
| Lake | 11/13 · 12/13, 11/13 | 0.88 |
| Metro station | 10/13 · 11/13, 10/13 | 0.91 |
| Airport | 10/12 · 10/12, 12/12 | 0.90 |
| **Total** | **59/67 · 61/67, 60/67 (121/134)** | |

**Behaviour findings** (structural incidents):

| Data | Found within 90 days | Found within 30 days | Right zone |
|---|---|---|---|
| Development seed | 8/9 | 6/9 | all found ones |
| Held-out seeds | 15/18 | 13/18 | all found ones |

The median delay after onset is about 24 days.

**Known limitations**
- Behaviour findings explain *what changed and where* well. As **early** warnings they are usually
  later than the per-sensor health alert; dam drain-blockage findings come about 2 months after
  onset.
- A metro over-excavation that happens inside the reference year is missed.
- The per-sensor baseline still uses an in-sample sigma and does not adapt to regime changes such as
  the end of excavation. This is the recommended next improvement.
- All data is synthetic. Real-site calibration is still needed before operational use.

## 8. Running it

```powershell
# one-time setup
py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd frontend; npm install; cd ..

# backend (port 8000): creates data\sensorsense.db, migrates and seeds 6 demo assets
$env:PYTHONPATH = "src"; $env:PYTHONUTF8 = "1"
python -m uvicorn sensorsense.api:app --port 8000

# frontend (port 5173, proxies /api to :8000)
cd frontend; npm run dev        # or: npm run dev:mock  (no backend needed)
```

For a single server, run `npm run build` in `frontend/` and open http://localhost:8000.

**Useful settings**

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | Database to use (Postgres or another SQLite file) |
| `SENSORSENSE_MODEL_DIR` | Where model files are stored |
| `SENSORSENSE_SCHEDULER=0` | Turn off background evaluation |
| `SENSORSENSE_EVAL_INTERVAL_MIN` | How often the background evaluation runs |

**Optional**
- `python scripts/fetch_model_library.py`: download the free 3D models (about 300 MB).
- `pip install -r requirements-extras.txt`: MCP server and LLM mode.

**Tests**
- Python: `pip install -r requirements-dev.txt`, then `pytest tests`.
- Frontend: `cd frontend; npm test -- --run`.

## 9. Repository map

| Path | Contents |
|---|---|
| `src/sensorsense/contracts/` | domain types, catalog, endpoint table and `schemas/` (one module per domain: assets, sensors, analytics, alerts, behaviour, design, twin, models, agent); the source of truth |
| `src/sensorsense/services/` | gateway + catalog, assets, sensors, analytics (`runtime`, `service`, `alerts`, `model_admin`, `twin`), escalation, audit, agent services |
| `src/sensorsense/analytics/` | pure methods (no I/O): baseline, lag, hysteresis, changepoint, conformal/QRA, quality, health, adaptive, RCA, synthesis, alerts, behaviour, explain, TARP, what-if, umap_lite, store |
| `src/sensorsense/reduction/` | instrument data reduction (inclinometer, vibrating wire, calibrations, manual readings) |
| `src/sensorsense/ingest/` | real-data import: format registry (`formats.py`), parsers (USGS RDB, wide CSV), all-or-nothing importer, CLI |
| `src/sensorsense/assistant/` | tool registry (`tools.py`), Claude agent loop, MCP server |
| `src/sensorsense/research/` | knowledge base search (`rag.py`) and the agentic research graph |
| `src/sensorsense/validation/` | reproducible validation against synthetic ground truth (`python -m sensorsense.validation`, `.adaptive`) |
| `src/sensorsense/modelstore/` | model files, registry, fingerprints, hit counters, retrain jobs |
| `src/sensorsense/scenario/`, `bim/` | synthetic asset simulators and BIM generators |
| `src/sensorsense/model_library/` | open-licence 3D model manifest and loader |
| `src/sensorsense/db/`, `migrations/` | database models and Alembic migrations 0001–0009 |
| `tests/unit/`, `tests/integration/` | unit tests (one module, no database or HTTP; `pytest -m unit`) and integration tests (database, API, full synthetic assets; `pytest -m integration`); shared test data in `tests/support/` |
| `knowledge/` | runbooks and guides for RAG |
| `frontend/src/` | `features/` (gallery, workspace, viewer3d, investigate, replay, asset, sensors, analytics, modelstore), `components/viz/`, `api/`, `mocks/` |
| `contracts/` | exported `openapi.json` and `API.md` |
| `eval/` | analytics validation report |
| `docs/` | architecture and BIM-source notes; `frontend/docs/UX_ROUND5.md` holds the UX rationale |
| `coordination/`, `.claude/` | multi-agent development setup: ownership, status and requests, skills and agent definitions |

## 10. How it was built

SensorSense was developed by a coordinated team of AI agents: scenario, backend, ML, frontend and an
integration reviewer.
- Each agent owns specific paths (`coordination/ownership.json`) and follows shared skills
  (`.claude/skills/`).
- Agents request changes in other areas through `coordination/REQUESTS.md` and report progress in
  `STATUS.md`.
- Every round ends with an integration review: ownership, contract, tests, end-to-end runs and an
  honesty check of the reported numbers.

## 11. Version history

| Version | Highlights |
|---|---|
| Baseline | Dam analytics, RCA, BIM viewer, MCP server |
| v0.3 | Multi-asset services and database, React + Resium frontend, API contracts, agent team |
| v0.4 | 3D inspection tools, analytics consensus, alert timeline, behaviour early warning with explainable findings and verdicts, zoomable charts, Monitor / Investigate / Replay UX overhaul |
| v0.5 | Model store: persisted, versioned models for 5 kinds with safe formats, per-kind invalidation, background retraining, replay cache and persistent counters |
| v0.8 (branch) | TOA5 / prism / REST readers, EGMS InSAR layer, inverse-velocity time of failure + TARP trigger, scheduled PDF and assistant-written reports, zone criticality, tailings asset + GISTM evidence pack, offline field mode with reading flags, OIDC sign-on, roles and tenancy |
| v0.7 | Real-data import (USGS RDB, wide CSV), synthetic vs external origin, field verification and report, adaptive CUSUM shift signal, what-if scenarios with conformal intervals and TARP, zone states and 3D zone layer, 4 MCP tools |
