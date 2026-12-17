from datetime import date
from decimal import Decimal

import pytest

from app.core.exceptions import BadRequestException
from app.models.sales import IncentivePolicy
from app.services.incentive_engine_service import (
    calculate_incentive_amount,
    is_policy_calculation_active,
    validate_formula_config,
)
from tests.conftest import auth_headers


def test_employee_lifecycle_create_edit_deactivate_and_transfer(client):
    hdrs = auth_headers(client)
    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=hdrs).json()}
    chromepet_id = branches["CHR"]["id"]
    padi_id = branches["PAD"]["id"]

    # Create employee assigned to Chromepet
    create_resp = client.post(
        "/api/v1/employees",
        headers=hdrs,
        json={
            "employee_code": "EMP-CHR-901",
            "employee_name": "  kavitha   sundaram ",
            "current_branch_id": chromepet_id,
            "designation": "Senior Jewellery Advisor",
            "mobile_number": "9876543210",
            "is_active": True,
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    emp = create_resp.json()
    assert emp["employee_code"] == "EMP-CHR-901"
    assert emp["employee_name"] == "kavitha   sundaram"
    assert emp["current_branch_id"] == chromepet_id
    assert len(emp["branch_history"]) == 1
    assert emp["branch_history"][0]["branch_id"] == chromepet_id

    # Duplicate employee_code is rejected
    dup_resp = client.post(
        "/api/v1/employees",
        headers=hdrs,
        json={
            "employee_code": "EMP-CHR-901",
            "employee_name": "Another Employee",
            "current_branch_id": chromepet_id,
        },
    )
    assert dup_resp.status_code == 409

    # Edit employee profile and deactivate
    patch_resp = client.patch(
        f"/api/v1/employees/{emp['id']}",
        headers=hdrs,
        json={
            "employee_name": "Kavitha Sundaram",
            "designation": "Floor Lead",
            "mobile_number": "9876500000",
            "is_active": False,
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched = patch_resp.json()
    assert patched["employee_name"] == "Kavitha Sundaram"
    assert patched["designation"] == "Floor Lead"
    assert patched["is_active"] is False

    # Same-branch transfer rejected
    same_branch = client.post(
        f"/api/v1/employees/{emp['id']}/transfer",
        headers=hdrs,
        json={"new_branch_id": chromepet_id, "effective_from": "2027-02-01"},
    )
    assert same_branch.status_code == 400

    # Transfer to Padi records branch history
    xfer_resp = client.post(
        f"/api/v1/employees/{emp['id']}/transfer",
        headers=hdrs,
        json={
            "new_branch_id": padi_id,
            "effective_from": "2027-02-01",
            "transfer_reason": "Event coverage transfer",
        },
    )
    assert xfer_resp.status_code == 200, xfer_resp.text
    transferred = xfer_resp.json()
    assert transferred["current_branch_id"] == padi_id
    assert len(transferred["branch_history"]) == 2

    # Reactivate and filter list
    reactivate_resp = client.patch(f"/api/v1/employees/{emp['id']}", headers=hdrs, json={"is_active": True})
    assert reactivate_resp.status_code == 200
    listed = client.get("/api/v1/employees?search=Kavitha&active_only=true&page_size=25", headers=hdrs).json()
    assert listed["total"] == 1
    assert listed["items"][0]["current_branch_id"] == padi_id


def test_purchase_direct_customer_cross_branch_duplicate_and_adjustments(client):
    hdrs = auth_headers(client)
    event = client.get("/api/v1/events", headers=hdrs).json()[0]
    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=hdrs).json()}
    padi_id = branches["PAD"]["id"]

    # Seeded customer SYN-CUST-1002 invited by Chromepet salesperson
    cust = client.get("/api/v1/customers?search=SYN-CUST-1002", headers=hdrs).json()["items"][0]

    # Record purchase directly by customer_id at Padi during event dates
    p_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "inv-direct-901",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "customer_id": cust["id"],
            "total_amount": "500000.00",
            "gold_weight": "55.000",
        },
    )
    assert p_resp.status_code == 201, p_resp.text
    purchase = p_resp.json()
    assert purchase["invoice_number"] == "INV-DIRECT-901"
    assert purchase["reconciliation_status"] == "matched"
    assert purchase["is_event_date_eligible"] is True
    assert purchase["attribution"] is not None
    assert purchase["attribution"]["is_cross_branch"] is True
    assert purchase["attribution"]["purchasing_branch_id"] == padi_id

    # Duplicate invoice rejected cleanly
    dup_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-DIRECT-901",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "customer_id": cust["id"],
            "total_amount": "500000.00",
        },
    )
    assert dup_resp.status_code == 409

    # Excessive adjustment exceeding net_amount is blocked
    too_much = client.post(
        f"/api/v1/purchases/{purchase['id']}/adjustments",
        headers=hdrs,
        json={
            "adjustment_type": "partial_return",
            "adjustment_date": str(event["start_date"]),
            "adjustment_amount": "600000.00",
            "reason": "Invalid amount",
        },
    )
    assert too_much.status_code == 400

    # Partial return reduces net_amount and incentive eligible_amount
    partial = client.post(
        f"/api/v1/purchases/{purchase['id']}/adjustments",
        headers=hdrs,
        json={
            "adjustment_type": "partial_return",
            "adjustment_date": str(event["end_date"]),
            "adjustment_amount": "150000.00",
            "reason": "Returned bangle",
            "reference_credit_note": "CN-101",
        },
    )
    assert partial.status_code == 201, partial.text

    purchases_after = client.get("/api/v1/purchases", headers=hdrs).json()
    updated = [p for p in purchases_after if p["id"] == purchase["id"]][0]
    assert Decimal(updated["net_amount"]) == Decimal("350000.00")

    # Full cancellation reverses attribution & cancels incentive
    cancel_resp = client.post(
        f"/api/v1/purchases/{purchase['id']}/adjustments",
        headers=hdrs,
        json={
            "adjustment_type": "cancellation",
            "adjustment_date": str(event["end_date"]),
            "adjustment_amount": "350000.00",
            "reason": "Order cancelled by customer",
        },
    )
    assert cancel_resp.status_code == 201, cancel_resp.text

    incentives = client.get("/api/v1/incentives", headers=hdrs).json()
    inv_inc = [i for i in incentives if i["invoice_number"] == "INV-DIRECT-901"][0]
    assert inv_inc["status"] == "cancelled"
    assert Decimal(inv_inc["eligible_amount"]) == Decimal("0.00")


