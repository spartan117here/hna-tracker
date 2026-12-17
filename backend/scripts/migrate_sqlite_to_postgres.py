"""
Safe, idempotent SQLite (hna_local.db) to PostgreSQL inspection and migration utility.

Features:
- Opens SQLite strictly in read-only mode (never modifies or deletes hna_local.db).
- Classifies records into Reference/Config, Shared Auth, Synthetic Demo, and Genuine Business Data.
- Excludes synthetic demo records and legacy disabled demo users by default (--include-demo to opt in).
- Coerces SQLite values (0/1 ints, ISO dates/datetimes, JSON strings, decimals) to strict PostgreSQL types.
- Migrates tables in strict foreign-key dependency order inside a single PostgreSQL transaction.
- Deduplicates by natural keys to remain idempotent and preserves relationships via ID mapping.
- Never resets an existing production HNA_TRACKER password and never logs secrets or password hashes.
- Synchronizes PostgreSQL SERIAL sequences after migration.

Usage (from backend/):
  py -3.13 scripts/migrate_sqlite_to_postgres.py --inspect
  py -3.13 scripts/migrate_sqlite_to_postgres.py --dry-run
  py -3.13 scripts/migrate_sqlite_to_postgres.py --apply
  py -3.13 scripts/migrate_sqlite_to_postgres.py --apply --include-demo
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.sql.sqltypes import Boolean, Date, DateTime, Integer, Numeric

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: F401 - register all tables on Base.metadata
from app.core.config import get_settings, mask_database_url, normalize_postgresql_url
from app.database.base import Base, FlexibleJSON


DEMO_EMPLOYEE_CODES = {"EMP001", "EMP002", "EMP003", "EMP004", "EMP005", "EMP006", "EMP007", "EMP008"}
LEGACY_DEMO_USERNAMES = {"superadmin", "admin", "agm", "mgr_chromepet", "mgr_padi", "sales_arjun"}

# Strict FK dependency order for insertion
MIGRATION_TABLE_ORDER = [
    "roles",
    "permissions",
    "role_permissions",
    "branches",
    "events",
    "event_source_targets",
    "followup_types",
    "employees",
    "users",
    "user_roles",
    "system_settings",
    "incentive_policies",
    "employee_branch_history",
    "employee_name_aliases",
    "import_batches",
    "import_row_errors",
    "import_change_logs",
    "customers",
    "invitations",
    "event_attendance",
    "followups",
    "purchases",
    "purchase_items",
    "purchase_attributions",
    "purchase_reconciliation_queue",
    "purchase_adjustments",
    "incentives",
    "incentive_approvals",
    "audit_logs",
]

# Foreign key remappings: table -> {column: referenced_table}
FK_COLUMN_TARGETS: Dict[str, Dict[str, str]] = {
    "role_permissions": {"role_id": "roles", "permission_id": "permissions"},
    "event_source_targets": {"event_id": "events", "branch_id": "branches"},
    "employees": {"current_branch_id": "branches"},
    "users": {"branch_id": "branches", "employee_id": "employees"},
    "user_roles": {"user_id": "users", "role_id": "roles"},
    "incentive_policies": {"event_id": "events", "approved_by_user_id": "users"},
    "employee_branch_history": {"employee_id": "employees", "branch_id": "branches"},
    "employee_name_aliases": {"employee_id": "employees", "resolved_by_user_id": "users"},
    "import_batches": {"event_id": "events", "uploaded_by_user_id": "users"},
    "import_row_errors": {"import_batch_id": "import_batches", "resolved_by_user_id": "users"},
    "import_change_logs": {"import_batch_id": "import_batches"},
    "invitations": {
        "event_id": "events",
        "customer_id": "customers",
        "inviting_employee_id": "employees",
        "inviting_branch_id": "branches",
        "source_import_id": "import_batches",
    },
    "event_attendance": {"invitation_id": "invitations", "recorded_by_user_id": "users"},
    "followups": {
        "invitation_id": "invitations",
        "followup_type_id": "followup_types",
        "employee_id": "employees",
        "source_import_id": "import_batches",
    },
    "purchases": {
        "event_id": "events",
        "purchasing_branch_id": "branches",
        "customer_id": "customers",
        "source_import_id": "import_batches",
    },
    "purchase_items": {"purchase_id": "purchases"},
    "purchase_attributions": {
        "purchase_id": "purchases",
        "invitation_id": "invitations",
        "original_inviting_employee_id": "employees",
        "original_inviting_branch_id": "branches",
        "purchasing_branch_id": "branches",
    },
    "purchase_reconciliation_queue": {
        "purchase_id": "purchases",
        "resolved_customer_id": "customers",
        "resolved_by_user_id": "users",
    },
    "purchase_adjustments": {"purchase_id": "purchases", "created_by_user_id": "users"},
    "incentives": {
        "event_id": "events",
        "policy_id": "incentive_policies",
        "purchase_attribution_id": "purchase_attributions",
        "employee_id": "employees",
        "branch_id": "branches",
    },
    "incentive_approvals": {"incentive_id": "incentives", "approved_by_user_id": "users"},
    "system_settings": {"updated_by_user_id": "users"},
    "audit_logs": {"user_id": "users"},
}


@dataclass
class ClassificationResult:
    table_rows: Dict[str, List[Dict[str, Any]]]
    selected_ids: Dict[str, Set[int]]
    demo_ids: Dict[str, Set[int]]
    genuine_ids: Dict[str, Set[int]]
    reference_counts: Dict[str, int]
    legacy_demo_user_ids: Set[int]


def open_sqlite_readonly(sqlite_path: Path) -> sqlite3.Connection:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")
    uri = f"file:{sqlite_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_json_safe(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (dict, list, bool, int, float)):
        return val
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None
        return json.loads(stripped)
    return val


def coerce_row_for_postgres(table_name: str, row: Dict[str, Any]) -> Dict[str, Any]:
    """Convert SQLite storage representations into strict Python types expected by PostgreSQL."""
    table = Base.metadata.tables[table_name]
    out: Dict[str, Any] = {}
    for col in table.columns:
        if col.name not in row:
            continue
        val = row[col.name]
        if val is None:
            out[col.name] = None
            continue

        col_type = col.type
        if isinstance(col_type, Boolean):
            out[col.name] = bool(int(val)) if isinstance(val, (int, str)) and str(val).isdigit() else bool(val)
        elif isinstance(col_type, Integer):
            out[col.name] = int(val)
        elif isinstance(col_type, Numeric):
            out[col.name] = Decimal(str(val))
        elif isinstance(col_type, Date):
            out[col.name] = val if isinstance(val, date) and not isinstance(val, datetime) else date.fromisoformat(str(val)[:10])
        elif isinstance(col_type, DateTime):
            if isinstance(val, datetime):
                dt = val
            else:
                dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
            out[col.name] = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        elif isinstance(col_type, FlexibleJSON):
            out[col.name] = _parse_json_safe(val)
        else:
            out[col.name] = val
    return out


def _is_demo_customer(row: Dict[str, Any]) -> bool:
    ext_id = (row.get("external_customer_id") or "").strip().upper()
    name = (row.get("customer_name") or "").strip()
    notes = (row.get("notes") or "").strip()
    if ext_id.startswith("SYN-CUST-"):
        return True
    if notes == "Synthetic demonstration record" and name.endswith("(Demo)"):
        return True
    return False


def _is_demo_purchase(row: Dict[str, Any], demo_customer_ids: Set[int]) -> bool:
    inv_no = (row.get("invoice_number") or "").strip().upper()
    if inv_no.startswith("DEMO-"):
        return True
    cid = row.get("customer_id")
    if cid is not None and int(cid) in demo_customer_ids:
        return True
    return False


def classify_sqlite_data(
    conn: sqlite3.Connection,
    *,
    include_demo: bool = False,
    include_audit_logs: bool = False,
) -> ClassificationResult:
    """Inspect all tables in hna_local.db and separate reference, demo, and genuine business records."""
    existing_tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    table_rows: Dict[str, List[Dict[str, Any]]] = {}
    for tbl in MIGRATION_TABLE_ORDER:
        if tbl in existing_tables:
            raw_rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{tbl}"').fetchall()]
            table_rows[tbl] = [coerce_row_for_postgres(tbl, r) for r in raw_rows]
        else:
            table_rows[tbl] = []

    shared_username = get_settings().SHARED_LOGIN_USERNAME.strip()

    # 1. Classify users (preserve only shared account; exclude legacy disabled demo logins)
    legacy_demo_user_ids: Set[int] = set()
    active_shared_user_ids: Set[int] = set()
    for u in table_rows["users"]:
        uname = (u.get("username") or "").strip()
        email = (u.get("email") or "").lower()
        if uname == shared_username:
            active_shared_user_ids.add(u["id"])
        elif uname in LEGACY_DEMO_USERNAMES or email.endswith("@pothys-hna.demo"):
            legacy_demo_user_ids.add(u["id"])

    # 2. Customers & Purchases first to detect genuine vs demo graph
    demo_customer_ids: Set[int] = {c["id"] for c in table_rows["customers"] if _is_demo_customer(c)}
    genuine_customer_ids: Set[int] = {c["id"] for c in table_rows["customers"] if c["id"] not in demo_customer_ids}

    demo_purchase_ids: Set[int] = {
        p["id"] for p in table_rows["purchases"] if _is_demo_purchase(p, demo_customer_ids)
    }
    genuine_purchase_ids: Set[int] = {p["id"] for p in table_rows["purchases"] if p["id"] not in demo_purchase_ids}

    # Any customer referenced by a genuine purchase is promoted to genuine
    for p in table_rows["purchases"]:
        if p["id"] in genuine_purchase_ids and p.get("customer_id") is not None:
            cid = p["customer_id"]
            demo_customer_ids.discard(cid)
            genuine_customer_ids.add(cid)

    # 3. Invitations, Attendance, Followups
    genuine_invitation_ids = {
        inv["id"] for inv in table_rows["invitations"] if inv["customer_id"] in genuine_customer_ids
    }
    demo_invitation_ids = {
        inv["id"] for inv in table_rows["invitations"] if inv["id"] not in genuine_invitation_ids
    }

    genuine_attendance_ids = {
        att["id"] for att in table_rows["event_attendance"] if att["invitation_id"] in genuine_invitation_ids
    }
    demo_attendance_ids = {
        att["id"] for att in table_rows["event_attendance"] if att["id"] not in genuine_attendance_ids
    }

    genuine_followup_ids = {
        fu["id"] for fu in table_rows["followups"] if fu["invitation_id"] in genuine_invitation_ids
    }
    demo_followup_ids = {
        fu["id"] for fu in table_rows["followups"] if fu["id"] not in genuine_followup_ids
    }

    # 4. Purchase child records & Incentives
    genuine_attr_ids = {
        pa["id"] for pa in table_rows["purchase_attributions"] if pa["purchase_id"] in genuine_purchase_ids
    }
    demo_attr_ids = {
        pa["id"] for pa in table_rows["purchase_attributions"] if pa["id"] not in genuine_attr_ids
    }
    genuine_pitem_ids = {
        pi["id"] for pi in table_rows["purchase_items"] if pi["purchase_id"] in genuine_purchase_ids
    }
    demo_pitem_ids = {
        pi["id"] for pi in table_rows["purchase_items"] if pi["id"] not in genuine_pitem_ids
    }
    genuine_recon_ids = {
        pq["id"] for pq in table_rows["purchase_reconciliation_queue"] if pq["purchase_id"] in genuine_purchase_ids
    }
    demo_recon_ids = {
        pq["id"] for pq in table_rows["purchase_reconciliation_queue"] if pq["id"] not in genuine_recon_ids
    }
    genuine_adj_ids = {
        adj["id"] for adj in table_rows["purchase_adjustments"] if adj["purchase_id"] in genuine_purchase_ids
    }
    demo_adj_ids = {
        adj["id"] for adj in table_rows["purchase_adjustments"] if adj["id"] not in genuine_adj_ids
    }
    genuine_incentive_ids = {
        inc["id"] for inc in table_rows["incentives"] if inc["purchase_attribution_id"] in genuine_attr_ids
    }
    demo_incentive_ids = {
        inc["id"] for inc in table_rows["incentives"] if inc["id"] not in genuine_incentive_ids
    }
    genuine_inc_app_ids = {
        ia["id"] for ia in table_rows["incentive_approvals"] if ia["incentive_id"] in genuine_incentive_ids
    }
    demo_inc_app_ids = {
        ia["id"] for ia in table_rows["incentive_approvals"] if ia["id"] not in genuine_inc_app_ids
    }

    # 5. Employees (demo seed employees unless referenced by any genuine invitation/followup/attribution/incentive)
    protected_emp_ids: Set[int] = set()
    for inv in table_rows["invitations"]:
        if inv["id"] in genuine_invitation_ids and inv.get("inviting_employee_id") is not None:
            protected_emp_ids.add(inv["inviting_employee_id"])
    for fu in table_rows["followups"]:
        if fu["id"] in genuine_followup_ids and fu.get("employee_id") is not None:
            protected_emp_ids.add(fu["employee_id"])
    for pa in table_rows["purchase_attributions"]:
        if pa["id"] in genuine_attr_ids:
            protected_emp_ids.add(pa["original_inviting_employee_id"])
    for inc in table_rows["incentives"]:
        if inc["id"] in genuine_incentive_ids:
            protected_emp_ids.add(inc["employee_id"])

    demo_emp_ids = {
        emp["id"]
        for emp in table_rows["employees"]
        if emp["employee_code"] in DEMO_EMPLOYEE_CODES and emp["id"] not in protected_emp_ids
    }
    genuine_emp_ids = {
        emp["id"] for emp in table_rows["employees"] if emp["id"] not in demo_emp_ids
    }
    genuine_emp_hist_ids = {
        eh["id"] for eh in table_rows["employee_branch_history"] if eh["employee_id"] in genuine_emp_ids
    }
    demo_emp_hist_ids = {
        eh["id"] for eh in table_rows["employee_branch_history"] if eh["id"] not in genuine_emp_hist_ids
    }
    genuine_alias_ids = {
        al["id"] for al in table_rows["employee_name_aliases"] if al["employee_id"] in genuine_emp_ids
    }
    demo_alias_ids = {
        al["id"] for al in table_rows["employee_name_aliases"] if al["id"] not in genuine_alias_ids
    }

    # 6. Import batches (exclude empty template test previews unless used or --include-demo)
    used_import_ids: Set[int] = set()
    for inv in table_rows["invitations"]:
        if inv["id"] in genuine_invitation_ids and inv.get("source_import_id") is not None:
            used_import_ids.add(inv["source_import_id"])
    for fu in table_rows["followups"]:
        if fu["id"] in genuine_followup_ids and fu.get("source_import_id") is not None:
            used_import_ids.add(fu["source_import_id"])
    for p in table_rows["purchases"]:
        if p["id"] in genuine_purchase_ids and p.get("source_import_id") is not None:
            used_import_ids.add(p["source_import_id"])

    demo_import_ids: Set[int] = set()
    genuine_import_ids: Set[int] = set()
    for ib in table_rows["import_batches"]:
        stats = ib.get("summary_stats") or {}
        is_blank_preview = (
            ib["id"] not in used_import_ids
            and ib.get("status") == "previewed"
            and int(stats.get("total_non_empty_rows", 0) or 0) == 0
        )
        if is_blank_preview:
            demo_import_ids.add(ib["id"])
        else:
            genuine_import_ids.add(ib["id"])

    genuine_import_err_ids = {
        re_row["id"] for re_row in table_rows["import_row_errors"] if re_row["import_batch_id"] in genuine_import_ids
    }
    demo_import_err_ids = {
        re_row["id"] for re_row in table_rows["import_row_errors"] if re_row["id"] not in genuine_import_err_ids
    }
    genuine_import_log_ids = {
        cl["id"] for cl in table_rows["import_change_logs"] if cl["import_batch_id"] in genuine_import_ids
    }
    demo_import_log_ids = {
        cl["id"] for cl in table_rows["import_change_logs"] if cl["id"] not in genuine_import_log_ids
    }

    demo_ids: Dict[str, Set[int]] = {
        "customers": demo_customer_ids,
        "employees": demo_emp_ids,
        "employee_branch_history": demo_emp_hist_ids,
        "employee_name_aliases": demo_alias_ids,
        "invitations": demo_invitation_ids,
        "event_attendance": demo_attendance_ids,
        "followups": demo_followup_ids,
        "purchases": demo_purchase_ids,
        "purchase_items": demo_pitem_ids,
        "purchase_attributions": demo_attr_ids,
        "purchase_reconciliation_queue": demo_recon_ids,
        "purchase_adjustments": demo_adj_ids,
        "incentives": demo_incentive_ids,
        "incentive_approvals": demo_inc_app_ids,
        "import_batches": demo_import_ids,
        "import_row_errors": demo_import_err_ids,
        "import_change_logs": demo_import_log_ids,
    }
    genuine_ids: Dict[str, Set[int]] = {
        "customers": genuine_customer_ids,
        "employees": genuine_emp_ids,
        "employee_branch_history": genuine_emp_hist_ids,
        "employee_name_aliases": genuine_alias_ids,
        "invitations": genuine_invitation_ids,
        "event_attendance": genuine_attendance_ids,
        "followups": genuine_followup_ids,
        "purchases": genuine_purchase_ids,
        "purchase_items": genuine_pitem_ids,
        "purchase_attributions": genuine_attr_ids,
        "purchase_reconciliation_queue": genuine_recon_ids,
        "purchase_adjustments": genuine_adj_ids,
        "incentives": genuine_incentive_ids,
        "incentive_approvals": genuine_inc_app_ids,
        "import_batches": genuine_import_ids,
        "import_row_errors": genuine_import_err_ids,
        "import_change_logs": genuine_import_log_ids,
    }

    # Reference/config tables
    selected_ids: Dict[str, Set[int]] = {}
    reference_tables = [
        "roles",
        "permissions",
        "branches",
        "events",
        "event_source_targets",
        "followup_types",
        "system_settings",
        "incentive_policies",
    ]
    reference_counts: Dict[str, int] = {}
    for tbl in reference_tables:
        ids = {r["id"] for r in table_rows[tbl]}
        selected_ids[tbl] = ids
        reference_counts[tbl] = len(ids)

    selected_ids["users"] = set(active_shared_user_ids)
    reference_counts["users"] = len(active_shared_user_ids)

    # Composite tables handled without single id PK
    for tbl, g_set in genuine_ids.items():
        d_set = demo_ids[tbl]
        selected_ids[tbl] = (g_set | d_set) if include_demo else set(g_set)

    selected_ids["audit_logs"] = (
        {r["id"] for r in table_rows["audit_logs"]} if include_audit_logs else set()
    )

    return ClassificationResult(
        table_rows=table_rows,
        selected_ids=selected_ids,
        demo_ids=demo_ids,
        genuine_ids=genuine_ids,
        reference_counts=reference_counts,
        legacy_demo_user_ids=legacy_demo_user_ids,
    )


def print_inspection_report(res: ClassificationResult, include_demo: bool) -> None:
    print("\n=== SQLite (hna_local.db) Data Classification Report ===")
    print("1. Shared Login & Legacy Accounts:")
    print(f"   - Active shared account(s) selected: {len(res.selected_ids['users'])} (HNA_TRACKER preserved; password hashes NOT printed)")
    print(f"   - Legacy multi-user demo accounts excluded: {len(res.legacy_demo_user_ids)}")

    print("\n2. Baseline Reference & Configuration Tables:")
    for tbl, cnt in res.reference_counts.items():
        if tbl != "users":
            print(f"   - {tbl}: {cnt} record(s)")

    print("\n3. Business Data Classification (Genuine vs Synthetic Demo):")
    for tbl in [
        "employees",
        "employee_branch_history",
        "employee_name_aliases",
        "customers",
        "invitations",
        "event_attendance",
        "followups",
        "purchases",
        "purchase_items",
        "purchase_attributions",
        "purchase_reconciliation_queue",
        "purchase_adjustments",
        "incentives",
        "incentive_approvals",
        "import_batches",
        "import_row_errors",
        "import_change_logs",
    ]:
        g_cnt = len(res.genuine_ids[tbl])
        d_cnt = len(res.demo_ids[tbl])
        sel_cnt = len(res.selected_ids[tbl])
        print(f"   - {tbl:30s} genuine={g_cnt:4d} | demo={d_cnt:4d} | will_migrate={sel_cnt:4d}")

    print(f"\nDemo inclusion mode: {'ENABLED (--include-demo)' if include_demo else 'DISABLED (production-safe default)'}")


def _lookup_existing_id(pg_conn, table_name: str, row: Dict[str, Any]) -> Optional[int]:
    """Resolve an existing PostgreSQL primary key by stable natural key to prevent duplicates."""
    tbl = Base.metadata.tables[table_name]
    natural_filters: List[Tuple[str, ...]] = {
        "roles": [("code",)],
        "permissions": [("code",)],
        "branches": [("branch_code",)],
        "events": [("event_code",)],
        "event_source_targets": [("event_id", "source_name")],
        "followup_types": [("code",)],
        "employees": [("employee_code",)],
        "users": [("username",)],
        "user_roles": [("user_id", "role_id")],
        "system_settings": [("setting_key",)],
        "incentive_policies": [("event_id", "policy_name")],
        "employee_name_aliases": [("alias_name",)],
        "customers": [("external_customer_id",)],
        "invitations": [("event_id", "customer_id")],
        "event_attendance": [("invitation_id", "event_date")],
        "purchases": [("invoice_number",)],
        "purchase_attributions": [("purchase_id",)],
        "purchase_reconciliation_queue": [("purchase_id",)],
        "incentives": [("purchase_attribution_id",)],
    }.get(table_name, [])

    for cols in natural_filters:
        values = [row.get(c) for c in cols]
        if any(v is None for v in values):
            continue
        stmt = select(tbl.c.id)
        for c, v in zip(cols, values):
            stmt = stmt.where(tbl.c[c] == v)
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    # Extra natural checks for nullable external_customer_id or composite-without-unique-constraint tables
    if table_name == "customers" and not row.get("external_customer_id"):
        stmt = select(tbl.c.id).where(
            tbl.c.customer_name == row.get("customer_name"),
            tbl.c.mobile_number == row.get("mobile_number"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "import_batches":
        stmt = select(tbl.c.id).where(
            tbl.c.event_id == row.get("event_id"),
            tbl.c.file_hash == row.get("file_hash"),
            tbl.c.sheet_name == row.get("sheet_name"),
            tbl.c.created_at == row.get("created_at"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "followups":
        stmt = select(tbl.c.id).where(
            tbl.c.invitation_id == row.get("invitation_id"),
            tbl.c.followup_type_id == row.get("followup_type_id"),
            tbl.c.followup_date == row.get("followup_date"),
            tbl.c.response_status == row.get("response_status"),
        )
        if row.get("external_row_hash"):
            stmt = stmt.where(tbl.c.external_row_hash == row.get("external_row_hash"))
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "employee_branch_history":
        stmt = select(tbl.c.id).where(
            tbl.c.employee_id == row.get("employee_id"),
            tbl.c.branch_id == row.get("branch_id"),
            tbl.c.effective_from == row.get("effective_from"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "purchase_items":
        stmt = select(tbl.c.id).where(
            tbl.c.purchase_id == row.get("purchase_id"),
            tbl.c.item_description == row.get("item_description"),
            tbl.c.item_amount == row.get("item_amount"),
            tbl.c.quantity == row.get("quantity"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "purchase_adjustments":
        stmt = select(tbl.c.id).where(
            tbl.c.purchase_id == row.get("purchase_id"),
            tbl.c.adjustment_type == row.get("adjustment_type"),
            tbl.c.adjustment_date == row.get("adjustment_date"),
            tbl.c.adjustment_amount == row.get("adjustment_amount"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "incentive_approvals":
        stmt = select(tbl.c.id).where(
            tbl.c.incentive_id == row.get("incentive_id"),
            tbl.c.action == row.get("action"),
            tbl.c.created_at == row.get("created_at"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "import_row_errors":
        stmt = select(tbl.c.id).where(
            tbl.c.import_batch_id == row.get("import_batch_id"),
            tbl.c.row_number == row.get("row_number"),
            tbl.c.error_code == row.get("error_code"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    if table_name == "import_change_logs":
        stmt = select(tbl.c.id).where(
            tbl.c.import_batch_id == row.get("import_batch_id"),
            tbl.c.row_number == row.get("row_number"),
            tbl.c.entity_type == row.get("entity_type"),
            tbl.c.action == row.get("action"),
        )
        found = pg_conn.execute(stmt).scalar_one_or_none()
        if found is not None:
            return int(found)

    return None


def _remap_foreign_keys(table_name: str, row: Dict[str, Any], id_map: Dict[str, Dict[int, int]]) -> Tuple[Dict[str, Any], bool]:
    """Translate SQLite primary/foreign keys to PostgreSQL target IDs. Returns (remapped_row, skip_row)."""
    fk_specs = FK_COLUMN_TARGETS.get(table_name, {})
    remapped = dict(row)
    for col, ref_table in fk_specs.items():
        src_val = row.get(col)
        if src_val is None:
            continue
        mapped_id = id_map.get(ref_table, {}).get(int(src_val))
        if mapped_id is None:
            # Nullable user references (e.g. legacy deleted user) fall back cleanly to NULL
            col_obj = Base.metadata.tables[table_name].c[col]
            if col_obj.nullable:
                remapped[col] = None
            else:
                return remapped, True
        else:
            remapped[col] = mapped_id

    if table_name == "purchase_reconciliation_queue" and remapped.get("candidate_customer_ids"):
        cust_map = id_map.get("customers", {})
        remapped["candidate_customer_ids"] = [
            cust_map.get(int(cid), int(cid)) for cid in remapped["candidate_customer_ids"]
        ]
    return remapped, False


def _sync_postgres_sequences(pg_conn, tables_with_id: Iterable[str]) -> None:
    for tbl in tables_with_id:
        pg_conn.execute(
            text(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('{tbl}', 'id'),
                    COALESCE((SELECT MAX(id) FROM "{tbl}"), 1),
                    (SELECT MAX(id) FROM "{tbl}") IS NOT NULL
                )
                """
            )
        )


