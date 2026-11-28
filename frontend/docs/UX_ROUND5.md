# Round 5: UI/UX overhaul (design note)

The request was to make an asset easy to analyse when it opens, to take the simulation out of the
permanent bottom timeline and make it a feature of its own, and to show little unless the user
asks for more.

## 1. Principles (research, used only as inspiration)

| Source | What we take from it |
|---|---|
| Shneiderman, *visual information-seeking mantra* | "Overview first, zoom and filter, details on demand." An asset opens on one overview answer, and the details are one click away. |
| Nielsen Norman Group, *progressive disclosure* | Show the 3-5 things the current task needs. Move advanced or rarely used features to a secondary level, at most 2 levels deep, and keep that level discoverable (a labelled "More analysis" button, never a hidden gesture). |
| ANSI/ISA-101.01 high-performance HMI (ASM Consortium) | Make the normal state quiet and the abnormal state loud. Normal uses neutral greys. Colour is reserved for abnormal states (amber WATCH, red ALERT) and is always paired with an icon and text. |
| Trimble 4D Control (public help: dashboard, 3D viewer) | A status dashboard leads with system health, alarm states and unacknowledged events. The 3D viewer is a separate view with preset angles. Alarms are acknowledged by people. |
| Bentley iTwin.js (timeline animation docs) | Schedule or time playback is a separate `TimelineComponent` with play, speed, loop and a start/end range. Users open it on purpose; it is not part of the base viewport chrome. |
| Senceive / Maxwell GeoSystems / Cesium twins (marketing pages) | Lead with the map or model and keep exceptions in a list beside it. We found few public UI details, so we copied nothing. |

References: ISA Interchange "The High Performance HMI" (blog.isa.org/the-high-performance-hmi);
control.com "Going Gray"; NN/g progressive disclosure (via IxDF and The Decision Lab summaries of
Nielsen 2006); help.fieldsystems.trimble.com/trimble-4d-control (core functionality, 3D viewer);
itwinjs.org/learning/display/timelineanimation and the TimelineDataProvider reference.

## 2. Audit of the round-4 UI: overload and friction

Gallery
- Each tile showed six facts at once: icon, name, type, coordinates, instrument count, up to four
  status pills and "updated". Users had to read the pills to learn *why* a tile was red.
- The OK pill was green, so a healthy fleet looked as loud as a sick one (against ISA-101).

Workspace (asset open)
- The permanent footer **TimeBar** took about 110 px under the model. It held play, speed, date,
  a driver select, a sensor readout, a legend, a marker lane, a canvas and month ticks. Playback
  stopped at the end, so users had to press play again ("rerun"). Leaving a past date had no
  explicit "back to now", and the 3D view silently stayed in the past.
- There was no single answer to "is this asset OK?". The header showed three count pills, and the
  rest had to be read off the coloured list.
- The header had six peer buttons (Alerts, Behaviour, Models, X-ray, Add instrument, plus pills),
  with no hierarchy and no task framing.
- Three panels were open at once: the assistant, the instrument list with the detail tabs, and the
  bottom dock (Alerts or Behaviour), plus the TimeBar. The 3D model got about 55 % of the screen.

Dock and tabs
- **Alerts** opened a full timeline with 5 source chips, 2 checkboxes, a level segment and an
  episode detail, all at once.
- **Behaviour** showed status, findings, heatmap, track record and an "Advanced" section in one
  long scroll. It also started a computation of up to 30 s as soon as it opened.
- Sensor detail had five peer tabs (Overview, Root cause, Analysis, Data quality, Settings). The
  answer to "why is it red?" was split between Overview (reasons) and Root cause (actions).

## 3. Information architecture: before and after

```
BEFORE                                         AFTER
/assets/:id                                    /assets/:id?mode=monitor|investigate|replay
┌ header: crumbs · pills · Alerts ·            ┌ header: crumbs · [Monitor|Investigate|Replay]
│ Behaviour · Models · X-ray · +Add            │          · X-ray · Instruments · Models · +Instrument
├ 3D ──────────────┬ assistant                 ├ 3D (≈ 72 % width) ──────┬ ONE panel per mode
│                  │ instrument list           │  Monitor: status header │  Monitor: instrument list,
│  dock: Alerts |  │ detail: 5 tabs            │  (1-3 attention cards)  │    assistant (collapsed)
│  Behaviour       │                           │  any mode: "3D shows    │  Investigate: home or one
├ footer TimeBar (always) ─────────────────────│  <date> · Back to now"  │    focused item
└──────────────────────────────────────────────└─────────────────────────┘  Replay: replay panel
```

- **Monitor** (default, now): one calm header, either "All normal" or "N instruments need
  attention", with the top 1-3 cards (status pill, code, one-line reason). The primary action is a
  card, which opens Investigate. The instrument list can be hidden ("Instruments" toggle), and the
  model then fills the width.
