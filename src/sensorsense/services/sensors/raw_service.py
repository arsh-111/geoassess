"""v0.6 reduction layer use cases: raw-unit, manual and profile ingest, calibration
certificates, layered readings (raw | reduced) and inclinometer profiles.

Raw rows are stored as received and never rewritten by reduction. Reduced values are computed
on read from raw rows + calibrations (+ the barometer driver) by ``reduction_io`` and cached
per asset data version; every write here bumps the asset's data version, which invalidates the
accessor, the analytics caches and the model-store training-window fingerprints at once.
"""

from __future__ import annotations

import secrets
import threading
from datetime import datetime

import numpy as np
import pandas as pd

from ...analytics.accessor import clean_frame
from ...contracts import schemas as s
from ...contracts.catalog import SENSOR_KINDS
from ...db import session_scope
from ...db.models import CalibrationRow, Sensor
from ..assets import service as assets
from ..common.errors import Conflict, Invalid, NotFound
from . import raw_repository as raw_repo
from . import reduction_io as rio
from . import repository as repo

BAROMETER_KIND = "barometer"


def data_type(kind: str) -> str:
    return SENSOR_KINDS.get(kind, {}).get("data_type", "scalar")


def _sec(dt) -> int:
    t = pd.Timestamp(dt)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return int(t.timestamp())


def _naive(dt) -> pd.Timestamp | None:
    if dt is None:
        return None
    t = pd.Timestamp(dt)
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t


def _aware(dt) -> datetime | None:
    if dt is None:
        return None
    t = pd.Timestamp(dt)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.to_pydatetime()


def _sensor(session, asset_id: str, code: str) -> Sensor:
    assets.get_or_404(session, asset_id)
    row = repo.get(session, asset_id, code.upper())
    if row is None:
        raise NotFound(f"sensor '{code}' not found on asset '{asset_id}'")
    return row


def _require(row: Sensor, *types: str, hint: str) -> None:
    dt = data_type(row.kind)
    if dt not in types:
        raise Invalid(f"{row.code} is a {row.kind} instrument (data_type '{dt}'); {hint}")


def _last_wins(ts: np.ndarray) -> np.ndarray:
    """Indices keeping the last occurrence of each timestamp."""
    _, idx = np.unique(ts[::-1], return_index=True)
    return np.sort(len(ts) - 1 - idx)


# =========================================================================== ingest
def ingest_raw(asset_id: str, code: str, batch: s.RawUnitBatch) -> s.IngestResult:
    records = []
    for i, r in enumerate(batch.readings):
        if r.frequency_hz is None and r.digits is None:
            raise Invalid(f"readings[{i}]: give frequency_hz or digits")
        vals = [v for v in (r.frequency_hz, r.digits, r.temperature_c) if v is not None]
        if not all(np.isfinite(vals)):
            raise Invalid(f"readings[{i}]: values must be finite numbers")
        records.append({"digits": r.digits, "frequency_hz": r.frequency_hz,
                        "temperature_c": r.temperature_c, "reader_id": r.reader_id,
                        "probe_serial": r.probe_serial, "notes": r.notes,
                        "manual": bool(r.manual)})
    ts = np.array([_sec(r.timestamp) for r in batch.readings], dtype=np.int64)
    keep = _last_wins(ts)
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        _require(row, "vibrating_wire",
                 hint="raw units (frequency/digits) are only accepted for vibrating-wire "
                      "instruments; use POST .../readings for engineering values")
        ins, upd = raw_repo.upsert_raw_units(session, row.id, ts[keep],
                                             [records[i] for i in keep])
        assets.bump_version(session, asset_id)
    return s.IngestResult(inserted=ins, updated=upd)


