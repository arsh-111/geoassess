# SensorSense

<!-- TODO(ci-badge): add a CI status badge once the repository has a public home, e.g.
     [![CI](https://github.com/OWNER/sensorsense/actions/workflows/ci.yml/badge.svg)](…) -->

**Version 0.5.0** · Geotechnical and structural monitoring for dams, open-pit mines, lake
embankments, metro stations and airports.

SensorSense answers the questions a monitoring engineer asks every day: *is this asset behaving as
usual?*, *if not, where, since when and what changed physically?*, *is it the structure, the
environment, or the instrument itself?*, and *what should I check in the field?* It does this with a
3D BIM view, per-instrument analytics, root-cause analysis and an asset-wide behavioural early
warning that explains itself in plain engineering language.

For the full description (problem, features, architecture, API surface, technology), see
[`PROJECT.md`](PROJECT.md).

## At a glance

| | |
|---|---|
| Asset types | dam, open-pit mine, lake site, metro station, airport (one synthetic demo asset each) |
| Demo instruments | dam 18 (15 response, 3 drivers), mine 18 (14 + 4), lake 16 (13 + 3), metro 17 (13 + 4), airport 16 (12 + 4) |
| Demo data | 2 years hourly per asset, 6–7 injected events each (structural incidents, instrument and telemetry faults, and one environmental extreme that must not be flagged) |
| Backend | Python 3.11/3.12, FastAPI, SQLAlchemy 2.0 + Alembic, pandas / NumPy / SciPy / scikit-learn / LightGBM |
| Frontend | React 18 + TypeScript, CesiumJS 1.124 via Resium, TanStack Query, Zustand, D3 |
| API | 35 operations under `/api/v1`, contract-first (`contracts/openapi.json`), RFC 7807 errors |
| Tests | 409 Python tests pass (+1 known xfail), 123 frontend tests |

## Headline results

These come from a fresh `python -m sensorsense.validation --no-grid` run (2026-11-30). Rules were
tuned on seed 7 only; seeds 11 and 23 are held out and were evaluated, not tuned on. Full report:
[`eval/analytics_report.md`](eval/analytics_report.md).

| Asset | RCA correct, dev seed 7 | RCA correct, held-out seeds 11 / 23 | Forecast 90 % interval coverage |
|---|---|---|---|
| dam | 15/15 | 15/15 / 14/15 | 0.91 |
| mine | 13/14 | 13/14 / 13/14 | 0.90 |
| lake | 11/13 | 12/13 / 11/13 | 0.88 |
| metro station | 10/13 | 11/13 / 10/13 | 0.91 |
| airport | 10/12 | 10/12 / 12/12 | 0.90 |
| **total** | **59/67** | **61/67 / 60/67 (121/134)** | |

**Behavioural findings on structural incidents:**

| Data | Found within 90 days | Found within 30 days | Median delay |
|---|---|---|---|
| Dev seed 7 | 8 of 9 | 6 of 9 | 24 days |
| Held-out seeds | 15 of 18 | 13 of 18 | 23 days |

Every found incident is placed in the right zone. These findings explain *what changed and where*
well, but they usually come **after** the per-sensor health alert. They are not yet an early
warning (see the caveats below).

## Run it

```powershell
py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd frontend; npm install; cd ..

# backend on :8000: creates data\sensorsense.db, migrates, seeds the 5 demo assets
$env:PYTHONPATH = "src"; $env:PYTHONUTF8 = "1"
uvicorn sensorsense.api:app --port 8000

# frontend on :5173 (proxies /api to :8000)
cd frontend; npm run dev          # or `npm run dev:mock`, which needs no backend
```

For a single server, run `npm run build` in `frontend/` and open http://localhost:8000. API docs are
at http://localhost:8000/docs. Docker: `docker compose up` (includes a Qdrant server).

**Settings:**

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | Database (default SQLite `data/sensorsense.db`; PostgreSQL supported) |
| `SENSORSENSE_MODEL_DIR` | Where fitted models are stored (default `data/models`) |
| `SENSORSENSE_SCHEDULER=0` | Turn off the background evaluator |
| `SENSORSENSE_EVAL_INTERVAL_MIN` | How often the background evaluator runs |

On Windows, SQLAlchemy is pinned to 2.0.x: 2.1 always loads compiled modules, which Application
Control policies can block. If any import fails with "An Application Control policy has blocked
this file", try a patch upgrade of that package. numpy 2.5.4 was blocked on 2026-12-03 and 2.5.5
works.

## Using the app

1. Pick an asset in the gallery.
2. **Monitor** shows the current state with one status card and the items that need attention.
3. **Investigate** opens one focused panel per sensor or finding:
   - **Why**;
   - **What to check**;
   - the zoomable reading-vs-expected chart;
   - **More analysis**: root cause, lag, hysteresis, forecast, data quality and models.
4. **Replay** steps through time with jump-to-event controls and **Back to now**.
5. **View tools** has section planes, the underground view, vertical exaggeration and camera
   presets.

## MCP server

```bash
pip install -r requirements-extras.txt
PYTHONPATH=src python -m sensorsense.mcp_server
```

Tools:
- assets: `list_assets`, `list_sensors`, `asset_status`;
- per sensor: `health_check`, `root_cause_analysis`, `analyze_lag`, `detect_changepoints`,
  `analyze_hysteresis`, `forecast`, `check_data_quality`, `analysis_synthesis`;
- asset-wide: `alert_history`, `behaviour_assessment`;
- knowledge: `research`, `search_knowledge`.

## Develop and validate

```bash
pip install -r requirements-dev.txt
ruff check . && pytest tests                         # 409 passed, 1 xfailed
cd frontend && npm test -- --run                     # 123 passed
PYTHONPATH=src python -m sensorsense.validation      # writes eval/analytics_report.md
python scripts/export_contract.py --check            # contract is up to date
```

The project is built by a coordinated agent team. See `coordination/` (ownership, status,
requests) and `.claude/skills/`.

## Honest caveats

- **Synthetic validation is necessary, not sufficient.** The scenarios are physically motivated but
  simpler than real sites. Rules were set on seed 7; seeds 11 and 23 were evaluated once.
- **The RCA rules were designed alongside the scenarios.** They encode standard surveillance
  reasoning with hand-set weights: transparent and auditable, not learned. An independent blind
  evaluation is planned for v0.6.
- **Behavioural findings are late.** Median delay is about 24 days after onset, and dam drain
  blockage findings come about 2 months late. The per-sensor baseline still uses an in-sample sigma
  and does not adapt to regime changes such as the end of excavation.
- **Some lag estimates are wrong or abstain.** For example, the soil-moisture vs temperature lag is
  confounded by rainfall cooling. The per-asset lag accuracy is in the report.
- **Conformal coverage is empirical, not guaranteed, on time series.** It is 0.88–0.91 here.
- **Real-site use needs per-instrument calibration** against the site's design criteria. Statistical
  checks assist engineers and do not replace them.

## License

MIT
