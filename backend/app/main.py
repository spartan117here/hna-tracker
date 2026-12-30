from contextlib import asynccontextmanager
import asyncio
from datetime import datetime, timezone
import logging
import sys
import threading
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import format_safe_db_diagnostics, get_settings
from app.database.session import _DynamicStderrHandler, get_db, get_engine, get_session_factory
from app.modules import (
    attendance,
    auth,
    branches,
    customers,
    employees,
    events,
    followups,
    imports,
    incentives,
    invitations,
    purchases,
    reports,
    settings as settings_router,
    sheets_sync,
    users,
)
from app.models.sync import SheetSyncRun, SheetSyncSource
from app.services.google_sheets_client import SheetsClientProtocol, get_google_sheets_client
from app.services.google_sheets_sync_service import reconcile_source, validate_managed_sheets_config
from app.services.seed_service import seed_initial_data

_SCHEDULER_ADVISORY_LOCK_ID = 78420193
#dir &.br git patch(resolve {import "channel -101"})
logger = logging.getLogger("hna.startup")
if not logger.handlers:
    _handler = _DynamicStderrHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)


class _PostgresSchedulerLeaderLock:
    """Ensure only one worker process executes scheduled Google Sheets reconciliation at a time."""

    def __init__(self, engine: Engine, lock_id: int = _SCHEDULER_ADVISORY_LOCK_ID) -> None:
        self._engine = engine
        self._lock_id = lock_id
        self._conn: Optional[Connection] = None
        self._local_lock = threading.Lock()
        self._holds_local = False

    def acquire_or_verify(self) -> bool:
        if self._engine.dialect.name != "postgresql":
            if self._holds_local:
                return True
            if self._local_lock.acquire(blocking=False):
                self._holds_local = True
                return True
            return False

        if self._conn is not None:
            try:
                self._conn.execute(text("SELECT 1"))
                self._conn.commit()
                return True
            except Exception:
                self._close_conn_quietly()

        conn: Optional[Connection] = None
        try:
            conn = self._engine.connect()
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": self._lock_id},
                ).scalar()
            )
            if acquired:
                conn.commit()
                self._conn = conn
                return True
            conn.rollback()
            conn.close()
            return False
        except Exception as exc:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            logger.warning("Could not acquire scheduler advisory lock: %s", exc)
            return False

    def _close_conn_quietly(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def release(self) -> None:
        if self._holds_local:
            self._holds_local = False
            try:
                self._local_lock.release()
            except RuntimeError:
                pass
        if self._conn is not None:
            try:
                self._conn.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"),
                    {"lock_id": self._lock_id},
                )
                self._conn.commit()
            except Exception:
                pass
            finally:
                self._close_conn_quietly()


def _record_scheduler_failure(
    session_factory: Callable[[], Session],
    *,
    source_id: int,
    error_message: str,
) -> None:
    """Persist source-level error diagnostics in an isolated session after rolling back a failed cycle."""
    with session_factory() as err_db:
        try:
            src = err_db.get(SheetSyncSource, source_id)
            if src is None:
                return
            now_ts = datetime.now(timezone.utc)
            truncated = error_message[:2000]
            src.last_checked_at = now_ts
            src.last_sync_status = "error"
            src.last_error_message = truncated
            err_db.add(
                SheetSyncRun(
                    sync_source_id=src.id,
                    event_id=src.event_id,
                    run_type="reconciliation",
                    trigger_source="scheduler",
                    status="error",
                    error_message=truncated,
                    started_at=now_ts,
                    completed_at=now_ts,
                )
            )
            err_db.commit()
        except Exception as record_exc:
            try:
                err_db.rollback()
            except Exception:
                pass
            logger.warning("Could not persist scheduler failure for source %s: %s", source_id, record_exc)


