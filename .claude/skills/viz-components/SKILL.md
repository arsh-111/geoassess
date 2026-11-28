---
name: viz-components
description: The SensorSense reusable visualisation component library (forest plot, correlogram, hysteresis loop, fan chart, PIT histogram, reliability diagram, MSPC control chart, contribution bars, embedding scatter, cluster swimlane, alert timeline, consistency panel) - API, design and reuse rules. Load before building or reviewing any chart in frontend/.
---

# Reusable visualisation components

All charts live in `frontend/src/components/viz/` and are pure, typed, presentational React
components: data in via props (shapes derived from the generated contract types), no data
fetching inside, no global state. Any page can use any chart. A catalogue route
`/dev/components` renders every component with fixture data (from `src/mocks`) so they can be
reviewed in isolation.

## Shared rules
- One charting approach for the whole library (D3 scales + SVG via React, or visx). Keep Chart.js
  only where it is clearly simpler; never mix two libraries inside one component.
- Every component: `title`, `ariaLabel`, `height`, optional `width` (responsive by default),
  loading/empty/error states via a shared `<ChartFrame>`, a crosshair or hover tooltip, a
  text/table alternative (toggle "Show data"), light/dark tokens from CSS variables.
- Colour: observed/primary = accent blue; expected/baseline = neutral grey dashed; status colours
  only for status (OK/WATCH/ALERT) and always with an icon/label; categorical palette in fixed
  order (validated, see the dataviz skill); sequential single-hue ramp for time (old → new).
- One y-axis per chart. Thin marks (2 px lines, ≥ 8 px hover targets). Direct labels when ≤ 4
  series, otherwise a legend.
- Time axes share a `TimeDomainContext` so charts on one page can sync zoom/brush with the
  workspace time slider (selected date shown as a vertical cursor).

## Components and what they show
| component | input | used for |
|---|---|---|
| `ForestPlot` | rows {label, estimate, low, high, highlight} + consensus band | lag methods + consensus |
| `Correlogram` | lags, values, significance | lag evidence |
| `HysteresisLoop` | load[], response[], time[], direction | loop with old→new colour + arrows |
| `IndexTable` / `ConsensusChip` | indices, consensus | hysteresis, synthesis |
| `FanChart` | history + quantile bands per horizon | forecast |
| `PitHistogram` | frequencies | forecast calibration |
| `ReliabilityDiagram` | (nominal, observed) pairs | forecast calibration |
| `ControlChart` | series, limit(s), EWMA, exceedances | MSPC T² / SPE |
| `ContributionBars` | sensor → contribution at a time | which sensors drive an exceedance |
| `EmbeddingScatter` | points {x, y, cluster, sensor, window} + selected sensor trajectory | PCA / UMAP |
| `ClusterSwimlane` | per sensor: cluster per window + transition markers | behaviour over time |
| `AlertTimeline` | episodes (swimlane per sensor/asset level), ground-truth markers, ack state | alerts |
| `ConsistencyPanel` | checks {title, passed, detail}, confidence | cross-feature synthesis |

## UX
- Every chart has a one-line plain-language caption explaining how to read it (e.g. "Each row is
  one method's lag estimate with its 90 % bootstrap interval; the shaded band is the consensus").
- Clicking an alert episode, a transition or a contribution bar selects that sensor and moves
  the workspace time slider to that date.
- Tooltips show values with units and dates; numbers formatted to sensible precision.

## Round 4 additions
- **TimeSeriesChart** (reusable; replaces Chart.js for reading vs expected): d3/SVG lines + bands
  (e.g. reading, expected, prediction interval), drag on the plot = box/x zoom, ctrl/cmd + wheel
  zoom at cursor, shift-drag or drag on a mini overview = pan, double-click or "Reset zoom"
  button = full range, range presets (30 d, 90 d, 1 y, All), hover crosshair with a tooltip
  listing every series value and the residual, legend toggles, alert-episode shading and event
  markers. Optionally linked to `TimeDomainContext` so zooming one chart zooms the others.
  Keyboard accessible (buttons for zoom in/out/reset). Smooth: render with requestAnimationFrame,
  decimate (min/max per pixel column) above ~2 points per pixel.
- **DepartureHeatmap**: sensor x window matrix grouped by zone, diverging/sequential scale with the
  threshold marked, hover tooltip, click selects the sensor and window.
- **FindingCard**: headline, level, since, confidence + reasons, FeatureChange rows as
  before -> after with unit and a small bar of z, sensors as chips (click selects in 3D),
  suggested checks, verdict buttons (confirmed / false alarm / known cause).
- **TrackRecordCard**: warnings, confirmed, false alarms, missed, median lead, basis label.
