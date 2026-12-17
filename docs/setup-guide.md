# Setup & Local Development Guide

## Option 1: Docker Compose (Recommended Production-Like Stack with PostgreSQL)

1. Copy `.env.example` to `.env` in the repository root and set strong credentials:
   - `POSTGRES_PASSWORD`
   - `SECRET_KEY` (at least 32 random characters)
2. Start PostgreSQL, FastAPI backend (with automatic `alembic upgrade head`), and React frontend:
   ```bash
   docker compose up --build
   ```
3. Access the services:
   - Frontend Portal: `http://localhost:5173`
   - Backend API & Swagger Docs: `http://localhost:8000/docs`

---

## Option 2: Local Manual Execution (Without Docker)

### Backend (FastAPI + Alembic)
1. Navigate to `backend/`:
   ```powershell
   cd backend
   ```
2. Install Python dependencies (`Python 3.11–3.13` recommended):
   ```powershell
   pip install -r requirements.txt
   ```
3. Configure `backend/.env` for **PostgreSQL** (Supabase Session Pooler or local Docker PostgreSQL):
   ```env
   DATABASE_URL=postgresql+psycopg2://postgres.[PROJECT-REF]:[YOUR-SUPABASE-DB-PASSWORD]@aws-0-[REGION].pooler.supabase.com:5432/postgres?sslmode=require
   SECRET_KEY=replace-with-a-32-char-random-secret
   SEED_DEMO_DATA=false
   ```
   SQLite is disabled in runtime; always supply a PostgreSQL connection string. See [docs/deployment-render-supabase.md](deployment-render-supabase.md) for Render + Supabase setup details.
4. Apply database migrations:
   ```powershell
   alembic upgrade head
   ```
5. Start the API server:
   ```powershell
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```

### Frontend (React + Vite + TypeScript)
1. Navigate to `frontend/`:
   ```powershell
   cd frontend
   npm install
   ```
2. Start the Vite dev server:
   ```powershell
   npm run dev
   ```
3. Open `http://localhost:5173` in your browser.

---

## Running Automated Tests

### Backend (Pytest API & Business Scenario Tests)
```powershell
cd backend
pytest -v
```

### Frontend (Vitest + Production TypeScript Check)
```powershell
cd frontend
npm run test
npm run build
```

---

## Pending Business Confirmations (Configurable in UI/Settings)
Do not hardcode these pending decisions in source code; update them via `/events`, `/branches`, `/followups`, `/incentives`, and `/settings` once confirmed by management and IT:
1. **Event Year**: Scheduled for Feb 6 & Feb 7; confirm official year on the Events page.
2. **Participating Branches**: Verify and rename the 5 Chennai participating branches on the Branches page.
3. **ERP Sales Feed**: Connect actual ERP invoice/product schema once IT approves ERP integration.
4. **Incentive Formula**: Calculation remains locked (`policy_pending`) until management approves the official percentage/formula.
5. **Follow-up Types & Workbook**: `Telecall` and `RLS` are active; 2 reserved follow-up slots and follow-up workbook layout remain configurable.
