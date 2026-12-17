# Render + Supabase PostgreSQL + Vercel Deployment Guide

## 1. Recommended Supabase Connection Method for Render

Use the **Supabase Session Pooler (`aws-0-<region>.pooler.supabase.com:5432`)** for the Render FastAPI backend.

Why Session Pooler (`:5432`) over the alternatives:
- **Direct connection (`db.<project-ref>.supabase.co:5432`)**: Defaults to IPv6 on Supabase unless the paid IPv4 add-on is enabled. Render web services connect reliably over IPv4, so direct IPv6 hosts can fail with network unreachable errors.
- **Transaction Pooler (`*.pooler.supabase.com:6543`)**: Runs in transaction pooling mode, which restricts session-scoped features and can interfere with Alembic migration locks.
- **Session Pooler (`*.pooler.supabase.com:5432`)**: IPv4-compatible, supports persistent SQLAlchemy connection pools and full Alembic schema migrations (`alembic upgrade head`), and enforces TLS (`sslmode=require`).

---

## 2. Obtaining Supabase PostgreSQL Connection Details

1. In your **Supabase Project Dashboard**, click **Connect** (or **Project Settings → Database**).
2. Choose **URI**, select **Method: Session pooler** (port `5432`).
3. Copy the connection string:
   ```text
   postgresql://postgres.[PROJECT-REF]:[YOUR-PASSWORD]@aws-0-[REGION].pooler.supabase.com:5432/postgres
   ```
4. Append `?sslmode=require` (the backend also adds `sslmode=require` automatically for Supabase hosts) and switch the scheme if desired to `postgresql+psycopg2://` (the backend normalizes `postgres://` and `postgresql://` automatically).
5. **Special characters in password:** URL-encode reserved characters in `[YOUR-PASSWORD]` (for example `@` -> `%40`, `#` -> `%23`, `/` -> `%2F`, `%` -> `%25`).

> **Note:** HNA Tracker enforces PostgreSQL exclusively. SQLite connection strings (`sqlite://...`) and fallbacks are disabled.

---

## 3. Running Alembic Migrations on Supabase PostgreSQL

From `backend/` with `DATABASE_URL` set to your Supabase Session Pooler URI:

```powershell
alembic upgrade head
```

This creates all 25 tables, indexes, constraints, `JSONB` columns, and `alembic_version`. Never create schema tables manually.

---

## 4. Migrating Data from Local `hna_local.db` (Optional / Repeatable)

Before committing anything to PostgreSQL, inspect `hna_local.db` (opened read-only; never deleted or modified):

```powershell
py -3.13 scripts/migrate_sqlite_to_postgres.py --inspect
```

Run a rolled-back dry run against Supabase PostgreSQL first:

```powershell
py -3.13 scripts/migrate_sqlite_to_postgres.py --dry-run
```

Commit genuine records and baseline configuration (synthetic demo customers, purchases, and legacy demo user accounts are **excluded by default**):

```powershell
py -3.13 scripts/migrate_sqlite_to_postgres.py --apply
```

To explicitly include demo records for a non-production staging database:

```powershell
py -3.13 scripts/migrate_sqlite_to_postgres.py --apply --include-demo
```

---

## 5. Render Backend Web Service Configuration

Create a **Web Service** on Render pointing to this repository:

- **Root Directory**: `backend`
- **Runtime**: Python 3 (`3.13.x`)
- **Build Command**: `pip install -r requirements.txt`
- **Start Command**: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path**: `/health`

### Required Render Environment Variables

| Variable | Example / Description |
| --- | --- |
| `ENVIRONMENT` | `production` |
| `DEBUG` | `false` |
| `DATABASE_URL` | `postgresql+psycopg2://postgres.[PROJECT-REF]:[PASSWORD]@aws-0-[REGION].pooler.supabase.com:5432/postgres?sslmode=require` |
| `SECRET_KEY` | Random 64-character secret (must be >= 32 chars in production) |
| `SEED_DEMO_DATA` | `false` (never enable in production) |
| `SHARED_LOGIN_USERNAME` | `HNA_TRACKER` |
| `SHARED_LOGIN_PASSWORD` | Strong initial password used only when `HNA_TRACKER` is created for the first time |
| `BACKEND_CORS_ORIGINS` | `https://your-app.vercel.app` (comma-separated exact origins) |
| `BACKEND_CORS_ORIGIN_REGEX` | Optional regex for Vercel preview branches, e.g. `https://your-app-.*\.vercel\.app` |
| `DB_POOL_SIZE` | `5` (keep modest so Supabase pooler limits are respected) |
| `DB_MAX_OVERFLOW` | `10` |

### Production Authentication Safeguard
- `HNA_TRACKER` password is always stored as a bcrypt hash (`rounds=12`).
- Existing `HNA_TRACKER` passwords in a `production` database are **never overwritten** on server restart; password updates occur strictly via **Settings → Change Password** (`/api/v1/auth/change-password`).

---

## 6. Vercel Frontend Configuration

Deploy `frontend/` on Vercel:
- **Framework Preset**: Vite
- **Root Directory**: `frontend`
- **Environment Variable**:
  - `VITE_API_BASE_URL` = `https://<your-render-backend>.onrender.com/api/v1`

Ensure your Vercel production domain (`https://...vercel.app`) is included in Render's `BACKEND_CORS_ORIGINS`.
