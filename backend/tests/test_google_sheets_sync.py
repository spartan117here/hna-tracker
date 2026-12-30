import base64
import hashlib
import hmac
import json
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.exceptions import BadRequestException
from app.main import _PostgresSchedulerLeaderLock, _run_reconcile_cycle
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event, EventSourceTarget
from app.models.followups import FollowupType
from app.models.organization import Branch, Employee, EmployeeBranchHistory
from app.models.sales import Purchase, PurchaseAttribution
from app.models.sync import (
    SheetRowState,
    SheetSnapshot,
    SheetSnapshotCell,
    SheetSyncRowLog,
    SheetSyncRun,
    SheetSyncSource,
)
from app.schemas.sales import PurchaseCreate
from app.services.purchase_attribution_service import create_purchase_record
from app.services.google_sheets_client import GoogleSheetsClient, extract_spreadsheet_id, set_google_sheets_client_override
from app.services.google_sheets_sync_service import validate_managed_sheets_config
from tests.conftest import auth_headers


class FakeGoogleSheetsClient:
    """In-memory fake Google Sheets v4 client for deterministic offline testing."""

    def __init__(self, spreadsheets: Dict[str, Dict[str, Any]]):
        self.spreadsheets = spreadsheets

    def is_configured(self) -> bool:
        return True

    def get_configuration_status(self) -> Dict[str, Any]:
        settings = get_settings()
        return {
            "service_account_configured": True,
            "auth_source": "test_fake",
            "service_account_hint": "...@test.iam.gserviceaccount.com",
            "webhook_secret_configured": bool((settings.GOOGLE_SHEETS_WEBHOOK_SECRET or "").strip()),
            "sync_enabled": bool(settings.GOOGLE_SHEETS_SYNC_ENABLED),
        }

    def get_spreadsheet_metadata(self, spreadsheet_id: str) -> Dict[str, Any]:
        ss = self.spreadsheets[spreadsheet_id]
        return {
            "spreadsheet_id": spreadsheet_id,
            "title": ss["title"],
            "worksheets": [
                {
                    "sheet_id": idx + 1,
                    "title": ws_name,
                    "row_count": len(rows),
                    "column_count": 15,
                }
                for idx, (ws_name, rows) in enumerate(ss["sheets"].items())
            ],
        }

    def get_sheet_values(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> List[List[Any]]:
        return self.spreadsheets[spreadsheet_id]["sheets"][worksheet_name]

    def get_sheet_snapshot(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> Dict[str, Any]:
        ss = self.spreadsheets[spreadsheet_id]
        unformatted = self.get_sheet_values(spreadsheet_id, worksheet_name, value_range)
        formatted = (ss.get("formatted") or {}).get(worksheet_name) or unformatted
        formulas = (ss.get("formulas") or {}).get(worksheet_name) or []
        return {
            "spreadsheet_id": spreadsheet_id,
            "spreadsheet_title": ss.get("title"),
            "worksheet_name": worksheet_name,
            "used_range": f"'{worksheet_name}'!A1:N{len(unformatted)}" if unformatted else None,
            "unformatted_values": unformatted,
            "formatted_values": formatted,
            "formula_values": formulas,
            "column_validations": ss.get("column_validations") or {},
        }


@pytest.fixture()
def sheets_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_SHEETS_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_SHEETS_WEBHOOK_SECRET", "super-secret-webhook-test-token-123")
    monkeypatch.setenv("HNA_GOOGLE_SPREADSHEET_ID", "")
    monkeypatch.setenv("HNA_GOOGLE_WORKSHEET", "Guest Tracker")
    monkeypatch.setenv("HNA_GOOGLE_HEADER_ROW", "23")
    monkeypatch.setenv("GOOGLE_SHEETS_SYNC_POLL_INTERVAL_SECONDS", "8")
    get_settings.cache_clear()
    yield "super-secret-webhook-test-token-123"
    set_google_sheets_client_override(None)
    get_settings.cache_clear()


def ops_headers(client, secret: str) -> dict:
    return {**auth_headers(client), "X-HNA-Webhook-Secret": secret}


def _guest_tracker_grid(data_rows: List[List[Any]]) -> List[List[Any]]:
    grid: List[List[Any]] = [[] for _ in range(22)]
    # Row 23 (index 22) matching PSM HNI Invite Tracker Section B headers
    grid.append([
        None,
        "Cust ID",
        "Customers Name",
        "Mobile number",
        "Cust Category",
        "Source",
        "Cust Invite person",
        "Gold - Weight",
        "Diamond - Cts",
        "Silver - Weight",
        "Feb 6th",
        "M/A/E",
        "Feb 7th",
        "M/A/E",
    ])
    for row in data_rows:
        grid.append([None] + row)
    return grid


def test_real_time_google_sheets_lifecycle_initial_approval_webhooks_soft_delete_and_retry(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    event = db_session.execute(select(Event)).scalar_one()
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    padi = db_session.execute(select(Branch).where(Branch.branch_code == "PAD")).scalar_one()

    emp = Employee(
        employee_code="EMP-GS-01",
        employee_name="Kavitha Ramesh",
        normalized_name="kavitha ramesh",
        current_branch_id=chromepet.id,
        is_active=True,
    )
    db_session.add(emp)
    db_session.flush()
    db_session.add(
        EmployeeBranchHistory(
            employee_id=emp.id,
            branch_id=chromepet.id,
            effective_from=date(2026, 1, 1),
            transfer_reason="Initial branch",
        )
    )
    db_session.commit()

    ss_id = "test-psm-hna-sheet-123"
    fake_client = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM HNA Live Tracker",
            "sheets": {
                "Guest Tracker": _guest_tracker_grid([
                    ["GS-CUST-001", "Meenakshi Sundaram", "9840111222", "New HNI", "  chromepet ", "Kavitha Ramesh", "1,200.5", "3.2", "50", "Attended", "M", None, None],
                    ["GS-CUST-002", "Suresh Babu", "9840333444", "Top vendor", "Padi", "Kavitha Ramesh", "450", "0", "0", "No-show", "A", "Attended", "E"],
                ]),
                "Employees": [
                    ["Employee Code", "Employee Name", "Branch", "Designation", "Mobile", "Active"],
                    ["EMP-GS-01", "Kavitha Ramesh", "PAD", "Senior Advisor", "9840099988", "Yes"],
                ],
            },
        }
    })
    set_google_sheets_client_override(fake_client)

    # 1. Verify status endpoint never exposes webhook secret or private keys
    status_resp = client.get("/api/v1/sheets-sync/status", headers=hdrs)
    assert status_resp.status_code == 200
    assert secret not in status_resp.text
    assert status_resp.json()["webhook_secret_configured"] is True

    # 2. Inspect live spreadsheet -> detects row 23 header and suggested Guest Tracker mapping
    inspect_resp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    )
    assert inspect_resp.status_code == 200, inspect_resp.text
    insp = inspect_resp.json()
    assert insp["detected_header_row"] == 23
    assert insp["total_non_empty_rows"] == 2
    mapping = insp["suggested_mapping"]
    assert mapping["external_customer_id"] == "B::Cust ID"
    assert mapping["source"] == "F::Source"

    # 3. Register sync source (initial_sync_approved=False by default)
    src_resp = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "Live Guest Tracker",
            "event_id": event.id,
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": mapping,
            "sync_enabled": True,
            "conflict_policy": "preserve_manual",
            "deletion_policy": "soft_deactivate",
        },
    )
    assert src_resp.status_code == 201, src_resp.text
    source_id = src_resp.json()["id"]
    assert src_resp.json()["initial_sync_approved"] is False

    # 4. Webhook writes MUST be refused before initial sync approval
    blocked_wh = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "edit",
            "delivery_id": "pre-approval-1",
            "edited_rows": [{"row_number": 24, "values": {"B::Cust ID": "GS-CUST-003", "C::Customers Name": "Early", "F::Source": "Chromepet"}}],
        },
    )
    assert blocked_wh.status_code == 200
    assert blocked_wh.json()["status"] == "initial_sync_approval_required"

    # 5. Initial sync preview & explicit approval
    prev_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-preview", headers=ops_hdrs)
    assert prev_resp.status_code == 200
    assert prev_resp.json()["status"] == "previewed"
    assert prev_resp.json()["rows_inserted"] == 2

    app_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-approve", headers=ops_hdrs)
    assert app_resp.status_code == 200, app_resp.text
    assert app_resp.json()["rows_inserted"] == 2

    # Verify normalized source ("Chromepet"), decimal parsing (1200.5), and DB persistence
    cust1 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-CUST-001")).scalar_one()
    assert cust1.gold_weight == Decimal("1200.500")
    inv1 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1.id)).scalar_one()
    assert inv1.source == "Chromepet"
    assert inv1.inviting_branch_id == chromepet.id
    att1 = db_session.execute(select(EventAttendance).where(EventAttendance.invitation_id == inv1.id)).scalars().all()
    assert len(att1) == 1 and att1[0].attendance_status == "Attended"

    # Stage an eligible cross-branch purchase for cust1 at Padi to prove historical preservation on deletion/transfer
    purch_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event.id,
            "invoice_number": "INV-GS-PRESERVE-1",
            "invoice_date": str(event.start_date),
            "purchasing_branch_id": padi.id,
            "customer_id": cust1.id,
            "total_amount": "500000.00",
            "net_amount": "490000.00",
            "gold_weight": "75.000",
            "diamond_cts": "0.000",
            "silver_weight": "0.000",
        },
    )
    assert purch_resp.status_code == 201

    # 6. Webhook security: missing/wrong secret rejected fail-closed
    bad_wh = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": "wrong-secret"},
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "trigger_type": "edit", "edited_rows": []},
    )
    assert bad_wh.status_code == 401

    # 7. Batched multi-row paste webhook using HMAC-SHA256 signature + 1 invalid row for retry check
    wh_body_dict = {
        "spreadsheet_id": ss_id,
        "worksheet_name": "Guest Tracker",
        "trigger_type": "paste",
        "delivery_id": "paste-batch-001",
        "edited_rows": [
            {
                "row_number": 26,
                "values": {
                    "B::Cust ID": "GS-CUST-003",
                    "C::Customers Name": "Anitha Krishnan",
                    "D::Mobile number": "9840777888",
                    "F::Source": "PNM",
                    "G::Cust Invite person": "Kavitha Ramesh",
                    "H::Gold - Weight": "250",
                },
            },
            {
                "row_number": 27,
                "values": {
                    "B::Cust ID": "GS-CUST-004",
                    "C::Customers Name": "Lakshmi Mani",
                    "D::Mobile number": "9840999000",
                    "F::Source": "KPM",
                    "G::Cust Invite person": "Kavitha Ramesh",
                    "H::Gold - Weight": "100",
                },
            },
            {
                "row_number": 28,
                "values": {
                    "B::Cust ID": "GS-CUST-BAD",
                    "C::Customers Name": "Missing Source Row",
                    "F::Source": "",
                },
            },
        ],
    }
    raw_bytes = json.dumps(wh_body_dict).encode("utf-8")
    sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()

    paste_resp = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Signature": sig, "Content-Type": "application/json"},
        content=raw_bytes,
    )
    assert paste_resp.status_code == 200, paste_resp.text
    pdata = paste_resp.json()
    assert pdata["rows_inserted"] == 2
    assert pdata["rows_failed"] == 1
    assert pdata["status"] == "completed_with_errors"

    # Duplicate delivery_id webhook must be deduplicated cleanly
    dup_resp = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json=wh_body_dict,
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate"] is True
    assert dup_resp.json()["status"] == "duplicate_ignored"

    # Check live-revision reflects latest sync
    rev1 = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs).json()
    assert rev1["active_sources_count"] == 1

    # 8. Retry failed row after correcting payload in row_log (simulating resolution/retry)
    failed_log = db_session.execute(
        select(SheetSyncRowLog).where(SheetSyncRowLog.sync_source_id == source_id, SheetSyncRowLog.action == "failed")
    ).scalar_one()
    failed_log.raw_row_payload = {
        "row_number": 28,
        "values": {
            "B::Cust ID": "GS-CUST-RECOVERED",
            "C::Customers Name": "Recovered Customer",
            "F::Source": "Chromepet",
        },
    }
    db_session.commit()

    retry_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/retry-failed", headers=ops_hdrs)
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["rows_inserted"] == 1
    db_session.refresh(failed_log)
    assert failed_log.retry_status == "retried_succeeded"

    # 9. Single source of truth (sheet_wins): app updates never set manually_protected for guest_tracker
    # and subsequent Google Sheet webhook cleanly overwrites with authoritative Sheet values.
    upd_cust = client.patch(
        f"/api/v1/customers/{cust1.id}",
        headers=hdrs,
        json={"customer_name": "Temporary App Override", "gold_weight": "1350.000"},
    )
    assert upd_cust.status_code == 200
    state1 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == source_id, SheetRowState.business_key == "GS-CUST-001")
    ).scalar_one()
    assert state1.manually_protected is False

    sheet_authoritative_wh = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "edit",
            "delivery_id": "sheet-authoritative-check-1",
            "edited_rows": [
                {
                    "row_number": 24,
                    "values": {
                        "B::Cust ID": "GS-CUST-001",
                        "C::Customers Name": "Meenakshi Sundaram",
                        "F::Source": "Chromepet",
                        "H::Gold - Weight": "1200.500",
                    },
                }
            ],
        },
    )
    assert sheet_authoritative_wh.status_code == 200
    db_session.refresh(cust1)
    assert cust1.customer_name == "Meenakshi Sundaram"
    assert cust1.gold_weight == Decimal("1200.500")

    # 10. Deleting GS-CUST-001 from sheet triggers scheduled reconciliation -> soft-deactivates without deleting Purchase!
    fake_client.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = _guest_tracker_grid([
        ["GS-CUST-002", "Suresh Babu", "9840333444", "Top vendor", "Padi", "Kavitha Ramesh", "450", "0", "0", "No-show", "A", "Attended", "E"],
    ])
    rec_resp = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec_resp.status_code == 200
    assert rec_resp.json()["reconciled_sources"] == 1
    db_session.expire_all()

    cust1_after = db_session.execute(select(Customer).where(Customer.id == cust1.id)).scalar_one()
    inv1_after = db_session.execute(select(Invitation).where(Invitation.id == inv1.id)).scalar_one()
    purch_after = db_session.execute(select(Purchase).where(Purchase.invoice_number == "INV-GS-PRESERVE-1")).scalar_one()
    attr_after = db_session.execute(select(PurchaseAttribution).where(PurchaseAttribution.purchase_id == purch_after.id)).scalar_one()
    assert cust1_after.is_active is False
    assert cust1_after.sheet_sync_status == "deactivated_from_sheet"
    assert inv1_after.is_active is False
    assert purch_after.id is not None
    assert attr_after.original_inviting_branch_id == chromepet.id  # Cross-branch credit preserved!

    # 11. Employees sync with branch transfer preserves historical invitation branch
    emp_insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Employees", "entity_type": "employees"},
    ).json()
    emp_src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "Staff Roster",
            "event_id": None,
            "spreadsheet_id": ss_id,
            "worksheet_name": "Employees",
            "entity_type": "employees",
            "header_row_index": 1,
            "data_start_row": 2,
            "column_mapping": emp_insp["suggested_mapping"],
            "sync_enabled": True,
            "conflict_policy": "sheet_wins",
            "deletion_policy": "soft_deactivate",
        },
    ).json()
    client.post(f"/api/v1/sheets-sync/sources/{emp_src['id']}/initial-preview", headers=ops_hdrs)
    emp_app = client.post(f"/api/v1/sheets-sync/sources/{emp_src['id']}/initial-approve", headers=ops_hdrs)
    assert emp_app.status_code == 200

    db_session.expire_all()
    emp_refreshed = db_session.get(Employee, emp.id)
    assert emp_refreshed.current_branch_id == padi.id
    inv1_still = db_session.get(Invitation, inv1.id)
    assert inv1_still.inviting_branch_id == chromepet.id  # Historical attribution UNCHANGED!


