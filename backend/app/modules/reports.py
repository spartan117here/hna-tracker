import io
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import (
    ROLE_ADMIN,
    ROLE_AGM_AGS,
    ROLE_BRANCH_MANAGER,
    ROLE_SALESPERSON,
    ROLE_SUPER_ADMIN,
    CurrentUserContext,
    enforce_branch_access,
    enforce_employee_access,
    require_roles,
)
from app.core.exceptions import BadRequestException, ForbiddenException
from app.database.session import get_db
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event, EventSourceTarget
from app.models.followups import Followup
from app.models.organization import Branch, Employee
from app.models.sales import Incentive, IncentivePolicy, Purchase, PurchaseAttribution
from app.services.google_sheets_sync_service import get_published_worksheet_snapshot

router = APIRouter(prefix="/reports", tags=["Dashboard & Reports"])


@router.get("/dashboard")
def get_dashboard_summary(
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, None)

    event = db.get(Event, event_id) if event_id else db.execute(select(Event).order_by(Event.id.desc())).scalar_one_or_none()
    if not event:
        return {"event": None, "kpis": {}, "source_progress": [], "branch_progress": [], "employee_performance": []}

    # Load event targets
    targets = db.execute(
        select(EventSourceTarget).where(EventSourceTarget.event_id == event.id).order_by(EventSourceTarget.display_order)
    ).scalars().all()

    inv_stmt = (
        select(Invitation)
        .join(Invitation.customer)
        .options(
            joinedload(Invitation.customer),
            joinedload(Invitation.inviting_employee),
            joinedload(Invitation.inviting_branch),
            joinedload(Invitation.attendance_records),
            joinedload(Invitation.followups),
        )
        .where(
            Invitation.event_id == event.id,
            Invitation.is_active.is_(True),
            Customer.is_active.is_(True),
        )
    )
    if scoped_branch_id is not None:
        inv_stmt = inv_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        inv_stmt = inv_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)

    invitations = list(db.execute(inv_stmt).unique().scalars().all())

    # Target calculation aligned to user scope
    if scoped_branch_id is not None:
        total_target = sum(t.invite_target for t in targets if t.branch_id == scoped_branch_id)
    elif scoped_emp_id is not None:
        total_target = 0
    else:
        total_target = sum(t.invite_target for t in targets)

    d1 = event.start_date or date(2027, 2, 6)
    d2 = event.end_date or date(2027, 2, 7)

    confirmed = 0
    pending_resp = 0
    followups_pending = 0
    personal_inv = 0
    followups_completed = 0
    unmatched_inviters = 0
    gold_total = Decimal("0.000")
    diamond_total = Decimal("0.000")
    silver_total = Decimal("0.000")
    day1_attended = 0
    day2_attended = 0
    unique_attended_customers = set()

    for inv in invitations:
        if inv.is_personal_invitation:
            personal_inv += 1
        if inv.invitation_status == "Confirmed":
            confirmed += 1
        elif inv.invitation_status in {"No response", "Follow-up needed", "Interested"}:
            pending_resp += 1
        if inv.invitation_status == "Follow-up needed" or (
            len(inv.followups) == 0 and inv.invitation_status in {"No response", "Interested"}
        ):
            followups_pending += 1
        if inv.match_status in {"unmatched", "ambiguous"} or inv.inviting_employee_id is None:
            unmatched_inviters += 1
        followups_completed += len(inv.followups)
        if inv.customer:
            gold_total += inv.customer.gold_weight or Decimal("0")
            diamond_total += inv.customer.diamond_cts or Decimal("0")
            silver_total += inv.customer.silver_weight or Decimal("0")
        for att in inv.attendance_records:
            if att.attendance_status == "Attended":
                unique_attended_customers.add(inv.customer_id)
                if att.event_date == d1:
                    day1_attended += 1
                elif att.event_date == d2:
                    day2_attended += 1

    # Source-wise progress (matching Master Excel Section A — always includes all 13 entries)
    all_event_invs = (
        db.execute(
            select(Invitation)
            .join(Invitation.customer)
            .options(joinedload(Invitation.customer))
            .where(
                Invitation.event_id == event.id,
                Invitation.is_active.is_(True),
                Customer.is_active.is_(True),
            )
        )
        .unique()
        .scalars()
        .all()
    )

    source_stats: Dict[str, Dict[str, Any]] = {}
    for t in targets:
        source_stats[t.source_name] = {
            "source": t.source_name,
            "invite_target": t.invite_target,
            "invited": 0,
            "personal_invitations": 0,
            "confirmed": 0,
            "gold_weight": 0.0,
            "diamond_cts": 0.0,
            "silver_weight": 0.0,
        }
    for inv in all_event_invs:
        bucket = source_stats.setdefault(
            inv.source,
            {
                "source": inv.source,
                "invite_target": 0,
                "invited": 0,
                "personal_invitations": 0,
                "confirmed": 0,
                "gold_weight": 0.0,
                "diamond_cts": 0.0,
                "silver_weight": 0.0,
            },
        )
        bucket["invited"] += 1
        if inv.is_personal_invitation:
            bucket["personal_invitations"] += 1
        if inv.invitation_status == "Confirmed":
            bucket["confirmed"] += 1
        if inv.customer:
            bucket["gold_weight"] = round(bucket["gold_weight"] + float(inv.customer.gold_weight or 0), 3)
            bucket["diamond_cts"] = round(bucket["diamond_cts"] + float(inv.customer.diamond_cts or 0), 3)
            bucket["silver_weight"] = round(bucket["silver_weight"] + float(inv.customer.silver_weight or 0), 3)

    db_source_list = list(source_stats.values())
    snapshot_data = get_published_worksheet_snapshot(db) if (scoped_branch_id is None and scoped_emp_id is None) else None
    use_section_a_snapshot = bool(
        snapshot_data
        and snapshot_data.get("has_snapshot")
        and snapshot_data.get("section_a_present")
        and (snapshot_data.get("section_a_rows") or [])
    )

    if use_section_a_snapshot and snapshot_data is not None:
        sa_rows = snapshot_data.get("section_a_rows") or []
        sa_totals = snapshot_data.get("section_a_totals")
        source_list = []
        for sa_row in sa_rows:
            src_label = sa_row.get("source") or ""
            canon_src = sa_row.get("canonical_source") or src_label
            db_match = source_stats.get(canon_src) or source_stats.get(src_label)
            source_list.append({
                "row_number": sa_row.get("row_number"),
                "source": src_label,
                "canonical_source": canon_src,
                "invite_target": sa_row.get("invite_target"),
                "invited": db_match["invited"] if db_match else sa_row.get("personal_invitation"),
                "personal_invitations": sa_row.get("personal_invitation"),
                "confirmed": sa_row.get("confirmed_customers"),
                "gold_weight": sa_row.get("gold_weight"),
                "diamond_cts": sa_row.get("diamond_cts"),
                "silver_weight": db_match["silver_weight"] if db_match else 0.0,
                "cells": sa_row.get("cells") or {},
            })

        def _sum_non_null(rows_list: List[Dict[str, Any]], key: str) -> Optional[float | int]:
            vals = [
                r.get(key)
                for r in rows_list
                if isinstance(r.get(key), (int, float)) and not isinstance(r.get(key), bool)
            ]
            if not vals:
                return None
            total_val = sum(float(v) for v in vals)
            if all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
                return int(total_val)
            return round(total_val, 3)

        if sa_totals:
            source_totals = {
                "row_number": sa_totals.get("row_number"),
                "source": sa_totals.get("source") or "Total",
                "invite_target": sa_totals.get("invite_target"),
                "invited": sum(r["invited"] for r in db_source_list) if db_source_list else sa_totals.get("personal_invitation"),
                "personal_invitations": sa_totals.get("personal_invitation"),
                "confirmed": sa_totals.get("confirmed_customers"),
                "gold_weight": sa_totals.get("gold_weight"),
                "diamond_cts": sa_totals.get("diamond_cts"),
                "silver_weight": round(sum(r["silver_weight"] for r in db_source_list), 3),
                "cells": sa_totals.get("cells") or {},
            }
        else:
            source_totals = {
                "source": "Total",
                "invite_target": _sum_non_null(source_list, "invite_target"),
                "invited": sum(r["invited"] for r in db_source_list),
                "personal_invitations": _sum_non_null(source_list, "personal_invitations"),
                "confirmed": _sum_non_null(source_list, "confirmed"),
                "gold_weight": _sum_non_null(source_list, "gold_weight"),
                "diamond_cts": _sum_non_null(source_list, "diamond_cts"),
                "silver_weight": round(sum(r["silver_weight"] for r in db_source_list), 3),
                "cells": {},
            }
    else:
        source_list = db_source_list
        source_totals = {
            "source": "TOTAL",
            "invite_target": sum(r["invite_target"] for r in source_list),
            "invited": sum(r["invited"] for r in source_list),
            "personal_invitations": sum(r["personal_invitations"] for r in source_list),
            "confirmed": sum(r["confirmed"] for r in source_list),
            "gold_weight": round(sum(r["gold_weight"] for r in source_list), 3),
            "diamond_cts": round(sum(r["diamond_cts"] for r in source_list), 3),
            "silver_weight": round(sum(r["silver_weight"] for r in source_list), 3),
            "cells": {},
        }

    # Branch-wise progress (participating branches)
    branch_stmt = select(Branch).where(Branch.is_participating.is_(True))
    if scoped_branch_id is not None:
        branch_stmt = branch_stmt.where(Branch.id == scoped_branch_id)
    part_branches = db.execute(branch_stmt.order_by(Branch.id)).scalars().all()
    target_by_branch = {}
    for t in targets:
        if t.branch_id:
            target_by_branch[t.branch_id] = target_by_branch.get(t.branch_id, 0) + t.invite_target

    branch_progress = []
    for b in part_branches:
        b_invs = [i for i in invitations if i.inviting_branch_id == b.id]
        branch_progress.append({
            "branch_id": b.id,
            "branch_code": b.branch_code,
            "branch_name": b.branch_name,
            "invite_target": target_by_branch.get(b.id, 0),
            "invited": len(b_invs),
            "confirmed": sum(1 for i in b_invs if i.invitation_status == "Confirmed"),
            "attended": sum(
                1 for i in b_invs if any(a.attendance_status == "Attended" for a in i.attendance_records)
            ),
            "followups": sum(len(i.followups) for i in b_invs),
            "gold_weight": round(sum(float(i.customer.gold_weight or 0) for i in b_invs if i.customer), 3),
            "diamond_cts": round(sum(float(i.customer.diamond_cts or 0) for i in b_invs if i.customer), 3),
        })

    # Employee-wise performance
    emp_buckets: Dict[int, Dict[str, Any]] = {}
    for inv in invitations:
        if inv.inviting_employee_id is None:
            continue
        eid = inv.inviting_employee_id
        if eid not in emp_buckets:
            emp_buckets[eid] = {
                "employee_id": eid,
                "employee_name": inv.inviting_employee.employee_name if inv.inviting_employee else f"Employee #{eid}",
                "branch_name": inv.inviting_branch.branch_name if inv.inviting_branch else "Unassigned",
                "invited": 0,
                "confirmed": 0,
                "followups": 0,
                "attended": 0,
                "gold_weight": 0.0,
                "diamond_cts": 0.0,
            }
        eb = emp_buckets[eid]
        eb["invited"] += 1
        if inv.invitation_status == "Confirmed":
            eb["confirmed"] += 1
        eb["followups"] += len(inv.followups)
        if any(a.attendance_status == "Attended" for a in inv.attendance_records):
            eb["attended"] += 1
        if inv.customer:
            eb["gold_weight"] = round(eb["gold_weight"] + float(inv.customer.gold_weight or 0), 3)
            eb["diamond_cts"] = round(eb["diamond_cts"] + float(inv.customer.diamond_cts or 0), 3)

    # Purchase & Incentive Stats
    purchases_stmt = select(Purchase).options(joinedload(Purchase.attribution)).where(Purchase.event_id == event.id)
    purchases = list(db.execute(purchases_stmt).unique().scalars().all())
    scoped_purchases = []
    for p in purchases:
        if scoped_branch_id is not None:
            if p.purchasing_branch_id != scoped_branch_id and not (p.attribution and p.attribution.original_inviting_branch_id == scoped_branch_id):
                continue
        if scoped_emp_id is not None:
            if not p.attribution or p.attribution.original_inviting_employee_id != scoped_emp_id:
                continue
        scoped_purchases.append(p)

    eligible_purchases = [p for p in scoped_purchases if p.is_event_date_eligible and p.reconciliation_status != "adjusted"]
    cross_branch_count = sum(1 for p in eligible_purchases if p.attribution and p.attribution.is_cross_branch)

    policy = db.execute(select(IncentivePolicy).where(IncentivePolicy.event_id == event.id)).scalar_one_or_none()
    inc_stmt = select(Incentive).where(Incentive.event_id == event.id)
    if scoped_branch_id is not None:
        inc_stmt = inc_stmt.where(Incentive.branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        inc_stmt = inc_stmt.where(Incentive.employee_id == scoped_emp_id)
    incentives = db.execute(inc_stmt).scalars().all()

    total_customers = (
        len({inv.customer_id for inv in invitations})
        if (scoped_branch_id is not None or scoped_emp_id is not None)
        else db.execute(select(func.count()).select_from(Customer).where(Customer.is_active.is_(True))).scalar_one()
    )
    emp_count_stmt = select(func.count()).select_from(Employee).where(Employee.is_active.is_(True))
    if scoped_branch_id is not None:
        emp_count_stmt = emp_count_stmt.where(Employee.current_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        emp_count_stmt = emp_count_stmt.where(Employee.id == scoped_emp_id)
    total_employees = db.execute(emp_count_stmt).scalar_one()

    return {
        "event": {
            "id": event.id,
            "event_code": event.event_code,
            "event_name": event.event_name,
            "start_date": event.start_date,
            "end_date": event.end_date,
            "event_year": event.event_year,
            "is_year_confirmed": event.is_year_confirmed,
            "status": event.status,
        },
        "kpis": {
            "total_target": (
                source_totals.get("invite_target")
                if use_section_a_snapshot
                else total_target
            ),
            "total_customers": total_customers,
            "total_employees": total_employees,
            "total_invited": len(invitations),
            "personal_invitations": (
                source_totals.get("personal_invitations")
                if use_section_a_snapshot
                else personal_inv
            ),
            "confirmed_customers": (
                source_totals.get("confirmed")
                if use_section_a_snapshot and source_totals.get("confirmed") is not None
                else (None if use_section_a_snapshot else confirmed)
            ),
            "pending_responses": pending_resp,
            "followups_completed": followups_completed,
            "followups_pending": followups_pending,
            "unmatched_inviters": unmatched_inviters,
            "attendance_total_unique": len(unique_attended_customers),
            "day1_attended": day1_attended,
            "day2_attended": day2_attended,
            "gold_weight": (
                source_totals.get("gold_weight")
                if use_section_a_snapshot
                else float(gold_total)
            ),
            "diamond_cts": (
                source_totals.get("diamond_cts")
                if use_section_a_snapshot
                else float(diamond_total)
            ),
            "silver_weight": float(silver_total),
            "purchase_count": len(scoped_purchases),
            "eligible_purchase_count": len(eligible_purchases),
            "eligible_purchase_amount": float(sum((p.net_amount or Decimal("0")) for p in eligible_purchases)),
            "cross_branch_purchase_count": cross_branch_count,
            "incentive_policy_enabled": bool(policy and policy.is_calculation_enabled),
            "incentive_records_count": len(incentives),
            "incentive_total_calculated": (
                float(sum((i.calculated_incentive_amount or Decimal("0")) for i in incentives))
                if policy and policy.is_calculation_enabled
                else None
            ),
        },
        "section_a_source": use_section_a_snapshot,
        "worksheet_snapshot": (
            {
                "snapshot_id": snapshot_data.get("snapshot_id"),
                "revision_number": snapshot_data.get("revision_number"),
                "worksheet_name": snapshot_data.get("worksheet_name"),
                "used_range": snapshot_data.get("used_range"),
                "section_a_title": snapshot_data.get("section_a_title"),
                "captured_at": snapshot_data.get("captured_at"),
                "last_synced_at": snapshot_data.get("last_synced_at"),
                "last_sync_status": snapshot_data.get("last_sync_status"),
                "last_error_message": snapshot_data.get("last_error_message"),
            }
            if snapshot_data and snapshot_data.get("has_snapshot")
            else None
        ),
        "source_progress": source_list,
        "source_totals": source_totals,
        "branch_progress": branch_progress,
        "employee_performance": sorted(emp_buckets.values(), key=lambda x: x["invited"], reverse=True),
    }


def _export_dataframe(rows: List[Dict[str, Any]], export: str, filename_base: str) -> Response:
    df = pd.DataFrame(rows)
    if export == "csv":
        csv_bytes = df.to_csv(index=False).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.csv"'},
        )
    if export == "xlsx":
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Report")
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.xlsx"'},
        )
    raise BadRequestException("Unsupported export format; use 'csv' or 'xlsx'")