def ingest_manual(asset_id: str, code: str, batch: s.ManualBatch) -> s.IngestResult:
    values = np.array([float(r.value) for r in batch.readings])
    if not np.isfinite(values).all():
        raise Invalid("reading values must be finite numbers")
    ts = np.array([_sec(r.timestamp) for r in batch.readings], dtype=np.int64)
    keep = _last_wins(ts)
    meta = [{"reader_id": r.reader_id, "probe_serial": r.probe_serial, "notes": r.notes}
            for r in batch.readings]
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        _require(row, "scalar",
                 hint="hand-taken raw units go to POST .../readings/raw with manual=true and "
                      "profile surveys to POST .../readings/profile")
        ins, upd = repo.upsert(session, row.id, ts[keep], values[keep])
        raw_repo.upsert_reading_meta(session, row.id, ts[keep], [meta[i] for i in keep])
        assets.bump_version(session, asset_id)
    return s.IngestResult(inserted=ins, updated=upd)


def _check_survey(i: int, sv: s.ProfileSurvey) -> None:
    n = len(sv.depths)
    bad = [name for name in ("a0", "a180", "b0", "b180") if len(getattr(sv, name)) != n]
    if bad:
        raise Invalid(f"surveys[{i}]: {', '.join(bad)} must have one value per depth "
                      f"({n} depths)")
    arr = np.array([sv.depths, sv.a0, sv.a180, sv.b0, sv.b180], dtype=float)
    if not np.isfinite(arr).all():
        raise Invalid(f"surveys[{i}]: depths and readings must be finite numbers")
    if np.any(np.diff(arr[0]) <= 0):
        raise Invalid(f"surveys[{i}]: depths must be strictly ascending")
    if arr[0][0] < 0:
        raise Invalid(f"surveys[{i}]: depths are metres below the casing top (>= 0)")


def ingest_profile(asset_id: str, code: str, batch: s.ProfileBatch) -> s.IngestResult:
    for i, sv in enumerate(batch.surveys):
        _check_survey(i, sv)
    by_ts: dict[int, dict] = {}
    for sv in batch.surveys:
        by_ts[_sec(sv.timestamp)] = {
            "ts": _sec(sv.timestamp), "probe_serial": sv.probe_serial,
            "reader_id": sv.reader_id, "notes": sv.notes,
            "depths": [float(x) for x in sv.depths], "a0": [float(x) for x in sv.a0],
            "a180": [float(x) for x in sv.a180], "b0": [float(x) for x in sv.b0],
            "b180": [float(x) for x in sv.b180]}
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        _require(row, "profile",
                 hint="profile surveys are only accepted for traversing-inclinometer "
                      "(inclinometer_profile) instruments")
        ins, upd = raw_repo.upsert_surveys(session, row.id, list(by_ts.values()))
        assets.bump_version(session, asset_id)
    return s.IngestResult(inserted=ins, updated=upd)


# =========================================================================== calibrations
def _cal_schema(row: CalibrationRow, code: str) -> s.Calibration:
    return s.Calibration(id=row.id, sensor_code=code, serial=row.serial, method=row.method,
                         coefficients=list(row.coefficients or []),
                         zero_reading=row.zero_reading, thermal_factor=row.thermal_factor,
                         zero_temperature_c=row.zero_temperature_c,
                         zero_barometric_kpa=row.zero_barometric_kpa,
                         valid_from=_aware(row.valid_from), valid_to=_aware(row.valid_to),
                         source=row.source or "", created_at=_aware(row.created_at))


def list_calibrations(asset_id: str, code: str) -> list[s.Calibration]:
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        return [_cal_schema(c, row.code) for c in raw_repo.list_calibrations(session, row.id)]


def validate_certificate(body: s.CalibrationCreate) -> None:
    k = body.coefficients
    if not all(np.isfinite(k)):
        raise Invalid("coefficients must be finite numbers")
    if body.method == "linear":
        if len(k) != 1:
            raise Invalid("a linear certificate has exactly one coefficient [G] "
                          "(P = G * (R - R0))")
        if body.zero_reading is None:
            raise Invalid("a linear certificate needs zero_reading (R0, digits)")
    elif len(k) != 3:
        raise Invalid("a polynomial certificate has exactly three coefficients [A, B, C] "
                      "(P = A*R^2 + B*R + C)")
    if (body.thermal_factor is None) != (body.zero_temperature_c is None):
        raise Invalid("thermal correction needs both thermal_factor (K) and "
                      "zero_temperature_c (T0)")
    if body.valid_to is not None and _naive(body.valid_to) <= _naive(body.valid_from):
        raise Invalid("valid_to must be after valid_from")


