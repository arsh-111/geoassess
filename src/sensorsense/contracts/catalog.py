"""Shared vocabulary: asset types, drivers, sensor kinds and RCA hypotheses.

Every service and the frontend use these identifiers. Owned by the integrator; other agents
request changes through coordination/REQUESTS.md instead of editing this file.
"""

from __future__ import annotations

from typing import Literal

# --------------------------------------------------------------------------- identifiers
AssetType = Literal["dam", "mine", "lake", "metro_station", "airport", "tailings"]
ASSET_TYPES: tuple[str, ...] = ("dam", "mine", "lake", "metro_station", "airport",
                                "tailings")

# Environmental / operational loads an instrument can respond to. "water_level" covers a
# reservoir, a lake or groundwater depending on the asset.
DriverName = Literal["rainfall", "water_level", "temperature", "excavation", "traffic",
                     "barometric_pressure"]
DRIVERS: tuple[str, ...] = ("rainfall", "water_level", "temperature", "excavation", "traffic",
                            "barometric_pressure")
# How an instrument's raw readings are shaped (v0.6 reduction layer):
#   scalar          one value per timestamp (raw == reduced unless a calibration applies)
#   profile         traversing inclinometer surveys: depth x (A0, A180, B0, B180) per timestamp
#   vibrating_wire  frequency / digits (+ temperature) -> pressure via calibration certificates
SensorDataType = Literal["scalar", "profile", "vibrating_wire"]

Status = Literal["OK", "WATCH", "ALERT", "UNKNOWN"]
SensorRole = Literal["driver", "response"]
DataSource = Literal["simulated", "manual"]
SensorCategory = Literal["hydraulic", "deformation", "structural", "environmental",
                         "operational"]

# --------------------------------------------------------------------------- asset types
ASSET_TYPE_INFO: dict[str, dict] = {
    "dam": {"label": "Dam", "icon": "dam",
            "description": "Embankment or concrete dam retaining a reservoir.",
            "drivers": ["rainfall", "water_level", "temperature"]},
    "mine": {"label": "Mining site", "icon": "mine",
             "description": "Open-pit mine with slope stability and dewatering monitoring.",
             "drivers": ["rainfall", "temperature", "excavation", "water_level"]},
    "lake": {"label": "Lake site", "icon": "lake",
             "description": "Lake shoreline, retaining embankment and slopes around a lake.",
             "drivers": ["rainfall", "water_level", "temperature"]},
    "metro_station": {"label": "Metro station", "icon": "metro",
                      "description": "Underground station box and tunnels in soft ground.",
                      "drivers": ["water_level", "temperature", "excavation", "traffic"]},
    "airport": {"label": "Airport", "icon": "airport",
                "description": "Runway, taxiway and apron pavements on compressible ground.",
                "drivers": ["rainfall", "temperature", "water_level", "traffic"]},
    # v0.8: simulated with the embankment-dam physics (decant pond = water_level); the GISTM
    # compliance pack (report kind "gistm") is aimed at this type.
    "tailings": {"label": "Tailings facility", "icon": "tailings",
                 "description": "Tailings storage facility: raised embankment retaining "
                                "tailings and a decant pond.",
                 "drivers": ["rainfall", "water_level", "temperature"]},
}

