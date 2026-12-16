"""Model library registry (contract: ``contracts/domain.py`` ``LibraryEntry``).

    list_entries() -> list[LibraryEntry]
    get_entry(library_id) -> LibraryEntry        (KeyError if unknown)

Only entries whose licence is in ``manifest.ALLOWED_LICENCES`` are ever returned. ``sha256`` /
``size_bytes`` describe the served file: taken from the lock file the fetch script writes next
to the files (``<models_dir>/library.lock.json``) when it exists, else from the values pinned in
the manifest. Whether a file is present is decided by the caller (``LibraryEntry.local_path``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..contracts.domain import LibraryEntry
from .manifest import ALLOWED_LICENCES, MANIFEST, ManifestItem

ROOT = Path(__file__).resolve().parents[3]
LOCK_NAME = "library.lock.json"


def models_dir() -> Path:
    return Path(os.getenv("SENSORSENSE_MODELS_DIR", str(ROOT / "data" / "external_models")))


def _lock() -> dict:
    path = models_dir() / LOCK_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("entries", {})
    except (OSError, ValueError, AttributeError):
        return {}


def _entry(item: ManifestItem, lock: dict) -> LibraryEntry:
    rec = lock.get(item.library_id) or {}
    return LibraryEntry(
        library_id=item.library_id, name=item.name, description=item.description,
        format=item.format, licence=item.licence, attribution=item.attribution,
        source_url=item.source_url, suggested_asset_types=tuple(item.suggested_asset_types),
        file_name=item.file_name,
        sha256=rec.get("sha256") or item.sha256,
        size_bytes=rec.get("size_bytes") or item.size_bytes)


def list_entries() -> list[LibraryEntry]:
    lock = _lock()
    return [_entry(item, lock) for item in MANIFEST if item.licence in ALLOWED_LICENCES]


def get_entry(library_id: str) -> LibraryEntry:
    for entry in list_entries():
        if entry.library_id == library_id:
            return entry
    raise KeyError(library_id)


def is_available(entry: LibraryEntry, root: Path | None = None) -> bool:
    """File (or 3D Tiles tileset) present in the models folder."""
    path = Path(entry.local_path(str(root or models_dir())))
    if entry.format == "3dtiles":
        return (path / "tileset.json").is_file()
    return path.is_file()