def _place_certificate(existing: list[CalibrationRow], body: s.CalibrationCreate) -> None:
    """409 on overlap. One exception: when the latest certificate is open-ended and the new
    one starts after it, the old one is closed at the new valid_from (that is how a
    replacement certificate is recorded; there is no PATCH for certificates)."""
    lo, hi = _naive(body.valid_from), _naive(body.valid_to)
    for c in existing:
        c_lo, c_hi = _naive(c.valid_from), _naive(c.valid_to)
        if c_hi is None and c is existing[-1] and lo > c_lo and \
                (hi is None or hi > lo):
            continue                       # closed below if nothing else overlaps
        if lo < (c_hi if c_hi is not None else pd.Timestamp.max) and \
                c_lo < (hi if hi is not None else pd.Timestamp.max):
            raise Conflict(f"certificate validity [{lo}, {hi or 'open'}) overlaps "
                           f"certificate {c.serial} ({c.id}) valid "
                           f"[{c_lo}, {c_hi or 'open'})")
    last = existing[-1] if existing else None
    if last is not None and last.valid_to is None and lo > _naive(last.valid_from):
        last.valid_to = _aware(lo)


def add_calibration(asset_id: str, code: str, body: s.CalibrationCreate) -> s.Calibration:
    validate_certificate(body)
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        _place_certificate(raw_repo.list_calibrations(session, row.id), body)
        cal = raw_repo.add_calibration(session, _cal_row(row.id, body.model_dump()))
        assets.bump_version(session, asset_id)
        return _cal_schema(cal, row.code)


def _cal_row(sensor_id: int, d: dict) -> CalibrationRow:
    return CalibrationRow(
        id="cal-" + secrets.token_hex(6), sensor_id=sensor_id, serial=d["serial"],
        method=d["method"], coefficients=[float(x) for x in d["coefficients"]],
        zero_reading=d.get("zero_reading"), thermal_factor=d.get("thermal_factor"),
        zero_temperature_c=d.get("zero_temperature_c"),
        zero_barometric_kpa=d.get("zero_barometric_kpa"),
        valid_from=_aware(d["valid_from"]), valid_to=_aware(d.get("valid_to")),
        source=d.get("source") or "")


def barometer_users(session, asset_id: str) -> list[str]:
    """Vibrating-wire instruments of the asset with an unvented certificate (one with
    ``zero_barometric_kpa``): they need the barometer."""
    rows = [r for r in repo.list_sensors(session, asset_id)
            if data_type(r.kind) == "vibrating_wire"]
    certs = raw_repo.calibrations_of(session, [r.id for r in rows])
    return [r.code for r in rows
            if any(c.zero_barometric_kpa is not None for c in certs.get(r.id, []))]


# =========================================================================== reduction
# Reduced state of an asset at one data version: code -> Reduced (+ the raw surveys of
# profile instruments, for GET /profile).
_state_lock = threading.Lock()
_state: dict[str, tuple[int, dict]] = {}
_profiles: dict[tuple, s.InclinometerProfile] = {}
_EMPTY = pd.DataFrame({"timestamp": pd.to_datetime([]).astype("datetime64[ns]"),
                       "value": np.zeros(0)})


