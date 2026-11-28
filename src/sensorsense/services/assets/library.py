"""Where the free 3D model library comes from (contracts/domain.py ``LibraryEntry``).

Default: ``sensorsense.model_library.registry`` (scenario-engineer) exposing
``list_entries() -> list[LibraryEntry]`` and ``get_entry(library_id)`` (KeyError if unknown).
Tests install a provider with ``set_provider``; ``SENSORSENSE_MODEL_LIBRARY_PROVIDER=<module>``
names any module with the same two functions. Without a provider the library is empty.

Files live in ``SENSORSENSE_MODELS_DIR`` (default ``<repo>/data/external_models``) and are served
by the gateway at ``/static/models/<file_name>``.
"""

from __future__ import annotations

import importlib
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ...contracts.domain import LibraryEntry

log = logging.getLogger("sensorsense.assets.library")
ROOT = Path(__file__).resolve().parents[4]
STATIC_PREFIX = "/static/models"

_provider: Any | None = None
_models_dir: Path | None = None


def set_provider(provider: Any | None) -> None:
    """``provider`` has ``list_entries()`` and ``get_entry(library_id)``; None = default."""
    global _provider
    _provider = provider


def set_models_dir(path: str | Path | None) -> None:
    global _models_dir
    _models_dir = None if path is None else Path(path)


def models_dir() -> Path:
    if _models_dir is not None:
        return _models_dir
    return Path(os.getenv("SENSORSENSE_MODELS_DIR", ROOT / "data" / "external_models"))


def _resolve() -> Any | None:
    if _provider is not None:
        return _provider
    name = os.getenv("SENSORSENSE_MODEL_LIBRARY_PROVIDER", "sensorsense.model_library.registry")
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        log.debug("model library unavailable (%s: %s)", name, exc)
        return None


def entries() -> list[LibraryEntry]:
    provider = _resolve()
    if provider is None:
        return []
    return list(provider.list_entries())


def get_entry(library_id: str) -> LibraryEntry | None:
    provider = _resolve()
    if provider is None:
        return None
    try:
        return provider.get_entry(library_id)
    except KeyError:
        return None


def local_path(entry: LibraryEntry) -> Path:
    return Path(entry.local_path(str(models_dir())))


def is_available(entry: LibraryEntry) -> bool:
    p = local_path(entry)
    if entry.format == "3dtiles" and p.is_dir():
        return (p / "tileset.json").is_file()
    return p.is_file()


def url_for(file_name: str, fmt: str) -> str:
    """Relative URL of a library file (a 3D Tiles folder points at its tileset.json)."""
    path = file_name.strip("/")
    if fmt == "3dtiles" and not path.lower().endswith(".json"):
        path = f"{path}/tileset.json"
    return f"{STATIC_PREFIX}/{quote(path)}"
