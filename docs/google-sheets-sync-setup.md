# Pothys HNA Tracker — Real-Time Google Sheets Synchronization Setup

## Data Architecture Overview

```
Google Sheets
   ├── Instant changes (edit / paste / row delete) ──▶ Google Apps Script Trigger ──▶ POST /api/v1/sheets-sync/webhook
   └── Periodic safety net (every 5 minutes)       ──▶ Apps Script / FastAPI Task ──▶ Google Sheets API v4 (Read-Only)
                                                                                              ▼
                                                                              Validation & Normalization Engine
                                                                                              ▼
                                                                                    Supabase PostgreSQL
                                                                                              ▼
                                                                                   Existing FastAPI APIs
                                                                                              ▼
                                                                       React Frontend (Auto-Refresh via Live Revision)
```

---

## Step 1: Google Cloud Service Account Setup

1. Open Google Cloud Console → select/create your project → **Enable Google Sheets API**.
2. Create a **Service Account** (e.g., `hna-sheets-reader@...iam.gserviceaccount.com`) with no broad admin permissions needed.
3. Create a JSON key for that Service Account.
4. Open each live Google Spreadsheet you want to connect and click **Share** → add the Service Account email with **Viewer** (Read-Only) access.

---

## Step 2: Render Backend Environment Variables

Set these variables on Render (never commit credentials into Git):

- `GOOGLE_SHEETS_SYNC_ENABLED=true`
- `GOOGLE_SERVICE_ACCOUNT_JSON=<paste single-line or base64 service-account JSON>`
- `GOOGLE_SHEETS_WEBHOOK_SECRET=<generate strong random 32+ char secret>`
- `GOOGLE_SHEETS_RECONCILE_INTERVAL_SECONDS=300`
- `GOOGLE_SHEETS_SYNC_POLL_INTERVAL_SECONDS=15`

Run Alembic migration on deploy / startup (`alembic upgrade head`).

---

## Step 3: Initial Spreadsheet Inspection & Approval (From HNA Tracker UI)

Go to **Settings → Google Sheets Real-Time Sync** (or `/imports` → Google Sheets tab):

1. Paste your actual **Google Spreadsheet ID** (from `docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/edit`).
2. Click **Inspect Live Spreadsheet** — the backend reads actual worksheets, headers, and sample rows without modifying the database.
3. Review/adjust the **column mapping**, **conflict policy** (`preserve_manual` or `sheet_wins`), and **deleted row policy** (`soft_deactivate`, `flag_reconciliation`, or `ignore`).
4. Click **Save Sync Source**, then run **Initial Sync Preview** to review proposed inserts, updates, duplicates, validation errors, and spreadsheet-vs-DB counts.
5. Click **Approve & Run Initial Sync**. Live webhook writes remain blocked for safety until this explicit approval succeeds.

---

## Step 4: Install Google Apps Script in Each Connected Spreadsheet

1. In the Google Sheet, open **Extensions → Apps Script**.
2. Copy the complete contents of [`google_apps_script/Code.gs`](../google_apps_script/Code.gs) into `Code.gs` and save.
3. Under **Project Settings → Script Properties**, add:
   - `HNA_BACKEND_BASE_URL`: `https://<your-render-domain>/api/v1`
   - `HNA_WEBHOOK_SECRET`: exact value of `GOOGLE_SHEETS_WEBHOOK_SECRET`
   - `HNA_HEADER_ROWS_JSON` *(optional)*: e.g. `{"Guest Tracker": 23}` (defaults automatically if omitted)
4. Run `HNA_SETUP_TRIGGERS` once (authorizing `SpreadsheetApp` and `UrlFetchApp`).

---

## Built-In Safety Guarantees

- **No infinite loops:** Communication is strictly one-way from Google Sheets → FastAPI → PostgreSQL.
- **Batched multi-row pastes:** `onInstallableEdit` reads entire edited/pasted ranges in one call and batches 200 rows per HTTP POST rather than firing per cell.
- **Duplicate protection:** Each webhook batch sends a deterministic `delivery_id` + HMAC signature; duplicate deliveries return `duplicate_ignored`.
- **Safe row removal:** Disappearing rows never `DELETE` historical purchases, attributions, follow-ups, or audit logs; records are soft-deactivated or flagged per policy.
- **Manual DB protection:** Edits made directly inside HNA Tracker UI flag `manually_protected = true` on linked sheet row states so `preserve_manual` prevents silent overwrites.
