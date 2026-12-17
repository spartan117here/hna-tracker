import logging
import sys
from typing import Generator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import (
    format_safe_db_diagnostics,
    get_runtime_database_url,
    get_settings,
    normalize_postgresql_url,
)


class _DynamicStderrHandler(logging.StreamHandler):
    """StreamHandler that always resolves sys.stderr dynamically (safe across test capture/rebinds)."""

    def __init__(self) -> None:
        super().__init__()

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


db_diag_logger = logging.getLogger("hna.db")
if not db_diag_logger.handlers:
    _handler = _DynamicStderrHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    db_diag_logger.addHandler(_handler)
    db_diag_logger.setLevel(logging.INFO)

_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker[Session]] = None


def attach_safe_connect_diagnostics(
    engine: Engine,
    source: str,
    target_logger: Optional[logging.Logger] = None,
) -> None:
    """Log safe PostgreSQL connection fields immediately before psycopg2 opens a connection."""
    cfg = get_settings()
    expected_ref = cfg.EXPECTED_SUPABASE_PROJECT_REF
    log = target_logger or db_diag_logger

    @event.listens_for(engine, "do_connect")
    def _log_pre_connect(_dialect, _conn_rec, _cargs, cparams):
        diag = format_safe_db_diagnostics(
            engine.url.render_as_string(hide_password=True),
            source=f"{source}:pre-connect",
            cparams=cparams,
            expected_project_ref=expected_ref,
        )
        log.info("Connecting to PostgreSQL %s", diag)


def build_engine(database_url: str, *, source: str = "app") -> Engine:
    """Create a PostgreSQL-only SQLAlchemy engine tuned for Supabase/Render deployment."""
    cfg = get_settings()
    pg_url = normalize_postgresql_url(database_url)
    db_diag_logger.info(
        "Initialized engine %s",
        format_safe_db_diagnostics(
            pg_url,
            source=source,
            expected_project_ref=cfg.EXPECTED_SUPABASE_PROJECT_REF,
        ),
    )
    engine = create_engine(
        pg_url,
        pool_pre_ping=True,
        pool_size=cfg.DB_POOL_SIZE,
        max_overflow=cfg.DB_MAX_OVERFLOW,
        pool_recycle=cfg.DB_POOL_RECYCLE,
        connect_args={"connect_timeout": cfg.DB_CONNECT_TIMEOUT},
        future=True,
    )
    attach_safe_connect_diagnostics(engine, source=source)
    return engine


def get_engine() -> Engine:
    """Lazily initialize and return the singleton PostgreSQL engine."""
    global _engine, _session_factory
    if _engine is None:
        _engine = build_engine(get_runtime_database_url(), source="app")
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
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