def reduce_asset(session, asset_id: str, rows: list[Sensor],
                 raw_frames: dict[str, pd.DataFrame], version: int) -> dict:
    """Reduce every instrument of an asset (inside the accessor load). Returns
    ``{"reduced": {code: Reduced}, "surveys": {code: [...]}, "known_changes": {code: [...]}}``
    and caches it for this data version."""
    certs_by_id = raw_repo.calibrations_of(session, [r.id for r in rows])
    with_meta = raw_repo.sensors_with_meta(session, [r.id for r in rows])
    baro_row = next((r for r in rows if r.kind == BAROMETER_KIND
                     and len(raw_frames.get(r.code, ()))), None)
    baro = raw_frames[baro_row.code] if baro_row is not None else None
    reduced: dict[str, rio.Reduced] = {}
    surveys_of: dict[str, list[dict]] = {}
    for r in rows:
        certs = rio.cert_dicts(certs_by_id.get(r.id, []))
        dt = data_type(r.kind)
        frame = raw_frames.get(r.code)
        if frame is None:
            frame = _EMPTY
        if dt == "vibrating_wire":
            raw = raw_repo.load_raw_units(session, r.id)
            reduced[r.code] = rio.reduce(r.code, dt, readings=frame, raw_units=raw,
                                         calibrations=certs, barometer=baro,
                                         barometer_code=baro_row.code if baro_row else None)
        elif dt == "profile":
            surveys = rio.survey_dicts(raw_repo.load_surveys(session, r.id))
            surveys_of[r.code] = surveys
            reduced[r.code] = rio.reduce(r.code, dt, readings=frame, surveys=surveys,
                                         calibrations=certs)
        else:
            meta = raw_repo.load_reading_meta(session, r.id) if r.id in with_meta else None
            if meta is None or not len(meta):
                # plain logger instrument: the stored frame as is (identity), like
                # AssetData.from_generated, which leaves such instruments untouched
                reduced[r.code] = rio.Reduced(frame, rio.identity(r.code), plain=True)
                continue
            # hand-taken readings (rows with reading_meta) are kept apart from the logger
            # series: identity on the logger part, the manual part gives audit + known
            # changes; a manual-only instrument is resampled with a gap mask
            is_manual = frame["timestamp"].isin(meta["timestamp"]).to_numpy()
            manual = meta.merge(frame, on="timestamp", how="inner")
            logger = frame[~is_manual].reset_index(drop=True)
            reduced[r.code] = rio.reduce(r.code, dt, readings=logger, manual=manual,
                                         calibrations=certs)
    state = {"reduced": reduced, "surveys": surveys_of,
             "known_changes": {c: red.known_changes for c, red in reduced.items()
                               if red.known_changes}}
    with _state_lock:
        _state[asset_id] = (version, state)
        for key in [k for k in _profiles if k[0] == asset_id and k[1] != version]:
            _profiles.pop(key, None)
    return state


def reduced_state(asset_id: str) -> dict:
    from . import service as sensors

    ad = sensors.load_asset_data(asset_id)
    with _state_lock:
        hit = _state.get(asset_id)
    if hit is not None and hit[0] == ad.version:
        return hit[1]
    sensors.forget(asset_id)                 # accessor cached without its state: reload
    sensors.load_asset_data(asset_id)
    with _state_lock:
        return _state[asset_id][1]


def forget(asset_id: str | None = None) -> None:
    with _state_lock:
        if asset_id is None:
            _state.clear()
            _profiles.clear()
        else:
            _state.pop(asset_id, None)
            for key in [k for k in _profiles if k[0] == asset_id]:
                _profiles.pop(key, None)


# =========================================================================== reads
def _raw_frame(session, row: Sensor, dt: str) -> tuple[pd.DataFrame, str, dict]:
    if dt == "profile":
        raise Invalid(f"{row.code} is a traversing-inclinometer profile: its raw data are "
                      "surveys (depth x A0/A180/B0/B180), not a time series; use GET "
                      ".../profile for the reduced profile, or layer=reduced for the derived "
                      "displacement series")
    raw = raw_repo.load_raw_units(session, row.id) if dt == "vibrating_wire" else None
    if raw is not None and len(raw):
        from ...reduction.vibrating_wire import digits_from_frequency

        d = raw["digits"].to_numpy(dtype=float)
        d = np.where(np.isnan(d), digits_from_frequency(raw["frequency_hz"].to_numpy(float)), d)
        return (pd.DataFrame({"timestamp": raw["timestamp"], "value": d}), "digits",
                {"quantity": "digits", "digits": "f^2/1000 where only the frequency was stored",
                 "manual_readings": int(raw["manual"].sum())})
    data = repo.load(session, [row.id])[row.id]
    frame = pd.DataFrame({"timestamp": pd.to_datetime(data[0], unit="s"), "value": data[1]})
    return frame, row.unit, {"quantity": "value", "manual_readings":
                             len(raw_repo.load_reading_meta(session, row.id))}