def test_manual_edit_protection_for_attendance_followups_resolve_and_multi_row_clear(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    event = db_session.execute(select(Event)).scalar_one()
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    ftype = db_session.execute(select(FollowupType).order_by(FollowupType.id).limit(1)).scalar_one()

    emp = Employee(
        employee_code="EMP-PROT-01",
        employee_name="Arjun Nair",
        normalized_name="arjun nair",
        current_branch_id=chromepet.id,
        is_active=True,
    )
    db_session.add(emp)
    db_session.commit()

    ss_id = "test-psm-manual-protect-sheet"
    fake_client = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM Protection Sheet",
            "sheets": {
                "Guest Tracker": _guest_tracker_grid([
                    ["GS-PROT-01", "Unmatched Inviter Guest", "9840100101", "New HNI", "Chromepet", "Unknown Typo", "100", "0", "0", None, None, None, None],
                    ["GS-PROT-02", "Attendance Guard Guest", "9840100102", "New HNI", "Chromepet", "Arjun Nair", "200", "0", "0", None, None, None, None],
                    ["GS-PROT-03", "Followup Guard Guest", "9840100103", "New HNI", "Chromepet", "Arjun Nair", "300", "0", "0", None, None, None, None],
                ])
            },
        }
    })
    set_google_sheets_client_override(fake_client)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "Manual Protection Sheet",
            "event_id": event.id,
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": insp["suggested_mapping"],
            "sync_enabled": True,
            "conflict_policy": "preserve_manual",
            "deletion_policy": "soft_deactivate",
        },
    ).json()
    client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-preview", headers=ops_hdrs)
    app_resp = client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-approve", headers=ops_hdrs)
    assert app_resp.status_code == 200
    assert app_resp.json()["rows_inserted"] == 3

    cust1 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-01")).scalar_one()
    cust2 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-02")).scalar_one()
    cust3 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-03")).scalar_one()
    inv1 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1.id)).scalar_one()
    inv2 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust2.id)).scalar_one()
    inv3 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust3.id)).scalar_one()

    # 1. App employee resolution does NOT lock guest_tracker against future Google Sheet updates
    res_emp = client.post(
        f"/api/v1/invitations/{inv1.id}/resolve-employee",
        headers=hdrs,
        json={"employee_id": emp.id, "save_alias": False},
    )
    assert res_emp.status_code == 200
    st1 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == src["id"], SheetRowState.business_key == "GS-PROT-01")
    ).scalar_one()
    assert st1.manually_protected is False

    # 2. App attendance upsert does NOT prevent subsequent Google Sheet updates from applying
    att_resp = client.put(
        "/api/v1/attendance",
        headers=hdrs,
        json={
            "invitation_id": inv2.id,
            "event_date": str(event.start_date),
            "attendance_status": "Attended",
            "time_slot": "Morning",
            "remarks": "Verified at desk",
        },
    )
    assert att_resp.status_code == 200
    st2 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == src["id"], SheetRowState.business_key == "GS-PROT-02")
    ).scalar_one()
    assert st2.manually_protected is False

    fake_client.spreadsheets[ss_id]["sheets"]["Guest Tracker"][24] = [
        None, "GS-PROT-02", "Attendance Guard Guest", "9840100102", "New HNI", "Chromepet", "Arjun Nair", "200", "0", "0", "No-show", "Evening", None, None
    ]
    wh_att_overwrite = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "edit",
            "delivery_id": "protect-att-1",
            "edited_rows": [
                {
                    "row_number": 25,
                    "values": {
                        "B::Cust ID": "GS-PROT-02",
                        "C::Customers Name": "Attendance Guard Guest",
                        "F::Source": "Chromepet",
                        "K::Feb 6th": "No-show",
                        "L::M/A/E": "Evening",
                    },
                }
            ],
        },
    )
    assert wh_att_overwrite.status_code == 200
    assert wh_att_overwrite.json()["rows_updated"] == 1
    db_session.expire_all()
    att2 = db_session.execute(
        select(EventAttendance).where(EventAttendance.invitation_id == inv2.id, EventAttendance.event_date == event.start_date)
    ).scalar_one()
    assert att2.attendance_status == "No-show"

    # 3. App follow-up creation does NOT block subsequent Google Sheet updates either
    fu_resp = client.post(
        "/api/v1/followups",
        headers=hdrs,
        json={
            "invitation_id": inv3.id,
            "followup_type_id": ftype.id,
            "followup_date": str(event.start_date),
            "employee_id": emp.id,
            "response_status": "Confirmed",
            "remarks": "Confirmed on call",
        },
    )
    assert fu_resp.status_code == 201
    st3 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == src["id"], SheetRowState.business_key == "GS-PROT-03")
    ).scalar_one()
    assert st3.manually_protected is False

    fake_client.spreadsheets[ss_id]["sheets"]["Guest Tracker"][25] = [
        None, "GS-PROT-03", "Followup Guard Guest", "9840100103", "New HNI", "Chromepet", "Arjun Nair", "999", "0", "0", None, None, None, None
    ]
    wh_fu_overwrite = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "edit",
            "delivery_id": "protect-fu-1",
            "edited_rows": [
                {
                    "row_number": 26,
                    "values": {
                        "B::Cust ID": "GS-PROT-03",
                        "C::Customers Name": "Followup Guard Guest",
                        "F::Source": "Chromepet",
                        "G::Cust Invite person": "Arjun Nair",
                        "H::Gold - Weight": "999",
                    },
                }
            ],
        },
    )
    assert wh_fu_overwrite.status_code == 200
    assert wh_fu_overwrite.json()["rows_updated"] == 1
    db_session.expire_all()
    assert db_session.get(Customer, cust3.id).gold_weight == Decimal("999.000")

    # 4. Clearing multiple rows at once triggers safe remove_row reconciliation without deleting active remaining row
    fake_client.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = _guest_tracker_grid([
        ["GS-PROT-01", "Unmatched Inviter Guest", "9840100101", "New HNI", "Chromepet", "Unknown Typo", "100", "0", "0", None, None, None, None],
    ])
    multi_clear_wh = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "remove_row",
            "delivery_id": "multi-row-clear-1",
            "edited_rows": [],
            "reconcile_recommended": True,
        },
    )
    assert multi_clear_wh.status_code == 200
    db_session.expire_all()
    assert db_session.get(Customer, cust1.id).is_active is True
    assert db_session.get(Customer, cust2.id).is_active is False
    assert db_session.get(Customer, cust3.id).is_active is False
    assert db_session.get(Invitation, inv2.id).is_active is False
    assert db_session.get(Invitation, inv3.id).is_active is False