def test_incentive_calculation_engine_and_policy_governance(client):
    # 1. Pure engine remains disabled without approved active formula
    draft_policy = IncentivePolicy(
        policy_name="Pending Draft",
        status="pending_management_approval",
        is_calculation_enabled=False,
        formula_config={"formula_defined": False},
    )
    assert is_policy_calculation_active(draft_policy) is False
    assert calculate_incentive_amount(eligible_amount=Decimal("250000.00"), policy=draft_policy) is None

    # Validation rejects missing formula or bad slabs
    with pytest.raises(BadRequestException):
        validate_formula_config({"formula_defined": False})
    with pytest.raises(BadRequestException):
        validate_formula_config({"formula_defined": True, "formula_type": "tiered_slabs", "slabs": []})

    # Percentage calculation when explicitly enabled
    pct_policy = IncentivePolicy(
        policy_name="Approved Pct",
        status="active",
        is_calculation_enabled=True,
        formula_config={
            "formula_defined": True,
            "formula_type": "percentage_of_eligible_amount",
            "rate_percent": 1.25,
        },
    )
    assert calculate_incentive_amount(eligible_amount=Decimal("200000.00"), policy=pct_policy) == Decimal("2500.00")

    # Bracket slab mode
    bracket_policy = IncentivePolicy(
        policy_name="Bracket Slabs",
        status="active",
        is_calculation_enabled=True,
        formula_config={
            "formula_defined": True,
            "formula_type": "tiered_slabs",
            "slab_mode": "bracket",
            "slabs": [
                {"min_amount": 0, "max_amount": 100000, "rate_percent": 0.5},
                {"min_amount": 100000.01, "max_amount": 500000, "rate_percent": 1.0},
                {"min_amount": 500000.01, "max_amount": None, "flat_amount": 7500},
            ],
        },
    )
    assert calculate_incentive_amount(eligible_amount=Decimal("300000.00"), policy=bracket_policy) == Decimal("3000.00")
    assert calculate_incentive_amount(eligible_amount=Decimal("600000.00"), policy=bracket_policy) == Decimal("7500.00")

    # Progressive slab mode
    prog_policy = IncentivePolicy(
        policy_name="Progressive Slabs",
        status="active",
        is_calculation_enabled=True,
        formula_config={
            "formula_defined": True,
            "formula_type": "tiered_slabs",
            "slab_mode": "progressive",
            "slabs": [
                {"min_amount": 0, "max_amount": 100000, "rate_percent": 1.0},
                {"min_amount": 100000, "max_amount": None, "rate_percent": 2.0},
            ],
        },
    )
    # 100k * 1% (1000) + 150k * 2% (3000) = 4000
    assert calculate_incentive_amount(eligible_amount=Decimal("250000.00"), policy=prog_policy) == Decimal("4000.00")

    # 2. API guard blocks recalculation while policy formula is unapproved
    hdrs = auth_headers(client)
    recalc_blocked = client.post("/api/v1/incentives/recalculate", headers=hdrs)
    assert recalc_blocked.status_code == 400

    policies = client.get("/api/v1/incentives/policies", headers=hdrs).json()
    pol_id = policies[0]["id"]

    # Cannot enable calculation without formula_defined=True
    bad_enable = client.patch(
        f"/api/v1/incentives/policies/{pol_id}",
        headers=hdrs,
        json={"is_calculation_enabled": True, "status": "active"},
    )
    assert bad_enable.status_code == 400

    # Ensure at least one eligible purchase exists on active event
    event = client.get("/api/v1/events", headers=hdrs).json()[0]
    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=hdrs).json()}
    padi_id = branches["PAD"]["id"]
    cust = client.get("/api/v1/customers?search=SYN-CUST-1002", headers=hdrs).json()["items"][0]
    p_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-CALC-901",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "customer_id": cust["id"],
            "total_amount": "400000.00",
        },
    )
    assert p_resp.status_code == 201, p_resp.text

    # When management supplies an approved formula & activates policy, recalculate works
    enable_ok = client.patch(
        f"/api/v1/incentives/policies/{pol_id}",
        headers=hdrs,
        json={
            "status": "active",
            "is_calculation_enabled": True,
            "formula_config": {
                "formula_defined": True,
                "formula_type": "percentage_of_eligible_amount",
                "rate_percent": 1.5,
            },
        },
    )
    assert enable_ok.status_code == 200, enable_ok.text

    recalc_ok = client.post("/api/v1/incentives/recalculate", headers=hdrs)
    assert recalc_ok.status_code == 200, recalc_ok.text
    assert recalc_ok.json()["updated_count"] >= 1

    incentives_after = client.get("/api/v1/incentives", headers=hdrs).json()
    calc_inc = [i for i in incentives_after if i["invoice_number"] == "INV-CALC-901"][0]
    assert calc_inc["status"] == "pending_approval"
    assert Decimal(calc_inc["calculated_incentive_amount"]) == Decimal("6000.00")  # 400000 * 1.5%

    # Recording a partial return automatically recalculates incentive under active policy
    adj_resp = client.post(
        f"/api/v1/purchases/{p_resp.json()['id']}/adjustments",
        headers=hdrs,
        json={
            "adjustment_type": "partial_return",
            "adjustment_date": str(event["end_date"]),
            "adjustment_amount": "100000.00",
            "reason": "Partial ring return under active policy",
        },
    )
    assert adj_resp.status_code == 201, adj_resp.text
    incentives_revised = client.get("/api/v1/incentives", headers=hdrs).json()
    revised_inc = [i for i in incentives_revised if i["invoice_number"] == "INV-CALC-901"][0]
    assert Decimal(revised_inc["eligible_amount"]) == Decimal("300000.00")
    assert Decimal(revised_inc["calculated_incentive_amount"]) == Decimal("4500.00")  # 300000 * 1.5%