def migrate_to_postgres(
    sqlite_path: Path,
    target_url: str,
    *,
    include_demo: bool = False,
    include_audit_logs: bool = False,
    apply_changes: bool = False,
) -> Dict[str, Dict[str, int]]:
    pg_url = normalize_postgresql_url(target_url)
    sqlite_conn = open_sqlite_readonly(sqlite_path)
    try:
        classification = classify_sqlite_data(
            sqlite_conn,
            include_demo=include_demo,
            include_audit_logs=include_audit_logs,
        )
    finally:
        sqlite_conn.close()

    engine: Engine = create_engine(pg_url, pool_pre_ping=True, future=True)
    summary: Dict[str, Dict[str, int]] = {}

    try:
        inspector = inspect(engine)
        if not inspector.has_table("alembic_version") or not inspector.has_table("customers"):
            raise RuntimeError(
                "Target PostgreSQL database schema is missing. Run 'alembic upgrade head' before migrating data."
            )

        with engine.connect() as pg_conn:
            trans = pg_conn.begin()
            try:
                id_map: Dict[str, Dict[int, int]] = {tbl: {} for tbl in MIGRATION_TABLE_ORDER}
                tables_with_serial_id: List[str] = []

                for tbl_name in MIGRATION_TABLE_ORDER:
                    tbl = Base.metadata.tables[tbl_name]
                    has_id_col = "id" in tbl.c
                    if has_id_col:
                        tables_with_serial_id.append(tbl_name)

                    rows = classification.table_rows.get(tbl_name, [])
                    # Special handling for composite junction tables
                    if tbl_name == "role_permissions":
                        role_map = id_map["roles"]
                        perm_map = id_map["permissions"]
                        existing_pairs = {
                            (int(r[0]), int(r[1]))
                            for r in pg_conn.execute(select(tbl.c.role_id, tbl.c.permission_id)).fetchall()
                        }
                        inserted = 0
                        skipped = 0
                        for r in rows:
                            new_rid = role_map.get(r["role_id"])
                            new_pid = perm_map.get(r["permission_id"])
                            if new_rid is None or new_pid is None or (new_rid, new_pid) in existing_pairs:
                                skipped += 1
                                continue
                            pg_conn.execute(tbl.insert().values(role_id=new_rid, permission_id=new_pid))
                            existing_pairs.add((new_rid, new_pid))
                            inserted += 1
                        summary[tbl_name] = {"inserted": inserted, "skipped_existing": skipped}
                        continue

                    if tbl_name == "user_roles":
                        user_map = id_map["users"]
                        role_map = id_map["roles"]
                        filtered = [r for r in rows if r["user_id"] in classification.selected_ids["users"]]
                    else:
                        sel_ids = classification.selected_ids.get(tbl_name)
                        filtered = [r for r in rows if sel_ids is None or r["id"] in sel_ids]

                    target_is_empty = pg_conn.execute(select(tbl.c.id if has_id_col else next(iter(tbl.c))).limit(1)).scalar_one_or_none() is None
                    inserted = 0
                    skipped_existing = 0

                    for r in filtered:
                        src_id = int(r["id"]) if has_id_col else None
                        remapped, should_skip = _remap_foreign_keys(tbl_name, r, id_map)
                        if should_skip:
                            skipped_existing += 1
                            continue

                        existing_pg_id = None if target_is_empty else _lookup_existing_id(pg_conn, tbl_name, remapped)
                        if existing_pg_id is not None:
                            if src_id is not None:
                                id_map[tbl_name][src_id] = existing_pg_id
                            skipped_existing += 1
                            continue

                        insert_payload = dict(remapped)
                        if has_id_col and not target_is_empty:
                            # Avoid colliding with pre-seeded IDs when merging into non-empty PG table
                            insert_payload.pop("id", None)

                        if has_id_col:
                            new_id = pg_conn.execute(tbl.insert().values(**insert_payload).returning(tbl.c.id)).scalar_one()
                            id_map[tbl_name][src_id] = int(new_id)  # type: ignore[arg-type]
                        else:
                            pg_conn.execute(tbl.insert().values(**insert_payload))
                        inserted += 1

                    summary[tbl_name] = {"inserted": inserted, "skipped_existing": skipped_existing}

                _sync_postgres_sequences(pg_conn, tables_with_serial_id)

                if apply_changes:
                    trans.commit()
                else:
                    trans.rollback()
            except Exception:
                trans.rollback()
                raise
    finally:
        engine.dispose()

    return summary


