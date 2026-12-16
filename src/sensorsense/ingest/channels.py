"""The common output of every adapter: one instrument channel with its readings."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from ..contracts.catalog import SENSOR_KINDS


@dataclass
class Channel:
    kind: str                            # a SENSOR_KINDS key, e.g. water_level, strain_gauge
    series: pd.Series                    # tz-naive UTC index, values in the kind's unit
    code: str | None = None              # None -> assigned by the server from the kind prefix
    description: str = ""
    zone: str = ""
    position: tuple[float, float, float] | None = None
    notes: list[str] = field(default_factory=list)   # provenance: source column, conversions

    def __post_init__(self) -> None:
        if self.kind not in SENSOR_KINDS:
            raise ValueError(f"unknown sensor kind '{self.kind}'")


def to_hourly(series: pd.Series, kind: str) -> pd.Series:
    """Readings at most hourly. Finer data is averaged per hour (rainfall: summed, so the
    value is mm in that hour = mm/h). Coarser data is kept; rainfall totals per interval are
    divided by the interval in hours to give the kind's unit (mm/h)."""
    s = series.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if len(s) < 2:
        return s
    step_h = float(s.index.to_series().diff().median() / pd.Timedelta(hours=1))
    rain = kind == "rain_gauge"
    if step_h < 1.0:
        g = s.resample("h")
        return (g.sum(min_count=1) if rain else g.mean()).dropna()
    return s / step_h if rain else s
