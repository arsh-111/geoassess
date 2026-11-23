# SensorSense

[![CI](https://github.com/<your-username>/sensorsense/actions/workflows/ci.yml/badge.svg)](https://github.com/<your-username>/sensorsense/actions)

**Dam safety monitoring: analytics, root cause analysis, a BIM + CesiumJS 3D viewer, and an
agentic RAG assistant exposed over REST and MCP.**

A dam carries piezometers, seepage weirs, inclinometers, GNSS and joint meters. Their readings
swing with the reservoir, the rain and the seasons, so the hard part of surveillance is not
reading the numbers. It is telling an engineer *what the loads cannot explain*, *when it
started*, *whether the instrument itself is lying*, and *what most likely caused it*.
SensorSense does that, and validates each step against a synthetic dam whose truth is known.

```
 scenario/ (synthetic dam: drivers -> instrument physics -> injected incidents = ground truth)
      |
   data.py  <- or SENSOR_DATA_DIR=<folder of real CSVs>
      |
 analytics/  lag · baseline (HST) · changepoint (PELT) · hysteresis · conformal (CQR) ·
             quality · health · rca
      |
   tools.py  (one validated tool layer)
   /    |     \
 REST  MCP   agent (LLM tool loop, or offline router)      bim/ -> web/ (CesiumJS viewer)
```

## What it does

| Capability | Module | How | Validated result (synthetic) |
|---|---|---|---|
| **Lag analysis** | `analytics/lag.py` | Response lag to rainfall, reservoir and temperature with **CCF, DTW, Granger and LightGBM**. A lag is accepted only when ≥ 3 of 4 methods agree; otherwise *inconclusive*. Rain effects are regressed out before reservoir lags (rain drives both). | **14/16** lags correct, 1 abstention, 1 wrong |
| **Driver-corrected baseline** | `analytics/baseline.py` | HST model (hydrostatic + seasonal + time) plus antecedent rainfall, fitted on a reference year. Terms chosen per instrument physics. | R² 0.80–1.00 on the reference year |
| **Changepoints** | `analytics/changepoint.py` | **PELT** with O(1) segment costs, BIC-scaled penalty, autocorrelation-corrected significance, and a *rate* mode that stops cumulative signals over-segmenting into staircases. | Identical to exact optimal partitioning; logger-offset date found to the day |
| **Hysteresis** | `analytics/hysteresis.py` | Zig-zag turning points → load cycles → **30 metrics**: energy, stiffness, damping, reversals, backbone, ratcheting, loop shape, phase lag. | Separates true backlash hysteresis from viscous lag |
| **Uncertainty** | `analytics/conformal.py` | **CQR** (LightGBM quantiles + conformal calibration), per horizon, with **adaptive conformal inference** for non-stationary data. | **0.903** mean coverage vs 0.90 target (raw quantile regression: 0.68) |
| **Data quality** | `analytics/quality.py` | Gaps, stuck values, isolated spikes, persistent steps, physical range, aware of the instrument type. | All injected faults found; no false faults on the rain gauge |
| **Root cause analysis** | `analytics/rca.py` | Evidence (load attribution, onset, quality, spatial corroboration, physical signatures such as *pressure up + seepage down*) scores a catalogue of 8 hypotheses. Every point of every score traces to a finding. | **12/12** on the development seed, **34/36** on held-out seeds |
| **BIM + 3D viewer** | `bim/`, `web/` | IFC-style element model (IFC classes, GlobalIds, property sets, meshes) generated from the same layout the simulator uses, rendered in **CesiumJS** with a time slider, x-ray mode and per-instrument analytics. | – |
| **Agents** | `mcp_server.py`, `agent.py` | **FastMCP** server so LLM agents (Claude Desktop / Code) can query everything; built-in agent with an LLM tool loop or a deterministic offline router. | – |
| **Agentic RAG** | `research/` | LangGraph + Qdrant over the runbooks: cited answers or explicit abstention, with a regression-gated evaluation suite. | See *Agentic RAG* below |

Full numbers: [`eval/analytics_report.md`](eval/analytics_report.md) (regenerate with
`python -m sensorsense.validation`).

## The synthetic dam

`src/sensorsense/scenario/` builds two years of hourly data for a fictitious 45 m, 420 m long
earthfill dam. The data comes from physics-style models, not random curves:

- **Drivers** (`drivers.py`): storm-based monsoon rainfall; air temperature with seasonal,
  diurnal and weather components; and a reservoir level computed from a **daily water balance**
  (catchment runoff routing, rule-curve releases, irrigation campaigns, spillway).
- **Instruments** (`sensors.py`): 12 response instruments react to the drivers through delayed
  exponential kernels (the delay is the ground-truth lag), with backlash hysteresis for the
  GNSS and the joint meter, creep, physical limits and drifting measurement noise.
- **Incidents** (`events.py`), each recording the RCA answer it expects:

| Event | What happens | Expected RCA |
|---|---|---|
| Toe-drain clogging (structural) | PZ-03 rises, PZ-04 echoes it, SW-01 seepage falls, IN-02 slope creep accelerates | drain blockage, pore-pressure-driven movement |
| Logger swap with wrong zero | +6 kPa step on PZ-05 only | calibration offset |
| Stuck probe | SM-02 repeats its last value | stuck sensor |
| Radio interference | three corrupt readings on IN-01 | telemetry spikes |
| 180 mm / 24 h storm | everything responds, then recovers | *nothing*: must not raise alarms |
| Receiver outage | GN-01 missing for 2 days | analytics must cope with gaps |

## The 3D viewer (BIM + CesiumJS)

```bash
PYTHONPATH=src uvicorn sensorsense.api:app      # then open http://localhost:8000/
```

- The dam body, clay core, terrain, toe drain, seepage weir, spillway, intake tower and
  weather mast are BIM elements. Click one to see its IFC class, GlobalId and properties.
- Instruments are `IfcSensor` elements at their true positions inside the embankment (x-ray
  mode makes the fill translucent). Colours show status on the selected date.
- **Drag the time slider or press ▶** to replay two years: the reservoir rises and falls, and
  PZ-03 turns amber then red as the drain clogs while SW-01 seepage drops.
- Click an instrument for tabs: **Overview** (reading vs load-based expectation with PELT
  changepoints), **Root cause**, **Lag**, **Hysteresis** (loop plot + 30 metrics),
  **Forecast** (conformal interval) and **Data quality**.
- Ask questions in plain English in the panel: *"Why is PZ-03 in alert?"*

The viewer loads CesiumJS and Chart.js from public CDNs and needs no Cesium ion token. To use a
real BIM model, export IFC from the design tool and convert it to glTF or 3D Tiles (IfcOpenShell,
Cesium ion). Instrument records already carry the `host_global_id` needed to link them.

## Quick start

```bash
git clone https://github.com/<your-username>/sensorsense && cd sensorsense
python -m venv .venv            # Python 3.11 or 3.12 (on Windows: py -3.12 -m venv .venv)
source .venv/bin/activate       # Windows PowerShell: .\.venv\Scripts\Activate.ps1
                                # (if blocked: Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser)
pip install -r requirements.txt
PYTHONPATH=src uvicorn sensorsense.api:app --reload
```

On Windows PowerShell set the path with `$env:PYTHONPATH="src"` instead of the `PYTHONPATH=src`
prefix.

```bash
curl localhost:8000/fleet/status
curl localhost:8000/sensors/PZ-03/rca
curl "localhost:8000/sensors/PZ-05/lag?driver=rainfall"
curl "localhost:8000/sensors/GN-01/hysteresis?load=reservoir"
curl localhost:8000/sensors/PZ-03/forecast
curl -X POST localhost:8000/ask -H 'content-type: application/json' \
     -d '{"question": "Why is PZ-03 in alert?"}'
```

API docs are at http://localhost:8000/docs. For Docker, run
`docker build -t sensorsense . && docker run -p 8000:8000 sensorsense`, or `docker compose up`
to include a Qdrant server.

## MCP server

```bash
pip install -r requirements-extras.txt
PYTHONPATH=src python -m sensorsense.mcp_server
```

```json
{ "mcpServers": { "sensorsense": {
    "command": "python", "args": ["-m", "sensorsense.mcp_server"],
    "env": { "PYTHONPATH": "/absolute/path/to/sensorsense/src" } } } }
```

Tools: `fleet_status`, `health_check`, `root_cause_analysis`, `analyze_lag`,
`detect_changepoints`, `analyze_hysteresis`, `forecast`, `check_data_quality`, `research`,
`search_knowledge`, `list_sensors`.

## Using real data

Set `SENSOR_DATA_DIR` to a folder of `<SENSOR_ID>.csv` files (`timestamp,value`). A file
replaces the simulator for that instrument, and the drivers `RG-01` (rain, mm/h), `RL-01`
(reservoir, m) and `AT-01` (air temperature) can be replaced the same way. For a different dam,
edit the instrument catalogue (`scenario/sensors.py`: type, unit, which drivers it responds to,
alert level) and the layout (`scenario/layout.py`: geometry, positions, zones, site origin).

## Agentic RAG

`POST /research` (also the `research` MCP tool) answers engineering questions from the
runbooks in `knowledge/` with citations, or abstains. It uses a LangGraph pipeline
(analyze → retrieve → grade → rewrite/generate → verify/abstain) over Qdrant. The RCA engine
cites the same runbooks; `knowledge/root_cause_signatures.md` describes each hypothesis.

```bash
PYTHONPATH=src python -m sensorsense.research.evaluation --check    # exit 1 on regression
```

On the 17-question dev set the agentic graph scores context precision 0.95, recall 1.00,
faithfulness 1.00 and abstention accuracy 1.00. The set is small and hand-written, so treat
these as smoke tests (details in `eval/report.md`).

## Develop and validate

```bash
pip install -r requirements-dev.txt
ruff check . && pytest -q                      # 63 tests, ~15 s
PYTHONPATH=src python -m sensorsense.validation # full report incl. CQR and held-out seeds (~3 min)
```

## Honest caveats

- **Synthetic validation is necessary, not sufficient.** The scenario is physically motivated
  but simpler than a real dam. Settings were chosen while looking at seed 7. Seeds 11, 23 and 42
  were evaluated once and not tuned on: RCA scored 34/36 there, with two false alarms, both
  listed in the report. Real-site validation is the next step.
- **The RCA rules were designed alongside the scenario.** They encode standard surveillance
  reasoning, but their weights are hand-set. They are transparent and auditable, not learned.
- **Known lag failure:** SM-01 vs temperature reports a confident 0 h (true ≈ 48 h at daily
  resolution). Soil-moisture saturation makes the rain response non-linear, and rain cooling
  ties that non-linearity to temperature: a real confounding trap that the consensus rule does
  not catch.
- **PELT speed-up is modest here (≈ 1–2.5×)** because both PELT and the exact reference run as
  vectorised Python. Large speed-ups need a compiled inner loop.
- **Conformal coverage is an empirical result, not a guarantee, on time series.** Split CQR
  under-covered (≈ 0.80) when the test period differed from calibration; adaptive conformal
  inference restored ≈ 0.90 with wider intervals.
- **Hysteresis needs cycles.** Two years give only 2–5 reservoir cycles, so trend metrics such
  as stiffness change per cycle rest on very few points.
- Statistical checks assist engineers and do not replace them. Thresholds must be calibrated
  per instrument against the site's design criteria.

## License

MIT
