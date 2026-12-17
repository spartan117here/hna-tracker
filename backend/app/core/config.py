from functools import lru_cache
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine.url import make_url


_PLACEHOLDER_TOKENS = ("[PROJECT-REF]", "[YOUR-PASSWORD]", "[YOUR-SUPABASE-DB-PASSWORD]", "[REGION]")
_DEV_SECRET_DEFAULT = "dev-only-pothys-hna-secret-key-change-in-production-2026"


def normalize_postgresql_url(raw_url: str) -> str:
    """
    Validate and normalize a PostgreSQL connection string for SQLAlchemy + psycopg2.
    Explicitly rejects empty values, unreplaced template placeholders, and SQLite URLs.
    """
    cleaned = (raw_url or "").strip().strip("'\"")
    if not cleaned:
        raise ValueError(
            "DATABASE_URL environment variable is required and must point to PostgreSQL "
            "(e.g. postgresql+psycopg2://...)."
        )

    for token in _PLACEHOLDER_TOKENS:
        if token in cleaned:
            raise ValueError(
                f"DATABASE_URL still contains placeholder {token}. "
                "Supply your real Supabase PostgreSQL connection details."
            )

    try:
        parsed = make_url(cleaned)
    except Exception as exc:
        raise ValueError("DATABASE_URL is not a valid SQLAlchemy PostgreSQL connection string.") from exc

    drivername = (parsed.drivername or "").lower()
    if drivername.startswith("sqlite"):
        raise ValueError(
            "SQLite is disabled in HNA Tracker. Configure a PostgreSQL DATABASE_URL (no SQLite fallback)."
        )

    if drivername in {"postgres", "postgresql"}:
        parsed = parsed.set(drivername="postgresql+psycopg2")
    elif not drivername.startswith("postgresql"):
        raise ValueError(
            f"Unsupported database dialect '{drivername}'. PostgreSQL is the only supported application database."
        )

    host = (parsed.host or "").lower()
    if "@" in host:
        raise ValueError(
            "DATABASE_URL hostname contains '@' (caused by an unescaped '@' inside the database password). "
            "URL-encode special characters in the password (for example replace '@' with '%40')."
        )

    username = parsed.username or ""
    if host.endswith(".pooler.supabase.com") and username == "postgres":
        raise ValueError(
            "Supabase Session Pooler requires username 'postgres.<project-ref>' (got 'postgres'). "
            "Copy the Session Pooler URI directly from Supabase Dashboard -> Connect -> Session Pooler."
        )

    if (host.endswith(".supabase.co") or host.endswith(".supabase.com")) and "sslmode" not in parsed.query:
        parsed = parsed.update_query_dict({"sslmode": "require"})

    return parsed.render_as_string(hide_password=False)


def mask_database_url(raw_url: str) -> str:
    """Return a log-safe PostgreSQL URL with credentials masked."""
    cleaned = (raw_url or "").strip().strip("'\"")
    if not cleaned:
        return "<unset>"
    try:
        return make_url(cleaned).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-url>"


def format_safe_db_diagnostics(raw_url: str) -> str:
    """Return log-safe PostgreSQL connection metadata without passwords or secrets."""
    cleaned = (raw_url or "").strip().strip("'\"")
    if not cleaned:
        return "driver=<unset> host=<unset> port=<unset> database=<unset> username=<unset>"
    try:
        parsed = make_url(cleaned)
    except Exception:
        return "driver=<unparseable> host=<unparseable>"

    sslmode = parsed.query.get("sslmode", "<default>") if parsed.query else "<default>"
    return (
        f"driver={parsed.drivername or '<unset>'} "
        f"host={parsed.host or '<unset>'} "
        f"port={parsed.port or '<default>'} "
        f"database={parsed.database or '<unset>'} "
        f"username={parsed.username or '<unset>'} "
        f"sslmode={sslmode}"
    )


class Settings(BaseSettings):
    """Application settings loaded strictly from environment variables or .env file."""

    APP_NAME: str = "Pothys Swarna Mahal HNA Event Management System"
    APP_VERSION: str = "1.0.0"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    SECRET_KEY: str = _DEV_SECRET_DEFAULT
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    # Must be provided via environment variable or backend/.env (never hardcoded with credentials)
    DATABASE_URL: str = ""
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 300
    DB_CONNECT_TIMEOUT: int = 10

    BACKEND_CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
    BACKEND_CORS_ORIGIN_REGEX: str = ""

    # Never seed synthetic demo data unless explicitly enabled in a non-production environment
    SEED_DEMO_DATA: bool = False

    # Single shared login configuration
    SHARED_LOGIN_USERNAME: str = "HNA_TRACKER"
    SHARED_LOGIN_PASSWORD: str = ""
    SHARED_LOGIN_FULL_NAME: str = "HNA Tracker Operator"
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"

    @property
    def is_development_like(self) -> bool:
        return self.ENVIRONMENT.strip().lower() in {"development", "dev", "local", "test"}

    @property
    def allow_demo_seeding(self) -> bool:
        return bool(self.SEED_DEMO_DATA and self.is_development_like)

    @property
    def normalized_database_url(self) -> str:
        return normalize_postgresql_url(self.DATABASE_URL)

    @property
    def cors_origins(self) -> List[str]:
        return [origin.strip() for origin in self.BACKEND_CORS_ORIGINS.split(",") if origin.strip()]

    def validate_runtime(self) -> None:
        """Fail fast on invalid database or unsafe production configuration."""
        _ = self.normalized_database_url
        if self.is_production:
            if not self.SECRET_KEY or self.SECRET_KEY == _DEV_SECRET_DEFAULT or len(self.SECRET_KEY) < 32:
                raise ValueError("SECRET_KEY must be set to a strong 32+ character secret in production.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
