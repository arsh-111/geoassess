# SensorSense

<!-- TODO(ci-badge): add a CI status badge once the repository has a public home, e.g.
     [![CI](https://github.com/OWNER/sensorsense/actions/workflows/ci.yml/badge.svg)](…) -->

**Version 0.5.0 + v0.6–v0.8 features (branch `feat/v0.8-competitive`, unreleased)** · Geotechnical and structural monitoring for dams, tailings facilities, open-pit mines, lake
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
| API | 54 operations under `/api/v1`, contract-first (`contracts/openapi.json`), RFC 7807 errors |
| Tests | 220 unit + 386 integration Python tests pass (+1 known xfail), 147 frontend tests |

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

# backend on :8000: creates data\sensorsense.db, migrates, seeds the 6 demo assets
copy .env.example .env            # once; put your GROQ_API_KEY in .env for the AI assistant
$env:PYTHONPATH = "src"; $env:PYTHONUTF8 = "1"
python -m uvicorn sensorsense.api:app --port 8000 --env-file .env

# frontend on :5173 (proxies /api to :8000)
cd frontend; npm run dev          # or `npm run dev:mock`, which needs no backend
```

For a single server, run `npm run build` in `frontend/` and open http://localhost:8000. API docs are
at http://localhost:8000/docs. Docker: `docker compose up` (includes a Qdrant server).

**Settings:**

| Setting | Purpose |
|---|---|
| `GROQ_API_KEY` | AI assistant via Groq (model: `SENSORSENSE_GROQ_MODEL`, default `llama-3.3-70b-versatile`); without a key it answers offline |
| `DATABASE_URL` | Database (default SQLite `data/sensorsense.db`; PostgreSQL supported) |
| `SENSORSENSE_MODEL_DIR` | Where fitted models are stored (default `data/models`) |
| `SENSORSENSE_SCHEDULER=0` | Turn off the background evaluator |
| `SENSORSENSE_EVAL_INTERVAL_MIN` | How often the background evaluator runs |
| `SENSORSENSE_REPORTS_DIR`, `SENSORSENSE_PHOTOS_DIR` | Generated PDF reports and inspection photos (default under `data/`) |
| `SENSORSENSE_REPORT_MODEL` | Model for assistant-written report text (default `claude-opus-5-5`; needs `anthropic` and credentials) |
| `SENSORSENSE_AUTH=oidc` + `SENSORSENSE_OIDC_*` | Company sign-on, roles and tenancy; see [SECURITY.md](SECURITY.md) |

On Windows, SQLAlchemy is pinned to 2.0.x: 2.1 always loads compiled modules, which Application
Control policies can block. If any import fails with "An Application Control policy has blocked
this file", try a patch upgrade of that package. numpy 2.5.4 was blocked on 2026-12-03 and 2.5.5
works.

## Using the app

0. The landing page (`/`) leads to everything below. It stays public when sign-on is enabled; the
   app behind it asks for sign-in.
1. Pick an asset in the gallery (`/assets`).
2. **Monitor** shows the current state with one status card and the items that need attention.
3. **Investigate** opens one focused panel per sensor or finding:
   - **Why**;
   - **What to check**;
   - the zoomable reading-vs-expected chart;
   - **More analysis**: root cause, lag, hysteresis, forecast, data quality and models.
4. **Replay** steps through time with jump-to-event controls and **Back to now**.
5. **View tools** has section planes, the underground view, vertical exaggeration and camera
   presets.

**Cookies and saved settings.** The app sets no cookies. On the first visit, on any page, it asks
to accept or reject optional browser storage: theme, name and view settings. Nothing optional is
written before **Accept**, and **Reject** deletes what was saved. The sign-in token, unsent field
data, the offline app shell and the choice itself are always kept, because the app needs them.
*Cookie settings* in the landing page footer asks again. New optional settings must be saved with
`savePreference()` (`frontend/src/app/consent.ts`).

**Landing page.** The hero uses [Topography](https://reactbits.dev) by React Bits (MIT + Commons
Clause: usable inside this app, not to be sold or redistributed on its own). The site models are
contour slices of the demo sites' own geometry; after changing a template, rebuild them with
`PYTHONPATH=src python frontend/scripts/build_site_contours.py`. Type: Archivo (OFL 1.1).

## Real data, TARP and the digital twin (v0.6–v0.7)

**Import real monitoring data.** Nothing is downloaded by the app: fetch the file yourself, then

```bash
# USGS NWIS instantaneous values, RDB format, e.g. from
# https://waterservices.usgs.gov/nwis/iv/?format=rdb&sites=<site>&parameterCd=62614,00045,72019&period=P365D
PYTHONPATH=src python -m sensorsense.ingest usgs site.rdb --name "Reservoir X" --type dam --dry-run
# any wide CSV (e.g. an SHM export) with a JSON channel map
PYTHONPATH=src python -m sensorsense.ingest csv shm.csv --map channels.json --name "Bridge Y" --type metro_station
```

USGS parameters map to instrument kinds: reservoir/stream level (62614, 62615, 00062, 00065) to
water level in m, precipitation (00045) to a rain gauge in mm, air temperature (00020, 00021),
and groundwater (72019, 62610, 62611) to a standpipe. Readings are resampled to hourly, time zones
converted to UTC, provisional values counted in the instrument notes. The import is all-or-nothing.
Imported assets are marked `data_origin: "external"` with a `source_ref`. The API and the UI show an
**External data** or **Synthetic** badge, and the demo assets are unchanged.

**TARP and field verification.** Each instrument has design-level triggers (Green / Amber / Red /
Black, with rate-of-change and persistence rules and a per-instrument calibration). They are shown
next to the statistical status and never merged with it. The escalation engine opens escalations
and writes an append-only audit log. On any alert, **Record field check…** stores what the
inspection found (structural / environmental / instrument / telemetry / unknown) and the inspection
date. **Export field report** downloads one JSON report per asset: statuses, open escalations,
field checks, a count of causes and the audit trail.

**Adaptive shift detection.** Each response instrument has a CUSUM on its baseline residual. Its
scale comes from a rolling 180-day window that looks only at the past, with a 30-day guard. It
restarts when excavation ends and reports how many same-zone sensors are also shifting. It is a
separate signal ("Shift evidence"), not part of the status. Results are in
[`eval/adaptive_report.md`](eval/adaptive_report.md) (`python -m sensorsense.validation.adaptive`;
H was chosen on seed 7 only):

| Seed | Health check: detected / median delay / false alarms per sensor-year | Adaptive CUSUM |
|---|---|---|
| 7 (dev) | 26/35 · 17 d · 1.72 | 26/35 · 23 d · 0.71 |
| 11 (held out) | 29/35 · 16 d · 1.99 | 25/35 · 21 d · 0.64 |
| 23 (held out) | 28/35 · 12 d · 1.71 | 26/35 · 18 d · 0.62 |

So the shift detector is **not earlier**: it flags about 5–7 days later, but with about a third of
the false alarms.

**What-if and zones.** `POST /assets/{id}/sensors/{code}/what-if` changes one or more drivers:
add, multiply or set a value, optionally ramped in. It returns the predicted trajectory under the
same load model that judges health, a split-conformal interval for each horizon, the peak TARP
level and caveats, for example when a driver goes outside its recorded range. Nothing is stored.
`GET /assets/{id}/zones` summarises each zone: both signals, the worst |z| and the shifting
sensors. In the UI this is the **What-if** tab on a response sensor, plus a **Zones** toggle and
fly-to list in the 3D view tools.

## v0.8: data sources, failure prediction, reports, field work, sign-on

- **More file formats and logger APIs.** Campbell Scientific TOA5 files, total-station prism
  exports and generic REST JSON (`python -m sensorsense.ingest <format> … --into <asset>`).
  Secrets are given as `env:NAME`. The readers are built from public format descriptions; no
  vendor preset was tested against a live vendor account.
- **InSAR.** Import a European Ground Motion Service CSV that you downloaded yourself. The
  points appear as a separate layer next to the instruments in 3D, with their own inspect panel.
- **Time of failure.** Inverse-velocity (Fukuzono) fits over 7, 14 and 30 days, and a `tof`
  TARP trigger. Results depend on the window and are often late; the panel lists these caveats.
- **Reports.** Status and GISTM monitoring-evidence PDFs, on demand or on a daily, weekly or
  monthly schedule. The assistant may rephrase the text, but a numbers guard keeps the template
  text when figures change. The GISTM pack is not a conformance assessment.
- **Zone criticality.** A 0–100 score per zone combines the design, statistical, departure and
  shift states. The parts are shown.
- **Field mode** (`/field/<asset>`, works on phones). Manual readings and inspections with photos
  are queued offline and sent when online. Single readings can be marked invalid; the raw value
  is kept and analyses leave it out.
- **Sign-on, roles, tenancy.** OIDC with PKCE; viewer, engineer and admin roles; assets scoped
  per organisation. See [SECURITY.md](SECURITY.md). SensorSense is not certified.

## Realistic 3D scenes

The 3D view can show a realistic generated scene instead of the schematic BIM:
- textured terrain with geology;
- a zoned embankment with spillway, intake and outlet works;
- vegetation and riprap;
- close-range instrument models;
- sun, shadows and sky lighting.

The scene is generated from a config by Python and headless Blender, and streamed as 3D Tiles.
Every source asset is CC0 (Poly Haven), with credits shown in the viewer. The scene is
labelled **synthetic** and is not surveyed.

Scenes exist for every asset type: dam, tailings, mine, lake, metro station and airport. Build them once (data stays in the git-ignored `data/scene3d/`):

```powershell
$env:SENSORSENSE_BLENDER = "C:\path\to\blender.exe"     # Blender 4.2+ (tested 5.2 LTS)
python scripts/build_scene.py scene3d/configs/dam.json     # and mine, lake, metro_station, airport, tailings
```

Without a built scene, the viewer shows the schematic BIM as before. The *View tools → Scene*
section switches between realistic and schematic, and toggles shadows and the provenance
tint. Design, performance and how to add other asset types:
[docs/DIGITAL_TWIN_3D.md](docs/DIGITAL_TWIN_3D.md).

## MCP server

```bash
pip install -r requirements-extras.txt
PYTHONPATH=src python -m sensorsense.assistant.mcp_server
```

Tools:
- assets: `list_assets`, `list_sensors`, `asset_status`;
- per sensor: `health_check`, `root_cause_analysis`, `analyze_lag`, `detect_changepoints`,
  `analyze_hysteresis`, `forecast`, `check_data_quality`, `analysis_synthesis`;
- asset-wide: `alert_history`, `behaviour_assessment`;
- digital twin: `tarp_status`, `zone_states`, `what_if`, `field_report`;
- knowledge: `research`, `search_knowledge`.

## Develop and validate

```bash
pip install -r requirements-dev.txt
ruff check . && pytest -m unit                       # unit tests (fast, no database)
pytest -m integration                                # database, API, full synthetic assets
cd frontend && npm test -- --run                     # 147 passed
PYTHONPATH=src python -m sensorsense.validation      # writes eval/analytics_report.md
PYTHONPATH=src python -m sensorsense.validation.adaptive  # writes eval/adaptive_report.md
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
- **No real data ships with the repo.** The USGS test fixture is a format sample with illustrative
  values. Imported assets reuse their asset type's template 3D model, have no ground truth, and are
  not part of any validation number.
- **TARP crossings are often late.** With each plan's persistence rule, a design-level crossing is
  within ±1 day of the true crossing in only about half the cases (for example dam 7–10 of 15,
  airport 1–4 of 8; see the "Design TARP totals" table in the analytics report). Persistence trades
  timeliness for few spurious triggers (0–0.5 per sensor-year).
- **What-if is the health baseline extrapolated.** Temperature enters only through seasonal terms,
  so changing it has no effect (a caveat says so). Drivers outside their recorded range are
  extrapolation.
- **v0.8 limits:**
  - The GISTM requirement texts are paraphrased and not verified against the standard.
  - The EGMS column layout follows the public product description, not a downloaded file.
  - The tailings template reuses the dam physics.
  - Existing databases do not get the new tailings demo asset.
  - Reports and photos are never deleted automatically.
- **Real-site use needs per-instrument calibration** against the site's design criteria. Statistical
  checks assist engineers and do not replace them.

## License

MIT
