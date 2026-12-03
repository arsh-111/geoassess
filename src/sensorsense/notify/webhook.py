"""Webhook notifier: JSON POST to ``SENSORSENSE_WEBHOOK_URL`` with timeout and retry.

    SENSORSENSE_WEBHOOK_URL        http(s) endpoint (required)
    SENSORSENSE_WEBHOOK_TIMEOUT_S  per-attempt timeout (default 5)
    SENSORSENSE_WEBHOOK_RETRIES    retries after the first attempt (default 2)
    SENSORSENSE_WEBHOOK_BACKOFF_S  first backoff, doubled after each retry (default 0.5)

Retries on connection errors, timeouts and 5xx / 429 responses; a 4xx is final. Tests use a
local in-process HTTP server.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from .base import NotificationEvent, NotificationResult


class WebhookNotifier:
    name = "webhook"

    def __init__(self, url: str | None = None, timeout: float | None = None,
                 retries: int | None = None, backoff: float | None = None, sleep=time.sleep):
        env = os.environ
        self.url = (url if url is not None else env.get("SENSORSENSE_WEBHOOK_URL", "")).strip()
        self.timeout = float(timeout if timeout is not None else
                             env.get("SENSORSENSE_WEBHOOK_TIMEOUT_S", "5"))
        self.retries = max(0, int(retries if retries is not None else
                                  env.get("SENSORSENSE_WEBHOOK_RETRIES", "2")))
        self.backoff = float(backoff if backoff is not None else
                             env.get("SENSORSENSE_WEBHOOK_BACKOFF_S", "0.5"))
        self.sleep = sleep

    def _post(self, payload: bytes) -> tuple[bool, bool, str]:
        """(ok, retryable, detail) of one attempt."""
        req = urllib.request.Request(self.url, data=payload, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "SensorSense-notifier"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:  # noqa: S310
                return True, False, f"HTTP {res.status}"
        except urllib.error.HTTPError as exc:
            return False, exc.code >= 500 or exc.code == 429, f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return False, True, f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"

    def send(self, event: NotificationEvent) -> NotificationResult:
        if not self.url:
            return NotificationResult(self.name, False,
                                      "not configured: set SENSORSENSE_WEBHOOK_URL", attempts=0)
        if not self.url.lower().startswith(("http://", "https://")):
            return NotificationResult(self.name, False, "SENSORSENSE_WEBHOOK_URL must be http(s)",
                                      attempts=0)
        payload = json.dumps(event.as_json(), default=str).encode("utf-8")
        delay, detail = self.backoff, ""
        for attempt in range(1, self.retries + 2):
            ok, retryable, detail = self._post(payload)
            if ok:
                return NotificationResult(self.name, True, detail, attempts=attempt)
            if not retryable or attempt > self.retries:
                return NotificationResult(self.name, False, detail, attempts=attempt)
            self.sleep(delay)
            delay *= 2
        return NotificationResult(self.name, False, detail, attempts=self.retries + 1)
