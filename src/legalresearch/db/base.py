"""SQLite-first persistence layer designed to migrate to PostgreSQL later.

Portability rules held to: no SQLite-only column types in the ORM, JSON stored via
the portable JSON type, FTS5 kept in a separate optional module, and every raw
statement routed through dialect checks.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from legalresearch.config import get_settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Declarative base for every ORM model."""


_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None


def _sqlite_pragmas(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute("PRAGMA busy_timeout=8000")
    cursor.close()


def get_engine(url: str | None = None) -> Engine:
    global _engine
    if _engine is not None and url is None:
        return _engine
    settings = get_settings()
    db_url = url or settings.database_url
    kwargs: dict = {"future": True, "echo": False}
    if db_url.startswith("sqlite"):
        db_path = db_url.replace("sqlite:///", "", 1)
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 20}
        if db_path == ":memory:":
            kwargs["poolclass"] = StaticPool
    engine = _create_engine(db_url, kwargs)
    if db_url.startswith("sqlite"):
        event.listen(engine, "connect", _sqlite_pragmas)
    _engine = engine
    return engine


def _create_engine(url: str, kwargs: dict) -> Engine:
    from sqlalchemy import create_engine

    return create_engine(url, **kwargs)


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    global _SessionFactory
    if _SessionFactory is None or engine is not None:
        _SessionFactory = sessionmaker(bind=engine or get_engine(), expire_on_commit=False, class_=Session)
    return _SessionFactory


def set_engine_for_url(url: str) -> Engine:
    """Point the ORM at another database (used by the test fixtures)."""
    global _engine, _SessionFactory
    _engine = None
    _SessionFactory = None
    engine = get_engine(url)
    _SessionFactory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    return engine


@contextmanager
def session_scope(commit: bool = True):
    session = get_session_factory()()
    try:
        yield session
        if commit:
            session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def session_for_url(url: str) -> Session:
    """Independent session bound to an explicit URL (tests, parallel jobs)."""
    from sqlalchemy import create_engine

    engine = create_engine(url, future=True, connect_args={"check_same_thread": False, "timeout": 20})
    event.listen(engine, "connect", _sqlite_pragmas)
    return Session(bind=engine, expire_on_commit=False)


def get_db():
    """FastAPI dependency yielding a session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def _fts_enabled(engine: Engine) -> bool:
    if engine.dialect.name != "sqlite":
        return False
    try:
        with engine.connect() as conn:
            conn.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(probe)"))
            conn.execute(text("DROP TABLE _fts_probe"))
            conn.commit()
        return True
    except Exception as exc:  # pragma: no cover - depends on the SQLite build
        log.warning("FTS5 unavailable, falling back to LIKE search: %s", exc)
        return False


def init_schema(engine: Engine | None = None, *, with_fts: bool = True) -> dict:
    """Create tables, indexes and FTS5 mirrors. Never drops anything."""
    from legalresearch.db import models  # noqa: F401  (registers mappers)
    from legalresearch.db.fts import apply_fts

    engine = engine or get_engine()
    existing = set(inspect(engine).get_table_names())
    Base.metadata.create_all(engine, checkfirst=True)
    fts_applied = False
    if with_fts and _fts_enabled(engine):
        fts_applied = apply_fts(engine)
    return {
        "tables_created": sorted(set(inspect(engine).get_table_names()) - existing),
        "table_count": len(inspect(engine).get_table_names()),
        "fts_enabled": fts_applied,
        "dialect": engine.dialect.name,
    }


def db_stats(engine: Engine | None = None) -> dict:
    engine = engine or get_engine()
    out: dict = {}
    insp = inspect(engine)
    out["tables"] = sorted(insp.get_table_names())
    with engine.connect() as conn:
        try:
            size = conn.execute(text("PRAGMA page_count")).scalar()
            psize = conn.execute(text("PRAGMA page_size")).scalar()
            out["size_bytes"] = int(size or 0) * int(psize or 0)
        except Exception:
            out["size_bytes"] = None
    return out


def dispose_engine() -> None:
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None
