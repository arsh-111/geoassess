---
name: data-reduction
description: SensorSense v0.6 instrument data reduction layer - traversing inclinometer profiles (checksums, bias-shift and rotation corrections, cumulative/incremental displacement, shear zone), vibrating-wire piezometers (digits, calibration, thermal, barometric), calibration history, manual/irregular readings, provenance. Load before touching reduction/, profile or raw-unit data, calibrations, or their UI.
---

# Instrument data reduction (v0.6 Phase 1)

Raw readings are **never modified**. Reduction is a pure, versioned function from raw readings plus
calibration plus drivers to engineering values. Every output carries a `Provenance` record
(contracts: `Provenance{layer, method, version, parameters, computed_at, inputs, notes}`).

## Package layout (ml-engineer owns `src/sensorsense/reduction/**`; pure, no I/O)
- `inclinometer.py`: traversing-probe surveys → `InclinometerProfile`.
- `vibrating_wire.py`: digits/frequency + temperature + barometer → pressure.
- `calibration.py`: choose the certificate valid at each timestamp; certificate or probe changes
  become known-change markers.
- `irregular.py`: resample irregular or manual readings with an explicit gap mask.
- `provenance.py`: `REDUCTION_VERSION`, builders for `Provenance`.

## Traversing inclinometer (standard formulation; assumptions stated)
- A survey reads the probe at depths `z_i` (equal interval `L`, the wheel base, typically 0.5 m),
  in two orientations per axis: A0/A180 and B0/B180. A reading is `R = K·sin(θ)`, where `K` is the
  instrument constant (reading units per sin θ). Configure `K` and `L` per instrument; the defaults
  must be documented.
- **Deviation per interval:** `d_i = L · (R0_i − R180_i) / (2K)`, in metres (× 1000 for mm).
  Taking the difference cancels the probe's zero offset.
- **Checksum:** `CS_i = R0_i + R180_i`, roughly constant within a survey (twice the zero offset).
  A survey-to-survey change in mean checksum signals a **bias shift**.
- **Incremental displacement** at interval `i` = `d_i(survey) − d_i(baseline survey)`.
  **Cumulative** = sum of incremental from the fixed bottom (the deepest interval assumed stable)
  upwards.
- **Bias-shift correction:** a constant error `e` per survey and axis adds `L·e/K` (approx.) to
  every interval, so the cumulative profile drifts linearly with depth. Estimate the per-survey
  constant on the **stable lower section** (a configurable depth range below the expected movement)
  as the mean incremental deviation there, and subtract it from all intervals. Record the
  correction in `corrections` and a `bias_shift_corrected` flag. Do not correct when the stable
  section shows real movement (flag instead).
- **Rotation correction:** a probe/casing rotation `δ` mixes the axes:
  `A' = A·cos δ + B·sin δ`, `B' = −A·sin δ + B·cos δ` (apply to deviations). Estimate `δ` only
  from a known survey (e.g. a documented probe or casing change), never fitted freely.
- **Resultant** `= sqrt(cumA² + cumB²)`. **Azimuth** `= atan2(cumB, cumA)` in degrees,
  clockwise from A+ (document the sign convention).
- **Shear zone:** the depth of the peak incremental resultant on the latest survey, with
  uncertainty of ±1 interval. Rate = slope of shear-zone displacement over time (mm/day).
  Derived scalar series (shear-zone displacement, top-of-casing resultant) feed the existing
  analytics as reduced series.
- **Checks:** checksum outliers (robust z on CS per depth), surveys with missing depths, and
  depth-count changes are flagged, not silently fixed.

## Vibrating-wire piezometer (standard formulation)
- `digits R = f² / 1000` (f in Hz). Accept either `frequency_hz` or `digits`.
- **Linear:** `P = G · (R − R0)`. Sign convention: many certificates give a negative `G` when
  `R` falls with pressure; use the certificate's sign as given.
- **Polynomial:** `P = A·R² + B·R + C`. Some certificates instead require `C` to be re-zeroed at
  installation; store whatever the certificate gives.
- **Thermal:** `P += K · (T − T0)`.
- **Barometric** (unvented gauge, which reads absolute pressure): `P −= (B − B0)` in kPa, using
  barometer driver `BP-01` interpolated to the reading time. Without compensation, barometric swings
  (± a few kPa) produce false trends and noise. Show this in validation.
- The certificate used is the one with `valid_from ≤ t < valid_to`; if there is none, the value is
  `None` and flagged as "no calibration".

## Calibration history and known changes
- Certificates are ordered by `valid_from`; overlaps return 409.
- Each certificate boundary or probe-serial change is a **known instrument change** at that time.
  The step detector and RCA treat a step at a known change as `known_instrument_change`, not as a
  structural signal, and the evidence names the certificate or probe.

## Irregular / manual readings
- Keep the raw timestamps. Resampling to the analysis frequency uses bins with an explicit
  `gap_mask` (True where the bin is farther than `max_gap` from any reading). There is no
  interpolation across gaps longer than `max_gap`: those bins are `None`.
- Within `max_gap`, use time-weighted linear interpolation only, and say so in provenance
  parameters.
- Manual readings keep `reader_id`, `probe_serial` and notes for audit; a probe change is a known
  change.

## Persistence (backend-engineer)
Migration 0007 adds:
- `profile_survey` (sensor, timestamp, probe_serial, reader, depths/a0/a180/b0/b180 as JSON);
- `raw_unit_reading` (sensor, timestamp, digits, frequency, temperature, reader, probe, notes,
  manual flag);
- `calibration`;
- `reading_meta` for manual scalar readings (reader, probe, notes).

The scalar `reading` table keeps raw scalar values only. Reduced series are computed on read and
cached like other analytics; persisting them is optional, and provenance always travels with them.

## UI (frontend-engineer)
- **Profile plot:** displacement against depth (depth increases downward) for several survey dates,
  with an A / B / resultant toggle, shear-zone marker and uncertainty band.
- **Calibrations:** listed under More analysis.
- **Readings:** a raw / reduced toggle on the readings chart, with provenance shown on demand.
- **Gaps:** shown as gaps, never as interpolated lines.

## Validation (ml-engineer)
- Shear-zone depth error must be within ±1 probe interval of the scenario truth on the dev seed;
  report held-out seeds too.
- Bias-shift and rotation faults: the corrected cumulative profile error against truth, compared
  with uncorrected.
- Barometric compensation: the false-trend magnitude or health flags with and without
  compensation.
- Probe swap: the step is attributed to `known_instrument_change`.
