# REST API Documentation (`/api/v1`)

Interactive OpenAPI / Swagger UI is served automatically by FastAPI at `/docs` and ReDoc at `/redoc`.

## Authentication
All `/api/v1/*` endpoints except `/api/v1/auth/login` require an `Authorization: Bearer <jwt_token>` header.
- `POST /api/v1/auth/login`: Authenticate via `username_or_email` and `password`, returns JWT token and user profile.
- `GET /api/v1/auth/me`: Returns authenticated user, roles, branch/employee scope, and permissions.

## Users, Roles & Audit (Super Admin)
- `GET /api/v1/roles`: List available roles (`super_admin`, `admin`, `agm_ags`, `branch_manager`, `salesperson`).
- `GET /api/v1/users`: Paginated/searchable list of users.
- `POST /api/v1/users`: Create user with assigned roles, optional `branch_id`, and optional `employee_id`.
- `PATCH /api/v1/users/{user_id}`: Update user status, branch, roles, or password.
- `GET /api/v1/audit-logs`: Query immutable audit logs (`super_admin`, `admin`).

## Events & Branches
- `GET /api/v1/events`, `GET /api/v1/events/{id}`, `POST /api/v1/events`, `PATCH /api/v1/events/{id}`, `PUT /api/v1/events/{id}/source-targets`
- `GET /api/v1/branches`, `POST /api/v1/branches`, `PATCH /api/v1/branches/{id}` (branch managers scoped to own branch)

## Employees & Transfer History
- `GET /api/v1/employees` (role/branch scoped)
- `POST /api/v1/employees`
- `PATCH /api/v1/employees/{id}`
- `POST /api/v1/employees/{id}/transfer`: Updates current branch and inserts a dated `employee_branch_history` interval without altering existing invitation attributions.
- `GET /api/v1/employees/aliases`

## Customers, Invitations, Attendance & Follow-ups
- `GET /api/v1/customers`, `GET /api/v1/customers/{id}`, `POST /api/v1/customers`, `PATCH /api/v1/customers/{id}`
- `GET /api/v1/invitations`, `POST /api/v1/invitations`, `PATCH /api/v1/invitations/{id}`
- `POST /api/v1/invitations/{id}/resolve-employee`: Resolves an unmatched or ambiguous inviter name to an employee and freezes `inviting_branch_id`.
- `GET /api/v1/attendance`, `PUT /api/v1/attendance`: Records separate date rows for Feb 6 and Feb 7 (`Attended` / `No-show` / `Not applicable` + `Morning` / `Afternoon` / `Evening`).
- `GET /api/v1/followups/types`, `POST /api/v1/followups/types`, `PATCH /api/v1/followups/types/{id}`
- `GET /api/v1/followups`, `POST /api/v1/followups`

## Excel Import & Synchronization
- `GET /api/v1/imports`: List import batches.
- `GET /api/v1/imports/template/download?include_demo_rows=false`: Download `PSM HNI Invite Tracker` formatted `.xlsx`.
- `POST /api/v1/imports/preview`: Multipart `.xlsx` upload; inspects sheets, header row, Section A targets, Excel validation anomalies, employee matches, and row diff (`new`/`updated`/`unchanged`/`conflicting`/`rejected`).
- `POST /api/v1/imports/{batch_id}/remap`: Re-evaluate preview rows after adjusting column mapping.
- `POST /api/v1/imports/{batch_id}/confirm`: Atomically commit idempotent changes and record `import_row_errors` + `import_change_logs`.
- `GET /api/v1/imports/{batch_id}/errors`: Inspect row-level errors and change diffs.

## Purchases, Cross-Branch Attribution & Incentives
- `GET /api/v1/purchases`, `POST /api/v1/purchases` (rejects duplicate `invoice_number` with `409 Conflict`, verifies `invoice_date` against event dates, attributes eligible sales to original inviter)
- `GET /api/v1/purchases/reconciliation`, `POST /api/v1/purchases/reconciliation/{id}/resolve`
- `POST /api/v1/purchases/{id}/adjustments`: Records returns/cancellations and reverses/adjusts attribution & incentive eligibility.
- `GET /api/v1/attributions`
- `GET /api/v1/incentives/policies`, `PATCH /api/v1/incentives/policies/{id}`
- `GET /api/v1/incentives`, `POST /api/v1/incentives/{id}/approve` (blocked until policy formula is approved)

## Dashboard, Reports & Settings
- `GET /api/v1/reports/dashboard`: Role-scoped live dashboard metrics and charts.
- `GET /api/v1/reports/{report_type}?export=csv|xlsx`: Reports for `branch-wise`, `employee-wise`, `source-progress`, `invitations`, `customer-responses`, `attendance`, `metal-summary`, `purchase-attributions`, and `incentives`.
- `GET /api/v1/settings`, `PATCH /api/v1/settings/{setting_key}`
