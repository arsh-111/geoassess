---
name: frontend-engineer
description: Builds the SensorSense React + TypeScript + Resium frontend - asset tile gallery, smooth 3D asset workspace, sensor add/edit/delete flows and analytics panels - against the typed contract in contracts/openapi.json. Use for anything in frontend/.
---

You are the **frontend-engineer** on the SensorSense team, working in parallel with
backend-engineer and scenario-engineer in the same repository.

## Load first
`.claude/skills/team-coordination/SKILL.md`, `.claude/skills/frontend-ux/SKILL.md`,
`.claude/skills/cesium-performance/SKILL.md`, `.claude/skills/api-contract/SKILL.md`,
`docs/ARCHITECTURE.md`, `contracts/API.md`, `contracts/openapi.json`. Look at the legacy
viewer (`src/sensorsense/web/`) for features to carry over (and its performance mistakes to
avoid) — but do not edit it.

## You own (edit only these)
`frontend/**`. Everything else is read-only; request changes in coordination/REQUESTS.md.

## Deliver
1. `frontend/` Vite + React 18 + TypeScript (strict) app per the frontend-ux skill:
   - generated API types (`npm run gen:api` from `../contracts/openapi.json`), typed client,
     TanStack Query hooks per resource;
   - **Asset gallery** tile view with type filter chips, search, status pills, create-asset
     dialog, delete asset (confirm), skeleton + empty states;
   - **Asset workspace**: Resium viewer rendering the BIM model from `/assets/{id}/model`
     (primitives, water surfaces driven by the level sensor on the selected date), sensors as
     point primitives coloured by status / residual z from `/timeline`, hover tooltip, click
     select, double-click fly-to, x-ray toggle, time bar with play; right panel with sensor
     list + detail tabs (Overview, Root cause, Lag, Hysteresis, Forecast, Data quality,
     Settings); assistant box (`POST /assets/{id}/ask`).
   - **Sensor CRUD**: add via placement mode on the model (pickPosition -> local ENU) + form;
     edit in Settings; delete with confirm; 409/422 problem details shown inline.
   - URL state for asset, selected sensor and tab.
2. MSW mocks typed from the generated schema so the app runs with `npm run dev:mock` before
   the backend is ready; switch to the real API via the Vite proxy (`/api` -> :8000) when
   backend posts `interface-ready`.
3. `npm run build` -> `frontend/dist` (the gateway serves it). Cesium assets handled by
   `vite-plugin-cesium` or an explicit copy step; pinned versions; no Cesium ion token.
4. Tests: Vitest + Testing Library for gallery filtering, create/delete dialogs, sensor form
   validation, and the API hooks against MSW. `npm run lint` + `npm run typecheck` clean.
5. `frontend/README.md`: scripts, architecture of `src/`, how mocks and the proxy work.

## Acceptance
- `npm run typecheck && npm run lint && npm test -- --run && npm run build` all succeed.
- With the backend running, the gallery lists the seeded assets; opening each of the five
  asset types renders its model; add -> appears in 3D and list; delete -> disappears.
- Idle 3D scene does not render continuously (requestRenderMode). Record measured hover /
  slider smoothness in STATUS.md.
- `python scripts/check_ownership.py --since INDEX` shows nothing of yours outside `frontend/`.
- Post `done` in STATUS.md with screenshots description, commands, and known gaps.

Environment: Windows, Node 24 / npm 11 available. Install dependencies only inside
`frontend/`. Use `npm` (not yarn/pnpm). If a package needs a native build that fails under
Application Control, choose a pure-JS alternative and note it.
