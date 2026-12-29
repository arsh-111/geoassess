---
name: frontend-ux
description: UI/UX and code conventions for the SensorSense React frontend - asset tile gallery, 3D asset workspace, sensor CRUD flows, charts, states, accessibility and theming. Load before building or reviewing any frontend screen.
---

# SensorSense frontend UX

## Stack (decided)
React 18 + TypeScript (strict) + Vite, Resium/CesiumJS (pinned), TanStack Query,
Zustand (UI state), openapi-typescript + openapi-fetch (typed client from
`contracts/openapi.json`), React Router, Chart.js (or uPlot for long series), MSW for mocks,
Vitest + Testing Library, ESLint + Prettier. No CSS framework required; CSS modules or
plain CSS with design tokens (CSS custom properties) and a light/dark theme.

## Information architecture
0. **Landing page** (`/`, `features/landing/`): public, always light; links into the app.
1. **Asset gallery** (`/assets`): tile grid of assets. Tile = type icon, name, location, sensor
   count, status pills (ALERT/WATCH/OK with icon + text, never colour alone), last updated.
   Filter chips by asset type, text search, sort (status severity first). A "New asset" tile
   opens a dialog (name, type, map/lat-lon, "include demo data" toggle). Empty state with a
   call to action. Skeleton tiles while loading.
2. **Asset workspace** (`/assets/:id`): breadcrumb back to gallery; 3D view (main) +
   right panel (instruments list -> instrument detail tabs); bottom time bar
   (date slider, play/pause, speed, driver sparkline). Selection is in the URL
   (`?sensor=PZ-03&tab=rca`) so views are shareable and the back button works.
3. **Instrument detail tabs**: Overview (reading vs expected + changepoints), Root cause,
   Lag, Hysteresis, Forecast, Data quality, Settings (edit/delete).

## Sensor CRUD flows
- **Add**: "Add instrument" button -> placement mode (cursor crosshair, hint banner,
  Esc cancels) -> click on the model picks the position -> side sheet form prefilled with
  position (editable numbers), kind (filtered to the asset type's typical kinds), code
  (auto suggestion, editable), zone, drivers (defaults from kind), alert level, data source.
  Submit -> optimistic marker, toast on success, select the new sensor.
- **Edit**: Settings tab form; dirty-state guard; Save/Cancel.
- **Delete**: confirm dialog naming the sensor and stating readings will be deleted and it
  cannot be undone; 409 (driver in use) shows the server's explanation. Never one-click delete.
- Every mutation: disabled submit while pending, inline field errors from 422 problem
  details, toast for success/failure, query invalidation (no full reload).

## Interaction quality
- 3D: hover tooltip (code, kind, status, latest value) within one frame; click selects and
  highlights in both 3D and list; double-click flies to. Follow the `cesium-performance` skill.
- Keyboard: list navigable with arrows, Enter selects, Esc closes dialogs/placement mode;
  visible focus rings; dialogs trap focus; all controls labelled (aria-label).
- Loading: skeletons for panels, spinner text for slow analytics ("Computing forecast…"),
  never a blank panel. Errors: inline message + retry button.
- Performance: code-split the workspace route (Cesium is heavy); prefetch an asset's
  model/status on tile hover; cache analytics with `staleTime` ≥ 5 min.

## Visual design
- Tokens: surfaces, text (primary/secondary/muted), border, accent, status
  (good #0ca30c, warning #fab219, critical #d03b3b, unknown neutral) for both themes.
- Charts: 2px lines, observed = accent blue, expected = neutral grey dashed, crosshair
  tooltips, legend when ≥ 2 series, one y-axis per chart.
- Layout works from 360 px (panel becomes a bottom sheet) to wide screens; no horizontal
  page scroll.

## Code conventions
```
frontend/src/
  api/        schema.d.ts (generated), client.ts, hooks/<resource>.ts
  app/        router, providers, theme
  features/   gallery/, workspace/, viewer3d/, sensors/, analytics/, assistant/
  components/ shared UI (Button, Dialog, Toast, Tabs, StatusPill, Skeleton, EmptyState)
  mocks/      MSW handlers + fixtures typed from schema.d.ts
```
Components small and typed; no `any`; data fetching only through hooks in `api/hooks`.

## Round 5: UI/UX overhaul (industry standards)
Principles every screen must follow:
- **Overview first, zoom and filter, details on demand** (Shneiderman). Open an asset → one calm
  answer ("3 sensors need attention") and the 3D model; everything else is one click away.
- **Progressive disclosure** (NN/g): show the 3-5 things needed for the current task; advanced
  analytics, method text, raw tables behind "More" / disclosure / drawers. Max 2 levels.
- **Exception-based, high-performance HMI** (ISA-101 / ASM): neutral greys for normal, colour
  reserved for abnormal states (WATCH amber, ALERT red), never colour alone (icon + text too).
- **Task-oriented navigation**: Monitor (now) → Investigate (a sensor/finding) → Simulate
  (replay over time) → Report. Each mode has one primary action.
- **Simulation is a mode, not a permanent footer**: a dedicated "Replay" view/panel the user
  opens explicitly, with play/pause, speed, range, event/alert jump list, and a clear exit back
  to "Now". The default workspace shows the current state (latest day) without a timeline.
- Consistency: one design-token set, 8 px spacing grid, one type scale, one icon set; empty /
  loading / error states for every panel; keyboard + WCAG 2.2 AA (contrast, focus, targets ≥ 24 px).
- Defaults remembered per user (last tab, layer toggles); URL reflects state for sharing.
