"""Where asset templates come from (contracts/domain.py ``AssetTemplate``).

Default: ``sensorsense.scenario.registry`` (scenario-engineer). Tests install a provider with
``set_provider``; ``SENSORSENSE_TEMPLATE_PROVIDER=<module>`` names any module exposing
``get_template(asset_type)`` (e.g. ``tests.backend.fakes`` while the registry is not ready).
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable

from ..common.errors import Invalid

_provider: Callable | None = None


def set_provider(get_template: Callable | None) -> None:
    global _provider
    _provider = get_template


def _resolve() -> Callable:
    if _provider is not None:
        return _provider
    name = os.getenv("SENSORSENSE_TEMPLATE_PROVIDER", "sensorsense.scenario.registry")
    try:
        module = importlib.import_module(name)
    except ImportError as exc:
        raise Invalid(f"asset templates are not available ({name}: {exc})") from exc
    return module.get_template


def get_template(asset_type: str):
    try:
        return _resolve()(asset_type)
    except KeyError as exc:
        raise Invalid(f"no template for asset type '{asset_type}'") from exc


def available() -> bool:
    try:
        _resolve()
        return True
    except Invalid:
        return False
