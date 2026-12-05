# Pothys Swarna Mahal HNA Event Management System — Architecture

## 1. Architectural Pattern
The system is designed as a **modular monolith** backed by **PostgreSQL** and **FastAPI** (SQLAlchemy 2.0 + Pydantic v2 + Alembic), paired with a **React + TypeScript + Vite** single-page portal.

Key architectural principles:
1. **Service-Layer Separation**: API route handlers in `backend/app/modules/` handle HTTP transport, Pydantic validation, and RBAC dependency enforcement, while domain logic lives in `backend/app/services/` (`excel_import_service.py`, `employee_matching_service.py`, `purchase_attribution_service.py`, `audit_service.py`, `seed_service.py`).
2. **Backend-Enforced RBAC**: Permissions and branch/employee scoping (`enforce_branch_access`, `enforce_employee_access`) are enforced inside FastAPI dependencies on every query and mutation, independent of frontend UI visibility.
3. **Immutable Historical Attribution**:
   - `invitations.inviting_branch_id` snapshots the salesperson's branch at invitation creation.
   - Subsequent transfers recorded in `employee_branch_history` update `employees.current_branch_id` without mutating prior invitation or purchase attribution credits.
   - Cross-branch ERP purchases store `purchasing_branch_id` separately from `original_inviting_branch_id` and `original_inviting_employee_id`.
4. **Honest Pending-Decision Architecture**: Unresolved business parameters (event year, 5 participating Chennai branches, ERP connector schema, incentive formula, and remaining follow-up types) are isolated into configurable settings and guarded database flags.

## 2. System Component Diagram

```mermaid
flowchart LR
    UI["React + TypeScript SPA (Vite / Tailwind / TanStack Query)"]
    API["FastAPI Modular Monolith (/api/v1)"]
    SVC["Domain Services (Excel Sync, Employee Matching, Cross-Branch Attribution, Audit)"]
    DB["PostgreSQL Database (SQLAlchemy 2.0 + Alembic)"]
    XLS["Master Excel Workbooks (.xlsx via OpenPyXL + Pandas)"]

    UI -->|"JWT Bearer + REST JSON"| API
    API --> SVC
    SVC --> DB
    XLS -->|"Upload / Preview / Remap / Confirm"| SVC
```

## 3. Entity Relationship Diagram (Core Domain)

```mermaid
erDiagram
    branches ||--o{ employees : "current_branch_id"
    branches ||--o{ employee_branch_history : "branch_id"
    employees ||--o{ employee_branch_history : "employee_id"
    employees ||--o{ employee_name_aliases : "employee_id"
    branches ||--o{ users : "branch_id"
    employees ||--o| users : "employee_id"
    users ||--o{ user_roles : "user_id"
    roles ||--o{ user_roles : "role_id"
    roles ||--o{ role_permissions : "role_id"
    permissions ||--o{ role_permissions : "permission_id"

    events ||--o{ event_source_targets : "event_id"
    branches ||--o{ event_source_targets : "branch_id"
    events ||--o{ invitations : "event_id"
    customers ||--o{ invitations : "customer_id"
    employees ||--o{ invitations : "inviting_employee_id"
    branches ||--o{ invitations : "inviting_branch_id"
    import_batches ||--o{ invitations : "source_import_id"

    invitations ||--o{ event_attendance : "invitation_id"
    invitations ||--o{ followups : "invitation_id"
    followup_types ||--o{ followups : "followup_type_id"

    events ||--o{ purchases : "event_id"
    branches ||--o{ purchases : "purchasing_branch_id"
    customers ||--o{ purchases : "customer_id"
    purchases ||--o{ purchase_items : "purchase_id"
    purchases ||--o| purchase_attributions : "purchase_id"
    purchases ||--o| purchase_reconciliation_queue : "purchase_id"
    purchases ||--o{ purchase_adjustments : "purchase_id"
    invitations ||--o{ purchase_attributions : "invitation_id"
    purchase_attributions ||--o| incentives : "purchase_attribution_id"
    incentive_policies ||--o{ incentives : "policy_id"
    incentives ||--o{ incentive_approvals : "incentive_id"
```
