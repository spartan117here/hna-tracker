from typing import Generator, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings, normalize_postgresql_url

_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker[Session]] = None


def build_engine(database_url: str) -> Engine:
    """Create a PostgreSQL-only SQLAlchemy engine tuned for Supabase/Render deployment."""
    cfg = get_settings()
    pg_url = normalize_postgresql_url(database_url)
    return create_engine(
        pg_url,
        pool_pre_ping=True,
        pool_size=cfg.DB_POOL_SIZE,
        max_overflow=cfg.DB_MAX_OVERFLOW,
        pool_recycle=cfg.DB_POOL_RECYCLE,
        connect_args={"connect_timeout": cfg.DB_CONNECT_TIMEOUT},
        future=True,
    )


def get_engine() -> Engine:
    """Lazily initialize and return the singleton PostgreSQL engine."""
    global _engine, _session_factory
    if _engine is None:
        cfg = get_settings()
        _engine = build_engine(cfg.DATABASE_URL)
        _session_factory = sessionmaker(bind=_engine, autocommit=False, autoflush=False, class_=Session)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the bound PostgreSQL sessionmaker."""
    global _session_factory
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


def reset_engine() -> None:
    """Dispose the cached engine/sessionmaker (useful when settings change in tests/scripts)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional PostgreSQL DB session."""
    session_cls = get_session_factory()
    db = session_cls()
    try:
        yield db
    finally:
        db.close()
