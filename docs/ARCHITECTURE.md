# SensorSense architecture (v0.3 target)

Multi-asset geotechnical monitoring: **dam, mining site, lake site, metro station, airport**.
One repository, several services with clean boundaries, one React frontend.

## Runtime view

```
 Browser (React + Resium/CesiumJS, TanStack Query)
   │  /            static SPA (frontend/dist)
   │  /api/v1/*    JSON, RFC 7807 errors
   ▼
 gateway  (sensorsense.services.gateway.app:create_app)
   ├── catalog   router   /asset-types, /sensor-kinds              (contracts.catalog)
   ├── assets    service  /assets, /assets/{id}, /assets/{id}/model
   ├── sensors   service  /assets/{id}/sensors[/{code}][/readings]
   ├── analytics service  /assets/{id}/status, /timeline, /sensors/{code}/{health,...}
   └── agent     service  /assets/{id}/ask, /research
          │
          ├── db (SQLAlchemy 2.0; SQLite file by default, DATABASE_URL for PostgreSQL)
          ├── analytics package (lag, baseline, changepoint, hysteresis, conformal, quality,
          │                      health, rca) - pure functions over an AssetData accessor
          └── scenario registry (synthetic asset generators + BIM), via contracts/domain.py
```

Each service is a package `src/sensorsense/services/<name>/` with:

| file | role |
|---|---|
| `router.py` | FastAPI `APIRouter`; HTTP only: parse, call service, map errors |
| `service.py` | use cases; no HTTP types; raises domain errors (`NotFound`, `Conflict`) |
| `repository.py` | database access for that service's tables (only it touches them) |
| `app.py` | `create_app()` so the service can also run standalone |

The gateway mounts all routers under `/api/v1`, installs the problem+json error handlers,
CORS for the Vite dev server, and serves `frontend/dist` with SPA fallback. Run modes:

```
uvicorn sensorsense.services.gateway.app:app            # everything, one process (dev)
uvicorn sensorsense.services.assets.app:app --port 8101  # one service standalone
docker compose -f deploy/docker-compose.services.yml up # one container per service (Postgres)
```

Services talk to each other in-process through their `service.py` functions, never through
another service's repository or tables. That boundary is what lets them split into containers.

## Data model

```
asset(id slug PK, name, type, lon, lat, height, datum_level, description, seed,
      created_at, updated_at)
sensor(id PK, asset_id FK -> asset ON DELETE CASCADE, code, kind, unit, role, description,
       east, north, up, zone, host_element, drivers JSON, alert_level, limits JSON,
       data_source, created_at;  UNIQUE(asset_id, code))
reading(sensor_id FK -> sensor ON DELETE CASCADE, ts, value; PK(sensor_id, ts))
bim_model(asset_id PK FK, model JSON)          -- generated once per asset
ground_truth_event(id, asset_id FK, event_id, category, start, description, expected JSON)
```

Analytics results are cached per (asset_id, sensor code, data version); any write to readings
or sensors of an asset bumps its data version.

## Contracts

* `src/sensorsense/contracts/` is the single source of truth (integrator-owned):
  `catalog.py` (identifiers), `schemas/` (request/response models, one module per domain), `endpoints.py`
  (endpoint table), `domain.py` (scenario <-> backend interface).
* `scripts/export_contract.py` publishes `contracts/openapi.json` and `contracts/API.md`.
* The frontend generates TypeScript types from `contracts/openapi.json` (openapi-typescript).
* `tests/integration/contract/test_contract.py` fails if the gateway drifts from the contract.

## Team and ownership

| agent | owns (see coordination/ownership.json) | delivers |
|---|---|---|
| integrator | contracts, docs, coordination, CI, root config | contract, reviews, merges |
| scenario-engineer | `scenario/`, `bim/`, `knowledge/` | 5 asset templates, BIM, ground truth |
| backend-engineer | `services/`, `db/`, `analytics/`, tools, agent, MCP, migrations | API per contract |
| frontend-engineer | `frontend/` | tile gallery, 3D asset view, CRUD UX |
| integration-reviewer | read-only + `coordination/` | ownership, contract, e2e checks |

Rules: edit only what you own; request the rest in `coordination/REQUESTS.md`; post
progress and published interfaces in `coordination/STATUS.md`; never change a contract
locally - ask the integrator.
