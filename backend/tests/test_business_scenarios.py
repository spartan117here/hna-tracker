import io
from datetime import date
import openpyxl
from openpyxl.worksheet.datavalidation import DataValidation

from tests.conftest import auth_headers


def _build_test_workbook(rows_data, include_anomalous_validations: bool = False) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Guest Tracker"

    ws["B2"] = "Pothys Swarna Mahal HNI Invite Tracker"
    ws["B6"] = "Source"
    ws["C6"] = "Invite target"
    ws["B7"] = "Chromepet"
    ws["C7"] = 300

    headers = [
        "Cust ID", "Customers Name", "Mobile number", "Cust Category", "Source",
        "Cust Invite person", "Gold -  Weight", "Diamond - Cts", "Silver - Weight",
        "Feb 6th ", "M/A/E (Morning/Afternoon/Evening)", "Feb 7th ", "M/A/E (Morning/Afternoon/Evening)",
    ]
    for idx, h in enumerate(headers, start=2):
        ws.cell(23, idx, h)

    if include_anomalous_validations:
        dv_resp = DataValidation(type="list", formula1='"No response,Interested,Confirmed,Declined,Follow-up needed"')
        dv_whole = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="0")
        dv_att = DataValidation(type="list", formula1='"Attended,No-show,Not applicable"')
        ws.add_data_validation(dv_resp)
        ws.add_data_validation(dv_whole)
        ws.add_data_validation(dv_att)
        dv_resp.add("I24:I1023")
        dv_whole.add("J24:J1023")
        dv_att.add("M24:M1023")

    for r_offset, row in enumerate(rows_data):
        for c_offset, val in enumerate(row):
            ws.cell(24 + r_offset, 2 + c_offset, val)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_1_to_5_and_14_15_excel_import_matching_idempotency_and_anomalies(client):
    """
    Tests scenarios 1, 2, 3, 4, 5, 14, and 15 plus master Excel anomaly detection:
    1. Customer imported successfully
    2. Same workbook imported twice without duplication (idempotent)
    3. Invalid customer ID is flagged & rejected
    4. Employee name matches correctly (with spaces/case normalization)
    5. Ambiguous employee name is flagged and NOT auto-attributed
    14. Attendance recorded separately for both event dates (Feb 6 & Feb 7)
    15. Missing/incomplete data reported rather than silently accepted
    """
    headers = auth_headers(client)
    events = client.get("/api/v1/events", headers=headers).json()
    event_id = events[0]["id"]

    wb_bytes = _build_test_workbook(
        [
            # Valid row with messy spacing/case on inviter name ("  arjun   NAIR ") + both Feb 6 and Feb 7 attendance
            ("TST-CUST-001", "Meera Krishnan", "9840099001", "New HNI", "Chromepet", "  arjun   NAIR ", 125.5, 2.5, 100.0, "Attended", "Morning", "No-show", "Evening"),
            # Ambiguous employee name ("Karthik S" exists at both Chromepet and Padi)
            ("TST-CUST-002", "Senthil Nathan", "9840099002", "Top vendor", "Padi", "Karthik S", 80.0, 1.2, 50.0, "Not applicable", None, "Attended", "Afternoon"),
            # Invalid Cust ID ("BAD ID!") and missing name
            ("BAD ID!", None, "123", "Other", "PNM", "Vignesh Balaji", 10.0, 0.0, 0.0, "Attended", "Morning", None, None),
        ],
        include_anomalous_validations=True,
    )

    # Upload & Preview
    resp = client.post(
        "/api/v1/imports/preview",
        headers=headers,
        data={"event_id": str(event_id)},
        files={"file": ("test_tracker.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()

    # Check validation anomalies flagged on I24:I1023, J24:J1023, and missing Feb 6th validation
    anomaly_codes = {a["code"] for a in preview["validation_anomalies"]}
    assert "VALIDATION_HEADER_MISMATCH" in anomaly_codes
    assert "WHOLE_NUMBER_ON_WEIGHT_COLUMN" in anomaly_codes
    assert "MISSING_ATTENDANCE_VALIDATION" in anomaly_codes

    # Check row classifications and matching
    rows_by_cid = {r["external_customer_id"]: r for r in preview["rows"]}
    r1 = rows_by_cid["TST-CUST-001"]
    assert r1["classification"] == "new"
    assert r1["employee_match_status"] == "matched"
    assert r1["matched_employee_name"] == "Arjun Nair"
    assert r1["feb6_attendance"] == "Attended"
    assert r1["feb6_slot"] == "Morning"
    assert r1["feb7_attendance"] == "No-show"
    assert r1["feb7_slot"] == "Evening"

    r2 = rows_by_cid["TST-CUST-002"]
    assert r2["classification"] == "new"
    assert r2["employee_match_status"] == "ambiguous"
    assert r2["matched_employee_id"] is None  # Never auto-attributed!
    assert len(r2["candidate_employees"]) == 2

    r3 = rows_by_cid["BAD ID!"]
    assert r3["classification"] == "rejected"
    err_codes = {e["code"] for e in r3["errors"]}
    assert "INVALID_CUST_ID" in err_codes
    assert "MISSING_CUSTOMER_NAME" in err_codes
    assert "INVALID_MOBILE" in err_codes

    # Confirm import
    confirm_resp = client.post(
        f"/api/v1/imports/{preview['batch_id']}/confirm",
        headers=headers,
        json={"conflict_strategy": "skip_conflicts"},
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    confirmed = confirm_resp.json()
    assert confirmed["summary"]["applied_new"] == 2
    assert confirmed["summary"]["rejected_count"] == 1

    # Verify separate Feb 6 and Feb 7 attendance rows persisted
    cust_resp = client.get("/api/v1/customers?search=TST-CUST-001", headers=headers)
    assert cust_resp.status_code == 200
    c_items = cust_resp.json()["items"]
    assert len(c_items) == 1
    att_records = c_items[0]["invitations"][0]["attendance_records"]
    assert len(att_records) == 2
    assert {a["attendance_status"] for a in att_records} == {"Attended", "No-show"}

    # Scenario 2: Re-import exact same workbook -> idempotent, zero duplicates, classified unchanged!
    resp2 = client.post(
        "/api/v1/imports/preview",
        headers=headers,
        data={"event_id": str(event_id)},
        files={"file": ("test_tracker.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp2.status_code == 200
    preview2 = resp2.json()
    assert preview2["summary"]["new_count"] == 0
    assert preview2["summary"]["unchanged_count"] == 2
    assert preview2["summary"]["rejected_count"] == 1

    confirm2 = client.post(f"/api/v1/imports/{preview2['batch_id']}/confirm", headers=headers, json={})
    assert confirm2.status_code == 200
    assert confirm2.json()["summary"]["applied_new"] == 0

    cust_after = client.get("/api/v1/customers?search=TST-CUST-001", headers=headers).json()["items"]
    assert len(cust_after) == 1


def test_6_to_13_cross_branch_attribution_transfers_dates_duplicates_rbac_and_returns(client):
    """
    Tests scenarios 6, 7, 8, 9, 10, 11, and 13:
    6. Customer invited by salesperson A (Chromepet)
    7. Customer purchases at another participating branch (Padi)
    8. Original inviter retains attribution
    9. Purchase outside event dates is ineligible
    10. Duplicate ERP invoice is not counted twice
    11. Employee changes branch after inviting a customer (historical invitation branch preserved)
    13. Returns and cancellations create adjustment records
    """
    shared_hdrs = auth_headers(client)

    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=shared_hdrs).json()}
    chr_id = branches["CHR"]["id"]
    padi_id = branches["PAD"]["id"]
    pnm_id = branches["PNM"]["id"]

    event = client.get("/api/v1/events", headers=shared_hdrs).json()[0]
    event_id = event["id"]

    # Create Salesperson A at Chromepet and invite Customer X
    emp_a = client.post(
        "/api/v1/employees",
        headers=shared_hdrs,
        json={
            "employee_code": "EMP-TEST-A",
            "employee_name": "Kavitha Rajan",
            "current_branch_id": chr_id,
            "designation": "Jewellery Advisor",
        },
    ).json()

    cust_x = client.post(
        "/api/v1/customers",
        headers=shared_hdrs,
        json={
            "external_customer_id": "CUST-X-900",
            "customer_name": "Bala Subramani",
            "mobile_number": "9840123456",
            "customer_category": "New HNI",
            "gold_weight": "100.000",
            "diamond_cts": "2.000",
            "silver_weight": "0.000",
        },
    ).json()

    inv_x = client.post(
        "/api/v1/invitations",
        headers=shared_hdrs,
        json={
            "event_id": event_id,
            "customer_id": cust_x["id"],
            "source": "Chromepet",
            "inviting_employee_id": emp_a["id"],
            "invitation_status": "Confirmed",
        },
    ).json()
    assert inv_x["inviting_branch_id"] == chr_id

    # Scenario 11: Employee A transfers from Chromepet to PNM AFTER inviting Customer X
    transfer_resp = client.post(
        f"/api/v1/employees/{emp_a['id']}/transfer",
        headers=shared_hdrs,
        json={
            "new_branch_id": pnm_id,
            "effective_from": "2027-02-01",
            "transfer_reason": "Branch staffing realignment",
        },
    )
    assert transfer_resp.status_code == 200
    assert transfer_resp.json()["current_branch_id"] == pnm_id
    assert len(transfer_resp.json()["branch_history"]) == 2

    # Confirm Customer X's invitation STILL belongs to original branch Chromepet!
    inv_check = client.get("/api/v1/invitations?search=CUST-X-900", headers=shared_hdrs).json()["items"][0]
    assert inv_check["inviting_branch_id"] == chr_id

    # Scenario 7 & 8: Customer X purchases at Padi on Feb 7 (eligible date!)
    p_cross = client.post(
        "/api/v1/purchases",
        headers=shared_hdrs,
        json={
            "event_id": event_id,
            "invoice_number": "INV-PAD-9001",
            "invoice_date": "2027-02-07",
            "purchasing_branch_id": padi_id,
            "external_customer_id": "CUST-X-900",
            "total_amount": "450000.00",
            "gold_weight": "55.000",
            "items": [{"item_description": "Diamond Bangle", "category": "Diamond", "quantity": "1", "item_amount": "450000.00"}],
        },
    )
    assert p_cross.status_code == 201, p_cross.text
    p_data = p_cross.json()
    assert p_data["is_event_date_eligible"] is True
    assert p_data["attribution"]["is_cross_branch"] is True
    assert p_data["attribution"]["purchasing_branch_id"] == padi_id
    assert p_data["attribution"]["original_inviting_branch_id"] == chr_id
    assert p_data["attribution"]["original_inviting_employee_id"] == emp_a["id"]
    assert p_data["attribution"]["attribution_status"] == "eligible_pending_policy"

    # Scenario 10: Duplicate ERP invoice rejected!
    dup_resp = client.post(
        "/api/v1/purchases",
        headers=shared_hdrs,
        json={
            "event_id": event_id,
            "invoice_number": "INV-PAD-9001",
            "invoice_date": "2027-02-07",
            "purchasing_branch_id": padi_id,
            "external_customer_id": "CUST-X-900",
            "total_amount": "450000.00",
        },
    )
    assert dup_resp.status_code == 409

    # Scenario 9: Purchase outside event dates (e.g. Feb 8) is ineligible!
    p_outside = client.post(
        "/api/v1/purchases",
        headers=shared_hdrs,
        json={
            "event_id": event_id,
            "invoice_number": "INV-PAD-9002",
            "invoice_date": "2027-02-08",
            "purchasing_branch_id": padi_id,
            "external_customer_id": "CUST-X-900",
            "total_amount": "120000.00",
        },
    )
    assert p_outside.status_code == 201
    p_out_data = p_outside.json()
    assert p_out_data["is_event_date_eligible"] is False
    assert p_out_data["attribution"]["attribution_status"] == "ineligible_outside_dates"

    # Multi-user management endpoints are disabled (410 Gone)
    assert client.get("/api/v1/users", headers=shared_hdrs).status_code == 410
    assert client.get("/api/v1/roles", headers=shared_hdrs).status_code == 410

    # Scenario 13: Return / cancellation adjustment record updates net amount and reverses attribution/incentive
    adj_resp = client.post(
        f"/api/v1/purchases/{p_data['id']}/adjustments",
        headers=shared_hdrs,
        json={
            "adjustment_type": "cancellation",
            "adjustment_date": "2027-02-08",
            "adjustment_amount": "450000.00",
            "reason": "Customer cancelled order prior to delivery",
            "reference_credit_note": "CN-2027-009",
        },
    )
    assert adj_resp.status_code == 201, adj_resp.text
    purchases_after = client.get("/api/v1/purchases", headers=shared_hdrs).json()
    target_p = [p for p in purchases_after if p["id"] == p_data["id"]][0]
    assert target_p["net_amount"] == "0.00"
    assert target_p["reconciliation_status"] == "adjusted"
    assert target_p["attribution"]["attribution_status"] == "reversed"
    assert len(target_p["adjustments"]) == 1


def test_real_master_workbook_template_inspection(client):
    """Verify preview against the actual blank PSM HNI Invite Tracker.xlsx master template if present."""
    from pathlib import Path
    master_path = Path(r"C:\Users\spart\Downloads\PSM HNI Invite Tracker.xlsx")
    if not master_path.exists():
        return

    headers = auth_headers(client)
    event_id = client.get("/api/v1/events", headers=headers).json()[0]["id"]
    resp = client.post(
        "/api/v1/imports/preview",
        headers=headers,
        data={"event_id": str(event_id)},
        files={
            "file": (
                "PSM HNI Invite Tracker.xlsx",
                master_path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["selected_sheet"] == "Guest Tracker"
    assert data["header_row"] == 23
    assert data["summary"]["total_non_empty_rows"] == 0
    assert data["summary"]["blank_rows_skipped"] == 1000
    assert len(data["section_a_targets"]) == 14  # 13 sources + Total
    codes = {a["code"] for a in data["validation_anomalies"]}
    assert "VALIDATION_HEADER_MISMATCH" in codes
    assert "WHOLE_NUMBER_ON_WEIGHT_COLUMN" in codes
    assert "MISSING_ATTENDANCE_VALIDATION" in codes
    assert "SOURCE_DROPDOWN_SUMMARY_DIFF" in codes

