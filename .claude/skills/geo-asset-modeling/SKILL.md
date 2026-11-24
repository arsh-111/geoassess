---
name: geo-asset-modeling
description: How to model a geotechnical asset type (dam, open-pit mine, lake site, metro station, airport) for SensorSense - drivers, instrument physics, synthetic incidents with ground truth, and the BIM element model. Load before writing or reviewing scenario templates or BIM generators.
---

# Modelling a geotechnical asset

Each asset type is an `AssetTemplate` (see `src/sensorsense/contracts/domain.py`) in
`src/sensorsense/scenario/templates/<type>.py`, registered in `scenario/registry.py`.
The existing dam (`scenario/drivers.py`, `sensors.py`, `events.py`, `layout.py`,
`bim/model.py`) is the reference implementation: generalise it, do not break it.

## 1. Drivers (loads)
Use the shared names in `contracts/catalog.py`: rainfall, water_level, temperature,
excavation, traffic. Each must come from a process model, not a sine wave:
- rainfall: storm arrivals (Poisson), seasonal rate, gamma durations.
- water_level: water balance (reservoir/lake) or groundwater response to rain + pumping.
- temperature: seasonal + diurnal + AR(1) weather.
- excavation: staged progress (benches, TBM advance) with pauses; blasting as impulses.
- traffic: daily/weekly cycles (trains, aircraft movements) with holidays.
Every driver is also an instrument (role "driver") with a code (RG-01, WL-01, AT-01, EX-01, TL-01).

## 2. Instruments
`SensorDefinition` with a kind from `catalog.SENSOR_KINDS`, local ENU position inside/on
the BIM geometry, a zone (instruments in one zone should move together), host element id.
Response = lagged kernels on drivers (delay = ground-truth lag) + creep + noise
(white + slow AR drift) + physical limits. Hysteresis via a play operator where physical.
Typical sets:
- **dam**: piezometers, seepage weir, inclinometers, crest GNSS, joint meter, soil moisture.
- **mine**: slope prisms/GNSS, extensometers, piezometers in pit walls, vibration (blasting),
  standpipes for dewatering; drivers rainfall, temperature, excavation, water_level.
- **lake**: shoreline/embankment piezometers, inclinometers on slopes, settlement points,
  lake level; drivers rainfall, water_level, temperature.
- **metro_station**: diaphragm-wall inclinometers, strut strain gauges, tunnel convergence,
  surface settlement points, building tiltmeters, standpipes; drivers water_level,
  temperature, excavation, traffic.
- **airport**: runway settlement points, subgrade piezometers/standpipes, pavement strain
  gauges, joint/crack meters; drivers rainfall, temperature, water_level, traffic.

## 3. Incidents = ground truth
At least one structural incident and two instrument/telemetry faults per asset, plus one
environmental extreme that must NOT be flagged. Every `GroundTruthEvent.expected_cause` value
must be a key of `catalog.RCA_HYPOTHESES` that applies to that asset type. Examples:
mine -> progressive_slope_failure (accelerating prism displacement), dewatering_failure;
metro -> excavation_induced_movement, groundwater_drawdown_settlement;
airport -> subgrade_settlement; lake -> pore_pressure_driven_movement.

## 4. BIM model
Output must validate against `contracts.schemas.BimModel`:
- elements with IFC class (IfcEarthworksFill, IfcGeographicElement, IfcBuilding, IfcWall,
  IfcSlab, IfcColumn, IfcTunnel/IfcCivilElement, IfcPavement/IfcCourse, IfcSensor is NOT an
  element here — sensors come from the sensor service), deterministic 22-char GlobalIds
  (`bim.model.ifc_guid`), properties, triangulated mesh in local ENU metres.
- water bodies as `water_surface` (polygon + level sensor code), never as a static mesh.
- Terrain patch large enough to frame the asset; keep each asset < ~5k triangles total.
- Mark terrain `pickable: false`.

## 5. Validation (required)
`tests/scenario/` must check for every template: deterministic for a seed; readings hourly,
2 years, no NaN except planned gaps; every sensor position inside the model extent; BIM
validates against the schema; expected causes valid for the asset type; true lags recorded;
`simulate_sensor` returns the same timestamps as the drivers.