def test_service_account_raw_base64_urlsafe_bom_and_invalid_credential_parsing(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from google.oauth2 import service_account
    from app.services.google_sheets_client import SHEETS_READONLY_SCOPES, _parse_service_account_info

    ephemeral_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ephemeral_pem = ephemeral_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    payload = {
        "type": "service_account",
        "project_id": "ephemeral-test-project",
        "private_key_id": "ephemeral-key-id",
        "private_key": ephemeral_pem,
        "client_email": "test-sa@ephemeral-test-project.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    raw_str = json.dumps(payload)
    std_b64 = base64.b64encode(raw_str.encode("utf-8")).decode("ascii")
    bom_b64 = base64.b64encode(("\ufeff" + raw_str).encode("utf-8")).decode("ascii").rstrip("=")
    urlsafe_wrapped = "\n".join([
        base64.urlsafe_b64encode(raw_str.encode("utf-8")).decode("ascii")[:64],
        base64.urlsafe_b64encode(raw_str.encode("utf-8")).decode("ascii")[64:],
    ])

    for variant in (raw_str, std_b64, bom_b64, urlsafe_wrapped, f"'{std_b64}'"):
        monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", variant)
        monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
        get_settings.cache_clear()
        parsed, mode = _parse_service_account_info()
        assert mode == "env_json"
        assert parsed["client_email"] == payload["client_email"]
        creds = service_account.Credentials.from_service_account_info(parsed, scopes=SHEETS_READONLY_SCOPES)
        assert creds.service_account_email == payload["client_email"]

    # Invalid 40-char non-JSON string must reject cleanly
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "0" * 40)
    get_settings.cache_clear()
    with pytest.raises(BadRequestException):
        _parse_service_account_info()
    get_settings.cache_clear()


def test_spreadsheet_id_extraction_guest_tracker_lookup_and_clear_google_errors(
    client, sheets_env
):
    from googleapiclient.errors import HttpError
    from httplib2 import Response

    # 1. Raw ID, URL with /edit#gid=0, query params, and whitespace all extract cleanly
    expected_id = "1Rlv-8tN8KhWx1wqv6wLjTZVLog6WcGKWYmvJKbrbJUTE"
    assert extract_spreadsheet_id(expected_id) == expected_id
    assert extract_spreadsheet_id(f"  https://docs.google.com/spreadsheets/d/{expected_id}/edit?usp=sharing#gid=0  ") == expected_id
    assert extract_spreadsheet_id(f"https://docs.google.com/spreadsheets/d/{expected_id}/") == expected_id

    # 2. Case/whitespace insensitive Guest Tracker worksheet lookup + row 23 auto-detection via full URL
    fake = FakeGoogleSheetsClient(
        spreadsheets={
            expected_id: {
                "title": "PSM HNI Invite Tracker",
                "sheets": {
                    "Summary": [["Info"]],
                    "Guest Tracker": _guest_tracker_grid(
                        [
                            [
                                "CUST-777",
                                "Lakshmi Narayanan",
                                "9840123456",
                                "New HNI",
                                "Chromepet",
                                "Kavitha Ramesh",
                                12.5,
                                0.5,
                                0,
                                "Attended",
                                "Morning",
                                "",
                                "",
                            ]
                        ]
                    ),
                },
            }
        }
    )
    set_google_sheets_client_override(fake)
    ops_hdrs = ops_headers(client, sheets_env)

    inspect_resp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={
            "spreadsheet_id": f"https://docs.google.com/spreadsheets/d/{expected_id}/edit#gid=0",
            "worksheet_name": " guest tracker ",
            "entity_type": "guest_tracker",
        },
    )
    assert inspect_resp.status_code == 200, inspect_resp.text
    body = inspect_resp.json()
    assert body["spreadsheet_id"] == expected_id
    assert body["selected_worksheet"] == "Guest Tracker"
    assert body["detected_header_row"] == 23
    assert body["suggested_mapping"].get("customer_name") == "C::Customers Name"
    assert body["suggested_mapping"].get("external_customer_id") == "B::Cust ID"

    # 3. Direct GoogleSheetsClient error differentiation (404 metadata vs 404 range vs 400 xlsx vs 403 disabled)
    gs_client = GoogleSheetsClient()

    def _raise_http_error(status_code: int, message: str, api_status: str):
        payload = json.dumps(
            {"error": {"code": status_code, "message": message, "status": api_status}}
        ).encode("utf-8")
        raise HttpError(resp=Response({"status": str(status_code)}), content=payload)

    with pytest.raises(BadRequestException) as meta_404:
        gs_client._execute_with_retry(
            lambda: _raise_http_error(404, "Requested entity was not found.", "NOT_FOUND"),
            context="spreadsheet_metadata",
            target=expected_id,
        )
    assert "was not found or is not shared with the configured Service Account" in meta_404.value.detail
    assert "Google API 404" in meta_404.value.detail

    with pytest.raises(BadRequestException) as range_404:
        gs_client._execute_with_retry(
            lambda: _raise_http_error(404, "Requested entity was not found.", "NOT_FOUND"),
            context="worksheet_range",
            target="Guest Tracker",
        )
    assert "Worksheet tab or range" in range_404.value.detail
    assert "was not found or is not shared" not in range_404.value.detail

    with pytest.raises(BadRequestException) as xlsx_400:
        gs_client._execute_with_retry(
            lambda: _raise_http_error(
                400, "This operation is not supported for this document", "FAILED_PRECONDITION"
            ),
            context="spreadsheet_metadata",
            target=expected_id,
        )
    assert "uploaded Excel (.xlsx) workbook" in xlsx_400.value.detail
    assert "Save as Google Sheets" in xlsx_400.value.detail

    with pytest.raises(BadRequestException) as disabled_403:
        gs_client._execute_with_retry(
            lambda: _raise_http_error(
                403,
                "Google Sheets API has not been used in project 502559507227 before or it is disabled.",
                "PERMISSION_DENIED",
            ),
            context="spreadsheet_metadata",
            target=expected_id,
        )
    assert "Google Sheets API is not enabled" in disabled_403.value.detail


def test_soft_deactivated_customers_and_invitations_excluded_from_active_lists_and_reports_preserving_history(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    event = db_session.execute(select(Event)).scalar_one()
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    padi = db_session.execute(select(Branch).where(Branch.branch_code == "PAD")).scalar_one()

    emp = Employee(
        employee_code="EMP-SOFT-01",
        employee_name="Lakshmi Sundar",
        normalized_name="lakshmi sundar",
        current_branch_id=chromepet.id,
        is_active=True,
    )
    db_session.add(emp)
    db_session.commit()

    baseline_dash = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    base_kpis = baseline_dash["kpis"]
    base_chr = next(r for r in baseline_dash["source_progress"] if r["source"] == "Chromepet")

    ss_id = "test-soft-filter-sheet"
    fake = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM Active Filter Test",
            "sheets": {
                "Guest Tracker": _guest_tracker_grid([
                    ["SOFT-001", "Archived Prospect", "9840700001", "New HNI", "Chromepet", "Lakshmi Sundar", "100", "2", "0", None, None, None, None],
                    ["SOFT-002", "Active Prospect", "9840700002", "New HNI", "Padi", "Lakshmi Sundar", "200", "3", "0", None, None, None, None],
                ])
            },
        }
    })
    set_google_sheets_client_override(fake)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "Active Filter Sheet",
            "event_id": event.id,
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": insp["suggested_mapping"],
            "sync_enabled": True,
            "conflict_policy": "preserve_manual",
            "deletion_policy": "soft_deactivate",
        },
    ).json()
    client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-preview", headers=ops_hdrs)
    approve = client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-approve", headers=ops_hdrs)
    assert approve.status_code == 200
    assert approve.json()["rows_inserted"] == 2

    cust1 = db_session.execute(select(Customer).where(Customer.external_customer_id == "SOFT-001")).scalar_one()
    inv1 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1.id)).scalar_one()
    # Mark SOFT-001 Confirmed via API so confirmed KPIs reflect the change before deactivation
    client.patch(f"/api/v1/invitations/{inv1.id}", headers=hdrs, json={"invitation_status": "Confirmed"})
    # Record an eligible cross-branch purchase for SOFT-001 to ensure historical sales credit survives deactivation
    create_purchase_record(
        db_session,
        payload=PurchaseCreate(
            event_id=event.id,
            invoice_number="INV-SOFT-HIST-1",
            invoice_date=event.start_date,
            purchasing_branch_id=padi.id,
            customer_id=cust1.id,
            total_amount=Decimal("250000.00"),
            net_amount=Decimal("250000.00"),
            gold_weight=Decimal("25.000"),
            diamond_cts=Decimal("0.000"),
            silver_weight=Decimal("0.000"),
        ),
        user_id=1,
    )

    mid_dash = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    assert mid_dash["kpis"]["total_customers"] == base_kpis["total_customers"] + 2
    assert mid_dash["kpis"]["total_invited"] == base_kpis["total_invited"] + 2
    assert mid_dash["kpis"]["confirmed_customers"] == base_kpis["confirmed_customers"] + 1
    assert mid_dash["kpis"]["eligible_purchase_count"] == base_kpis["eligible_purchase_count"] + 1

    # Remove SOFT-001 from sheet -> scheduled reconciliation soft-deactivates it
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = _guest_tracker_grid([
        ["SOFT-002", "Active Prospect", "9840700002", "New HNI", "Padi", "Lakshmi Sundar", "200", "3", "0", None, None, None, None],
    ])
    rec = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec.status_code == 200
    assert rec.json()["reconciled_sources"] == 1

    # Active lists & reports must exclude SOFT-001, while SOFT-002 remains active
    assert client.get("/api/v1/customers?search=SOFT-001", headers=hdrs).json()["total"] == 0
    assert client.get("/api/v1/invitations?search=SOFT-001", headers=hdrs).json()["total"] == 0
    assert client.get("/api/v1/customers?search=SOFT-002", headers=hdrs).json()["total"] == 1
    assert client.get("/api/v1/invitations?search=SOFT-002", headers=hdrs).json()["total"] == 1

    # Historical records remain preserved in DB and accessible via include_inactive=true
    assert client.get("/api/v1/customers?search=SOFT-001&include_inactive=true", headers=hdrs).json()["total"] == 1
    assert client.get("/api/v1/invitations?search=SOFT-001&include_inactive=true", headers=hdrs).json()["total"] == 1

    after_dash = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    assert after_dash["kpis"]["total_customers"] == base_kpis["total_customers"] + 1
    assert after_dash["kpis"]["total_invited"] == base_kpis["total_invited"] + 1
    assert after_dash["kpis"]["confirmed_customers"] == base_kpis["confirmed_customers"]
    assert after_dash["kpis"]["eligible_purchase_count"] == base_kpis["eligible_purchase_count"] + 1
    after_chr = next(r for r in after_dash["source_progress"] if r["source"] == "Chromepet")
    assert after_chr["invited"] == base_chr["invited"]

    inv_rep = client.get("/api/v1/reports/invitations", headers=hdrs).json()
    rep_cids = {r["cust_id"] for r in inv_rep["rows"]}
    assert "SOFT-001" not in rep_cids
    assert "SOFT-002" in rep_cids

    purch_rep = client.get("/api/v1/reports/purchase-attributions", headers=hdrs).json()
    assert any(r["invoice_number"] == "INV-SOFT-HIST-1" for r in purch_rep["rows"])