def export_clean_snapshot(sqlite_path: Path, output_path: Path, include_demo: bool = False) -> None:
    """Export a redacted JSON snapshot of classified business records (excludes password hashes)."""
    conn = open_sqlite_readonly(sqlite_path)
    try:
        res = classify_sqlite_data(conn, include_demo=include_demo)
    finally:
        conn.close()

    def _serialize(obj: Any) -> Any:
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        if isinstance(obj, Decimal):
            return str(obj)
        raise TypeError(f"Unsupported type: {type(obj)}")

    payload: Dict[str, Any] = {
        "include_demo": include_demo,
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "tables": {},
    }
    for tbl in MIGRATION_TABLE_ORDER:
        rows = res.table_rows.get(tbl, [])
        if tbl == "role_permissions":
            exported_rows = rows
        elif tbl == "user_roles":
            exported_rows = [r for r in rows if r["user_id"] in res.selected_ids["users"]]
        else:
            sel = res.selected_ids.get(tbl, set())
            exported_rows = [r for r in rows if r["id"] in sel]

        if tbl == "users":
            exported_rows = [{k: v for k, v in r.items() if k != "hashed_password"} for r in exported_rows]

        payload["tables"][tbl] = exported_rows

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, default=_serialize), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect and migrate hna_local.db to PostgreSQL.")
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=BACKEND_DIR / "hna_local.db",
        help="Path to local SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--target-url",
        type=str,
        default="",
        help="Target PostgreSQL DATABASE_URL (defaults to DATABASE_URL env var).",
    )
    parser.add_argument("--inspect", action="store_true", help="Inspect hna_local.db classification without PostgreSQL.")
    parser.add_argument("--dry-run", action="store_true", help="Validate full migration against PostgreSQL and roll back.")
    parser.add_argument("--apply", action="store_true", help="Commit idempotent migration into PostgreSQL.")
    parser.add_argument(
        "--include-demo",
        action="store_true",
        help="Opt in to migrate synthetic demo records (excluded by default for production safety).",
    )
    parser.add_argument("--include-audit-logs", action="store_true", help="Also migrate audit_logs entries.")
    parser.add_argument("--export-json", type=Path, default=None, help="Write redacted snapshot JSON to file.")

    args = parser.parse_args()

    conn = open_sqlite_readonly(args.sqlite_path)
    try:
        res = classify_sqlite_data(
            conn,
            include_demo=args.include_demo,
            include_audit_logs=args.include_audit_logs,
        )
    finally:
        conn.close()

    print_inspection_report(res, include_demo=args.include_demo)

    if args.export_json:
        export_clean_snapshot(args.sqlite_path, args.export_json, include_demo=args.include_demo)
        print(f"\nExported redacted JSON snapshot to: {args.export_json}")

    if args.inspect and not args.dry_run and not args.apply:
        return 0

    if args.dry_run or args.apply:
        target = args.target_url or get_settings().DATABASE_URL
        print(f"\nTarget PostgreSQL: {mask_database_url(target)}")
        summary = migrate_to_postgres(
            args.sqlite_path,
            target,
            include_demo=args.include_demo,
            include_audit_logs=args.include_audit_logs,
            apply_changes=bool(args.apply),
        )
        mode_label = "COMMITTED" if args.apply else "DRY-RUN (ROLLED BACK)"
        print(f"\n=== Migration Result [{mode_label}] ===")
        for tbl, counts in summary.items():
            if counts["inserted"] or counts["skipped_existing"]:
                print(f"  {tbl:30s}: inserted={counts['inserted']:4d}, skipped_existing={counts['skipped_existing']:4d}")
        return 0

    if not args.export_json:
        print("\nPass --inspect, --dry-run, or --apply to run an action.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
