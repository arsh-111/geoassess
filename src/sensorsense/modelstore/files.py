"""Filesystem layout of the model store (safe formats only: JSON + npz, never pickle).

    <root>/<asset>/<kind>/<subject>/v<N>-<hash12>/{meta.json, arrays.npz}

``<root>`` is ``SENSORSENSE_MODEL_DIR`` (default ``./data/models``), read on every call so tests
can point it at a temporary folder. A version directory is written to a temporary sibling
directory first and renamed into place, so a reader never sees a half-written artifact. The
sha256 over ``meta.json`` + ``arrays.npz`` (in that order) is returned by ``write`` and checked
by ``read``; a mismatch raises ``Corrupt``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

META = "meta.json"
ARRAYS = "arrays.npz"
DEFAULT_DIR = "data/models"
_SAFE = re.compile(r"[^A-Za-z0-9._-]")
# dtype kinds that np.load(allow_pickle=False) can read back: bool, int, uint, float,
# complex, datetime/timedelta, bytes, unicode. Object arrays ("O") need pickle: refused.
_ALLOWED_KINDS = set("biufcmMSU")


class Corrupt(Exception):
    """Artifact files are missing, unreadable or do not match their recorded sha256."""


def root() -> Path:
    return Path(os.getenv("SENSORSENSE_MODEL_DIR", DEFAULT_DIR))


def safe_part(name: str) -> str:
    """A path component for an asset id, kind or subject ("PZ-01|rainfall" -> "PZ-01__rainfall")."""
    s = _SAFE.sub("_", str(name).replace("|", "__")).strip(".") or "_"
    return s[:120]


def subject_dir(asset_id: str, kind: str, subject: str) -> Path:
    return root() / safe_part(asset_id) / safe_part(kind) / safe_part(subject)


def asset_dir(asset_id: str) -> Path:
    return root() / safe_part(asset_id)


def _npz_bytes(arrays: dict[str, np.ndarray]) -> bytes:
    clean: dict[str, np.ndarray] = {}
    for name, value in arrays.items():
        if not isinstance(name, str) or not name or "/" in name:
            raise ValueError(f"invalid array name {name!r}")
        a = np.asarray(value)
        if a.dtype.kind not in _ALLOWED_KINDS:
            raise ValueError(f"array {name!r} has dtype {a.dtype}, which needs pickle; "
                             "store numbers, booleans or strings only")
        clean[name] = a
    buf = io.BytesIO()
    np.savez(buf, **clean)
    return buf.getvalue()


def digest(meta_bytes: bytes, arrays_bytes: bytes) -> str:
    h = hashlib.sha256()
    h.update(meta_bytes)
    h.update(arrays_bytes)
    return h.hexdigest()


def manifest(arrays: dict[str, np.ndarray]) -> dict[str, dict]:
    return {k: {"dtype": str(np.asarray(v).dtype), "shape": list(np.asarray(v).shape)}
            for k, v in arrays.items()}


@dataclass(frozen=True)
class Written:
    rel_path: str        # relative to root(), forward slashes
    sha256: str
    size_bytes: int


def write(asset_id: str, kind: str, subject: str, version: int, meta: dict,
          arrays: dict[str, np.ndarray]) -> Written:
    """Write one artifact atomically and return its relative path and checksum."""
    arrays_bytes = _npz_bytes(arrays)
    meta_bytes = json.dumps(meta, sort_keys=True, indent=1, allow_nan=False,
                            default=str).encode("utf-8")
    sha = digest(meta_bytes, arrays_bytes)
    parent = subject_dir(asset_id, kind, subject)
    parent.mkdir(parents=True, exist_ok=True)
    final = parent / f"v{int(version)}-{sha[:12]}"
    tmp = parent / f".tmp-{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        for name, data in ((ARRAYS, arrays_bytes), (META, meta_bytes)):
            with open(tmp / name, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        if final.exists():                       # same version + content written before
            shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    rel = final.relative_to(root()).as_posix()
    return Written(rel, sha, len(meta_bytes) + len(arrays_bytes))


def read(rel_path: str, sha256: str) -> tuple[dict, dict[str, np.ndarray]]:
    """(meta, arrays) of an artifact, verified against ``sha256``. Raises ``Corrupt``."""
    d = root() / rel_path
    try:
        meta_bytes = (d / META).read_bytes()
        arrays_bytes = (d / ARRAYS).read_bytes()
    except OSError as exc:
        raise Corrupt("load_failed") from exc
    if digest(meta_bytes, arrays_bytes) != sha256:
        raise Corrupt("checksum_mismatch")
    try:
        meta = json.loads(meta_bytes.decode("utf-8"))
        with np.load(io.BytesIO(arrays_bytes), allow_pickle=False) as npz:
            arrays = {k: npz[k] for k in npz.files}
    except Exception as exc:  # a matching checksum makes this unlikely, but never trust files
        raise Corrupt("load_failed") from exc
    return meta, arrays


def remove(rel_path: str | None) -> None:
    if not rel_path:
        return
    d = root() / rel_path
    # never follow a stored path outside the store
    try:
        d.resolve().relative_to(root().resolve())
    except ValueError:
        return
    shutil.rmtree(d, ignore_errors=True)


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def sweep_temp(asset_id: str | None = None) -> int:
    """Remove leftover ``.tmp-*`` directories (a crash during ``write``). Returns the count."""
    base = asset_dir(asset_id) if asset_id else root()
    n = 0
    if base.exists():
        for p in base.rglob(".tmp-*"):
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                n += 1
    return n
