"""Write imported readings into existing instruments through the sensors service."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..analytics.accessor import clean_frame
from ..contracts import schemas as s
from ..services.sensors import service as sensors

BATCH = 10_000


def ingest_frame(asset_id: str, code: str, df: pd.DataFrame) -> int:
    """Upsert a ``timestamp,value`` frame into an existing instrument (``BATCH`` per request).
    Returns the number of readings inserted or updated."""
    df = clean_frame(df)
    total = 0
    for i in range(0, len(df), BATCH):
        chunk = df.iloc[i:i + BATCH]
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
