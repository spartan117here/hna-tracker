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
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event
from app.models.followups import FollowupType
from app.models.organization import Branch, Employee, EmployeeBranchHistory
from app.models.sales import Purchase, PurchaseAttribution
from app.models.sync import SheetRowState, SheetSyncRowLog
from app.services.google_sheets_client import set_google_sheets_client_override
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


@pytest.fixture()
def sheets_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_SHEETS_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_SHEETS_WEBHOOK_SECRET", "super-secret-webhook-test-token-123")
    get_settings.cache_clear()
    yield "super-secret-webhook-test-token-123"
    set_google_sheets_client_override(None)
    get_settings.cache_clear()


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
        headers=hdrs,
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
        headers=hdrs,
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
    prev_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-preview", headers=hdrs)
    assert prev_resp.status_code == 200
    assert prev_resp.json()["status"] == "previewed"
    assert prev_resp.json()["rows_inserted"] == 2

    app_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-approve", headers=hdrs)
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

    retry_resp = client.post(f"/api/v1/sheets-sync/sources/{source_id}/retry-failed", headers=hdrs)
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["rows_inserted"] == 1
    db_session.refresh(failed_log)
    assert failed_log.retry_status == "retried_succeeded"

    # 9. Manual UI edit marks SheetRowState.manually_protected -> sheet sync skips silent overwrite
    upd_cust = client.patch(
        f"/api/v1/customers/{cust1.id}",
        headers=hdrs,
        json={"customer_name": "Meenakshi Corrected In App", "gold_weight": "1350.000"},
    )
    assert upd_cust.status_code == 200
    state1 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == source_id, SheetRowState.business_key == "GS-CUST-001")
    ).scalar_one()
    assert state1.manually_protected is True

    # Incoming sheet edit with different name/weight is skipped (conflict preserved)
    conflict_wh = client.post(
        "/api/v1/sheets-sync/webhook",
        headers={"X-HNA-Webhook-Secret": secret},
        json={
            "spreadsheet_id": ss_id,
            "worksheet_name": "Guest Tracker",
            "trigger_type": "edit",
            "delivery_id": "manual-conflict-check-1",
            "edited_rows": [
                {
                    "row_number": 24,
                    "values": {
                        "B::Cust ID": "GS-CUST-001",
                        "C::Customers Name": "Old Sheet Name Overwrite Attempt",
                        "F::Source": "Chromepet",
                        "H::Gold - Weight": "111.000",
                    },
                }
            ],
        },
    )
    assert conflict_wh.status_code == 200
    db_session.refresh(cust1)
    assert cust1.customer_name == "Meenakshi Corrected In App"
    assert cust1.gold_weight == Decimal("1350.000")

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
        headers=hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Employees", "entity_type": "employees"},
    ).json()
    emp_src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=hdrs,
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
    client.post(f"/api/v1/sheets-sync/sources/{emp_src['id']}/initial-preview", headers=hdrs)
    emp_app = client.post(f"/api/v1/sheets-sync/sources/{emp_src['id']}/initial-approve", headers=hdrs)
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
        headers=hdrs,
        json={"spreadsheet_id": ss_id, "worksheet_name": "Guest Tracker", "entity_type": "guest_tracker"},
    ).json()
    src = client.post(
        "/api/v1/sheets-sync/sources",
        headers=hdrs,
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
    client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-preview", headers=hdrs)
    app_resp = client.post(f"/api/v1/sheets-sync/sources/{src['id']}/initial-approve", headers=hdrs)
    assert app_resp.status_code == 200
    assert app_resp.json()["rows_inserted"] == 3

    cust1 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-01")).scalar_one()
    cust2 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-02")).scalar_one()
    cust3 = db_session.execute(select(Customer).where(Customer.external_customer_id == "GS-PROT-03")).scalar_one()
    inv1 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust1.id)).scalar_one()
    inv2 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust2.id)).scalar_one()
    inv3 = db_session.execute(select(Invitation).where(Invitation.customer_id == cust3.id)).scalar_one()

    # 1. Manual employee resolution protects GS-PROT-01
    res_emp = client.post(
        f"/api/v1/invitations/{inv1.id}/resolve-employee",
        headers=hdrs,
        json={"employee_id": emp.id, "save_alias": False},
    )
    assert res_emp.status_code == 200
    st1 = db_session.execute(
        select(SheetRowState).where(SheetRowState.sync_source_id == src["id"], SheetRowState.business_key == "GS-PROT-01")
    ).scalar_one()
    assert st1.manually_protected is True

    # 2. Manual attendance upsert protects GS-PROT-02 from subsequent sheet overwrites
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
    assert st2.manually_protected is True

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
    assert wh_att_overwrite.json()["rows_updated"] == 0
    db_session.expire_all()
    att2 = db_session.execute(
        select(EventAttendance).where(EventAttendance.invitation_id == inv2.id, EventAttendance.event_date == event.start_date)
    ).scalar_one()
    assert att2.attendance_status == "Attended"

    # 3. Manual follow-up creation protects GS-PROT-03 status from subsequent sheet overwrites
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
    assert st3.manually_protected is True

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
    assert wh_fu_overwrite.json()["rows_updated"] == 0
    db_session.expire_all()
    assert db_session.get(Customer, cust3.id).gold_weight == Decimal("300.000")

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
