from app.core.config import get_settings
from app.core.rate_limit import login_rate_limiter
from tests.conftest import auth_headers


def test_single_shared_login_concurrent_sessions_logout_and_rate_limit(client):
    # 1. Valid login with HNA_TRACKER / HNA_1234
    r1 = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"})
    assert r1.status_code == 200, r1.text
    t1 = r1.json()["access_token"]
    assert r1.json()["user"]["username"] == "HNA_TRACKER"

    # 2. Simultaneous login from a second separate device/session works concurrently
    r2 = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"})
    assert r2.status_code == 200
    t2 = r2.json()["access_token"]

    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {t1}"}).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {t2}"}).status_code == 200

    # 3. Old legacy demo credentials are rejected
    for legacy_user, legacy_pw in [("admin", "Admin@2026"), ("agm", "AgmAgs@2026"), ("sales_arjun", "Sales@2026")]:
        bad_legacy = client.post("/api/v1/auth/login", json={"username": legacy_user, "password": legacy_pw})
        assert bad_legacy.status_code == 401
        assert bad_legacy.json()["detail"] == "Invalid username or password"

    # 4. Logout endpoint succeeds
    logout_resp = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {t1}"})
    assert logout_resp.status_code == 200

    # 5. Rate limiting triggers 429 after max failed attempts
    login_rate_limiter.clear_all()
    max_attempts = get_settings().LOGIN_RATE_LIMIT_MAX_ATTEMPTS
    for _ in range(max_attempts):
        bad = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "WRONG_PASSWORD"})
        assert bad.status_code == 401
    limited = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "WRONG_PASSWORD"})
    assert limited.status_code == 429
    login_rate_limiter.clear_all()


def test_reconciliation_incentive_guard_workflows_and_reports(client):
    hdrs = auth_headers(client)

    event = client.get("/api/v1/events", headers=hdrs).json()[0]
    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=hdrs).json()}
    padi_id = branches["PAD"]["id"]

    # 1. Stage a purchase with unmatched external_customer_id -> goes into reconciliation queue
    p_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-RECON-700",
            "invoice_date": "2027-02-06",
            "purchasing_branch_id": padi_id,
            "external_customer_id": "UNKNOWN-ERP-ID",
            "customer_name_raw": "Lakshmi Narayanan",
            "total_amount": "225000.00",
        },
    )
    assert p_resp.status_code == 201
    p_data = p_resp.json()
    assert p_data["reconciliation_status"] == "needs_reconciliation"
    assert p_data["attribution"] is None

    queue = client.get("/api/v1/purchases/reconciliation?status=pending", headers=hdrs).json()
    recon_item = [q for q in queue if q["invoice_number"] == "INV-RECON-700"][0]

    cust = client.get("/api/v1/customers?search=SYN-CUST-1001", headers=hdrs).json()["items"][0]
    res_resp = client.post(
        f"/api/v1/purchases/reconciliation/{recon_item['id']}/resolve",
        headers=hdrs,
        json={"customer_id": cust["id"], "notes": "Matched ERP walk-in to HNI customer"},
    )
    assert res_resp.status_code == 200
    assert res_resp.json()["status"] == "resolved"

    attrs = client.get("/api/v1/attributions?cross_branch_only=true", headers=hdrs).json()
    recon_attr = [a for a in attrs if a["invoice_number"] == "INV-RECON-700"][0]
    assert recon_attr["is_cross_branch"] is True
    assert recon_attr["original_inviting_employee_name"] == "Arjun Nair"

    # 2. Incentive calculation & approval remain blocked while policy formula is pending
    incentives = client.get("/api/v1/incentives", headers=hdrs).json()
    assert len(incentives) >= 1
    assert incentives[0]["status"] == "policy_pending"
    assert incentives[0]["calculated_incentive_amount"] is None

    blocked_approve = client.post(
        f"/api/v1/incentives/{incentives[0]['id']}/approve",
        headers=hdrs,
        json={"action": "approved", "remarks": "Try early approval"},
    )
    assert blocked_approve.status_code == 400

    # 3. Follow-ups & Attendance workflow endpoints work cleanly
    ftypes = client.get("/api/v1/followups/types", headers=hdrs).json()
    invs = client.get("/api/v1/invitations", headers=hdrs).json()["items"]
    fu_resp = client.post(
        "/api/v1/followups",
        headers=hdrs,
        json={
            "invitation_id": invs[0]["id"],
            "followup_type_id": ftypes[0]["id"],
            "followup_date": "2027-02-01",
            "response_status": "Confirmed",
            "remarks": "Confirmed visit via mobile check",
        },
    )
    assert fu_resp.status_code == 201

    att_resp = client.put(
        "/api/v1/attendance",
        headers=hdrs,
        json={
            "invitation_id": invs[0]["id"],
            "event_date": "2027-02-06",
            "attendance_status": "Attended",
            "time_slot": "Morning",
        },
    )
    assert att_resp.status_code == 200

    # 4. Dashboard & CSV/XLSX Reports export
    dash = client.get("/api/v1/reports/dashboard", headers=hdrs)
    assert dash.status_code == 200
    dash_json = dash.json()
    assert dash_json["kpis"]["total_target"] == 1000
    assert "followups_pending" in dash_json["kpis"]
    assert dash_json["kpis"]["incentive_policy_enabled"] is False

    # Verify all 13 official Invite Progress by Source entries & zero placeholder branches
    expected_sources = [
        ("Chromepet", 300), ("Padi", 300), ("PNM", 100), ("KPM", 50), ("Pondy", 30),
        ("TPJ", 10), ("SLM", 10), ("CBE", 10), ("TVL", 10), ("NGL", 10),
        ("TVM", 10), ("VLY", 10), ("Other marketing", 150),
    ]
    actual_sources = [(s["source"], s["invite_target"]) for s in dash_json["source_progress"]]
    assert actual_sources == expected_sources
    assert dash_json["source_totals"]["invite_target"] == 1000

    all_branches = client.get("/api/v1/branches", headers=hdrs).json()
    branch_names_lower = [b["branch_name"].lower() for b in all_branches]
    assert not any("tbd" in n or "chennai branch" in n or "other marketing" in n for n in branch_names_lower)

    # 5. Change password works and rejects wrong current password
    bad_pw = client.post(
        "/api/v1/auth/change-password",
        headers=hdrs,
        json={"current_password": "WRONG", "new_password": "NewPass@2026"},
    )
    assert bad_pw.status_code == 400
    good_pw = client.post(
        "/api/v1/auth/change-password",
        headers=hdrs,
        json={"current_password": "HNA_1234", "new_password": "NewPass@2026"},
    )
    assert good_pw.status_code == 200
    assert client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "NewPass@2026"}).status_code == 200

    csv_resp = client.get("/api/v1/reports/branch-wise?export=csv", headers=hdrs)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]

    xlsx_resp = client.get("/api/v1/reports/purchase-attributions?export=xlsx", headers=hdrs)
    assert xlsx_resp.status_code == 200
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
