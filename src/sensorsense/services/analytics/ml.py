"""Adapter to ml-engineer's analytics entry points (``sensorsense.analytics.*``).

    analytics.synthesis.synthesize(ad, code)            -> AnalysisSynthesis-shaped dict/model
    analytics.behaviour.assess(ad, window_days=14[, verdicts={alert_id: verdict}])
                                                        -> BehaviourAssessment-shaped dict/model
    analytics.alerts.alert_history(ad, since, until)    -> list of AlertEpisode-shaped dicts
                                                           (or {"episodes": [...]})

``require`` resolves an entry point or raises ``Unavailable`` (503 problem+json) when the module
or function is missing, so a broken install fails loudly instead of returning made-up results.
Tests that want fast deterministic doubles monkeypatch ``entry`` (see tests/backend/fakes.py).
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import logging
from collections.abc import Callable
from typing import Any

from ..common.errors import Unavailable

log = logging.getLogger("sensorsense.analytics.adapter")


def entry(module: str, name: str) -> Callable | None:
    try:
        mod = importlib.import_module(f"sensorsense.analytics.{module}")
    except ImportError as exc:
        log.debug("analytics.%s unavailable: %s", module, exc)
        return None
    fn = getattr(mod, name, None)
    return fn if callable(fn) else None


def require(module: str, name: str) -> Callable:
    """The entry point, or ``Unavailable`` (-> 503) naming what is missing."""
    fn = entry(module, name)
    if fn is None:
        log.error("analytics entry point sensorsense.analytics.%s.%s is missing", module, name)
        raise Unavailable(f"analytics component 'sensorsense.analytics.{module}.{name}' is not "
                          "available on this server")
    return fn


def accepts(fn: Callable, name: str) -> bool:
    """True when ``fn`` takes a parameter called ``name`` (or ``**kwargs``)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is p.VAR_KEYWORD for p in params.values())


def call(fn: Callable, *args, **kwargs) -> Any:
    """Call ``fn`` passing only the keyword arguments its signature accepts."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    if not any(p.kind is p.VAR_KEYWORD for p in params.values()):
        kwargs = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **kwargs)


def as_dict(obj: Any) -> Any:
    """pydantic model / dataclass / mapping -> plain dict (lists element-wise)."""
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, list | tuple):
        return [as_dict(x) for x in obj]
    if isinstance(obj, dict):
        return dict(obj)
    return obj
