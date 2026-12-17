import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import format_safe_db_diagnostics, get_settings
from app.database.base import Base
import app.models  # noqa: F401 - register all ORM models on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
target_metadata = Base.metadata
alembic_logger = logging.getLogger("alembic")


def _get_postgresql_url() -> str:
    raw_url = settings.DATABASE_URL
    alembic_logger.info("PostgreSQL raw target: %s", format_safe_db_diagnostics(raw_url))
    normalized = settings.normalized_database_url
    alembic_logger.info("PostgreSQL normalized target: %s", format_safe_db_diagnostics(normalized))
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
    # Create engine directly from normalized URL so URL-encoded passwords containing '%'
    # do not trigger ConfigParser interpolation errors.
    connectable = create_engine(_get_postgresql_url(), poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
