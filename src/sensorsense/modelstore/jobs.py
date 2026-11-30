"""Background refit jobs: at most one per asset at a time.

``submit(asset_id, kinds, reason)`` queues a refit on a small thread pool and returns
immediately; a second submit for an asset whose job is still queued or running is not queued
(the caller reports that). The work itself is done by a runner registered by the analytics
service (``set_runner``): it fits the requested kinds through a store in "force" mode,
invalidates the dependent results caches and warms them again.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime

log = logging.getLogger("sensorsense.modelstore.jobs")

Runner = Callable[[str, list[str], str], dict]


@dataclass
class Job:
    asset_id: str
    kinds: list[str]
    reason: str
    queued_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    stale_code: str = "manual"     # stale_reason of the artifacts this job will replace
    result: dict | None = None
    error: str | None = None
    future: Future | None = None

    @property
    def done(self) -> bool:
        return self.finished_at is not None


_lock = threading.Lock()
_jobs: dict[str, Job] = {}          # latest job per asset
_runner: Runner | None = None
_executor: ThreadPoolExecutor | None = None


def set_runner(fn: Runner | None) -> None:
    global _runner
    _runner = fn


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            n = max(1, int(os.getenv("SENSORSENSE_RETRAIN_WORKERS", "1")))
            _executor = ThreadPoolExecutor(max_workers=n, thread_name_prefix="retrain")
        return _executor


def running(asset_id: str) -> Job | None:
    with _lock:
        j = _jobs.get(asset_id)
        return j if j is not None and not j.done else None


def retrain_code(asset_id: str, kind: str) -> str | None:
    """stale_reason of the pending job's artifacts of ``kind`` (None without such a job)."""
    j = running(asset_id)
    return j.stale_code if j is not None and kind in j.kinds else None


def last(asset_id: str) -> Job | None:
    with _lock:
        return _jobs.get(asset_id)


_local = threading.local()


def in_job() -> bool:
    """True inside a refit job (its cache writes are allowed while the job is running)."""
    return bool(getattr(_local, "active", False))


def _run(job: Job) -> None:
    job.started_at = datetime.now(UTC)
    _local.active = True
    try:
        if _runner is None:
            raise RuntimeError("no refit runner registered")
        job.result = _runner(job.asset_id, job.kinds, job.reason)
        log.info("refit of %s (%s, %s) done: %s", job.asset_id, ",".join(job.kinds),
                 job.reason, job.result)
    except Exception as exc:
        job.error = f"{type(exc).__name__}: {exc}"
        log.exception("refit of %s failed", job.asset_id)
    finally:
        _local.active = False
        job.finished_at = datetime.now(UTC)


def submit(asset_id: str, kinds: Iterable[str], reason: str, stale_code: str = "manual",
           on_queued: Callable[[Job], None] | None = None) -> tuple[Job, bool]:
    """(job, queued). ``queued`` is False when a job for the asset is already pending.
    ``on_queued`` runs before the job can start (e.g. to mark its artifacts stale)."""
    pool = _pool()
    with _lock:
        current = _jobs.get(asset_id)
        if current is not None and not current.done:
            return current, False
        job = _jobs[asset_id] = Job(asset_id, list(kinds), reason, stale_code=stale_code)
        if on_queued is not None:
            on_queued(job)
    job.future = pool.submit(_run, job)
    return job, True


def run_now(asset_id: str, kinds: Iterable[str], reason: str, stale_code: str = "refit_due",
            on_queued: Callable[[Job], None] | None = None) -> Job:
    """Run a refit in the calling thread (the scheduler), unless one is already pending."""
    with _lock:
        current = _jobs.get(asset_id)
        if current is not None and not current.done:
            return current
        job = _jobs[asset_id] = Job(asset_id, list(kinds), reason, stale_code=stale_code)
        if on_queued is not None:
            on_queued(job)
    _run(job)
    return job


def wait(asset_id: str, timeout: float = 120.0) -> Job | None:
    """Tests: block until the asset's current job finished."""
    j = last(asset_id)
    if j is not None and j.future is not None:
        j.future.result(timeout)
    return j


def reset() -> None:
    """Tests: forget finished jobs."""
    with _lock:
        for k in [k for k, j in _jobs.items() if j.done]:
            del _jobs[k]
