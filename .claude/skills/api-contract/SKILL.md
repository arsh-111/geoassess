---
name: api-contract
description: How SensorSense APIs are designed, implemented and consumed against the shared contract (src/sensorsense/contracts, contracts/openapi.json). Load before adding or changing any endpoint, request/response model, or API client code.
---

# API contract rules

## Source of truth
- `src/sensorsense/contracts/schemas/` (models, one module per domain, re-exported by the package), `endpoints.py` (method, path, status,
  query params, errors), `catalog.py` (identifiers), `domain.py` (scenario <-> backend).
- Published as `contracts/openapi.json` + `contracts/API.md` by
  `python scripts/export_contract.py`. CI runs `--check`.
- Only the **integrator** edits contracts. Need a change? Append to
  `coordination/REQUESTS.md` addressed to integrator, with the exact field/endpoint diff and
  why. Keep working against the current contract meanwhile.

## Design conventions (already applied in the contract — keep to them)
- Base path `/api/v1`; nouns, plural collections, kebab-case paths
  (`/asset-types`), snake_case JSON fields.
- Assets are addressed by slug `asset_id`; sensors by `(asset_id, code)`.
- Methods: GET read, POST create (201 + body), PATCH partial update (200 + body),
  DELETE (204, no body). POST `/readings` upserts and returns counts.
- Errors: RFC 7807 `application/problem+json` `{type,title,status,detail,instance}`.
  404 unknown asset/sensor, 409 conflict (duplicate code, deleting a driver in use),
  422 validation (FastAPI's own validation errors must ALSO be converted to problem+json).
- Lists that can grow (assets) are wrapped: `{items, total}`.
- Timestamps ISO-8601 UTC. Positions local ENU metres relative to the asset origin.
- Analytic responses: declared core fields are guaranteed; extra diagnostic fields are
  allowed (`extra="allow"`) and must not be relied on by the frontend.

## Backend implementation
- Use the contract models directly as `response_model` / body types:
  `from sensorsense.contracts import schemas as s`. Do not redefine them.
- Register routes with the same `operation_id`, `status_code` and query parameter names as
  `ENDPOINTS` in `endpoints.py`. The simplest way: iterate `ENDPOINTS` for metadata.
- `tests/integration/contract/test_contract.py` must pass: it compares the gateway's OpenAPI with the
  contract (paths, methods, status codes, response schemas, parameters, component schemas).

## Frontend consumption
- Generate types: `npx openapi-typescript ../contracts/openapi.json -o src/api/schema.d.ts`
  (script `npm run gen:api`). Never hand-write response types.
- One typed client (`openapi-fetch` recommended) + TanStack Query hooks per resource;
  query keys `['assets']`, `['asset', id]`, `['sensors', assetId]`, `['sensor', assetId, code, part]`.
- Mutations invalidate exactly the affected keys; show problem `title/detail` to the user.
- Mocks (MSW) must be built from the generated types so they cannot drift.
