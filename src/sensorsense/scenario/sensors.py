"""Instrument catalogue and response models.

Each instrument responds to the drivers through a *lagged kernel*: a pure delay followed by an
exponential decay (``Response``). The delay is the ground-truth lag that the lag-analysis
pipeline must recover. Some instruments also respond hysteretically (a play/backlash operator
on the load), which is what the hysteresis module measures.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .drivers import Drivers

RESERVOIR_REFERENCE = 530.0   # m; responses are expressed relative to this level
TEMPERATURE_REFERENCE = 24.0  # degC
WATER_UNIT_WEIGHT = 9.81      # kPa per metre of head


@dataclass(frozen=True)
class Response:
    """Linear lagged response of an instrument to one driver."""

    gain: float          # instrument units per driver unit
    delay_h: int         # pure delay = ground-truth lag (hours)
    tau_h: float         # exponential spreading after the delay (hours)
    play_width: float = 0.0  # >0 adds hysteresis: backlash width in driver units


@dataclass(frozen=True)
class SensorSpec:
    sensor_id: str
    kind: str
    unit: str
    description: str
    role: str = "response"           # "driver" for rain gauge / level / temperature
    base: float = 0.0
    noise: float = 0.0               # white measurement noise (std)
    reservoir: Response | None = None
    rainfall: Response | None = None
    temperature: Response | None = None
    creep_per_day: float = 0.0       # slow irreversible movement (settlement, creep)
    limits: tuple[float, float] | None = None  # physical range (e.g. soil moisture 5-48 %)
    alert_level: float | None = None  # design threshold used for status colouring
    tags: dict = field(default_factory=dict)


def lag_kernel(delay_h: int, tau_h: float) -> np.ndarray:
    """Delayed exponential kernel, normalised to unit area. Its peak is at ``delay_h``."""
    length = delay_h + int(6 * tau_h) + 1
    k = np.arange(length, dtype=float)
    kernel = np.where(k >= delay_h, np.exp(-(k - delay_h) / tau_h), 0.0)
    return kernel / kernel.sum()


def effective_lag_hours(resp: Response, step_hours: float) -> float:
    """Ground-truth lag as seen at an analysis resolution of ``step_hours``.

    Averaging hourly data into bins spreads each hour of the kernel over the two neighbouring
    bins (a triangular weight). The bin where the binned kernel peaks is the lag an ideal
    estimator should report at that resolution. At hourly resolution it equals ``delay_h``.
    """
    kernel = lag_kernel(resp.delay_h, resp.tau_h)
    hours = np.arange(len(kernel))
    n_bins = int(len(kernel) / step_hours) + 2
    binned = [np.sum(kernel * np.clip(1 - np.abs(hours - m * step_hours) / step_hours, 0, None))
              for m in range(n_bins)]
    return float(np.argmax(binned) * step_hours)


def lagged(x: np.ndarray, delay_h: int, tau_h: float) -> np.ndarray:
    """Causal convolution of a driver with the lag kernel (edge-padded to avoid start-up dips)."""
    kernel = lag_kernel(delay_h, tau_h)
    padded = np.concatenate([np.full(len(kernel), x[0]), x])
    return np.convolve(padded, kernel, mode="full")[len(kernel) : len(kernel) + len(x)]


def play_operator(x: np.ndarray, width: float) -> np.ndarray:
    """Backlash (play) hysteresis: output only follows the input once the gap is closed."""
    if width <= 0:
        return x
    out = np.empty_like(x)
    half = width / 2
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = min(max(out[i - 1], x[i] - half), x[i] + half)
    return out


def _driven(resp: Response | None, driver: np.ndarray) -> np.ndarray:
    if resp is None:
        return np.zeros_like(driver)
    loaded = lagged(driver, resp.delay_h, resp.tau_h)
    return resp.gain * play_operator(loaded, resp.play_width)


def respond(spec: SensorSpec, drivers: Drivers) -> np.ndarray:
    """Noise-free physical response of one instrument to the drivers."""
    if spec.role == "driver":
        raise ValueError("driver instruments are read directly from the drivers")
    hours = np.arange(len(drivers.index), dtype=float)
    value = (spec.base
             + _driven(spec.reservoir, drivers.reservoir - RESERVOIR_REFERENCE)
             + _driven(spec.rainfall, drivers.rainfall)
             + _driven(spec.temperature, drivers.air_temp - TEMPERATURE_REFERENCE)
             + spec.creep_per_day * hours / 24)
    return value


# ----------------------------------------------------------------------------------------
# Catalogue. Gains are chosen so each instrument's signal-to-noise ratio is realistic.
# ----------------------------------------------------------------------------------------
W = WATER_UNIT_WEIGHT

SENSORS: dict[str, SensorSpec] = {spec.sensor_id: spec for spec in [
    # --- drivers ---
    SensorSpec("RG-01", "rain_gauge", "mm/h", "Tipping-bucket rain gauge at the crest",
               role="driver"),
    SensorSpec("RL-01", "reservoir_level", "m", "Reservoir level radar at the intake tower",
               role="driver"),
    SensorSpec("AT-01", "air_temperature", "degC", "Air temperature at the crest weather station",
               role="driver"),

    # --- piezometers (pore water pressure). Response slows with distance from the reservoir.
    SensorSpec("PZ-01", "piezometer", "kPa", "Upstream shell, close to the reservoir",
               base=200.0, noise=0.6,
               reservoir=Response(0.9 * W, delay_h=6, tau_h=12),
               rainfall=Response(0.15, delay_h=4, tau_h=12), alert_level=320.0),
    SensorSpec("PZ-02", "piezometer", "kPa", "Clay core centreline",
               base=150.0, noise=0.5,
               reservoir=Response(0.6 * W, delay_h=72, tau_h=48),
               rainfall=Response(0.10, delay_h=12, tau_h=24), alert_level=230.0),
    SensorSpec("PZ-03", "piezometer", "kPa", "Downstream shell above the toe drain",
               base=60.0, noise=0.4,
               reservoir=Response(0.25 * W, delay_h=240, tau_h=120),
               rainfall=Response(0.40, delay_h=18, tau_h=24), alert_level=100.0),
    SensorSpec("PZ-04", "piezometer", "kPa", "Foundation, below the core trench",
               base=240.0, noise=0.6,
               reservoir=Response(0.5 * W, delay_h=48, tau_h=72), alert_level=310.0),
    SensorSpec("PZ-05", "piezometer", "kPa", "Shallow piezometer at the downstream toe",
               base=25.0, noise=0.3,
               reservoir=Response(0.08 * W, delay_h=360, tau_h=120),
               rainfall=Response(0.60, delay_h=12, tau_h=18), alert_level=55.0),

    # --- soil moisture (volumetric water content) on the downstream face
    SensorSpec("SM-01", "soil_moisture", "%VWC", "Downstream face, 0.15 m depth",
               base=18.0, noise=0.25, rainfall=Response(1.6, delay_h=2, tau_h=30),
               temperature=Response(-0.15, delay_h=24, tau_h=48), limits=(5.0, 46.0)),
    SensorSpec("SM-02", "soil_moisture", "%VWC", "Downstream face, 0.60 m depth",
               base=24.0, noise=0.2, rainfall=Response(1.1, delay_h=20, tau_h=72),
               limits=(8.0, 46.0)),

    # --- seepage, deformation, joints
    SensorSpec("SW-01", "seepage_weir", "L/s", "V-notch weir collecting toe drain seepage",
               base=9.0, noise=0.15,
               reservoir=Response(0.45, delay_h=120, tau_h=96),
               rainfall=Response(0.08, delay_h=6, tau_h=12), alert_level=20.0),
    SensorSpec("IN-01", "inclinometer", "mm", "Crest inclinometer, cumulative displacement at 5 m",
               base=4.0, noise=0.04,
               reservoir=Response(0.12, delay_h=24, tau_h=72), creep_per_day=0.002,
               alert_level=15.0),
    SensorSpec("IN-02", "inclinometer", "mm",
               "Downstream slope inclinometer, cumulative displacement at 8 m",
               base=6.0, noise=0.05, rainfall=Response(0.02, delay_h=30, tau_h=72),
               creep_per_day=0.004, alert_level=20.0),
    SensorSpec("GN-01", "gnss", "mm", "Crest GNSS, downstream horizontal displacement",
               base=12.0, noise=0.6,
               reservoir=Response(0.9, delay_h=48, tau_h=96, play_width=3.0),
               creep_per_day=0.006, alert_level=40.0),
    SensorSpec("CM-01", "joint_meter", "mm", "Spillway training-wall joint opening",
               base=3.0, noise=0.02,
               temperature=Response(-0.06, delay_h=12, tau_h=36, play_width=1.5),
               alert_level=6.0),
]}
