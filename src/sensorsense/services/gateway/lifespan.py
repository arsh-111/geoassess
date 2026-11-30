"""Startup: migrate the database and seed the demo assets (in a background thread, so the
API answers immediately; assets appear as they are created). SENSORSENSE_SEED_DEMO=0 disables
seeding, SENSORSENSE_SEED_SYNC=1 seeds before the app starts serving. After seeding the
background evaluator (scheduler.py) re-evaluates every asset periodically
(SENSORSENSE_SCHEDULER=0 disables it)."""

from __future__ import annotations

import logging
import os
import threading
from contextlib import asynccontextmanager

from ...db import init_db
from . import scheduler

log = logging.getLogger("sensorsense.gateway")
_seed_thread: threading.Thread | None = None


def _seed() -> None:
    from ..assets import service as assets
    from ..assets import templates

    if not templates.available():
        log.warning("asset templates unavailable: demo assets not seeded")
        return
    try:
        created = assets.seed_demo_assets()
        if created:
            log.info("seeded demo assets: %s", ", ".join(created))
    except Exception:
        log.exception("demo seeding failed")


def start_seeding(sync: bool = False) -> threading.Thread | None:
    global _seed_thread
    if os.getenv("SENSORSENSE_SEED_DEMO", "1") == "0":
        return None
    if sync:
        _seed()
        return None
    if _seed_thread is None or not _seed_thread.is_alive():
        _seed_thread = threading.Thread(target=_seed, name="seed-demo", daemon=True)
        _seed_thread.start()
    return _seed_thread


@asynccontextmanager
async def lifespan(app):
    init_db()
    seeding = start_seeding(sync=os.getenv("SENSORSENSE_SEED_SYNC", "0") == "1")
    scheduler.start(wait_for=seeding)
    try:
        yield
    finally:
        scheduler.stop()
        try:                                    # persisted model-store hit/miss counters
            from ...modelstore.hitcounts import counters

            counters.flush()
        except Exception:
            log.exception("could not write the model-store counters")