# --------------------------------------------------------------------------- sensor kinds
# prefix: used when the server auto-assigns a sensor code (e.g. "PZ" -> PZ-07).
SENSOR_KINDS: dict[str, dict] = {
    "rain_gauge": {"label": "Rain gauge", "unit": "mm/h", "category": "environmental",
                   "prefix": "RG", "role": "driver", "default_drivers": []},
    "water_level": {"label": "Water level", "unit": "m", "category": "hydraulic",
                    "prefix": "WL", "role": "driver", "default_drivers": []},
    "air_temperature": {"label": "Air temperature", "unit": "degC",
                        "category": "environmental", "prefix": "AT", "role": "driver",
                        "default_drivers": []},
    "excavation_progress": {"label": "Excavation progress", "unit": "m",
                            "category": "operational", "prefix": "EX", "role": "driver",
                            "default_drivers": []},
    "traffic_load": {"label": "Traffic load", "unit": "movements/h",
                     "category": "operational", "prefix": "TL", "role": "driver",
                     "default_drivers": []},
    "piezometer": {"label": "Piezometer", "unit": "kPa", "category": "hydraulic",
                   "prefix": "PZ", "role": "response",
                   "default_drivers": ["rainfall", "water_level"]},
    "standpipe": {"label": "Standpipe (groundwater)", "unit": "m", "category": "hydraulic",
                  "prefix": "SP", "role": "response",
                  "default_drivers": ["rainfall", "water_level"]},
    "seepage_weir": {"label": "Seepage weir", "unit": "L/s", "category": "hydraulic",
                     "prefix": "SW", "role": "response",
                     "default_drivers": ["rainfall", "water_level"]},
    "soil_moisture": {"label": "Soil moisture", "unit": "%VWC", "category": "hydraulic",
                      "prefix": "SM", "role": "response",
                      "default_drivers": ["rainfall", "temperature"]},
    "inclinometer": {"label": "Inclinometer", "unit": "mm", "category": "deformation",
                     "prefix": "IN", "role": "response",
                     "default_drivers": ["rainfall", "water_level"]},
    "gnss": {"label": "GNSS displacement", "unit": "mm", "category": "deformation",
             "prefix": "GN", "role": "response", "default_drivers": ["water_level"]},
    "prism": {"label": "Survey prism", "unit": "mm", "category": "deformation",
              "prefix": "PR", "role": "response",
              "default_drivers": ["rainfall", "excavation"]},
    "extensometer": {"label": "Extensometer", "unit": "mm", "category": "deformation",
                     "prefix": "EXT", "role": "response",
                     "default_drivers": ["excavation", "rainfall"]},
    "settlement_point": {"label": "Settlement point", "unit": "mm", "category": "deformation",
                         "prefix": "ST", "role": "response",
                         "default_drivers": ["water_level", "traffic"]},
    "tiltmeter": {"label": "Tiltmeter", "unit": "mrad", "category": "deformation",
                  "prefix": "TM", "role": "response",
                  "default_drivers": ["excavation", "temperature"]},
    "convergence": {"label": "Tunnel convergence", "unit": "mm", "category": "deformation",
                    "prefix": "CV", "role": "response",
                    "default_drivers": ["excavation", "traffic"]},
    "joint_meter": {"label": "Joint / crack meter", "unit": "mm", "category": "structural",
                    "prefix": "CM", "role": "response", "default_drivers": ["temperature"]},
    "strain_gauge": {"label": "Strain gauge", "unit": "microstrain", "category": "structural",
                     "prefix": "SG", "role": "response",
                     "default_drivers": ["temperature", "traffic"]},
    "vibration": {"label": "Vibration (PPV)", "unit": "mm/s", "category": "structural",
                  "prefix": "VB", "role": "response",
                  "default_drivers": ["excavation", "traffic"]},
    # ---- v0.6 reduction layer
    "barometer": {"label": "Barometer", "unit": "kPa", "category": "environmental",
                  "prefix": "BP", "role": "driver", "default_drivers": []},
    "inclinometer_profile": {"label": "Inclinometer (traversing probe profile)", "unit": "mm",
                             "category": "deformation", "prefix": "IP", "role": "response",
                             "default_drivers": ["rainfall", "water_level"],
                             "data_type": "profile"},
    "vw_piezometer": {"label": "Vibrating-wire piezometer", "unit": "kPa",
                      "category": "hydraulic", "prefix": "VW", "role": "response",
                      "default_drivers": ["rainfall", "water_level"],
                      "data_type": "vibrating_wire"},
}
for _info in SENSOR_KINDS.values():
    _info.setdefault("data_type", "scalar")

# --------------------------------------------------------------------------- RCA hypotheses
# applies_to: asset types where the hypothesis is meaningful ("*" = all).
RCA_HYPOTHESES: dict[str, dict] = {
    "normal_load_response": {"category": "environmental", "applies_to": ["*"],
                             "title": "Normal response to the loads"},
    "calibration_offset": {"category": "instrument", "applies_to": ["*"],
                           "title": "Instrument offset (re-zeroing, logger swap, cable)"},
    "known_instrument_change": {"category": "instrument", "applies_to": ["*"],
                                "title": "Recorded probe swap or new calibration certificate"},
    "stuck_sensor": {"category": "instrument", "applies_to": ["*"],
                     "title": "Stuck sensor or frozen logger"},
    "telemetry_spikes": {"category": "telemetry", "applies_to": ["*"],
                         "title": "Telemetry corruption (isolated spikes)"},
    "instrument_drift": {"category": "instrument", "applies_to": ["*"],
                         "title": "Slow instrument drift (no physical corroboration)"},
    "drain_blockage": {"category": "structural", "applies_to": ["dam", "lake", "tailings"],
                       "title": "Blocked or clogged drainage"},
    "internal_erosion": {"category": "structural", "applies_to": ["dam", "lake", "tailings"],
                         "title": "Internal erosion / new seepage path"},
    "pore_pressure_driven_movement": {"category": "structural",
                                      "applies_to": ["dam", "lake", "mine", "tailings"],
                                      "title": "Movement driven by rising pore pressure"},
    "progressive_slope_failure": {"category": "structural", "applies_to": ["mine"],
                                  "title": "Accelerating slope movement (failure precursor)"},
    "dewatering_failure": {"category": "structural", "applies_to": ["mine", "metro_station"],
                           "title": "Dewatering system failure (groundwater recovering)"},
    "excavation_induced_movement": {"category": "structural",
                                    "applies_to": ["mine", "metro_station"],
                                    "title": "Movement induced by excavation"},
    "groundwater_drawdown_settlement": {"category": "structural",
                                       "applies_to": ["metro_station", "airport"],
                                       "title": "Settlement from groundwater drawdown"},
    "subgrade_settlement": {"category": "structural", "applies_to": ["airport"],
                            "title": "Pavement subgrade settlement under traffic"},
}