def test_background_scheduler_resilience_isolation_db_rollback_recovery_and_worker_lock(
    client, db_session, sheets_env, monkeypatch
):
    from sqlalchemy.orm import sessionmaker

    hdrs = ops_headers(client, sheets_env)
    event = db_session.execute(select(Event)).scalar_one()
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()

    emp = Employee(
        employee_code="EMP-RES-01",
        employee_name="Sathish Kumar",
        normalized_name="sathish kumar",
        current_branch_id=chromepet.id,
        is_active=True,
    )
    db_session.add(emp)
    db_session.commit()

    ss_fail_id = "sheet-resilience-one"
    ss_ok_id = "sheet-resilience-two"

    base_client = FakeGoogleSheetsClient({
        ss_fail_id: {
            "title": "Source One",
            "sheets": {
                "Guest Tracker": _guest_tracker_grid([
                    ["RES-001", "Initial Guest One", "9840800001", "New HNI", "Chromepet", "Sathish Kumar", "50", "1", "0", None, None, None, None],
                ])
            },
        },
        ss_ok_id: {
            "title": "Source Two",
            "sheets": {
                "Employees": [
                    ["Employee Code", "Employee Name", "Branch", "Designation", "Mobile", "Active"],
                    ["EMP-RES-01", "Sathish Kumar", "CHR", "Advisor", "9840800010", "Yes"],
                ]
            },
        },
    })
    set_google_sheets_client_override(base_client)

    # Register & approve both sources
    insp1 = client.post("/api/v1/sheets-sync/inspect", headers=hdrs, json={"spreadsheet_id": ss_fail_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"}).json()
    src1 = client.post("/api/v1/sheets-sync/sources", headers=hdrs, json={
        "name": "Resilience Guests", "event_id": event.id, "spreadsheet_id": ss_fail_id, "worksheet_name": "Guest Tracker",
        "entity_type": "guest_tracker", "header_row_index": 23, "data_start_row": 24,
        "column_mapping": insp1["suggested_mapping"], "sync_enabled": True,
        "conflict_policy": "preserve_manual", "deletion_policy": "soft_deactivate",
    }).json()
    client.post(f"/api/v1/sheets-sync/sources/{src1['id']}/initial-preview", headers=hdrs)
    assert client.post(f"/api/v1/sheets-sync/sources/{src1['id']}/initial-approve", headers=hdrs).status_code == 200

    insp2 = client.post("/api/v1/sheets-sync/inspect", headers=hdrs, json={"spreadsheet_id": ss_ok_id, "worksheet_name": "Employees", "entity_type": "employees"}).json()
    src2 = client.post("/api/v1/sheets-sync/sources", headers=hdrs, json={
        "name": "Resilience Employees", "event_id": None, "spreadsheet_id": ss_ok_id, "worksheet_name": "Employees",
        "entity_type": "employees", "header_row_index": 1, "data_start_row": 2,
        "column_mapping": insp2["suggested_mapping"], "sync_enabled": True,
        "conflict_policy": "sheet_wins", "deletion_policy": "soft_deactivate",
    }).json()
    client.post(f"/api/v1/sheets-sync/sources/{src2['id']}/initial-preview", headers=hdrs)
    assert client.post(f"/api/v1/sheets-sync/sources/{src2['id']}/initial-approve", headers=hdrs).status_code == 200

    # Add a new row in Source 2 and a new row in Source 1
    base_client.spreadsheets[ss_fail_id]["sheets"]["Guest Tracker"] = _guest_tracker_grid([
        ["RES-001", "Initial Guest One", "9840800001", "New HNI", "Chromepet", "Sathish Kumar", "50", "1", "0", None, None, None, None],
        ["RES-002", "Recovered Guest Two", "9840800002", "New HNI", "Chromepet", "Sathish Kumar", "75", "1", "0", None, None, None, None],
    ])
    base_client.spreadsheets[ss_ok_id]["sheets"]["Employees"].append(
        ["EMP-RES-02", "Priya Menon", "CHR", "Advisor", "9840800020", "Yes"]
    )

    # Track session open/close balance to verify all sessions close cleanly even on errors
    raw_factory = sessionmaker(bind=db_session.get_bind(), autocommit=False, autoflush=False)
    session_counts = {"opened": 0, "closed": 0}

    class _CountingSessionWrapper:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self.close()

        def close(self):
            session_counts["closed"] += 1
            self._inner.close()

        def __getattr__(self, item):
            return getattr(self._inner, item)

    def tracked_factory():
        session_counts["opened"] += 1
        return _CountingSessionWrapper(raw_factory())

    # 1. Temporary Google API outage on Source 1 must NOT block Source 2
    class _FlakySheetsClient(FakeGoogleSheetsClient):
        def __init__(self, inner):
            super().__init__(inner.spreadsheets)
            self.fail_sid = ss_fail_id

        def get_sheet_values(self, spreadsheet_id: str, worksheet_name: str, value_range=None):
            if spreadsheet_id == self.fail_sid:
                raise BadRequestException("Temporary Google Sheets API 503 outage")
            return super().get_sheet_values(spreadsheet_id, worksheet_name, value_range)

    flaky = _FlakySheetsClient(base_client)
    res1 = _run_reconcile_cycle(tracked_factory, sheets_client=flaky)
    assert res1["leader"] is True
    assert src2["id"] in res1["succeeded"]
    assert src1["id"] in res1["failed"]
    assert "Temporary Google Sheets API 503 outage" in res1["failed"][src1["id"]]
    assert session_counts["opened"] == session_counts["closed"]

    db_session.expire_all()
    s1_err = db_session.get(SheetSyncSource, src1["id"])
    assert s1_err.last_sync_status == "error"
    assert "Temporary Google Sheets API 503 outage" in (s1_err.last_error_message or "")
    # Healthy source synced its new employee independently!
    assert db_session.execute(select(Employee).where(Employee.employee_code == "EMP-RES-02")).scalar_one_or_none() is not None
    # Error run persisted in audit trail
    err_runs = db_session.execute(
        select(SheetSyncRun).where(SheetSyncRun.sync_source_id == src1["id"], SheetSyncRun.status == "error")
    ).scalars().all()
    assert len(err_runs) == 1

    # 2. Database exception mid-transaction for Source 1 rolls back cleanly and still lets Source 2 finish
    base_client.spreadsheets[ss_ok_id]["sheets"]["Employees"].append(
        ["EMP-RES-03", "Karthik Raja", "CHR", "Advisor", "9840800030", "Yes"]
    )
    import app.main as main_mod
    real_reconcile = main_mod.reconcile_source

    def _db_boom_reconcile(db, *, source_id, trigger_source="scheduler", user_id=None, client=None):
        if source_id == src1["id"]:
            # Dirty the session before failing to confirm isolated rollback protects src2
            db.add(Employee(employee_code="EMP-DIRTY-ROLLBACK", employee_name="Should Not Commit", normalized_name="should not commit"))
            db.flush()
            raise RuntimeError("Simulated mid-transaction DB failure")
        return real_reconcile(db, source_id=source_id, trigger_source=trigger_source, user_id=user_id, client=client)

    monkeypatch.setattr(main_mod, "reconcile_source", _db_boom_reconcile)
    res_db_err = _run_reconcile_cycle(tracked_factory, sheets_client=base_client)
    assert src1["id"] in res_db_err["failed"]
    assert src2["id"] in res_db_err["succeeded"]
    assert session_counts["opened"] == session_counts["closed"]
    db_session.expire_all()
    # Uncommitted flushed change from failed source must be rolled back completely!
    assert db_session.execute(select(Employee).where(Employee.employee_code == "EMP-DIRTY-ROLLBACK")).scalar_one_or_none() is None
    assert db_session.execute(select(Employee).where(Employee.employee_code == "EMP-RES-03")).scalar_one_or_none() is not None

    # 3. Recovery cycle after transient outages clears error status & avoids duplicates
    monkeypatch.setattr(main_mod, "reconcile_source", real_reconcile)
    res_recover = _run_reconcile_cycle(tracked_factory, sheets_client=base_client)
    assert res_recover["succeeded"] == [src1["id"], src2["id"]]
    assert res_recover["failed"] == {}
    assert session_counts["opened"] == session_counts["closed"]
    db_session.expire_all()
    s1_recovered = db_session.get(SheetSyncSource, src1["id"])
    assert s1_recovered.last_sync_status == "synced"
    assert s1_recovered.last_error_message is None
    assert db_session.execute(select(Customer).where(Customer.external_customer_id == "RES-002")).scalar_one_or_none() is not None

    # 4. PostgreSQL advisory lock coordination prevents duplicate runs across multiple Uvicorn workers
    sql_calls: list[str] = []

    class _FakePgConn:
        def __init__(self, acquire_result: bool):
            self.acquire_result = acquire_result
            self.closed = False

        def execute(self, stmt, _params=None):
            sql = str(stmt)
            sql_calls.append(sql)
            res = type("_Res", (), {})()
            if "pg_try_advisory_lock" in sql:
                res.scalar = lambda: self.acquire_result
            else:
                res.scalar = lambda: 1
            return res

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    class _FakePgDialect:
        name = "postgresql"

    class _FakePgEngine:
        dialect = _FakePgDialect()

        def __init__(self, acquire_result: bool):
            self.acquire_result = acquire_result
            self.conns: list[_FakePgConn] = []

        def connect(self):
            c = _FakePgConn(self.acquire_result)
            self.conns.append(c)
            return c

    non_leader_engine = _FakePgEngine(acquire_result=False)
    non_leader_lock = _PostgresSchedulerLeaderLock(non_leader_engine)
    res_skipped = _run_reconcile_cycle(tracked_factory, sheets_client=base_client, leader_lock=non_leader_lock)
    assert res_skipped == {"leader": False, "sources_checked": 0, "succeeded": [], "failed": {}}
    assert non_leader_engine.conns[0].closed is True

    leader_engine = _FakePgEngine(acquire_result=True)
    leader_lock = _PostgresSchedulerLeaderLock(leader_engine)
    res_leader = _run_reconcile_cycle(tracked_factory, sheets_client=base_client, leader_lock=leader_lock)
    assert res_leader["leader"] is True
    assert res_leader["succeeded"] == [src1["id"], src2["id"]]
    assert any("pg_try_advisory_lock" in s for s in sql_calls)
    leader_lock.release()
    assert any("pg_advisory_unlock" in s for s in sql_calls)
    assert leader_engine.conns[0].closed is True


def test_backend_managed_config_locks_frontend_endpoints_validates_startup_and_protects_blank_overwrites(
    client, db_session, sheets_env, monkeypatch
):
    secret = sheets_env
    user_hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    event = db_session.execute(select(Event)).scalar_one()
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()

    emp = Employee(
        employee_code="EMP-MGT-01",
        employee_name="Anand Kumar",
        normalized_name="anand kumar",
        current_branch_id=chromepet.id,
        is_active=True,
    )
    db_session.add(emp)
    db_session.commit()

    # 1. Ordinary frontend user JWT MUST be blocked (403) from all sheet configuration/modification endpoints
    assert client.post("/api/v1/sheets-sync/inspect", headers=user_hdrs, json={"spreadsheet_id": "abcde"}).status_code == 403
    assert client.get("/api/v1/sheets-sync/sources", headers=user_hdrs).status_code == 403
    assert (
        client.post(
            "/api/v1/sheets-sync/sources",
            headers=user_hdrs,
            json={"name": "Rogue", "spreadsheet_id": "abcde", "worksheet_name": "Guest Tracker"},
        ).status_code
        == 403
    )
    assert client.patch("/api/v1/sheets-sync/sources/1", headers=user_hdrs, json={"sync_enabled": False}).status_code == 403
    assert client.post("/api/v1/sheets-sync/sources/1/initial-preview", headers=user_hdrs).status_code == 403
    assert client.post("/api/v1/sheets-sync/sources/1/initial-approve", headers=user_hdrs).status_code == 403
    assert client.post("/api/v1/sheets-sync/sources/1/reconcile", headers=user_hdrs).status_code == 403

    # Read-only status & live-revision remain accessible to frontend users without returning mutable config
    st_resp = client.get("/api/v1/sheets-sync/status", headers=user_hdrs)
    assert st_resp.status_code == 200
    assert st_resp.json()["sources"] == []
    rev_resp = client.get("/api/v1/sheets-sync/live-revision", headers=user_hdrs)
    assert rev_resp.status_code == 200
    assert rev_resp.json()["poll_interval_seconds"] == 8
    assert "ETag" in rev_resp.headers

    # 2. Seed existing persisted source matching HNA_GOOGLE_* env vars
    ss_id = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM"
    fake = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM HNI Invite Tracker",
            "sheets": {
                "Guest Tracker": _guest_tracker_grid([
                    ["MGT-001", "Original Customer", "9840900001", "New HNI", "Chromepet", "Anand Kumar", "150", "3.5", "20", "Attended", "Morning", "", ""],
                ])
            },
        }
    })
    set_google_sheets_client_override(fake)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "PSM HNI Invite Tracker — Guest Tracker",
            "event_id": event.id,
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": insp["suggested_mapping"],
            "sync_enabled": True,
            "conflict_policy": "preserve_manual",
            "deletion_policy": "soft_deactivate",
        },
    ).json()
    client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-preview", headers=ops_hdrs)
    assert client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-approve", headers=ops_hdrs).status_code == 200

    # Validate managed env config matches existing source without duplicating or resetting
    monkeypatch.setenv("HNA_GOOGLE_SPREADSHEET_ID", ss_id)
    monkeypatch.setenv("HNA_GOOGLE_WORKSHEET", "Guest Tracker")
    monkeypatch.setenv("HNA_GOOGLE_HEADER_ROW", "23")
    monkeypatch.setenv("GOOGLE_SHEETS_SYNC_POLL_INTERVAL_SECONDS", "8")
    get_settings.cache_clear()
    val = validate_managed_sheets_config(db_session)
    assert val["validated"] is True
    assert val["source_id"] == src["id"]
    assert len(db_session.execute(select(SheetSyncSource)).scalars().all()) == 1

    # Mismatch in HNA_GOOGLE_HEADER_ROW or HNA_GOOGLE_SPREADSHEET_ID raises ValueError loudly at startup
    monkeypatch.setenv("HNA_GOOGLE_HEADER_ROW", "1")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="HNA_GOOGLE_HEADER_ROW"):
        validate_managed_sheets_config(db_session)

    monkeypatch.setenv("HNA_GOOGLE_HEADER_ROW", "23")
    monkeypatch.setenv("HNA_GOOGLE_SPREADSHEET_ID", "wrong-id-999")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="does not match existing persisted source"):
        validate_managed_sheets_config(db_session)
    monkeypatch.setenv("HNA_GOOGLE_SPREADSHEET_ID", ss_id)
    get_settings.cache_clear()

    # 3. Under single-source-of-truth (sheet_wins), clearing optional cells in Google Sheet clears stale DB values;
    # duplicate Cust ID rows and completely blank rows are handled cleanly without creating duplicates.
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = _guest_tracker_grid([
        ["MGT-001", "Original Customer Updated", "", "", "Chromepet", "Anand Kumar", "", "", "", "Attended", "", "", ""],
        ["MGT-001", "Duplicate Paste Row Ignored", "9840999999", "Other", "Padi", "Anand Kumar", "999", "9", "9", "", "", "", ""],
        [],  # completely blank row must be ignored silently
    ])
    rec = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec.status_code == 200
    assert rec.json()["reconciled_sources"] == 1
    db_session.expire_all()

    cust = db_session.execute(select(Customer).where(Customer.external_customer_id == "MGT-001")).scalar_one()
    assert cust.customer_name == "Original Customer Updated"
    assert cust.mobile_number is None
    assert cust.customer_category is None
    assert cust.gold_weight == Decimal("0.000")
    assert cust.diamond_cts == Decimal("0.000")
    assert cust.silver_weight == Decimal("0.000")
    att = db_session.execute(
        select(EventAttendance).join(Invitation).where(Invitation.customer_id == cust.id)
    ).scalar_one()
    assert att.time_slot is None

    dup_logs = db_session.execute(
        select(SheetSyncRowLog).where(SheetSyncRowLog.error_code == "DUPLICATE_IN_SHEET")
    ).scalars().all()
    assert len(dup_logs) == 1


