"""Self-alerting: a lightweight background evaluator started by the gateway lifespan.

Every ``SENSORSENSE_EVAL_INTERVAL_MIN`` minutes (default 15) it re-evaluates every asset
(status, behaviour, alert history) through ``analytics.alerts.evaluate_asset``. That keeps the
analytics caches warm (first page loads are fast) and logs newly raised ALERT episodes and
early warnings. ``SENSORSENSE_SCHEDULER=0`` disables it (the backend tests do).

Before evaluating an asset it refits the stored models that are due (model store: refit
cadence per kind, see ``modelstore.store.REFIT_DAYS``); a refit changes the active-models token
and so invalidates the persisted results, which the evaluation then recomputes.

Each cycle also opens live escalations for new TARP crossings (readings after each
instrument's watermark) and runs the escalation deadline check (``escalation.engine.tick``):
live escalations past their deadline move to the next role of the escalation chain. Historical
(replayed) escalations are never escalated. Due report schedules then generate their PDFs.

Results are recomputed only when an asset's data version or its active models changed (writes
and refits invalidate the cached analyses), so a quiet system costs almost nothing per cycle.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import UTC, datetime

log = logging.getLogger("sensorsense.scheduler")


def enabled() -> bool:
    return os.getenv("SENSORSENSE_SCHEDULER", "1") != "0"


def interval_s() -> float:
    return max(5.0, float(os.getenv("SENSORSENSE_EVAL_INTERVAL_MIN", "15")) * 60.0)


class Evaluator:
    def __init__(self, interval: float | None = None, initial_delay: float | None = None,
                 wait_for: threading.Thread | None = None):
        self.interval = interval if interval is not None else interval_s()
        self.initial_delay = (initial_delay if initial_delay is not None else
                              float(os.getenv("SENSORSENSE_EVAL_INITIAL_DELAY_S", "5")))
        self.wait_for = wait_for
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.seen: dict[str, set[str]] = {}       # asset -> ALERT episode / warning ids seen
        self.last_run: dict | None = None

    # ------------------------------------------------------------------ one cycle
    def run_once(self) -> dict:
        from ...db import session_scope
        from ..analytics import alerts, model_admin
        from ..assets import repository as assets_repo

        t0 = time.perf_counter()
        with session_scope() as session:
            ids = sorted(assets_repo.ids(session))
        summary: dict = {"at": datetime.now(UTC).isoformat(), "assets": {}, "new": {}}
        from ..escalation import engine as escalation

        for aid in ids:               # live TARP crossings, then escalation deadlines
            opened = escalation.process_live_safe(aid)
            if opened:
                summary.setdefault("escalations_opened", {})[aid] = opened
        try:
            escalated = escalation.tick()
            if escalated:
                summary["escalated"] = escalated
        except Exception:
            log.exception("escalation deadline check failed")
        try:
            from ..reports import service as reports

            generated = reports.run_due()
            if generated:
                summary["reports"] = generated
        except Exception:
            log.exception("scheduled reports failed")
        for aid in ids:
            if self._stop.is_set():
                break
            try:
                refitted = model_admin.refit_due(aid)   # models past their refit date
                if refitted:
                    summary.setdefault("refitted", {})[aid] = refitted
            except Exception:
                log.exception("scheduled refit of %s failed", aid)
            try:
                r = alerts.evaluate_asset(aid)
            except Exception:  # one asset must not stop the cycle
                log.exception("evaluation of %s failed", aid)
                continue
            current = set(r["active_alert_episodes"]) | set(r["warnings"])
            new = sorted(current - self.seen.get(aid, set())) if aid in self.seen else []
            self.seen[aid] = current
            if new:
                log.warning("self-alert on %s: new ALERT episode(s) / warning(s) %s", aid,
                            ", ".join(new))
                summary["new"][aid] = new
            summary["assets"][aid] = {"alert_sensors": r["alert_sensors"],
                                      "active_alert_episodes": len(r["active_alert_episodes"]),
                                      "warnings": len(r["warnings"])}
        summary["seconds"] = round(time.perf_counter() - t0, 2)
        self.last_run = summary
        try:
            with session_scope() as session:
                assets_repo.set_meta(session, "evaluator_last_run", json.dumps(summary))
        except Exception:
            log.exception("could not persist the evaluator summary")
        log.info("evaluated %d asset(s) in %.1fs", len(summary["assets"]), summary["seconds"])
        return summary

    # ------------------------------------------------------------------ thread
    def _loop(self) -> None:
        if self.wait_for is not None:
            while self.wait_for.is_alive() and not self._stop.wait(1.0):
                pass
        if self._stop.wait(self.initial_delay):
            return
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                log.exception("evaluation cycle failed")
            if self._stop.wait(self.interval):
                return

    def start(self) -> Evaluator:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="evaluator", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)


_evaluator: Evaluator | None = None


def start(wait_for: threading.Thread | None = None) -> Evaluator | None:
    global _evaluator
    if not enabled():
        return None
    if _evaluator is None:
        _evaluator = Evaluator(wait_for=wait_for)
    return _evaluator.start()


def stop() -> None:
    global _evaluator
    if _evaluator is not None:
        _evaluator.stop()
        _evaluator = None