def get_readings(asset_id: str, info, freq: str, t0, t1, layer: str) -> s.Series:
    """``info`` is the accessor SensorInfo of an existing sensor."""
    with session_scope() as session:
        row = _sensor(session, asset_id, info.code)
        if layer == "raw":
            frame, unit, params = _raw_frame(session, row, data_type(row.kind))
    if layer == "raw":
        prov = rio.raw_provenance(row.code, {**params, "freq": freq}, [])
        return s.Series(**rio.to_series(row.code, unit, row.kind, frame, freq, "raw", prov,
                                        None, t0, t1))

    red = reduced_state(asset_id)["reduced"].get(row.code)
    frame = red.frame if red is not None else _EMPTY
    prov = dict(red.provenance) if red is not None else None
    if red is not None and red.known_changes:
        noted = " ".join(prov.get("notes", []))
        prov["notes"] = list(prov.get("notes", [])) + [
            f"known instrument change at {pd.Timestamp(c['timestamp']).isoformat()}: "
            f"{c.get('description', c.get('kind'))}" for c in red.known_changes
            if c.get("description", "") not in noted]
    out = rio.to_series(row.code, row.unit, row.kind, frame, freq, "reduced", prov,
                        red.gaps if red is not None else None, t0, t1)
    if freq == "D" and row.role != "driver" and out["timestamps"]:
        from ..analytics import service as analytics

        try:
            exp = analytics.expected_series(asset_id, row.code)
        except Exception:
            exp = None
        if exp is not None:
            idx = pd.DatetimeIndex([_naive(t) for t in out["timestamps"]])
            out["expected"] = [None if not np.isfinite(v) else round(float(v), 4)
                               for v in exp.reindex(idx).to_numpy(dtype=float)]
    return s.Series(**out)


def get_profile(asset_id: str, code: str, max_surveys: int, t0, t1) -> s.InclinometerProfile:
    from ...reduction import inclinometer
    from . import service as sensors

    if not 1 <= int(max_surveys) <= 500:
        raise Invalid("max_surveys must be between 1 and 500")
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        _require(row, "profile", hint="GET .../profile is only available for traversing-"
                 "inclinometer (inclinometer_profile) instruments")
        code = row.code
    state = reduced_state(asset_id)
    surveys = state["surveys"].get(code) or []
    if not surveys:
        raise Invalid(f"{code} has no surveys yet; POST them to .../readings/profile")
    key = (asset_id, sensors.load_asset_data(asset_id).version, code, t0, t1, int(max_surveys))
    with _state_lock:
        hit = _profiles.get(key)
    if hit is not None:
        return hit
    try:
        prof = inclinometer.reduce_profile(code, surveys, start=t0, end=t1,
                                           max_surveys=int(max_surveys))
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    if not prof["surveys"]:
        raise Invalid("no survey in the requested window")
    out = s.InclinometerProfile.model_validate(prof)
    with _state_lock:
        if len(_profiles) > 64:
            _profiles.clear()
        _profiles[key] = out
    return out


def latest_reduced(asset_id: str, code: str) -> tuple[int, float] | None:
    red = reduced_state(asset_id)["reduced"].get(code)
    if red is None or red.frame.empty:
        return None
    last = red.frame.iloc[-1]
    return int(pd.Timestamp(last["timestamp"]).timestamp()), float(last["value"])