def test_phase2_hardening_raw_erp_validation_reconciliation_conflict_and_approved_incentive_audit(
    client, monkeypatch
):
    hdrs = auth_headers(client)
    event = client.get("/api/v1/events", headers=hdrs).json()[0]
    branches = {b["branch_code"]: b for b in client.get("/api/v1/branches", headers=hdrs).json()}
    padi_id = branches["PAD"]["id"]

    # 1. Completely blank raw ERP purchase is rejected (422)
    blank_raw = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-BLANK-01",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "external_customer_id": "   ",
            "customer_name_raw": "",
            "mobile_number_raw": None,
            "total_amount": "10000.00",
        },
    )
    assert blank_raw.status_code == 422

    # 2. Reconciliation item cannot be resolved twice (second attempt returns 409 Conflict)
    unmatched = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-RACE-01",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "customer_name_raw": "Unknown Guest",
            "total_amount": "100000.00",
        },
    )
    assert unmatched.status_code == 201
    recon_items = client.get("/api/v1/purchases/reconciliation?status=pending", headers=hdrs).json()
    target_recon = [r for r in recon_items if r["invoice_number"] == "INV-RACE-01"][0]
    cust = client.get("/api/v1/customers?search=SYN-CUST-1002", headers=hdrs).json()["items"][0]

    first_res = client.post(
        f"/api/v1/purchases/reconciliation/{target_recon['id']}/resolve",
        headers=hdrs,
        json={"customer_id": cust["id"]},
    )
    assert first_res.status_code == 200
    second_res = client.post(
        f"/api/v1/purchases/reconciliation/{target_recon['id']}/resolve",
        headers=hdrs,
        json={"customer_id": cust["id"]},
    )
    assert second_res.status_code == 409

    # 3. Activate policy, approve calculated incentive, verify recalculate preserves approved record,
    #    and verify subsequent partial return appends an IncentiveApproval audit trail without changing policy.
    pol_id = client.get("/api/v1/incentives/policies", headers=hdrs).json()[0]["id"]
    assert (
        client.patch(
            f"/api/v1/incentives/policies/{pol_id}",
            headers=hdrs,
            json={
                "status": "active",
                "is_calculation_enabled": True,
                "formula_config": {
                    "formula_defined": True,
                    "formula_type": "percentage_of_eligible_amount",
                    "rate_percent": 2.0,
                },
            },
        ).status_code
        == 200
    )
    assert client.post("/api/v1/incentives/recalculate", headers=hdrs).status_code == 200

    inc = [i for i in client.get("/api/v1/incentives", headers=hdrs).json() if i["invoice_number"] == "INV-RACE-01"][0]
    assert Decimal(inc["calculated_incentive_amount"]) == Decimal("2000.00")

    appr = client.post(
        f"/api/v1/incentives/{inc['id']}/approve",
        headers=hdrs,
        json={"action": "approved", "remarks": "Approved before post-event adjustment"},
    )
    assert appr.status_code == 200
    assert appr.json()["status"] == "approved"

    # Re-running recalculate does not alter already approved incentive
    assert (
        client.patch(
            f"/api/v1/incentives/policies/{pol_id}",
            headers=hdrs,
            json={
                "status": "active",
                "is_calculation_enabled": True,
                "formula_config": {
                    "formula_defined": True,
                    "formula_type": "percentage_of_eligible_amount",
                    "rate_percent": 5.0,
                },
            },
        ).status_code
        == 200
    )
    assert client.post("/api/v1/incentives/recalculate", headers=hdrs).status_code == 200
    inc_still_approved = [
        i for i in client.get("/api/v1/incentives", headers=hdrs).json() if i["invoice_number"] == "INV-RACE-01"
    ][0]
    assert inc_still_approved["status"] == "approved"
    assert Decimal(inc_still_approved["calculated_incentive_amount"]) == Decimal("2000.00")

    # Partial return revises approved incentive with audit trail & preserves active policy
    adj = client.post(
        f"/api/v1/purchases/{unmatched.json()['id']}/adjustments",
        headers=hdrs,
        json={
            "adjustment_type": "partial_return",
            "adjustment_date": str(event["end_date"]),
            "adjustment_amount": "25000.00",
            "reason": "Gold coin return",
        },
    )
    assert adj.status_code == 201
    inc_adjusted = [
        i for i in client.get("/api/v1/incentives", headers=hdrs).json() if i["invoice_number"] == "INV-RACE-01"
    ][0]
    assert inc_adjusted["status"] == "adjusted"
    assert Decimal(inc_adjusted["eligible_amount"]) == Decimal("75000.00")
    assert any(a["action"] == "adjustment_partial_return" for a in inc_adjusted["approvals"])

    pol_after = client.get("/api/v1/incentives/policies", headers=hdrs).json()[0]
    assert pol_after["status"] == "active"
    assert pol_after["is_calculation_enabled"] is True

    # 4. Simulated concurrent duplicate invoice DB IntegrityError returns 409 and rolls back cleanly
    from sqlalchemy.exc import IntegrityError
    from app.services import purchase_attribution_service

    original_apply = purchase_attribution_service.apply_purchase_attribution

    def _raise_integrity_once(*args, **kwargs):
        raise IntegrityError("INSERT INTO purchases ...", {}, Exception("UNIQUE constraint failed: purchases.invoice_number"))

    monkeypatch.setattr(purchase_attribution_service, "apply_purchase_attribution", _raise_integrity_once)
    race_resp = client.post(
        "/api/v1/purchases",
        headers=hdrs,
        json={
            "event_id": event["id"],
            "invoice_number": "INV-RACE-CONCURRENT-99",
            "invoice_date": str(event["start_date"]),
            "purchasing_branch_id": padi_id,
            "customer_id": cust["id"],
            "total_amount": "50000.00",
        },
    )
    monkeypatch.setattr(purchase_attribution_service, "apply_purchase_attribution", original_apply)
    assert race_resp.status_code == 409
    assert [p for p in client.get("/api/v1/purchases", headers=hdrs).json() if p["invoice_number"] == "INV-RACE-CONCURRENT-99"] == []
