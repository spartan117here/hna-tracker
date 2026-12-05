# Pothys Swarna Mahal — HNA Event Management System

Production-oriented full-stack web application for managing Pothys Swarna Mahal's High Net-worth Customer (HNA) event invitation lifecycle, two-day event attendance, Excel workbook synchronization, cross-branch purchase attribution, and incentive governance.

## Key Capabilities
- **Master Excel Integration (`PSM HNI Invite Tracker.xlsx`)**:
  - Reads `Guest Tracker` Section A targets (`Chromepet: 300`, `Padi: 300`, ..., `Total: 1000`) and Section B customer rows (`rows 24–1023`).
  - Inspects OpenPyXL data validations and explicitly flags mismatches (such as the response dropdown on Column `I: Diamond - Cts`, whole-number constraint on Column `J: Silver - Weight`, missing Feb 6th validation on `K`, and `Other Store 1..7` vs Section A codes) without silently altering data.
  - Idempotent diff preview (`New`, `Updated`, `Unchanged`, `Conflicting`, `Rejected`) and admin-controlled column remapping.
  - Normalized employee-name matching that detects ambiguous/unmatched names without auto-attributing uncertain records.
- **Cross-Branch Purchase Attribution**:
  - Evaluates purchase eligibility strictly by `invoice_date` against event dates.
  - Prevents duplicate ERP invoices (`invoice_number` uniqueness) and queues unmatched/ambiguous customers for reconciliation.
  - Attributes eligible cross-branch purchases to the **original inviting salesperson and original inviting branch**, even if the customer bills at another participating Chennai branch or the employee subsequently transfers branches.
  - Records returns/cancellations via immutable adjustment records.
  - Keeps incentive calculations disabled until management approves the official incentive policy.
- **Mobile-First Single-Login Portal**:
  - Optimized around `360px–430px` mobile screens with bottom navigation (`Overview`, `Customers`, `Invites`, `Follow-ups`, `Attend`), slide-over drawer, and touch-friendly cards, while remaining functional on desktop.
  - Uses a single shared account configured via `SHARED_LOGIN_USERNAME` and `SHARED_LOGIN_PASSWORD`, bcrypt password hashing, stateless JWT sessions across concurrent devices, and login rate limiting.

## Technology Stack
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, React Router, TanStack Query, Recharts, Lucide React, Axios, React Hook Form, Zod, Vitest
- **Backend**: Python 3.13, FastAPI, SQLAlchemy 2.0, Pydantic v2, Alembic, PostgreSQL (with SQLite FK-enforced local fallback option), PyJWT, Bcrypt, Pandas, OpenPyXL, Pytest

## Project Structure
```text
hna-management-system/
├── backend/
│   ├── app/
│   │   ├── core/        # Config, JWT/Bcrypt security, rate limiter, auth deps, exceptions
│   │   ├── database/    # SQLAlchemy 2.0 Base, FlexibleJSON, engine/session
│   │   ├── models/      # 25 normalized ORM models across all modules
│   │   ├── schemas/     # Pydantic request/response contracts
│   │   ├── modules/     # FastAPI v1 route modules
│   │   ├── services/    # Excel sync, employee matching, attribution, seed, audit
│   │   └── main.py
│   ├── migrations/      # Alembic migrations
│   └── tests/           # Pytest integration & business scenario tests
├── frontend/            # Mobile-first React + TypeScript + Vite portal
├── docs/                # Architecture, schema, API, and setup documentation
├── docker-compose.yml
└── .env.example
```

## Quick Start
See [docs/setup-guide.md](docs/setup-guide.md) for Docker Compose PostgreSQL startup and local manual instructions.

### Shared Application Credentials (Configured via `.env`)
- **Username**: `HNA_TRACKER`
- **Password**: `HNA_1234` (stored as a bcrypt hash; never stored in plaintext)
