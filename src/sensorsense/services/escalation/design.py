"""The design signal: TARP level, envelope position and crossings of one instrument.

Evaluation uses ml-engineer's ``analytics.tarp.evaluate_sensor`` (interface-ready 2026-12-01)
with the plan and envelope read from the database; if that module is missing or fails, the
backend's own pure fallback (``evaluate.py``, same rules) is used. Results are memoised on the
asset's accessor (one per data version) under the plan version and envelope stamp, so plan /
envelope edits and data writes both invalidate them.

The design signal is never merged with the statistical one (``Health.status``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pandas as pd

from ...analytics import quality
from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from . import evaluate as fallback

log = logging.getLogger("sensorsense.escalation")
MAX_CROSSINGS_IN_HEALTH = 20

try:  # published by ml-engineer (v0.6 Phase 2)
    from ...analytics import tarp as _ml_tarp
except ImportError:  # pragma: no cover - only without the ML module
    _ml_tarp = None
_use_ml = True


def use_ml(flag: bool) -> None:
    """Tests: force the fallback evaluator (False) or the ML one (True, when available)."""
    global _use_ml
    _use_ml = bool(flag)


def _ml_evaluate():
    if not _use_ml or _ml_tarp is None:
        return None
    return getattr(_ml_tarp, "evaluate_sensor", None)


def engine_name() -> str:
    return "analytics.tarp" if _ml_evaluate() is not None else "backend fallback"


def _aware(t) -> datetime | None:
    if t is None:
        return None
    ts = pd.Timestamp(t)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.to_pydatetime()


def _faulty(ad: AssetData, code: str) -> list:
    try:
        return [pd.Timestamp(sp["timestamp"]) for sp in quality.find_spikes(ad.get_series(code))]
    except Exception:  # quality flags are a caveat only; never block the evaluation
        log.exception("quality flags of %s/%s failed", ad.asset_id, code)
        return []


def _load(ad: AssetData, envelope: dict | None) -> pd.Series | None:
    if not envelope or envelope.get("basis") != "load":
        return None
    driver = envelope.get("load_driver")
    if not driver or driver not in ad.driver_sensors:
        return None
    return ad.driver_series(driver, "h")


def _from_ml(r: dict | None, plan: dict | None) -> dict:
    st = dict((r or {}).get("status") or {})
    return {"level": st.get("level"), "rank_now": st.get("rank"), "since": st.get("since"),
            "crossings": list(st.get("crossings") or []),
            "envelope": st.get("envelope") or "none",
            "envelope_margin": st.get("envelope_margin"),
            "levels": list(st.get("levels") or [])}


def evaluate(ad: AssetData, code: str, plan: dict | None, envelope: dict | None,
             stamp: tuple) -> dict:
    """Memoised evaluation (see module doc). ``stamp`` = repository.design_stamp.

    Returns ``level, rank_now, since, crossings, envelope, envelope_margin, levels, last_ts``
    (``last_ts``: the last reading evaluated, naive UTC, or None)."""
    def build() -> dict:
        frame = ad.get_series(code)
        last = frame["timestamp"].iloc[-1] if len(frame) else None
        fn = _ml_evaluate()
        if fn is not None:
            try:
                return {**_from_ml(fn(ad, code, plan, envelope), plan), "last_ts": last,
                        "engine": "analytics.tarp"}
            except Exception:
                log.exception("analytics.tarp.evaluate_sensor failed for %s/%s; using the "
                              "fallback", ad.asset_id, code)
        r = fallback.evaluate(plan, frame, envelope=envelope, load=_load(ad, envelope),
                              faulty=_faulty(ad, code))
        return {**r, "last_ts": last, "engine": "backend fallback"}

    return ad.memo(("tarp_design", code, stamp), build)


def crossing_model(c: dict) -> s.TarpCrossing:
    return s.TarpCrossing(at=_aware(c["at"]), from_level=str(c["from_level"]),
                          to_level=str(c["to_level"]), trigger=str(c.get("trigger") or ""),
                          value=c.get("value"),
                          data_quality_caveat=bool(c.get("data_quality_caveat", False)))


def status(code: str, result: dict, since: datetime | None = None,
           max_crossings: int | None = None) -> s.TarpStatus:
    crossings = [crossing_model(c) for c in result.get("crossings") or []]
    if since is not None:
        crossings = [c for c in crossings if c.at >= since]
    if max_crossings is not None:
        crossings = crossings[-max_crossings:]
    m = result.get("envelope_margin")
    return s.TarpStatus(sensor_code=code, level=result.get("level"),
                        rank=result.get("rank_now"), since=_aware(result.get("since")),
                        envelope=result.get("envelope") or "none",
                        envelope_margin=None if m is None else round(float(m), 6),
                        crossings=crossings, levels=list(result.get("levels") or []))


def now() -> datetime:
    return datetime.now(UTC)
