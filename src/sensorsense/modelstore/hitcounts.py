"""Persisted model-store counters (hits / misses / forced refits per asset).

Hot path: ``add`` only bumps an in-process delta under a short lock. Deltas are written to
``model_store_counter`` (migration 0006) in batches, as atomic in-place increments
(``hits = hits + :n``), so several processes can add to the same row without a
read-modify-write race. A batch is written

- in a background thread once ``FLUSH_EVERY_N`` events or ``FLUSH_EVERY_S`` seconds have
  accumulated (one flusher at a time; a request never waits for it),
- synchronously before every read (``get`` / ``hit_ratio`` / the API summary),
- at interpreter exit and when the gateway stops (``flush``).

A failed write puts the deltas back, so nothing is lost while the database is busy.
"""

from __future__ import annotations

import atexit
import logging
import threading
import time
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from ..db import session_scope
from ..db.models import ModelStoreCounterRow as Row

log = logging.getLogger("sensorsense.modelstore")

FIELDS = ("hits", "misses", "refits")
FLUSH_EVERY_N = 64
FLUSH_EVERY_S = 5.0


def _zero() -> dict[str, int]:
    return dict.fromkeys(FIELDS, 0)


def _aware(t: datetime | None) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=UTC))


class Counters:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._pending: dict[str, dict[str, int]] = {}
        self._n = 0
        self._last = time.monotonic()
        self.writes = 0                     # batches written (tests / diagnostics)

    # ------------------------------------------------------------------ hot path
    def add(self, asset_id: str, what: str, n: int = 1) -> None:
        if what not in FIELDS:
            raise ValueError(f"unknown counter {what!r}")
        with self.lock:
            d = self._pending.setdefault(asset_id, _zero())
            d[what] += n
            self._n += n
            due = self._n >= FLUSH_EVERY_N or time.monotonic() - self._last >= FLUSH_EVERY_S
        if due and not self._flush_lock.locked():
            threading.Thread(target=self.flush, kwargs={"blocking": False},
                             name="modelstore-counters", daemon=True).start()

    # ------------------------------------------------------------------ persistence
    def _take(self) -> dict[str, dict[str, int]]:
        with self.lock:
            batch, self._pending, self._n = self._pending, {}, 0
            self._last = time.monotonic()
        return {a: d for a, d in batch.items() if any(d.values())}

    def _put_back(self, batch: dict[str, dict[str, int]]) -> None:
        with self.lock:
            for a, d in batch.items():
                p = self._pending.setdefault(a, _zero())
                for k, v in d.items():
                    p[k] += v
                    self._n += v

    @staticmethod
    def _write(batch: dict[str, dict[str, int]]) -> None:
        now = datetime.now(UTC)
        with session_scope() as session:
            for aid, d in batch.items():
                res = session.execute(sa.update(Row).where(Row.asset_id == aid).values(
                    hits=Row.hits + d["hits"], misses=Row.misses + d["misses"],
                    refits=Row.refits + d["refits"], updated_at=now))
                if not res.rowcount:
                    session.add(Row(asset_id=aid, since=now, updated_at=now, **d))
                    session.flush()

    def flush(self, blocking: bool = True) -> bool:
        """Write the pending deltas. False when another flush is running (non-blocking) or
        the write failed (the deltas are kept for the next one)."""
        if not self._flush_lock.acquire(blocking=blocking):
            return False
        try:
            batch = self._take()
            if not batch:
                return True
            for attempt in range(2):
                try:
                    self._write(batch)
                    self.writes += 1
                    return True
                except IntegrityError:      # another process inserted the row first: update
                    if attempt == 1:
                        break
                except Exception:
                    log.debug("model-store counters not written", exc_info=True)
                    break
            self._put_back(batch)
            return False
        finally:
            self._flush_lock.release()

    # ------------------------------------------------------------------ reads
    def get(self, asset_id: str) -> dict:
        """{hits, misses, refits, since} persisted for the asset (pending deltas included)."""
        self.flush()
        out: dict = {**_zero(), "since": None}
        try:
            with session_scope() as session:
                row = session.get(Row, asset_id)
                if row is not None:
                    out.update(hits=int(row.hits or 0), misses=int(row.misses or 0),
                               refits=int(row.refits or 0), since=_aware(row.since))
        except Exception:
            log.debug("model-store counters not readable", exc_info=True)
        with self.lock:                     # whatever could not be written yet
            for k, v in self._pending.get(asset_id, {}).items():
                out[k] += v
        return out

    def reset(self, asset_id: str | None = None) -> None:
        """Forget the counters of one asset (or all): pending deltas and the persisted row."""
        with self._flush_lock:
            with self.lock:
                if asset_id is None:
                    self._pending.clear()
                    self._n = 0
                else:
                    self._n -= sum(self._pending.pop(asset_id, {}).values())
            try:
                with session_scope() as session:
                    q = sa.delete(Row)
                    if asset_id is not None:
                        q = q.where(Row.asset_id == asset_id)
                    session.execute(q)
            except Exception:
                log.debug("model-store counters not reset", exc_info=True)

    def forget_process_state(self) -> None:
        """Tests: drop unwritten deltas (what a crash would lose) - simulates a restart."""
        with self.lock:
            self._pending.clear()
            self._n = 0


counters = Counters()


def hit_ratio(asset_id: str) -> float | None:
    """Share of model loads served from the store (persisted; None before any load)."""
    c = counters.get(asset_id)
    n = c["hits"] + c["misses"]
    return None if n == 0 else round(c["hits"] / n, 4)


@atexit.register
def _flush_at_exit() -> None:
    try:
        counters.flush()
    except Exception:  # the engine may already be gone
        pass