def _full_psm_worksheet_grids(
    section_a_rows: List[List[Any]],
    section_a_totals_unformatted: Optional[List[Any]] = None,
    section_a_totals_formulas: Optional[List[Any]] = None,
    section_b_rows: Optional[List[List[Any]]] = None,
) -> Dict[str, Any]:
    """Build realistic PSM HNI Invite Tracker Section A (rows 5-20) + Section B (rows 22-24+) grids."""
    unformatted: List[List[Any]] = [[] for _ in range(22)]
    formulas: List[List[Any]] = [[] for _ in range(22)]

    # Row 5 banner & Row 6 Section A headers matching live PSM sheet
    unformatted[4] = ["", "Invite progress by source"]
    unformatted[5] = ["", "Source", "Invite target", "Personal Invitation", "Confirmed Cust", "Gold -  Weight", "Diamond - Cts"]

    for idx, sa_row in enumerate(section_a_rows):
        row_pos = 6 + idx
        if row_pos >= 21:
            break
        unformatted[row_pos] = [""] + sa_row

    if section_a_totals_unformatted is not None:
        unformatted[19] = [""] + section_a_totals_unformatted
    if section_a_totals_formulas is not None:
        formulas[19] = [""] + section_a_totals_formulas

    unformatted[21] = ["", "Customers list"]
    unformatted.append([
        None,
        "Cust ID",
        "Customers Name",
        "Mobile number",
        "Cust Category",
        "Source",
        "Cust Invite person",
        "Gold -  Weight",
        "Diamond - Cts",
        "Silver - Weight",
        "Feb 6th ",
        "M/A/E (Morning/Afternoon/Evening)",
        "Feb 7th ",
        "M/A/E (Morning/Afternoon/Evening)",
    ])
    for b_row in section_b_rows or []:
        unformatted.append([None] + b_row)

    # Include trailing formatting-only blank rows that must NOT bloat snapshot cell rows
    unformatted.extend([[], [None, None, ""]])

    return {"unformatted": unformatted, "formulas": formulas}