# =========================================================================== seeding
def persist_generated_extras(session, asset_id: str, gen) -> int:
    """Store the v0.6 fields of a GeneratedAsset (profile surveys, raw units, calibrations,
    manual readings) inside the caller's transaction. Returns the number of raw rows."""
    by_code = {r.code: r for r in repo.list_sensors(session, asset_id)}
    n = 0

    def sensor(code: str) -> Sensor | None:
        return by_code.get(code)

    for code, certs in (getattr(gen, "calibrations", None) or {}).items():
        row = sensor(code)
        if row is None:
            continue
        placed: list[CalibrationRow] = []
        for d in sorted(certs, key=lambda c: pd.Timestamp(c["valid_from"])):
            body = s.CalibrationCreate.model_validate(d)
            validate_certificate(body)
            _place_certificate(placed, body)
            placed.append(raw_repo.add_calibration(session, _cal_row(row.id, body.model_dump())))
    for code, surveys in (getattr(gen, "profile_surveys", None) or {}).items():
        row = sensor(code)
        if row is None or not surveys:
            continue
        batch = s.ProfileBatch.model_validate({"surveys": surveys})
        for i, sv in enumerate(batch.surveys):
            _check_survey(i, sv)
        recs = {_sec(sv.timestamp): {"ts": _sec(sv.timestamp), "probe_serial": sv.probe_serial,
                                     "reader_id": sv.reader_id, "notes": sv.notes,
                                     "depths": sv.depths, "a0": sv.a0, "a180": sv.a180,
                                     "b0": sv.b0, "b180": sv.b180} for sv in batch.surveys}
        n += sum(raw_repo.upsert_surveys(session, row.id, list(recs.values())))
    for code, df in (getattr(gen, "raw_units", None) or {}).items():
        row = sensor(code)
        if row is None or df is None or not len(df):
            continue
        df = df.copy()
        ts = _seconds(df["timestamp"])
        recs = [{"digits": _num(df, "digits", i), "frequency_hz": _num(df, "frequency_hz", i),
                 "temperature_c": _num(df, "temperature_c", i),
                 "reader_id": _str(df, "reader_id", i), "probe_serial": _str(df, "probe_serial", i),
                 "notes": _str(df, "notes", i),
                 "manual": bool(df["manual"].iloc[i]) if "manual" in df else False}
                for i in range(len(df))]
        keep = _last_wins(ts)
        n += sum(raw_repo.upsert_raw_units(session, row.id, ts[keep], [recs[i] for i in keep]))
    for code, df in (getattr(gen, "manual_readings", None) or {}).items():
        row = sensor(code)
        if row is None or df is None or not len(df):
            continue
        vals = clean_frame(df[["timestamp", "value"]])
        df = df.assign(_ts=_seconds(df["timestamp"]))
        df = df[np.isfinite(pd.to_numeric(df["value"], errors="coerce"))]
        ts = df["_ts"].to_numpy(np.int64)
        keep = _last_wins(ts)
        repo.upsert(session, row.id, _seconds(vals["timestamp"]), vals["value"].to_numpy())
        raw_repo.upsert_reading_meta(session, row.id, ts[keep], [
            {"reader_id": _str(df, "reader_id", i) or "unknown",
             "probe_serial": _str(df, "probe_serial", i), "notes": _str(df, "notes", i)}
            for i in keep])
        n += len(keep)
    return n


def _seconds(ts) -> np.ndarray:
    idx = pd.DatetimeIndex(pd.to_datetime(ts, utc=True))
    return idx.tz_localize(None).values.astype("datetime64[s]").astype(np.int64)


def _num(df: pd.DataFrame, col: str, i: int) -> float | None:
    if col not in df:
        return None
    v = df[col].iloc[i]
    return None if v is None or pd.isna(v) else float(v)


def _str(df: pd.DataFrame, col: str, i: int) -> str | None:
    if col not in df:
        return None
    v = df[col].iloc[i]
    return None if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v)


def list_manual(asset_id: str, code: str, t0=None, t1=None) -> list[s.ManualReading]:
    """Hand-taken scalar readings with their audit fields, oldest first (R-frontend-2; routed
    once the contract has the operation)."""
    with session_scope() as session:
        row = _sensor(session, asset_id, code)
        meta = raw_repo.load_reading_meta(session, row.id)
        data = repo.load(session, [row.id])[row.id]
    vals = pd.DataFrame({"timestamp": pd.to_datetime(data[0], unit="s"), "value": data[1]})
    df = meta.merge(vals, on="timestamp", how="inner")
    if t0 is not None:
        df = df[df["timestamp"] >= t0]
    if t1 is not None:
        df = df[df["timestamp"] <= t1]
    df = df.reset_index(drop=True)
    return [s.ManualReading(timestamp=_aware(df["timestamp"].iloc[i]),
                            value=float(df["value"].iloc[i]),
                            reader_id=_str(df, "reader_id", i) or "unknown",
                            probe_serial=_str(df, "probe_serial", i),
                            notes=_str(df, "notes", i)) for i in range(len(df))]
