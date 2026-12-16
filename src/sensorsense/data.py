"""Sensor data access.

Data lives in the database (``sensorsense.db``) and is read per asset through an
``analytics.accessor.AssetData``:

    from sensorsense import data
    ad = data.asset_data("demo-dam")            # from the database, cached per data version
    ad = data.from_generated(template.generate(...))   # straight from a scenario template

Real data is ingested with ``POST /api/v1/assets/{asset_id}/sensors/{code}/readings`` (or
``load_csv_dir`` below for a folder of ``<CODE>.csv`` files with ``timestamp,value``).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .analytics.accessor import AssetData, SensorInfo, TruthEvent, clean_frame

__all__ = ["AssetData", "SensorInfo", "TruthEvent", "asset_data", "from_generated",
           "ingest_frame", "load_csv_dir"]


def asset_data(asset_id: str) -> AssetData:
    from .services.sensors.service import load_asset_data

    return load_asset_data(asset_id)


def from_generated(gen, asset_id: str = "generated") -> AssetData:
    return AssetData.from_generated(gen, asset_id)


def ingest_frame(asset_id: str, code: str, df: pd.DataFrame) -> int:
    """Upsert a ``timestamp,value`` frame into an existing instrument (10 000 per batch).
    Returns the number of readings inserted or updated."""
    from .contracts import schemas as s
    from .services.sensors import service as sensors

    df = clean_frame(df)
    total = 0
    for i in range(0, len(df), 10_000):
        chunk = df.iloc[i:i + 10_000]
        batch = s.ReadingBatch(readings=[
            s.Reading(timestamp=t.to_pydatetime(), value=float(v))
            for t, v in zip(chunk["timestamp"], chunk["value"], strict=True)])
        res = sensors.ingest_readings(asset_id, code, batch)
        total += res.inserted + res.updated
    return total


def load_csv_dir(asset_id: str, folder: str | Path) -> dict[str, int]:
    """Upsert ``<CODE>.csv`` files (``timestamp,value``) into existing instruments."""
    return {path.stem.upper(): ingest_frame(asset_id, path.stem.upper(), pd.read_csv(path))
            for path in sorted(Path(folder).glob("*.csv"))}
