"""Engine and session management.

``DATABASE_URL`` selects the database (default ``sqlite:///./data/sensorsense.db``). SQLite
connections get foreign keys, WAL journaling and a busy timeout. ``init_db()`` brings the schema
to the latest Alembic revision (``create_all`` is used for throw-away test databases).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_URL = "sqlite:///./data/sensorsense.db"

_lock = threading.RLock()
_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None
_schema_ready = False


def database_url() -> str:
    return os.getenv("DATABASE_URL", DEFAULT_URL)


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
        event.listen(engine, "connect", _sqlite_pragmas)
        return engine
    return create_engine(url, pool_pre_ping=True)


def configure(url: str | None = None) -> Engine:
    """(Re)create the global engine, e.g. for a temporary test database."""
    global _engine, _factory, _schema_ready
    with _lock:
        _schema_ready = False
        if _engine is not None:
            _engine.dispose()
        _engine = make_engine(url or database_url())
        _factory = sessionmaker(bind=_engine, expire_on_commit=False)
        return _engine


def get_engine() -> Engine:
    if _engine is None:
        configure()
    assert _engine is not None
    return _engine


def is_sqlite() -> bool:
    return get_engine().dialect.name == "sqlite"


def ensure_schema() -> None:
    """Bring the schema up to date once per engine (lazily, on first use), so the services
    work even when the application lifespan did not run (e.g. a bare TestClient)."""
    global _schema_ready
    if _schema_ready:
        return
    with _lock:
        if not _schema_ready:
            init_db()
            _schema_ready = True


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on error."""
    get_engine()
    ensure_schema()
    assert _factory is not None
    session = _factory()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def create_all() -> None:
    global _schema_ready
    Base.metadata.create_all(get_engine())
    _schema_ready = True


def upgrade_to_head() -> None:
    """Apply Alembic migrations (``alembic upgrade head``) against the configured engine."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", str(get_engine().url).replace("%", "%%"))
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")


def init_db() -> None:
    global _schema_ready
    get_engine()
    if (ROOT / "migrations" / "env.py").exists() and (ROOT / "alembic.ini").exists():
        upgrade_to_head()
    else:  # installed without the migrations folder
        create_all()
    _schema_ready = True