def test_full_worksheet_snapshot_d7_formulas_cleared_cells_and_atomic_rollback(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)

    emp = Employee(
        employee_code="EMP-SNAP-01",
        employee_name="Kavitha Ramesh",
        normalized_name="kavitha ramesh",
        is_active=True,
    )
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    emp.current_branch_id = chromepet.id
    db_session.add(emp)
    db_session.commit()

    ss_id = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM"
    initial_sa = [
        ["Chromepet", 300, 123, 0, 0, 0],
        ["Padi", 300, 0, 0, 0, 0],
        ["Other marketing", 150, 0, 0, 0, 0],
    ]
    initial_grids = _full_psm_worksheet_grids(
        initial_sa,
        section_a_totals_unformatted=["Total", 750, 123, 0, 0, 0],
        section_a_totals_formulas=["Total", 750, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[
            ["SNP-001", "Meenakshi Sundaram", "9840111222", "Existing HNI", "Chromepet", "Kavitha Ramesh", "100", "2.5", "0", "Attended", "M", "", ""],
        ],
    )
    fake = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM HNI Invite Tracker",
            "sheets": {"Guest Tracker": initial_grids["unformatted"]},
            "formulas": {"Guest Tracker": initial_grids["formulas"]},
        }
    })
    set_google_sheets_client_override(fake)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "PSM Full Sheet",
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": insp["detected_header_row"],
            "data_start_row": insp["suggested_data_start_row"],
            "column_mapping": insp["suggested_mapping"],
            "conflict_policy": "sheet_wins",
            "deletion_policy": "soft_deactivate",
        },
    ).json()
    source_id = src["id"]

    assert client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-preview", headers=ops_hdrs).status_code == 200
    assert client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-approve", headers=ops_hdrs).status_code == 200

    # 1. Verify initial Section A snapshot D7=123 + Google formula preservation + Dashboard integration
    snap1 = client.get("/api/v1/sheets-sync/snapshot?include_cells=true", headers=hdrs)
    assert snap1.status_code == 200, snap1.text
    s1 = snap1.json()
    assert s1["has_snapshot"] is True
    assert s1["revision_number"] == 1
    assert s1["section_a_present"] is True
    assert s1["section_a_title"] == "Invite progress by source"
    assert s1["section_a_rows"][0]["source"] == "Chromepet"
    assert s1["section_a_rows"][0]["personal_invitation"] == 123
    assert s1["section_a_rows"][0]["cells"]["personal_invitation"]["coordinate"] == "D7"
    assert s1["section_a_totals"]["personal_invitation"] == 123
    assert s1["section_a_totals"]["cells"]["personal_invitation"]["formula"] == "=SUM(D7:D19)"
    # Formatting-only blank rows at end were trimmed & not saved as phantom cells
    assert all(c["row_number"] <= 24 for c in s1["cells"])

    dash1 = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    assert dash1["section_a_source"] is True
    assert dash1["kpis"]["total_target"] == 750
    assert dash1["kpis"]["personal_invitations"] == 123
    assert dash1["source_progress"][0]["source"] == "Chromepet"
    assert dash1["source_progress"][0]["personal_invitations"] == 123
    assert dash1["source_totals"]["personal_invitations"] == 123

    rev1 = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs).json()
    assert rev1["snapshot_revision"] == 1

    # 2. D7 (123 -> 150) & Target (300 -> 350) Acceptance Test via Section A sheet_edit webhook!
    d7_grids = _full_psm_worksheet_grids(
        [
            ["Chromepet", 350, 150, 12, 550.5, 4.25],
            ["Padi", 300, 0, 0, 0, 0],
            ["Other marketing", 150, 0, 0, 0, 0],
        ],
        section_a_totals_unformatted=["Total", 800, 150, 12, 550.5, 4.25],
        section_a_totals_formulas=["Total", 800, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[
            ["SNP-001", "Meenakshi Sundaram", "9840111222", "Existing HNI", "Chromepet", "Kavitha Ramesh", "100", "2.5", "0", "Attended", "M", "", ""],
        ],
    )
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = d7_grids["unformatted"]
    fake.spreadsheets[ss_id]["formulas"]["Guest Tracker"] = d7_grids["formulas"]

    d7_payload = {
        "spreadsheet_id": ss_id,
        "worksheet_name": "Guest Tracker",
        "trigger_type": "sheet_edit",
        "delivery_id": "d7-123-to-150",
        "edited_range": "C7:D7",
        "edited_rows": [],
        "reconcile_recommended": True,
    }
    raw_d7 = json.dumps(d7_payload).encode("utf-8")
    sig_d7 = "sha256=" + hmac.new(secret.encode("utf-8"), raw_d7, hashlib.sha256).hexdigest()
    wh_d7 = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Signature": sig_d7, "Content-Type": "application/json"},
        content=raw_d7,
    )
    assert wh_d7.status_code == 200, wh_d7.text
    assert wh_d7.json()["snapshot_revision"] == 2

    dash2 = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    assert dash2["kpis"]["total_target"] == 800
    assert dash2["kpis"]["personal_invitations"] == 150
    assert dash2["kpis"]["confirmed_customers"] == 12
    assert dash2["kpis"]["gold_weight"] == 550.5
    assert dash2["kpis"]["diamond_cts"] == 4.25
    assert dash2["source_progress"][0]["invite_target"] == 350
    assert dash2["source_progress"][0]["personal_invitations"] == 150
    assert dash2["source_totals"]["personal_invitations"] == 150

    # Target update synced into EventSourceTarget
    ev_target = db_session.execute(
        select(EventSourceTarget).where(EventSourceTarget.source_name == "Chromepet")
    ).scalar_one()
    assert ev_target.invite_target == 350

    rev2 = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs).json()
    assert rev2["snapshot_revision"] == 2
    assert rev2["revision"] != rev1["revision"]

    # 3. Cleared cell (null -> None, NOT 0!) vs literal 0 + formula #DIV/0! safety
    cleared_grids = _full_psm_worksheet_grids(
        [
            ["Chromepet", 350, "", 0, "#DIV/0!", 4.25],  # D7 cleared, E7 explicit 0, F7 formula error
            ["Padi", 300, 10, 2, 100, 1.5],
            ["Pondy", 30, 5, 1, 20, 0],  # Added Section A row!
        ],
        section_a_totals_unformatted=["Total", 680, 15, 3, 120, 5.75],
        section_a_totals_formulas=["Total", 680, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[
            ["SNP-001", "Meenakshi Sundaram", "", "VIP HNI", "Chromepet", "Kavitha Ramesh", "125", "2.5", "0", "", "", "", ""],
            ["SNP-002", "Suresh Kumar", "9840999888", "New HNI", "Padi", "Kavitha Ramesh", "50", "1.0", "0", "Attended", "E", "", ""],
        ],
    )
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = cleared_grids["unformatted"]
    fake.spreadsheets[ss_id]["formulas"]["Guest Tracker"] = cleared_grids["formulas"]

    # First verify editing app-only fields (notes / invitation_status) does NOT block future sheet_wins sync
    cust1 = db_session.execute(select(Customer).where(Customer.external_customer_id == "SNP-001")).scalar_one()
    inv1 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1.id)).scalar_one()
    assert client.patch(f"/api/v1/customers/{cust1.id}", headers=hdrs, json={"notes": "VIP parking requested"}).status_code == 200
    assert client.patch(f"/api/v1/invitations/{inv1.id}", headers=hdrs, json={"invitation_status": "Confirmed"}).status_code == 200
    st1 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == source_id, SheetRowState.business_key == "SNP-001")
    ).scalar_one()
    assert st1.manually_protected is False

    rec3 = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec3.status_code == 200
    db_session.expire_all()

    snap3 = client.get("/api/v1/sheets-sync/snapshot", headers=hdrs).json()
    assert snap3["revision_number"] == 3
    assert len(snap3["section_a_rows"]) == 3  # Other marketing removed, Pondy added!
    assert snap3["section_a_rows"][0]["personal_invitation"] is None  # Cleared D7 is null, NOT 0 or stale 150!
    assert snap3["section_a_rows"][0]["confirmed_customers"] == 0     # Literal 0 stays 0!
    assert snap3["section_a_rows"][2]["source"] == "Pondy"

    # Section B sheet_wins updated gold_weight, cleared mobile/attendance, preserved app-only notes & status, and added SNP-002!
    cust1_after = db_session.execute(select(Customer).where(Customer.external_customer_id == "SNP-001")).scalar_one()
    inv1_after = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1_after.id)).scalar_one()
    assert cust1_after.gold_weight == Decimal("125.000")
    assert cust1_after.mobile_number is None  # Cleared mobile under sheet_wins
    assert cust1_after.notes == "VIP parking requested"
    assert inv1_after.invitation_status == "Confirmed"
    assert len(inv1_after.attendance_records) == 0  # Cleared Feb 6th under sheet_wins removed stale attendance!
    cust2_after = db_session.execute(select(Customer).where(Customer.external_customer_id == "SNP-002")).scalar_one()
    assert cust2_after.customer_name == "Suresh Kumar"

    # 4. Idle reconcile with unchanged sheet does NOT bump snapshot_revision unnecessarily
    rec_idle = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec_idle.status_code == 200
    assert client.get("/api/v1/sheets-sync/live-revision", headers=hdrs).json()["snapshot_revision"] == 3

    # 5. Atomic rollback when sync fails after snapshot #3: previously published snapshot #3 stays intact!
    class _FailingSnapshotClient(FakeGoogleSheetsClient):
        def get_sheet_values(self, spreadsheet_id: str, worksheet_name: str, value_range=None):
            raise BadRequestException("Simulated Sheets outage during sync")

    set_google_sheets_client_override(_FailingSnapshotClient(fake.spreadsheets))
    rec_fail = client.post(
        "/api/v1/sheets-sync/reconcile-scheduled",
        headers={"X-HNA-Webhook-Secret": secret},
        json={},
    )
    assert rec_fail.status_code == 200
    assert rec_fail.json()["results"][0]["status"] == "error"

    snap_after_fail = client.get("/api/v1/sheets-sync/snapshot", headers=hdrs).json()
    assert snap_after_fail["has_snapshot"] is True
    assert snap_after_fail["revision_number"] == 3
    assert snap_after_fail["last_sync_status"] == "error"
    assert "Simulated Sheets outage" in (snap_after_fail["last_error_message"] or "")

    # 6. Cell pruning keeps at most 5 newest snapshot cell sets when > 5 revisions are published
    set_google_sheets_client_override(fake)
    for bump in range(1, 5):
        next_grids = _full_psm_worksheet_grids(
            [
                ["Chromepet", 350, 200 + bump, 5, 100, 4.25],
                ["Padi", 300, 10, 2, 100, 1.5],
            ],
            section_a_totals_unformatted=["Total", 650, 210 + bump, 7, 200, 5.75],
            section_b_rows=[
                ["SNP-001", "Meenakshi Sundaram", "", "VIP HNI", "Chromepet", "Kavitha Ramesh", "125", "2.5", "0", "", "", "", ""],
            ],
        )
        fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = next_grids["unformatted"]
        assert client.post(
            "/api/v1/sheets-sync/reconcile-scheduled",
            headers={"X-HNA-Webhook-Secret": secret},
            json={},
        ).status_code == 200

    db_session.expire_all()
    all_snaps = db_session.execute(
        select(SheetSnapshot).where(SheetSnapshot.sync_source_id == source_id).order_by(SheetSnapshot.revision_number)
    ).scalars().all()
    assert len(all_snaps) == 7
    assert all_snaps[-1].status == "published"
    assert all_snaps[-2].status == "superseded"
    # Revision 1 and Revision 2 cells should be pruned (kept latest 5: rev 3..7)
    rev1_cells = db_session.execute(
        select(SheetSnapshotCell).where(SheetSnapshotCell.snapshot_id == all_snaps[0].id)
    ).scalars().all()
    rev7_cells = db_session.execute(
        select(SheetSnapshotCell).where(SheetSnapshotCell.snapshot_id == all_snaps[-1].id)
    ).scalars().all()
    assert len(rev1_cells) == 0
    assert len(rev7_cells) > 0


