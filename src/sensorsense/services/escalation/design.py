"""The design signal: TARP level, envelope position and crossings of one instrument.

Evaluation is ml-engineer's ``analytics.tarp.evaluate_sensor`` (the only TARP evaluator) with the
plan and envelope read from the database. Results are memoised on the asset's accessor (one per
data version) under the plan version and envelope stamp, so plan / envelope edits and data writes
both invalidate them. If the evaluation fails the design signal is reported as unavailable (level
None) and the error is logged; escalations are never raised from a failed evaluation.

The design signal is never merged with the statistical one (``Health.status``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pandas as pd

from ...analytics import tarp
from ...analytics.accessor import AssetData
from ...contracts import schemas as s

log = logging.getLogger("sensorsense.escalation")
MAX_CROSSINGS_IN_HEALTH = 20
ENGINE = "analytics.tarp"


def _aware(t) -> datetime | None:
    if t is None:
        return None
    ts = pd.Timestamp(t)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.to_pydatetime()


def _result(r: dict | None) -> dict:
    st = dict((r or {}).get("status") or {})
    return {"level": st.get("level"), "rank_now": st.get("rank"), "since": st.get("since"),
            "crossings": list(st.get("crossings") or []),
            "envelope": st.get("envelope") or "none",
            "envelope_margin": st.get("envelope_margin"),
            "levels": list(st.get("levels") or [])}


def evaluate(ad: AssetData, code: str, plan: dict | None, envelope: dict | None,
             stamp: tuple) -> dict:
    """Memoised evaluation (see module doc). ``stamp`` = repository.design_stamp.

    Returns ``level, rank_now, since, crossings, envelope, envelope_margin, levels, last_ts,
    engine`` (``last_ts``: the last reading evaluated, naive UTC, or None; ``engine`` is
    ``"unavailable"`` when the evaluation failed)."""
    def build() -> dict:
        frame = ad.get_series(code)
        last = frame["timestamp"].iloc[-1] if len(frame) else None
        try:
            r = tarp.evaluate_sensor(ad, code, plan, envelope)
        except Exception:
            log.exception("TARP evaluation failed for %s/%s", ad.asset_id, code)
            return {**_result(None), "last_ts": last, "engine": "unavailable"}
        return {**_result(r), "last_ts": last, "engine": ENGINE}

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
