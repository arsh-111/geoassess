---
name: tarp-escalation
description: SensorSense v0.6 Phase 2 - design-predicted envelopes, Trigger Action Response Plans (TARP), the escalation engine, pluggable notifications and the append-only audit log. Load before touching envelopes, TARP levels, escalations, notifiers, audit, or the two-signal health display.
---

# Design envelopes, TARP and escalation (v0.6 Phase 2)

Industry alert levels come from **design predictions and response plans**, not statistics alone.
SensorSense reports two independent signals per instrument and **never merges them**:
1. **Statistical signal:** the existing residual / changepoint health (OK / WATCH / ALERT / UNKNOWN).
2. **Design signal:** the design envelope and TARP level (`none` / Green / Amber / Red / Black, or a
   custom ordered list).

## Design envelopes
- **What an envelope is:** expected value and band as a function of `time` (date) or `load`
  (a driver value, e.g. reservoir level), from design calculations or FEM output. It is imported as
  CSV (`x, expected, lower, upper`), with a source note kept for audit.
- **Evaluation:** linear interpolation between envelope points; outside the x-range the result is
  "not covered" (no extrapolation).
- **Exceedance:** the reading is above `upper` or below `lower`. Report the margin to each bound in
  engineering units and as a fraction of the band half-width.

## TARP levels
- **Definition:** an ordered list per instrument (Green < Amber < Red < Black by default). Each level
  has:
  - **value triggers:** `>=`/`<=` threshold, with an optional basis `reading | envelope_margin`;
  - **rate triggers:** change per day over a window (e.g. ≥ 2 mm/day over 7 days), computed by
    least squares on the window;
  - **persistence:** the condition must hold for N consecutive readings or hours, which avoids
    single-spike triggers;
  - `required_actions[]`, `responsible_role`, `response_time_h`.
- **Evaluation** (pure, `analytics/tarp.py`): for each timestamp, the level is the highest level
  whose trigger condition holds with persistence. Hysteresis on de-escalation: drop a level only
  after the condition has been clear for the persistence period. Output a level time series and
  crossing events.
- **Data quality:** readings flagged as faulty by quality checks still evaluate, but the crossing
  carries a `data_quality_caveat` flag. Never silently suppress a crossing.

## Escalation engine (backend)
- **State machine:** `open → acknowledged → actioned → closed`. If the deadline passes without
  acknowledgement or required action, the state becomes `escalated`, and the escalation moves to
  the next role in the level's `escalation_chain` with a new deadline.
- **Lifecycle:**
  - A TARP crossing to a higher level creates an escalation with the required actions, the assignee
    role and a deadline (`triggered_at + response_time_h`).
  - Each action taken is recorded (who, what, when, note).
  - Close-out needs a closing note and the role that closed it.
- **Scheduler:** deadline checks run on the existing scheduler tick. On the demo data, crossings are
  replayed historically and timestamped at the reading time; the deadlines of replayed historical
  escalations are marked `historical` and are not escalated in real time.

## Notifications
- `Notifier` protocol: `send(event: NotificationEvent) -> NotificationResult`.
- Implementations:
  - `LogNotifier` (default);
  - `SmtpNotifier`, configured only by environment variables (`SENSORSENSE_SMTP_HOST`, port,
    user, from, to, TLS flag; the password from an env var);
  - `WebhookNotifier` (URL from env, JSON POST, timeout, retry with backoff).
- **No credentials in the repo.** Tests use fakes or local servers; nothing is ever sent to a real
  address from tests or demo seeding.
- Failures are logged and recorded on the escalation. A notifier failure never breaks the request.

## Audit log
- **Contents:** an append-only table of `(id, at, actor, action, entity_type, entity_id, before,
  after, note)`.
- **Recorded actions:** alert acknowledgements and verdicts, TARP/envelope create-update-delete,
  threshold (alert_level) edits, escalation transitions and notifications.
- **Append-only:** the repository exposes insert and select only; there are no update or delete
  code paths, and a test asserts it. Deleting an asset keeps its audit rows (soft reference).

## UI
- Two badges per instrument: **Statistical** and **Design / TARP**, side by side. Each has its own
  icon and text; colour is used only for WATCH/ALERT and Amber/Red/Black.
- A TARP timeline viz shows the level band over time, crossings and escalation markers.
- An escalation panel lists open escalations with deadline countdown, required actions, an
  acknowledge button, record action, and close with note.
- The audit log sits under More analysis and is read-only.

## Validation
- **Scenario truth:** per affected instrument, the expected TARP crossing times derived from the
  injected incidents (the scenario sets the TARP thresholds and records the times at which the true
  signal crosses them).
- **Pass:** each crossing fires within ±1 day of the truth; zero crossings during the 180 mm storm
  on instruments where the storm stays within design (scenario truth).
- **Report:** detection delay per crossing, spurious crossings per sensor-year, and the effect of
  persistence.
