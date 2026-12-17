from contextlib import asynccontextmanager
import logging
import sys

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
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
    users,
)
from app.services.seed_service import seed_initial_data

logger = logging.getLogger("hna.startup")
if not logger.handlers:
    _handler = _DynamicStderrHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)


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
        yield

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
