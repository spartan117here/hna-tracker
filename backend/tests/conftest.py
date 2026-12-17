import os
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings, normalize_postgresql_url
from app.core.rate_limit import login_rate_limiter
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app
from app.services.seed_service import seed_initial_data


@pytest.fixture()
def db_session(monkeypatch):
    login_rate_limiter.clear_all()
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    monkeypatch.setenv("SHARED_LOGIN_USERNAME", "HNA_TRACKER")
    monkeypatch.setenv("SHARED_LOGIN_PASSWORD", "HNA_1234")
    get_settings.cache_clear()

    test_pg_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if test_pg_url:
        # When real PostgreSQL test DB credentials are supplied, execute tests directly against PostgreSQL
        pg_url = normalize_postgresql_url(test_pg_url)
        engine = create_engine(pg_url, pool_pre_ping=True, future=True)
    else:
        # Isolated in-memory test harness ONLY (application runtime remains strictly PostgreSQL-only)
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = TestingSession()
    seed_initial_data(session)
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
        get_settings.cache_clear()


@pytest.fixture()
def client(db_session):
    app = create_app(run_startup_seed=False)

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def auth_headers(client: TestClient, username: str = "HNA_TRACKER", password: str = "HNA_1234") -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
