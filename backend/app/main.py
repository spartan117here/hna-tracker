from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.database.base import Base
from app.database.session import SessionLocal, engine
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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Ensure tables exist when running directly (Alembic migrations are primary in production)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed_initial_data(db)
    yield


def create_app() -> FastAPI:
    cfg = get_settings()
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

    @app.get("/health", tags=["Health"])
    def health_check():
        return {"status": "ok", "app": cfg.APP_NAME, "version": cfg.APP_VERSION}

    return app


app = create_app()
