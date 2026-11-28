"""Analytics code fingerprint for persisted analytics caches.

Persisted results (asset status, behaviour, alert history, ...) are keyed by the asset's data
version *and* this fingerprint, so a change to the analytics code (or the package version)
turns every row written by the old code into a cache miss after a restart."""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
from pathlib import Path

import sensorsense

log = logging.getLogger("sensorsense.cache")

_ANALYTICS_DIR = Path(sensorsense.__file__).resolve().parent / "analytics"


@lru_cache(maxsize=1)
def _compute() -> str:
    h = hashlib.sha256(f"sensorsense {sensorsense.__version__}\n".encode())
    try:
        for path in sorted(_ANALYTICS_DIR.glob("*.py")):
            h.update(path.name.encode() + b"\0")
            h.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    except OSError:  # no sources (frozen install): the package version alone
        log.warning("analytics sources not readable; cache fingerprint uses the version only")
    return h.hexdigest()[:16]


_override: str | None = None


def analytics_fingerprint() -> str:
    """Short sha256 over ``sensorsense/analytics/*.py`` + ``sensorsense.__version__``,
    computed once per process."""
    return _override if _override is not None else _compute()


def set_fingerprint(value: str | None) -> None:
    """Tests: force a fingerprint (``None`` restores the computed one)."""
    global _override
    _override = value
