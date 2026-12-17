import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import (
    format_safe_db_diagnostics,
    get_runtime_database_url,
    get_settings,
)
from app.database.base import Base
from app.database.session import attach_safe_connect_diagnostics
import app.models  # noqa: F401 - register all ORM models on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata
alembic_logger = logging.getLogger("alembic")


def _get_postgresql_url() -> str:
    cfg = get_settings()
    expected_ref = cfg.EXPECTED_SUPABASE_PROJECT_REF
    alembic_logger.info(
        "Raw target %s",
        format_safe_db_diagnostics(
            cfg.DATABASE_URL,
            source="alembic:raw",
            expected_project_ref=expected_ref,
        ),
    )
    normalized = get_runtime_database_url()
    alembic_logger.info(
        "Normalized target %s",
        format_safe_db_diagnostics(
            normalized,
            source="alembic:normalized",
            expected_project_ref=expected_ref,
        ),
    )
    return normalized


def run_migrations_offline() -> None:
    url = _get_postgresql_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Create engine directly from canonical runtime URL so URL-encoded passwords containing '%'
    # do not trigger ConfigParser interpolation errors, and Alembic/app use identical credentials.
    pg_url = _get_postgresql_url()
    connectable = create_engine(pg_url, poolclass=pool.NullPool)
    attach_safe_connect_diagnostics(connectable, source="alembic", target_logger=alembic_logger)

    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
            )

            with context.begin_transaction():
                context.run_migrations()
    except Exception:
        alembic_logger.error(
            "Alembic DB connection failed for %s",
            format_safe_db_diagnostics(
                pg_url,
                source="alembic:error",
                expected_project_ref=get_settings().EXPECTED_SUPABASE_PROJECT_REF,
            ),
        )
        raise


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
