"""Dam geometry and instrument layout.

Coordinate system (metres, local to the dam):
    station   chainage along the dam axis, 0 at the left abutment
    offset    perpendicular to the axis, negative = upstream, positive = downstream
    elevation metres above datum (same datum as the reservoir level)

This module is the single source of truth for geometry: the simulator uses it to decide how
far each instrument is from the reservoir, and the BIM model builds its meshes from it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .drivers import FOUNDATION_LEVEL, FULL_SUPPLY_LEVEL

DAM_NAME = "Demo Valley Dam (synthetic)"

# Fictitious site in a remote area; change it to place the model anywhere.
ORIGIN_LON = 133.8800
ORIGIN_LAT = -23.7000

CREST_LEVEL = 545.0
CREST_LENGTH = 420.0          # m along the axis
CREST_WIDTH = 10.0            # m
UPSTREAM_SLOPE = 3.0          # horizontal : vertical
DOWNSTREAM_SLOPE = 2.5
VALLEY_HALF_WIDTH = 210.0     # abutments reach crest level at the ends of the axis


def foundation_level_at(station: float) -> float:
    """U-shaped valley: river bed at mid-length, rising to crest level at the abutments."""
    u = (station - CREST_LENGTH / 2) / VALLEY_HALF_WIDTH  # -1 .. 1 across the valley
    return FOUNDATION_LEVEL + (CREST_LEVEL - FOUNDATION_LEVEL) * min(1.0, abs(u)) ** 2.2


def section_toes(station: float) -> tuple[float, float]:
    """Upstream and downstream toe offsets of the embankment cross-section at a station."""
    height = CREST_LEVEL - foundation_level_at(station)
    upstream = -(CREST_WIDTH / 2 + UPSTREAM_SLOPE * height)
    downstream = CREST_WIDTH / 2 + DOWNSTREAM_SLOPE * height
    return upstream, downstream


@dataclass(frozen=True)
class Location:
    station: float
    offset: float
    elevation: float
    zone: str            # embankment zone used to find neighbouring instruments
    host_element: str    # BIM element the instrument is installed in


# Where each instrument is installed. Zones group instruments that should move together.
SENSOR_LOCATIONS: dict[str, Location] = {
    # environmental instruments
    "RG-01": Location(380.0, 3.0, 547.5, "site", "weather_station"),
    "AT-01": Location(380.0, 3.0, 546.5, "site", "weather_station"),
    "RL-01": Location(150.0, -150.0, 545.0, "reservoir", "intake_tower"),
    # piezometers: upstream shell -> core -> downstream shell -> toe, plus foundation
    "PZ-01": Location(210.0, -40.0, 510.0, "upstream_shell", "embankment"),
    "PZ-02": Location(210.0, 0.0, 512.0, "core", "embankment"),
    "PZ-03": Location(210.0, 55.0, 504.0, "downstream_shell", "embankment"),
    "PZ-04": Location(240.0, 10.0, 492.0, "foundation", "foundation"),
    "PZ-05": Location(230.0, 102.0, 501.0, "downstream_toe", "toe_drain"),
    # soil moisture on the downstream face
    "SM-01": Location(170.0, 60.0, 522.85, "downstream_face", "embankment"),
    "SM-02": Location(170.0, 60.0, 522.4, "downstream_face", "embankment"),
    # seepage, deformation and structural joints
    "SW-01": Location(215.0, 118.0, 500.0, "downstream_toe", "seepage_weir"),
    "IN-01": Location(200.0, 2.0, 545.0, "crest", "embankment"),
    "IN-02": Location(205.0, 70.0, 519.0, "downstream_shell", "embankment"),
    "GN-01": Location(250.0, 0.0, 545.2, "crest", "embankment"),
    "CM-01": Location(395.0, 6.0, 541.0, "spillway", "spillway"),
    # right-abutment contact (internal-erosion precursor chain, round 2)
    "SM-03": Location(262.0, 95.0, 508.7, "right_contact", "embankment"),
    "SW-02": Location(262.0, 120.0, 502.0, "right_contact", "seepage_weir"),
    "PZ-06": Location(262.0, 70.0, 506.0, "right_contact", "embankment"),
}

assert FULL_SUPPLY_LEVEL < CREST_LEVEL  # freeboard sanity check