- **Investigate**: the home view lists *Needs attention*, *Active alerts* and *Behaviour findings*.
  Findings load only on request, because the behaviour computation is expensive. Every row opens
  **one focused panel**:
  - sensor: summary (status sentence; Latest / Residual / Alert level; **Why** = health reasons;
    **What to check** = the most likely cause and its recommended actions), then the zoomable
    reading vs expected chart, then **More analysis** (collapsed) with Root cause, Lag · hysteresis
    · forecast, Data quality and Settings. URL `tab`, where `overview` means collapsed.
  - finding: the FindingCard with evidence chart and verdicts (the same code as the Behaviour view).
  - alert: opens its sensor. An asset-level alert opens the alert history.
  - **More analysis** on the home view keeps the heavy views reachable: *Alert history* (full
    timeline, filters, acknowledge) and *Behaviour statistics* (heatmap, track record, MSPC,
    embeddings, clusters) open in the dock as before. "All instruments" keeps the full list.
- **Replay** (simulation, opened explicitly): its own side panel, not a footer. It has:
  - a large date readout and transport controls: range start, previous event, step back, **Play**
    (primary), step forward, next event;
  - speed 1× / 4× / 16× and **Loop / Stop at end** (loop is the default, so it never needs a rerun);
  - a small chart (driver line plus the selected sensor's reading or residual, with alert and
    incident ticks) and a cursor synced to the 3D date;
  - a period setting (presets for 90 d, 1 y and All, or From/To dates);
  - an **Alerts and incidents** jump list with one tab stop and arrow-key navigation, filterable to
    the selected sensor;
  - **Back to now**.
  Leaving Replay always restores the latest day.

## 4. Decisions and reasons

| Decision | Reason |
|---|---|
| A mode switch with three modes, each with one primary action | It follows the task-oriented navigation in the frontend-ux skill and gives each screen a clear purpose. Shown as a segmented control in the header, so the mode is always visible. |
| The asset opens on the latest day with no timeline | This was the user's request. It also follows "overview first". The time cursor exists only in Replay. |
| A "3D shows <date> · Back to now / Replay from here" chip outside Replay | Chart clicks and alert jumps can still move the 3D date. The chip states this and gives a way back, so the view is never silently left in the past. |
| Replay is not restored from browser memory, only from a URL | "Opening an asset shows the current state." A shared link `?mode=replay&at=YYYY-MM-DD` still opens that exact moment. |
| Loop is on by default | It removes the "rerun" friction. "Stop at end" is one click away. |
| Behaviour findings load on demand in Investigate | The first assessment can take about 30 s. Monitor stays instant (it uses `GET /status` only). |
| Opening a card does not fly the camera | It keeps spatial context: the selection is highlighted, and "Fly to" or a double-click moves the camera on request. |
| The OK pill and OK points in 3D are neutral grey; WATCH is amber and ALERT red, always with an icon and text | ISA-101. Drivers stay blue (a role, not a status). |
| One token set: 8 px spacing (`--space-*`), a type scale (`--text-*`), `--status-normal*`, a `.btn-sm` size of at least 28 px | Consistency, plus WCAG 2.2 target size (≥ 24 px). Light and dark themes are both kept. |
| Per-asset preferences in localStorage (mode, x-ray, ground, instrument list) | "Remember the user's mode and layer toggles." Storage failures fall back to the defaults. |
| URL: `mode`, `sensor`, `tab`, `finding`, `view`, `at` | Shareable, and the back button works. Old links (`?view=…`, `?sensor=…`, `?tab=lag`) still open Investigate. |
| The gallery tile shows name, type, status pill and one-line reason; coordinates and "updated" appear on hover or focus | Progressive disclosure. On touch devices (`hover: none`) the details stay visible. |

## 5. Accessibility

- Mode switch, toolbar and transport buttons are real buttons with `aria-pressed` or `aria-label`.
  The status header is a labelled region with `aria-live="polite"`. The replay jump list is a
  `toolbar` with one tab stop (roving tabindex, arrows, Home, End). The "More analysis" button has
  `aria-expanded` and `aria-controls`.
- Focus rings stay visible, including in forced-colours mode (transparent outline plus focus
  shadow). Controls are at least 28 px tall.
- The existing behaviour is kept: listbox navigation in the instrument list, dialogs that trap
  focus, live regions for pending states, and Esc to cancel placement. Space plays or pauses when
  focus is inside the replay panel.

## 6. Performance

- Playback writes only the store's `dayIndex`. The date readout, slider, cursor and value readouts
  of the replay panel are painted imperatively, once per animation frame. The Cesium layers
  subscribe to the store themselves. The hover tooltip reads the day only while something is
  hovered, so it does not re-render during playback.
- The idle scene keeps `requestRenderMode` (0 draw calls per second, measured).