def _run_reconcile_cycle(
    session_factory: Optional[Callable[[], Session]] = None,
    *,
    sheets_client: Optional[SheetsClientProtocol] = None,
    leader_lock: Optional[_PostgresSchedulerLeaderLock] = None,
    stop_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Run one background reconciliation sweep with per-source transaction & failure isolation."""
    if stop_event is not None and stop_event.is_set():
        return {"leader": False, "sources_checked": 0, "succeeded": [], "failed": {}}
    if leader_lock is not None and not leader_lock.acquire_or_verify():
        return {"leader": False, "sources_checked": 0, "succeeded": [], "failed": {}}

    sf = session_factory or get_session_factory()
    try:
        with sf() as list_db:
            source_ids = list(
                list_db.execute(
                    select(SheetSyncSource.id)
                    .where(
                        SheetSyncSource.sync_enabled.is_(True),
                        SheetSyncSource.initial_sync_approved.is_(True),
                    )
                    .order_by(SheetSyncSource.id)
                )
                .scalars()
                .all()
            )
    except Exception as exc:
        logger.warning("Scheduled reconciliation could not query active sources: %s", exc)
        return {"leader": True, "sources_checked": 0, "succeeded": [], "failed": {"discovery": str(exc)}}

    succeeded: list[int] = []
    failed: Dict[int, str] = {}
    for sid in source_ids:
        if stop_event is not None and stop_event.is_set():
            break
        with sf() as src_db:
            try:
                reconcile_source(
                    src_db,
                    source_id=sid,
                    trigger_source="scheduler",
                    client=sheets_client,
                )
                succeeded.append(sid)
            except Exception as exc:
                try:
                    src_db.rollback()
                except Exception:
                    pass
                err_msg = (getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__)[:2000]
                logger.warning("Scheduled reconciliation failed for source %s: %s", sid, err_msg)
                _record_scheduler_failure(sf, source_id=sid, error_message=err_msg)
                failed[sid] = err_msg

    return {
        "leader": True,
        "sources_checked": len(source_ids),
        "succeeded": succeeded,
        "failed": failed,
    }


def create_app(run_startup_seed: bool = True) -> FastAPI:
    cfg = get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if run_startup_seed:
            logger.info(
                "Startup configuration -> env=%s %s",
                cfg.ENVIRONMENT,
                format_safe_db_diagnostics(
                    cfg.DATABASE_URL,
                    source="app:startup-raw",
                    expected_project_ref=cfg.EXPECTED_SUPABASE_PROJECT_REF,
                ),
            )
            cfg.validate_runtime()
            engine = get_engine()
            logger.info(
                "Normalized PostgreSQL engine ready -> %s",
                format_safe_db_diagnostics(
                    cfg.normalized_database_url,
                    source="app:startup-normalized",
                    expected_project_ref=cfg.EXPECTED_SUPABASE_PROJECT_REF,
                ),
            )
            schema_inspector = inspect(engine)
            if not schema_inspector.has_table("branches") or not schema_inspector.has_table("alembic_version"):
                raise RuntimeError(
                    "Database schema is not initialized. Run 'alembic upgrade head' before starting the server."
                )
            session_factory = get_session_factory()
            with session_factory() as db:
                seed_initial_data(db)
                validate_managed_sheets_config(db)

        reconcile_task: asyncio.Task | None = None
        leader_lock: _PostgresSchedulerLeaderLock | None = None
        stop_event = threading.Event()
        if (
            run_startup_seed
            and cfg.GOOGLE_SHEETS_SYNC_ENABLED
            and cfg.GOOGLE_SHEETS_RECONCILE_INTERVAL_SECONDS > 0
            and get_google_sheets_client().is_configured()
        ):
            leader_lock = _PostgresSchedulerLeaderLock(get_engine())

            async def _reconcile_loop() -> None:
                interval = max(30, cfg.GOOGLE_SHEETS_RECONCILE_INTERVAL_SECONDS)
                while not stop_event.is_set():
                    await asyncio.sleep(interval)
                    if stop_event.is_set():
                        break
                    await asyncio.to_thread(
                        _run_reconcile_cycle,
                        leader_lock=leader_lock,
                        stop_event=stop_event,
                    )

            reconcile_task = asyncio.create_task(_reconcile_loop())
        try:
            yield
        finally:
            stop_event.set()
            if reconcile_task is not None:
                reconcile_task.cancel()
                try:
                    await reconcile_task
                except asyncio.CancelledError:
                    pass
            if leader_lock is not None:
                leader_lock.release()
            try:
                client = get_google_sheets_client()
                if hasattr(client, "close"):
                    client.close()
            except Exception:
                pass

    app = FastAPI(
        title=cfg.APP_NAME,
        version=cfg.APP_VERSION,
        description="Enterprise HNA Event Invitation, Attendance, Cross-Branch Purchase Attribution, and Incentive Management System for Pothys Swarna Mahal.",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_origin_regex=cfg.BACKEND_CORS_ORIGIN_REGEX or None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag"],
    )

    api_v1 = APIRouter(prefix=cfg.API_V1_PREFIX)
    api_v1.include_router(auth.router)
    api_v1.include_router(users.router)
    api_v1.include_router(events.router)
    api_v1.include_router(branches.router)
    api_v1.include_router(employees.router)
    api_v1.include_router(customers.router)
    api_v1.include_router(invitations.router)
    api_v1.include_router(attendance.router)
    api_v1.include_router(followups.router)
    api_v1.include_router(imports.router)
    api_v1.include_router(purchases.router)
    api_v1.include_router(incentives.router)
    api_v1.include_router(reports.router)
    api_v1.include_router(settings_router.router)
    api_v1.include_router(sheets_sync.router)

    app.include_router(api_v1)

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request, _exc: IntegrityError):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "A conflicting duplicate or relational integrity constraint occurred."},
        )

    @app.get("/health", tags=["Health"])
    def health_check():
        return {
            "status": "ok",
            "app": cfg.APP_NAME,
            "version": cfg.APP_VERSION,
            "database_backend": "postgresql",
        }

    @app.get("/health/db", tags=["Health"])
    def health_db_check(db: Session = Depends(get_db)):
        try:
            db.execute(text("SELECT 1"))
            dialect = db.bind.dialect.name if db.bind is not None else "unknown"
            return {"status": "ok", "database": "connected", "dialect": dialect}
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database connectivity check failed",
            ) from exc

    return app


app = create_app()