def test_section_a_and_b_dynamic_columns_header_renames_and_section_b_endpoint(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    db_session.add(
        Employee(
            employee_code="EMP-DYN-1",
            employee_name="Kavitha Ramesh",
            normalized_name="kavitha ramesh",
            current_branch_id=chromepet.id,
            is_active=True,
        )
    )
    db_session.commit()

    ss_id = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM"
    unformatted: List[List[Any]] = [[] for _ in range(22)]
    formulas: List[List[Any]] = [[] for _ in range(22)]
    unformatted[1] = ["", "Pothys Swarna Mahal HNI Invite Tracker"]
    unformatted[2] = ["", "Customers Tracker"]
    unformatted[4] = ["", "Invite progress by source"]
    unformatted[5] = ["", "Source", "Invite target", "Personal Invitation", "Confirmed Cust", "Gold -  Weight", "Diamond - Cts"]
    unformatted[6] = ["", "Chromepet", 300, 123, 0, 100.5, 2.0]
    unformatted[19] = ["", "Total", 300, 123, 0, 100.5, 2.0]
    formulas[19] = ["", "Total", 300, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"]
    unformatted[21] = ["", "Customers list"]
    unformatted.append([
        None,
        "Cust ID",
        "Customers Name",
        "Mobile number",
        "Cust Category",
        "Source",
        "Cust Invite person",
        "Gold -  Weight",
        "Diamond - Cts",
        "Silver - Weight",
        "Feb 6th ",
        "M/A/E (Morning/Afternoon/Evening)",
        "Feb 7th ",
        "M/A/E (Morning/Afternoon/Evening)",
    ])
    unformatted.append([None, "DYN-001", "Aravind Swami", "9840123456", "New HNI", "Chromepet", "Kavitha Ramesh", 50, 0, 10, "Attended", "Morning", None, None])

    fake = FakeGoogleSheetsClient({
        ss_id: {"title": "PSM HNI Invite Tracker", "sheets": {"Guest Tracker": unformatted}, "formulas": {"Guest Tracker": formulas}}
    })
    set_google_sheets_client_override(fake)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "PSM Dynamic Test",
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": insp["suggested_mapping"],
        },
    ).json()
    assert src["conflict_policy"] == "sheet_wins"
    assert client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-preview", headers=ops_hdrs).status_code == 200
    assert client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-approve", headers=ops_hdrs).status_code == 200

    # Verify nearest Section A title (Row 5) & top banners + Section B endpoint initially
    snap1 = client.get("/api/v1/sheets-sync/snapshot", headers=hdrs).json()
    assert snap1["section_a_title"] == "Invite progress by source"
    assert "Pothys Swarna Mahal HNI Invite Tracker" in snap1["section_a_sheet_banners"]
    sb1 = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    assert sb1["section_b_title"] == "Customers list"
    assert len(sb1["columns"]) == 13
    assert sb1["total"] == 1
    assert sb1["items"][0]["cells"]["B"]["display_value"] == "DYN-001"
    assert sb1["items"][0]["cells"]["I"]["display_value"] == "0"  # Literal 0 preserved cleanly

    # Now rename headers, add a column in Section A (Walk-ins), remove Diamond-Cts,
    # rename Section B headers (Client Code, Guest Full Name), and add Section B Column O (City)
    unformatted2: List[List[Any]] = [[] for _ in range(22)]
    formulas2: List[List[Any]] = [[] for _ in range(22)]
    unformatted2[4] = ["", "Invite progress by source"]
    unformatted2[5] = ["", "Source", "Invite target", "Personal Invites", "Confirmed Cust", "Gold -  Weight", "Walk-ins"]
    unformatted2[6] = ["", "Chromepet", 350, 150, 10, 120, 14]
    unformatted2[19] = ["", "Total", 350, 150, 10, 120, 14]
    formulas2[19] = ["", "Total", 350, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"]
    unformatted2[21] = ["", "Customers list"]
    unformatted2.append([
        None,
        "Client Code",       # B renamed in place!
        "Guest Full Name",   # C renamed in place!
        "Mobile number",
        "Cust Category",
        "Source",
        "Cust Invite person",
        "Gold -  Weight",
        "Diamond - Cts",
        "Silver - Weight",
        "Feb 6th ",
        "M/A/E (Morning/Afternoon/Evening)",
        "Feb 7th ",
        "M/A/E (Morning/Afternoon/Evening)",
        "City",              # O added!
    ])
    unformatted2.append([None, "DYN-001", "Aravind Swami Jr", "9840123456", "VIP", "Chromepet", "Kavitha Ramesh", 75, "", 10, "Attended", "Morning", None, None, "Chennai"])

    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = unformatted2
    fake.spreadsheets[ss_id]["formulas"] = {"Guest Tracker": formulas2}

    rec = client.post("/api/v1/sheets-sync/reconcile-scheduled", headers={"X-HNA-Webhook-Secret": secret}, json={})
    assert rec.status_code == 200
    assert rec.json()["results"][0]["status"] == "completed"

    snap2 = client.get("/api/v1/sheets-sync/snapshot", headers=hdrs).json()
    col_labels_a = [c["label"] for c in snap2["section_a_columns"]]
    assert col_labels_a == ["Source", "Invite target", "Personal Invites", "Confirmed Cust", "Gold - Weight", "Walk-ins"]
    assert "Diamond - Cts" not in col_labels_a
    assert snap2["section_a_rows"][0]["cells"]["walk_ins"]["value"] == 14
    assert snap2["section_a_totals"]["cells"]["walk_ins"]["formula"] == "=SUM(G7:G19)"

    sb2 = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    col_headers_b = [c["header"] for c in sb2["columns"]]
    assert col_headers_b[0] == "Client Code"
    assert col_headers_b[1] == "Guest Full Name"
    assert col_headers_b[-1] == "City"
    assert sb2["items"][0]["cells"]["O"]["display_value"] == "Chennai"
    assert "I" not in sb2["items"][0]["cells"]  # Cleared Diamond cell is blank, not old 0

    # Underlying Customer mapping stayed intact across renamed headers!
    cust = db_session.execute(select(Customer).where(Customer.external_customer_id == "DYN-001")).scalar_one()
    assert cust.customer_name == "Aravind Swami Jr"
    assert cust.gold_weight == Decimal("75.000")

    # Search, source filter, CSV & XLSX exports reflect exact live Section B columns
    assert client.get("/api/v1/sheets-sync/section-b?search=Chennai", headers=hdrs).json()["total"] == 1
    assert client.get("/api/v1/sheets-sync/section-b?source=Chromepet", headers=hdrs).json()["total"] == 1
    assert client.get("/api/v1/sheets-sync/section-b?source=Padi", headers=hdrs).json()["total"] == 0
    csv_resp = client.get("/api/v1/sheets-sync/section-b?export=csv", headers=hdrs)
    assert csv_resp.status_code == 200
    assert "Client Code,Guest Full Name" in csv_resp.text
    assert "City" in csv_resp.text
    assert client.get("/api/v1/sheets-sync/section-b?export=xlsx", headers=hdrs).status_code == 200


def test_etag_304_no_change_timestamps_and_analytics_positional_sessions(
    client, db_session, sheets_env
):
    secret = sheets_env
    hdrs = auth_headers(client)
    ops_hdrs = ops_headers(client, secret)
    ss_id = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM"

    chromepet = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    db_session.add(
        Employee(
            employee_code="EMP-ANL-1",
            employee_name="Meera Krishnan",
            normalized_name="meera krishnan",
            current_branch_id=chromepet.id,
            is_active=True,
        )
    )
    db_session.commit()

    # Start with zero customer rows in Section B to verify graceful empty analytics state
    empty_grids = _full_psm_worksheet_grids(
        [["Chromepet", 300, 0, 0, 0, 0], ["Padi", 300, 0, 0, 0, 0]],
        section_a_totals_unformatted=["Total", 600, 0, 0, 0, 0],
        section_a_totals_formulas=["Total", 600, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[],
    )
    fake = FakeGoogleSheetsClient({
        ss_id: {
            "title": "PSM HNI Invite Tracker",
            "sheets": {"Guest Tracker": empty_grids["unformatted"]},
            "formulas": {"Guest Tracker": empty_grids["formulas"]},
        }
    })
    set_google_sheets_client_override(fake)

    insp = client.post(
        "/api/v1/sheets-sync/inspect",
        headers=ops_hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=ops_hdrs,
        json={
            "name": "PSM Analytics Test",
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "entity_type": "guest_tracker",
            "header_row_index": 23,
            "data_start_row": 24,
            "column_mapping": insp["suggested_mapping"],
        },
    ).json()
    sid = src["id"]
    assert client.post(f"/api/v1/sheets-sync/sources/{sid}/initial-preview", headers=ops_hdrs).status_code == 200
    assert client.post(f"/api/v1/sheets-sync/sources/{sid}/initial-approve", headers=ops_hdrs).status_code == 200

    # Verify zero-customer analytics payload is explicit & non-fabricated while category dropdown lists all sheet categories
    sb_empty = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    assert sb_empty["total"] == 0
    assert sb_empty["analytics"]["total_customers"] == 0
    assert sb_empty["analytics"]["category_distribution"] == []
    assert sb_empty["analytics"]["source_distribution"] == []
    assert sb_empty["analytics"]["date_distribution"] == []
    assert sb_empty["category_options"] == [
        "New HNI",
        "Existing Swarna Mahal customer",
        "Pothys textile HNI",
        "Top vendor",
        "Other",
    ]
    assert sb_empty["column_roles"]["feb6"] == "K"
    assert sb_empty["column_roles"]["feb6_session"] == "L"
    assert sb_empty["column_roles"]["feb7"] == "M"
    assert sb_empty["column_roles"]["feb7_session"] == "N"

    # 1. Verify ETag + 304 behavior AND that logins (AuditLog writes) do NOT bust data revision
    rev_r1 = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs)
    assert rev_r1.status_code == 200
    etag1 = rev_r1.headers.get("ETag")
    assert etag1
    assert "no-cache" in (rev_r1.headers.get("Cache-Control") or "")
    body1 = rev_r1.json()
    assert body1["poll_interval_seconds"] == 8
    initial_synced_at = body1["last_synced_at"]
    assert initial_synced_at is not None

    # Login creates AuditLog rows — data revision and ETag must stay identical!
    login_r = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"})
    assert login_r.status_code == 200
    rev_r2 = client.get("/api/v1/sheets-sync/live-revision", headers={**hdrs, "If-None-Match": etag1})
    assert rev_r2.status_code == 304
    rev_r2_full = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs)
    assert rev_r2_full.json()["revision"] == body1["revision"]

    # 2. No-change scheduler reconciliation updates last_checked_at, NOT last_synced_at or ETag!
    import time
    time.sleep(0.02)
    rec_noop = client.post("/api/v1/sheets-sync/reconcile-scheduled", headers={"X-HNA-Webhook-Secret": secret}, json={})
    assert rec_noop.status_code == 200
    rev_r3_304 = client.get("/api/v1/sheets-sync/live-revision", headers={**hdrs, "If-None-Match": etag1})
    assert rev_r3_304.status_code == 304
    rev_r3 = client.get("/api/v1/sheets-sync/live-revision", headers=hdrs).json()
    assert rev_r3["last_synced_at"] == initial_synced_at
    assert rev_r3["last_checked_at"] != initial_synced_at

    # 3. Genuine Section A webhook updates last_synced_at, last_webhook_at, webhook_event_count, and busts ETag
    time.sleep(0.02)
    sa_edit_grids = _full_psm_worksheet_grids(
        [["Chromepet", 700, 12, 5, 250.5, 3.25], ["Padi", 300, 0, 0, 0, 0]],
        section_a_totals_unformatted=["Total", 1000, 12, 5, 250.5, 3.25],
        section_a_totals_formulas=["Total", 1000, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[
            ["ANL-001", "Lakshmi Narayanan", "9840100001", "VIP HNI", "Chromepet", "Meera Krishnan", "125.500", "2.250", "10.000", "Confirmed", "Morning", "", ""],
            ["ANL-002", "Rajeshwari S", "9840100002", "New HNI", "Padi", "Meera Krishnan", "80.000", "0", "25.500", "Attended", "Evening", "Invited", "Afternoon"],
            ["ANL-003", "Vikramaditya R", "9840100003", "VIP HNI", "Chromepet", "Meera Krishnan", "45.000", "1.000", "0", "", "", "Confirmed", "Evening"],
        ],
    )
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = sa_edit_grids["unformatted"]
    fake.spreadsheets[ss_id]["formulas"]["Guest Tracker"] = sa_edit_grids["formulas"]

    wh_payload = {
        "spreadsheet_id": ss_id,
        "worksheet_name": "Guest Tracker",
        "trigger_type": "section_a_edit",
        "delivery_id": "wh-sa-c7-700",
        "edited_range": "C7",
        "edited_rows": [],
        "reconcile_recommended": True,
    }
    raw_wh = json.dumps(wh_payload).encode("utf-8")
    sig_wh = "sha256=" + hmac.new(secret.encode("utf-8"), raw_wh, hashlib.sha256).hexdigest()
    wh_resp = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Signature": sig_wh, "Content-Type": "application/json"},
        content=raw_wh,
    )
    assert wh_resp.status_code == 200, wh_resp.text
    assert wh_resp.json()["snapshot_revision"] == 2

    # Previous ETag must no longer yield 304 -> returns 200 with updated timestamps
    rev_r4 = client.get("/api/v1/sheets-sync/live-revision", headers={**hdrs, "If-None-Match": etag1})
    assert rev_r4.status_code == 200
    body4 = rev_r4.json()
    assert rev_r4.headers.get("ETag") != etag1
    assert body4["snapshot_revision"] == 2
    assert body4["webhook_event_count"] == 1
    assert body4["last_webhook_at"] is not None
    assert body4["last_synced_at"] != initial_synced_at

    # Verify apps_script_webhook run is recorded in SheetSyncRun
    runs = client.get(f"/api/v1/sheets-sync/sources/{sid}/runs", headers=ops_hdrs).json()
    assert any(r["trigger_source"] == "apps_script_webhook" and r["status"] == "completed" for r in runs)

    # 4. Verify Section B Customer Analytics, Column L vs Column N separation, and drill-down filters
    sb = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    assert sb["total"] == 3
    anl = sb["analytics"]
    assert anl["total_customers"] == 3
    assert anl["total_gold_weight"] == 250.5
    assert anl["total_diamond_cts"] == 3.25
    assert anl["total_silver_weight"] == 35.5
    assert anl["feb6_count"] == 2  # ANL-001, ANL-002
    assert anl["feb7_count"] == 2  # ANL-002, ANL-003

    cat_map = {b["label"]: b["count"] for b in anl["category_distribution"]}
    assert cat_map == {"VIP HNI": 2, "New HNI": 1}

    src_map = {b["label"]: b["count"] for b in anl["source_distribution"]}
    assert src_map == {"Chromepet": 2, "Padi": 1}

    # Col L (Feb 6th M/A/E): 1 Morning, 0 Afternoon, 1 Evening
    # Col N (Feb 7th M/A/E): 0 Morning, 1 Afternoon, 1 Evening
    sess_map = {s["key"]: s for s in anl["session_distribution"]}
    assert sess_map["M"]["feb6_count"] == 1 and sess_map["M"]["feb7_count"] == 0
    assert sess_map["A"]["feb6_count"] == 0 and sess_map["A"]["feb7_count"] == 1
    assert sess_map["E"]["feb6_count"] == 1 and sess_map["E"]["feb7_count"] == 1

    # Drill-down queries filter strictly by Col L vs Col N!
    f6_eve = client.get("/api/v1/sheets-sync/section-b?event_date=feb6&session=E", headers=hdrs).json()
    assert f6_eve["total"] == 1
    assert f6_eve["items"][0]["cells"]["B"]["display_value"] == "ANL-002"

    f7_eve = client.get("/api/v1/sheets-sync/section-b?event_date=feb7&session=E", headers=hdrs).json()
    assert f7_eve["total"] == 1
    assert f7_eve["items"][0]["cells"]["B"]["display_value"] == "ANL-003"

    vip_only = client.get("/api/v1/sheets-sync/section-b?category=VIP%20HNI", headers=hdrs).json()
    assert vip_only["total"] == 2

    # 5. Multi-row Section B paste webhook (trigger_type="paste") preserving literal 0 & updating analytics
    paste_grids = _full_psm_worksheet_grids(
        [["Chromepet", 700, 14, 6, 300.5, 4.25], ["Padi", 300, 0, 0, 0, 0]],
        section_a_totals_unformatted=["Total", 1000, 14, 6, 300.5, 4.25],
        section_a_totals_formulas=["Total", 1000, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"],
        section_b_rows=[
            ["ANL-001", "Lakshmi Narayanan", "9840100001", "VIP HNI", "Chromepet", "Meera Krishnan", "125.500", "2.250", "10.000", "Confirmed", "Morning", "", ""],
            ["ANL-002", "Rajeshwari S", "9840100002", "New HNI", "Padi", "Meera Krishnan", "80.000", "0", "25.500", "Attended", "Evening", "Invited", "Afternoon"],
            ["ANL-003", "Vikramaditya R", "9840100003", "VIP HNI", "Chromepet", "Meera Krishnan", "45.000", "1.000", "0", "", "", "Confirmed", "Evening"],
            ["ANL-004", "Divya Prabha", "9840100004", "Ultra HNI", "Chromepet", "Meera Krishnan", "50.000", "1.000", "0", "Yes", "Morning", "Yes", "Morning"],
            ["ANL-005", "Karthik Subramanian", "9840100005", "New HNI", "Padi", "Meera Krishnan", "0", "0", "15.000", "", "", "", ""],
        ],
    )
    fake.spreadsheets[ss_id]["sheets"]["Guest Tracker"] = paste_grids["unformatted"]
    fake.spreadsheets[ss_id]["formulas"]["Guest Tracker"] = paste_grids["formulas"]

    paste_payload = {
        "spreadsheet_id": ss_id,
        "worksheet_name": "Guest Tracker",
        "trigger_type": "paste",
        "delivery_id": "wh-secb-paste-27-28",
        "edited_range": "B27:N28",
        "edited_rows": [
            {
                "row_number": 27,
                "values": {
                    "B::Cust ID": "ANL-004",
                    "C::Customers Name": "Divya Prabha",
                    "D::Mobile number": "9840100004",
                    "E::Cust Category": "Ultra HNI",
                    "F::Source": "Chromepet",
                    "G::Cust Invite person": "Meera Krishnan",
                    "H::Gold -  Weight": 50,
                    "I::Diamond - Cts": 1,
                    "J::Silver - Weight": 0,
                    "K::Feb 6th": "Yes",
                    "L::M/A/E (Morning/Afternoon/Evening)": "Morning",
                    "M::Feb 7th": "Yes",
                    "N::M/A/E (Morning/Afternoon/Evening)": "Morning",
                },
            },
            {
                "row_number": 28,
                "values": {
                    "B::Cust ID": "ANL-005",
                    "C::Customers Name": "Karthik Subramanian",
                    "D::Mobile number": "9840100005",
                    "E::Cust Category": "New HNI",
                    "F::Source": "Padi",
                    "G::Cust Invite person": "Meera Krishnan",
                    "H::Gold -  Weight": 0,
                    "I::Diamond - Cts": 0,
                    "J::Silver - Weight": 15,
                    "K::Feb 6th": "",
                    "L::M/A/E (Morning/Afternoon/Evening)": "",
                    "M::Feb 7th": "",
                    "N::M/A/E (Morning/Afternoon/Evening)": "",
                },
            },
        ],
        "reconcile_recommended": True,
    }
    raw_paste = json.dumps(paste_payload).encode("utf-8")
    sig_paste = "sha256=" + hmac.new(secret.encode("utf-8"), raw_paste, hashlib.sha256).hexdigest()
    paste_resp = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Signature": sig_paste, "Content-Type": "application/json"},
        content=raw_paste,
    )
    assert paste_resp.status_code == 200, paste_resp.text
    assert paste_resp.json()["snapshot_revision"] == 3
    sb_after_paste = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    assert sb_after_paste["analytics"]["total_customers"] == 5
    assert sb_after_paste["analytics"]["total_gold_weight"] == 300.5
    assert sb_after_paste["analytics"]["total_diamond_cts"] == 4.25
    assert sb_after_paste["analytics"]["total_silver_weight"] == 50.5
    # Verify literal 0 preserved for ANL-005 Gold & Diamond and category dropdown includes sheet options + row categories
    anl5 = [item for item in sb_after_paste["items"] if item["cells"]["B"]["display_value"] == "ANL-005"][0]
    assert anl5["cells"]["H"]["display_value"] == "0"
    for expected_cat in (
        "New HNI",
        "Existing Swarna Mahal customer",
        "Pothys textile HNI",
        "Top vendor",
        "Other",
        "VIP HNI",
        "Ultra HNI",
    ):
        assert expected_cat in sb_after_paste["category_options"]

    # 6. Dynamic Google Sheet column_validations override takes precedence in snapshot metadata
    fake.spreadsheets[ss_id]["column_validations"] = {
        "E": [
            "New HNI",
            "Existing Swarna Mahal customer",
            "Pothys textile HNI",
            "Top vendor",
            "Other",
            "VVIP Platinum",
        ]
    }
    rec_val = client.post("/api/v1/sheets-sync/reconcile-scheduled", headers={"X-HNA-Webhook-Secret": secret}, json={})
    assert rec_val.status_code == 200
    sb_with_val = client.get("/api/v1/sheets-sync/section-b", headers=hdrs).json()
    assert "VVIP Platinum" in sb_with_val["category_options"]