@router.get("/{report_type}")
def get_report(
    report_type: str,
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    export: Optional[str] = Query(None, pattern="^(csv|xlsx)$"),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    if export and "reports.export" not in current.permission_codes:
        raise ForbiddenException("Your role does not have permission to export reports")

    dash = get_dashboard_summary(event_id=event_id, branch_id=branch_id, current=current, db=db)
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, None)

    rows: List[Dict[str, Any]] = []
    if report_type == "branch-wise":
        rows = dash["branch_progress"]
    elif report_type == "employee-wise":
        rows = dash["employee_performance"]
    elif report_type == "source-progress":
        rows = dash["source_progress"]
    elif report_type in {"invitations", "customer-responses", "attendance", "metal-summary"}:
        stmt = (
            select(Invitation)
            .join(Invitation.customer)
            .options(
                joinedload(Invitation.customer),
                joinedload(Invitation.inviting_employee),
                joinedload(Invitation.inviting_branch),
                joinedload(Invitation.attendance_records),
            )
            .where(Invitation.is_active.is_(True), Customer.is_active.is_(True))
        )
        if dash["event"]:
            stmt = stmt.where(Invitation.event_id == dash["event"]["id"])
        if scoped_branch_id is not None:
            stmt = stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
        if scoped_emp_id is not None:
            stmt = stmt.where(Invitation.inviting_employee_id == scoped_emp_id)

        invs = db.execute(stmt.order_by(Invitation.id.desc())).unique().scalars().all()
        for inv in invs:
            att_str = ", ".join(f"{a.event_date}: {a.attendance_status} ({a.time_slot or '-'})" for a in inv.attendance_records)
            rows.append({
                "cust_id": inv.customer.external_customer_id if inv.customer else None,
                "customer_name": inv.customer.customer_name if inv.customer else "",
                "mobile_number": inv.customer.mobile_number if inv.customer else None,
                "customer_category": inv.customer.customer_category if inv.customer else None,
                "source": inv.source,
                "inviting_employee": inv.inviting_employee.employee_name if inv.inviting_employee else inv.original_inviter_name,
                "inviting_branch": inv.inviting_branch.branch_name if inv.inviting_branch else None,
                "invitation_status": inv.invitation_status,
                "match_status": inv.match_status,
                "gold_weight": float(inv.customer.gold_weight or 0) if inv.customer else 0.0,
                "diamond_cts": float(inv.customer.diamond_cts or 0) if inv.customer else 0.0,
                "silver_weight": float(inv.customer.silver_weight or 0) if inv.customer else 0.0,
                "attendance": att_str,
            })
    elif report_type == "purchase-attributions":
        stmt = (
            select(PurchaseAttribution)
            .join(PurchaseAttribution.purchase)
            .options(
                joinedload(PurchaseAttribution.purchase).joinedload(Purchase.customer),
                joinedload(PurchaseAttribution.original_inviting_employee),
                joinedload(PurchaseAttribution.original_inviting_branch),
                joinedload(PurchaseAttribution.purchasing_branch),
            )
        )
        if scoped_branch_id is not None:
            stmt = stmt.where(
                (PurchaseAttribution.original_inviting_branch_id == scoped_branch_id)
                | (PurchaseAttribution.purchasing_branch_id == scoped_branch_id)
            )
        if scoped_emp_id is not None:
            stmt = stmt.where(PurchaseAttribution.original_inviting_employee_id == scoped_emp_id)
        for a in db.execute(stmt).unique().scalars().all():
            rows.append({
                "invoice_number": a.purchase.invoice_number,
                "invoice_date": str(a.purchase.invoice_date),
                "customer_name": a.purchase.customer.customer_name if a.purchase.customer else a.purchase.customer_name_raw,
                "purchasing_branch": a.purchasing_branch.branch_name if a.purchasing_branch else None,
                "original_inviting_branch": a.original_inviting_branch.branch_name if a.original_inviting_branch else None,
                "original_inviting_employee": a.original_inviting_employee.employee_name if a.original_inviting_employee else None,
                "is_cross_branch": a.is_cross_branch,
                "net_amount": float(a.purchase.net_amount),
                "attribution_status": a.attribution_status,
            })
    elif report_type == "incentives":
        stmt = select(Incentive).options(joinedload(Incentive.employee), joinedload(Incentive.branch))
        if scoped_branch_id is not None:
            stmt = stmt.where(Incentive.branch_id == scoped_branch_id)
        if scoped_emp_id is not None:
            stmt = stmt.where(Incentive.employee_id == scoped_emp_id)
        for inc in db.execute(stmt).unique().scalars().all():
            rows.append({
                "incentive_id": inc.id,
                "employee_name": inc.employee.employee_name if inc.employee else None,
                "branch_name": inc.branch.branch_name if inc.branch else None,
                "eligible_amount": float(inc.eligible_amount),
                "calculated_incentive_amount": float(inc.calculated_incentive_amount) if inc.calculated_incentive_amount is not None else None,
                "status": inc.status,
            })
    else:
        raise BadRequestException(f"Unknown report type '{report_type}'")

    if export:
        return _export_dataframe(rows, export, f"pothys_hna_{report_type}")

    return {"report_type": report_type, "count": len(rows), "rows": rows}
