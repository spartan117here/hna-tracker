import io
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import (
    Settings,
    format_safe_db_diagnostics,
    get_settings,
    mask_database_url,
    normalize_postgresql_url,
)
from app.core.security import verify_password
from app.database.base import Base
from app.database.session import build_engine
from app.models.auth import User
from app.models.customers import Customer, Invitation
from app.models.organization import Employee
from app.models.sales import Purchase
from app.services.seed_service import seed_initial_data
from scripts.migrate_sqlite_to_postgres import (
    classify_sqlite_data,
    coerce_row_for_postgres,
    open_sqlite_readonly,
)


def test_sqlite_rejected_and_postgresql_url_normalized():
    # SQLite must never be allowed or used as a fallback
    with pytest.raises(ValueError, match="SQLite is disabled"):
        normalize_postgresql_url("sqlite:///./hna_local.db")

    with pytest.raises(ValueError, match="SQLite is disabled"):
        build_engine("sqlite:///./hna_local.db")

    with pytest.raises(ValueError, match="required"):
        normalize_postgresql_url("")

    with pytest.raises(ValueError, match="placeholder"):
        normalize_postgresql_url(
            "postgresql+psycopg2://postgres.[PROJECT-REF]:[YOUR-SUPABASE-DB-PASSWORD]@aws-0-[REGION].pooler.supabase.com:5432/postgres"
        )

    # Render postgres:// and Supabase URLs normalize cleanly with sslmode=require
    normalized = normalize_postgresql_url(
        "postgres://postgres.proj123:P%40ss%23word@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    )
    assert normalized.startswith("postgresql+psycopg2://")
    assert "sslmode=require" in normalized
    assert "P%40ss%23word" in normalized

    masked = mask_database_url(normalized)
    assert "P%40ss%23word" not in masked
    assert "***" in masked

    # Unescaped '@' in password is detected clearly
    with pytest.raises(ValueError, match="unescaped '@'"):
        normalize_postgresql_url(
            "postgresql://postgres.dwxzfovprsnpiathtouo:Bad@Pass@aws-1-eu-west-1.pooler.supabase.com:5432/postgres"
        )

    # Bare 'postgres' username on pooler.supabase.com is detected clearly
    with pytest.raises(ValueError, match=r"postgres\.<project-ref>"):
        normalize_postgresql_url(
            "postgresql://postgres:GoodPass123@aws-1-eu-west-1.pooler.supabase.com:5432/postgres"
        )

    diag = format_safe_db_diagnostics(normalized)
    assert "driver=postgresql+psycopg2" in diag
    assert "host=aws-0-ap-south-1.pooler.supabase.com" in diag
    assert "port=5432" in diag
    assert "username=postgres.proj123" in diag
    assert "sslmode=require" in diag
    assert "P%40ss" not in diag
    assert "word" not in diag


def test_production_mode_blocks_demo_seeding_and_preserves_password(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")  # Even if set, production must block demo seeding!
    monkeypatch.setenv("SECRET_KEY", "x" * 48)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://user:pass@localhost:5432/hna_db")
    monkeypatch.setenv("SHARED_LOGIN_USERNAME", "HNA_TRACKER")
    monkeypatch.setenv("SHARED_LOGIN_PASSWORD", "InitialProdSecret@2026")
    get_settings.cache_clear()

    cfg = get_settings()
    assert cfg.is_production is True
    assert cfg.allow_demo_seeding is False
    cfg.validate_runtime()

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    Base.metadata.create_all(bind=engine)
    SessionCls = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    try:
        with SessionCls() as db:
            seed_initial_data(db)
            assert db.execute(select(Customer)).scalars().all() == []
            assert db.execute(select(Employee)).scalars().all() == []
            assert db.execute(select(Invitation)).scalars().all() == []
            assert db.execute(select(Purchase)).scalars().all() == []
            users = db.execute(select(User)).scalars().all()
            assert len(users) == 1
            assert users[0].username == "HNA_TRACKER"
            assert verify_password("InitialProdSecret@2026", users[0].hashed_password)
            orig_hash = users[0].hashed_password

        # Simulate restart with a different env SHARED_LOGIN_PASSWORD: must NOT reset existing production password
        monkeypatch.setenv("SHARED_LOGIN_PASSWORD", "UnexpectedOverrideAttempt")
        get_settings.cache_clear()
        with SessionCls() as db:
            seed_initial_data(db)
            u_after = db.execute(select(User).where(User.username == "HNA_TRACKER")).scalar_one()
            assert u_after.hashed_password == orig_hash
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_alembic_postgresql_offline_sql_generation(monkeypatch, capsys):
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://postgres.ref:P%40ss%231@aws-0-ap-south-1.pooler.supabase.com:5432/postgres")
    get_settings.cache_clear()
    try:
        alembic_cfg = Config(str(backend_dir / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
        command.upgrade(alembic_cfg, "head", sql=True)
        ddl = capsys.readouterr().out
        assert "CREATE TABLE branches" in ddl
        assert "CREATE TABLE customers" in ddl
        assert "JSONB" in ddl
        assert "TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP" in ddl
        assert "(CURRENT_TIMESTAMP)" not in ddl
    finally:
        get_settings.cache_clear()


def test_local_sqlite_inspection_preserves_db_and_separates_demo_data():
    db_path = Path(__file__).resolve().parents[1] / "hna_local.db"
    assert db_path.exists(), "hna_local.db must remain intact on disk"
    size_before = db_path.stat().st_size

    conn = open_sqlite_readonly(db_path)
    try:
        res_prod = classify_sqlite_data(conn, include_demo=False)
        res_demo = classify_sqlite_data(conn, include_demo=True)
    finally:
        conn.close()

    assert db_path.stat().st_size == size_before
    # Production default excludes the 8 synthetic demo customers & 6 legacy demo logins
    assert len(res_prod.legacy_demo_user_ids) == 6
    assert len(res_prod.selected_ids["users"]) == 1
    assert len(res_prod.selected_ids["customers"]) == 0
    assert len(res_prod.demo_ids["customers"]) == 8
    assert res_prod.reference_counts["branches"] == 12
    assert res_prod.reference_counts["event_source_targets"] == 13
    # Explicit demo opt-in includes them safely
    assert len(res_demo.selected_ids["customers"]) == 8
    assert len(res_demo.selected_ids["invitations"]) == 8
    assert len(res_demo.selected_ids["purchases"]) == 1


def test_migration_type_coercion_and_genuine_record_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")
    monkeypatch.setenv("SHARED_LOGIN_USERNAME", "HNA_TRACKER")
    monkeypatch.setenv("SHARED_LOGIN_PASSWORD", "HNA_1234")
    get_settings.cache_clear()

    temp_db = tmp_path / "mixed.db"
    engine = create_engine(f"sqlite:///{temp_db}", future=True)
    Base.metadata.create_all(bind=engine)
    SessionCls = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    try:
        with SessionCls() as db:
            seed_initial_data(db)
            emp = Employee(
                employee_code="REAL-EMP-01",
                employee_name="Genuine Advisor",
                normalized_name="genuine advisor",
                is_active=True,
            )
            cust = Customer(
                external_customer_id="ERP-HNI-5001",
                customer_name="Real VIP Customer",
                mobile_number="9840999888",
                customer_category="New HNI",
                gold_weight=Decimal("150.250"),
                diamond_cts=Decimal("3.500"),
                silver_weight=Decimal("0.000"),
            )
            db.add_all([emp, cust])
            db.flush()
            inv = Invitation(
                event_id=1,
                customer_id=cust.id,
                source="Chromepet",
                inviting_employee_id=emp.id,
                original_inviter_name=emp.employee_name,
                invitation_status="Confirmed",
                match_status="matched",
                is_personal_invitation=True,
            )
            db.add(inv)
            db.commit()
    finally:
        engine.dispose()
        get_settings.cache_clear()

    conn = open_sqlite_readonly(temp_db)
    try:
        res = classify_sqlite_data(conn, include_demo=False)
    finally:
        conn.close()

    assert len(res.selected_ids["customers"]) == 1
    assert len(res.demo_ids["customers"]) == 8
    assert len(res.selected_ids["employees"]) == 1
    assert len(res.demo_ids["employees"]) == 8
    assert len(res.selected_ids["invitations"]) == 1
    assert len(res.demo_ids["invitations"]) == 8

    # Verify PostgreSQL strict type coercion
    coerced = coerce_row_for_postgres(
        "customers",
        {
            "id": 10,
            "customer_name": "Test",
            "gold_weight": 150.25,
            "diamond_cts": "3.500",
            "silver_weight": 0,
            "created_at": "2026-12-05 10:38:12.276645",
            "updated_at": "2026-12-05 10:38:12.276645",
        },
    )
    assert isinstance(coerced["gold_weight"], Decimal)
    assert isinstance(coerced["created_at"], datetime) and coerced["created_at"].tzinfo == timezone.utc

    coerced_bool = coerce_row_for_postgres("branches", {"id": 1, "is_participating": 1, "is_active": 0})
    assert coerced_bool["is_participating"] is True
    assert coerced_bool["is_active"] is False

    coerced_json = coerce_row_for_postgres("system_settings", {"id": 1, "setting_value": '{"ok": true}', "is_pending_confirmation": 0})
    assert coerced_json["setting_value"] == {"ok": True}


def test_health_endpoints_and_no_password_or_secret_exposure(client):
    h1 = client.get("/health")
    assert h1.status_code == 200
    assert h1.json()["database_backend"] == "postgresql"

    h2 = client.get("/health/db")
    assert h2.status_code == 200
    assert h2.json()["database"] == "connected"

    login = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"})
    assert login.status_code == 200
    body_text = login.text
    assert "hashed_password" not in body_text
    assert "HNA_1234" not in body_text
    assert "SECRET_KEY" not in body_text
    assert "DATABASE_URL" not in body_text
