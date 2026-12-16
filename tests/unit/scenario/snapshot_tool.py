"""Hashes of everything a generated asset contained before v0.6 Phase 2 (the TARP data).

Run ``python tests/unit/scenario/snapshot_tool.py`` only to *create* the snapshot from code that is
known-good; the test compares against the stored file."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SNAPSHOT_FILE = Path(__file__).parent / "snapshot_v06p1_seed7.json"


def frame_hash(frame: pd.DataFrame) -> str:
    """sha256[:16] over every column (timestamps as int seconds, numbers exact, text repr)."""
    m = hashlib.sha256()
    for col in frame.columns:
        m.update(str(col).encode())
        values = frame[col]
        if pd.api.types.is_datetime64_any_dtype(values):
            m.update(values.to_numpy().astype("datetime64[s]").astype(np.int64).tobytes())
        elif pd.api.types.is_numeric_dtype(values):
            m.update(values.to_numpy(dtype=float).tobytes())
        else:
            m.update(repr(values.tolist()).encode())
    return m.hexdigest()[:16]


def obj_hash(obj) -> str:
    def norm(o):
        if isinstance(o, pd.DataFrame):
            return ("frame", frame_hash(o))
        if isinstance(o, dict):
            return {str(k): norm(v) for k, v in sorted(o.items(), key=lambda kv: str(kv[0]))}
        if isinstance(o, (list, tuple)):
            return [norm(v) for v in o]
        if isinstance(o, np.ndarray):
            return norm(o.tolist())
        if isinstance(o, float):
            return repr(o)
        return str(o)
    return hashlib.sha256(json.dumps(norm(obj), sort_keys=True).encode()).hexdigest()[:16]


def asset_snapshot(asset) -> dict:
    out = {f"readings/{code}": frame_hash(frame) for code, frame in asset.readings.items()}
    out["_sensors"] = obj_hash([repr(s) for s in asset.sensors])
    out["_events"] = obj_hash([repr(e) for e in asset.events])
    out["_lags"] = obj_hash({f"{a}|{b}": v for (a, b), v in asset.true_lag_hours.items()})
    for name in ("profile_surveys", "raw_units", "calibrations", "manual_readings",
                 "reduction_truth"):
        out[f"_{name}"] = obj_hash(getattr(asset, name))
    out["_bim"] = obj_hash(asset.bim_model)
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
    from sensorsense.contracts.catalog import ASSET_TYPES
    from sensorsense.scenario.registry import get_template

    snap = {t: asset_snapshot(get_template(t).generate(name="", origin=None, seed=7))
            for t in ASSET_TYPES}
    SNAPSHOT_FILE.write_text(json.dumps(snap, indent=1, sort_keys=True) + "\n")
    print("wrote", SNAPSHOT_FILE)
