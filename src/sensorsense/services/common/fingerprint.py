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


# --------------------------------------------------------------------------- per model kind
# The model store checks a stored model against the code its fit depends on only:
# ``analytics.store.KIND_MODULES`` (ml-engineer) maps each kind to the analytics modules of its
# fit path. The fingerprint of a kind hashes those files, the kind's SCHEMA_VERSION and the
# package version, so editing e.g. explain.py does not invalidate baselines. Kinds without an
# entry (or before KIND_MODULES exists) use the global analytics fingerprint above.
_kind_overrides: dict[str, str] = {}


def kind_modules(kind: str) -> list[str] | None:
    """Module files (relative to ``sensorsense/analytics``) listed for ``kind``, else None."""
    try:
        from ...analytics import store as ml_store
    except ImportError:
        return None
    table = getattr(ml_store, "KIND_MODULES", None)
    if not hasattr(table, "get"):
        return None
    mods = table.get(kind)
    if not mods:
        return None
    if isinstance(mods, str):
        mods = [mods]
    return sorted({_module_file(m) for m in mods})


def _module_file(name) -> str:
    """'baseline', 'baseline.py', 'sensorsense.analytics.baseline', 'analytics/baseline.py'
    -> 'baseline.py' (subpackages keep their folder: 'sub/x.py')."""
    n = str(name).replace("\\", "/").strip()
    if n.endswith(".py"):
        n = n[:-3]
    n = n.replace("/", ".")
    for prefix in ("sensorsense.analytics.", "analytics."):
        if n.startswith(prefix):
            n = n[len(prefix):]
    return n.replace(".", "/") + ".py"


@lru_cache(maxsize=64)
def _kind_hash(kind: str, schema_version: str, modules: tuple[str, ...]) -> str:
    h = hashlib.sha256(f"sensorsense {sensorsense.__version__}\nkind {kind}\n"
                       f"schema {schema_version}\n".encode())
    for rel in modules:
        path = _ANALYTICS_DIR / rel
        h.update(rel.encode() + b"\0")
        try:
            h.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
        except OSError:
            log.warning("module %s listed for model kind %s is not readable", rel, kind)
            h.update(b"<missing>\0")
    return h.hexdigest()[:16]


def kind_fingerprint(kind: str, schema_version=None) -> str:
    """Code fingerprint of one model kind: sha256 over the analytics modules its fit depends
    on (``analytics.store.KIND_MODULES``) + its SCHEMA_VERSION + ``sensorsense.__version__``.
    Falls back to ``analytics_fingerprint()`` for a kind without a module list. A forced
    global fingerprint (``set_fingerprint``) applies to every kind; ``set_kind_fingerprint``
    forces one kind."""
    if kind in _kind_overrides:
        return _kind_overrides[kind]
    if _override is not None:
        return _override
    mods = kind_modules(kind)
    if mods is None:
        return _compute()
    return _kind_hash(kind, "" if schema_version is None else str(schema_version), tuple(mods))


def set_kind_fingerprint(kind: str, value: str | None) -> None:
    """Tests: force the code fingerprint of one kind (``None`` restores the computed one)."""
    if value is None:
        _kind_overrides.pop(kind, None)
    else:
        _kind_overrides[kind] = value
