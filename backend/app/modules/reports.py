import csv
import io
import json
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Response
from openpyxl import Workbook
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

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


def _resolve_dashboard_event(db: Session, event_id: Optional[int]) -> Optional[Event]:
    if event_id:
        return db.get(Event, event_id)
    return db.execute(select(Event).order_by(Event.id.desc()).limit(1)).scalar_one_or_none()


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

    event = _resolve_dashboard_event(db, event_id)
    if not event:
        return {"event": None, "kpis": {}, "source_progress": [], "branch_progress": [], "employee_performance": []}

    targets = db.execute(
        select(EventSourceTarget).where(EventSourceTarget.event_id == event.id).order_by(EventSourceTarget.display_order)
    ).scalars().all()

    inv_stmt = (
        select(
            Invitation.id,
            Invitation.customer_id,
            Invitation.source,
            Invitation.inviting_employee_id,
            Invitation.inviting_branch_id,
            Invitation.invitation_status,
            Invitation.match_status,
            Invitation.is_personal_invitation,
            Customer.gold_weight,
            Customer.diamond_cts,
            Customer.silver_weight,
            Employee.employee_name.label("inviting_employee_name"),
            Branch.branch_name.label("inviting_branch_name"),
        )
        .join(Invitation.customer)
        .outerjoin(Invitation.inviting_employee)
        .outerjoin(Invitation.inviting_branch)
        .where(
            Invitation.event_id == event.id,
            Invitation.is_active.is_(True),
            Customer.is_active.is_(True),
        )
    )
    fu_stmt = (
        select(Followup.invitation_id, func.count(Followup.id))
        .join(Followup.invitation)
        .join(Invitation.customer)
        .where(
            Invitation.event_id == event.id,
            Invitation.is_active.is_(True),
            Customer.is_active.is_(True),
        )
        .group_by(Followup.invitation_id)
    )
    att_stmt = (
        select(
            EventAttendance.invitation_id,
            Invitation.customer_id,
            EventAttendance.event_date,
        )
        .join(EventAttendance.invitation)
        .join(Invitation.customer)
        .where(
            Invitation.event_id == event.id,
            Invitation.is_active.is_(True),
            Customer.is_active.is_(True),
            EventAttendance.attendance_status == "Attended",
        )
    )

    if scoped_branch_id is not None:
        inv_stmt = inv_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
        fu_stmt = fu_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
        att_stmt = att_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        inv_stmt = inv_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
        fu_stmt = fu_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
        att_stmt = att_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)

    inv_rows = db.execute(inv_stmt).all()
    fu_counts: Dict[int, int] = dict(db.execute(fu_stmt).all())
    att_rows = db.execute(att_stmt).all()

    if scoped_branch_id is not None:
        total_target = sum(t.invite_target for t in targets if t.branch_id == scoped_branch_id)
    elif scoped_emp_id is not None:
        total_target = 0
    else:
        total_target = sum(t.invite_target for t in targets)

    d1 = event.start_date or date(2027, 2, 6)
    d2 = event.end_date or date(2027, 2, 7)

    attended_inv_ids: set[int] = set()
    unique_attended_customers: set[int] = set()
    day1_attended = 0
    day2_attended = 0
    for att_inv_id, att_cust_id, att_date in att_rows:
        attended_inv_ids.add(att_inv_id)
        unique_attended_customers.add(att_cust_id)
        if att_date == d1:
            day1_attended += 1
        elif att_date == d2:
            day2_attended += 1

    confirmed = 0
    pending_resp = 0
    followups_pending = 0
    personal_inv = 0
    followups_completed = 0
    unmatched_inviters = 0
    gold_total = Decimal("0.000")
    diamond_total = Decimal("0.000")
    silver_total = Decimal("0.000")

    branch_buckets: Dict[int, Dict[str, Any]] = {}
    emp_buckets: Dict[int, Dict[str, Any]] = {}
    unscoped = scoped_branch_id is None and scoped_emp_id is None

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

    scoped_customer_ids: set[int] = set()
    for r in inv_rows:
        scoped_customer_ids.add(r.customer_id)
        fu_count = fu_counts.get(r.id, 0)
        is_att = r.id in attended_inv_ids

        if r.is_personal_invitation:
            personal_inv += 1
        if r.invitation_status == "Confirmed":
            confirmed += 1
        elif r.invitation_status in {"No response", "Follow-up needed", "Interested"}:
            pending_resp += 1
        if r.invitation_status == "Follow-up needed" or (
            fu_count == 0 and r.invitation_status in {"No response", "Interested"}
        ):
            followups_pending += 1
        if r.match_status in {"unmatched", "ambiguous"} or r.inviting_employee_id is None:
            unmatched_inviters += 1
        followups_completed += fu_count

        g_dec = r.gold_weight or Decimal("0")
        d_dec = r.diamond_cts or Decimal("0")
        s_dec = r.silver_weight or Decimal("0")
        gold_total += g_dec
        diamond_total += d_dec
        silver_total += s_dec

        if unscoped:
            bucket = source_stats.setdefault(
                r.source,
                {
                    "source": r.source,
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
            if r.is_personal_invitation:
                bucket["personal_invitations"] += 1
            if r.invitation_status == "Confirmed":
                bucket["confirmed"] += 1
            bucket["gold_weight"] = round(bucket["gold_weight"] + float(g_dec), 3)
            bucket["diamond_cts"] = round(bucket["diamond_cts"] + float(d_dec), 3)
            bucket["silver_weight"] = round(bucket["silver_weight"] + float(s_dec), 3)

        if r.inviting_branch_id is not None:
            bb = branch_buckets.setdefault(
                r.inviting_branch_id,
                {"invited": 0, "confirmed": 0, "attended": 0, "followups": 0, "gold_weight": 0.0, "diamond_cts": 0.0},
            )
            bb["invited"] += 1
            if r.invitation_status == "Confirmed":
                bb["confirmed"] += 1
            if is_att:
                bb["attended"] += 1
            bb["followups"] += fu_count
            bb["gold_weight"] += float(g_dec)
            bb["diamond_cts"] += float(d_dec)

        if r.inviting_employee_id is not None:
            eid = r.inviting_employee_id
            eb = emp_buckets.setdefault(
                eid,
                {
                    "employee_id": eid,
                    "employee_name": r.inviting_employee_name or f"Employee #{eid}",
                    "branch_name": r.inviting_branch_name or "Unassigned",
                    "invited": 0,
                    "confirmed": 0,
                    "followups": 0,
                    "attended": 0,
                    "gold_weight": 0.0,
                    "diamond_cts": 0.0,
                },
            )
            eb["invited"] += 1
            if r.invitation_status == "Confirmed":
                eb["confirmed"] += 1
            eb["followups"] += fu_count
            if is_att:
                eb["attended"] += 1
            eb["gold_weight"] = round(eb["gold_weight"] + float(g_dec), 3)
            eb["diamond_cts"] = round(eb["diamond_cts"] + float(d_dec), 3)

    if not unscoped:
        # Compute full-event source metrics via SQL GROUP BY without loading full ORM rows twice
        agg_rows = db.execute(
            select(
                Invitation.source,
                func.count(Invitation.id).label("invited"),
                func.sum(case((Invitation.is_personal_invitation.is_(True), 1), else_=0)).label("personal_invitations"),
                func.sum(case((Invitation.invitation_status == "Confirmed", 1), else_=0)).label("confirmed"),
                func.coalesce(func.sum(Customer.gold_weight), 0).label("gold_weight"),
                func.coalesce(func.sum(Customer.diamond_cts), 0).label("diamond_cts"),
                func.coalesce(func.sum(Customer.silver_weight), 0).label("silver_weight"),
            )
            .join(Invitation.customer)
            .where(
                Invitation.event_id == event.id,
                Invitation.is_active.is_(True),
                Customer.is_active.is_(True),
            )
            .group_by(Invitation.source)
        ).all()
        for agg in agg_rows:
            bucket = source_stats.setdefault(
                agg.source,
                {
                    "source": agg.source,
                    "invite_target": 0,
                    "invited": 0,
                    "personal_invitations": 0,
                    "confirmed": 0,
                    "gold_weight": 0.0,
                    "diamond_cts": 0.0,
                    "silver_weight": 0.0,
                },
            )
            bucket["invited"] = int(agg.invited or 0)
            bucket["personal_invitations"] = int(agg.personal_invitations or 0)
            bucket["confirmed"] = int(agg.confirmed or 0)
            bucket["gold_weight"] = round(float(agg.gold_weight or 0), 3)
            bucket["diamond_cts"] = round(float(agg.diamond_cts or 0), 3)
            bucket["silver_weight"] = round(float(agg.silver_weight or 0), 3)

    db_source_list = list(source_stats.values())
    snapshot_data = get_published_worksheet_snapshot(db) if unscoped else None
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
    branch_stmt = select(Branch.id, Branch.branch_code, Branch.branch_name).where(Branch.is_participating.is_(True))
    if scoped_branch_id is not None:
        branch_stmt = branch_stmt.where(Branch.id == scoped_branch_id)
    part_branches = db.execute(branch_stmt.order_by(Branch.id)).all()
    target_by_branch: Dict[int, int] = {}
    for t in targets:
        if t.branch_id:
            target_by_branch[t.branch_id] = target_by_branch.get(t.branch_id, 0) + t.invite_target

    branch_progress = []
    for b_id, b_code, b_name in part_branches:
        bb = branch_buckets.get(b_id)
        branch_progress.append({
            "branch_id": b_id,
            "branch_code": b_code,
            "branch_name": b_name,
            "invite_target": target_by_branch.get(b_id, 0),
            "invited": bb["invited"] if bb else 0,
            "confirmed": bb["confirmed"] if bb else 0,
            "attended": bb["attended"] if bb else 0,
            "followups": bb["followups"] if bb else 0,
            "gold_weight": round(bb["gold_weight"], 3) if bb else 0.0,
            "diamond_cts": round(bb["diamond_cts"], 3) if bb else 0.0,
        })

    # Purchase & Incentive Stats via lightweight flat projections / aggregates
    purchase_stmt = (
        select(
            Purchase.purchasing_branch_id,
            Purchase.is_event_date_eligible,
            Purchase.reconciliation_status,
            Purchase.net_amount,
            PurchaseAttribution.original_inviting_branch_id,
            PurchaseAttribution.original_inviting_employee_id,
            PurchaseAttribution.is_cross_branch,
        )
        .outerjoin(Purchase.attribution)
        .where(Purchase.event_id == event.id)
    )
    purchase_rows = db.execute(purchase_stmt).all()
    purchase_count = 0
    eligible_purchase_count = 0
    eligible_purchase_amount = Decimal("0")
    cross_branch_count = 0
    for p in purchase_rows:
        if scoped_branch_id is not None:
            if p.purchasing_branch_id != scoped_branch_id and p.original_inviting_branch_id != scoped_branch_id:
                continue
        if scoped_emp_id is not None:
            if p.original_inviting_employee_id != scoped_emp_id:
                continue
        purchase_count += 1
        if p.is_event_date_eligible and p.reconciliation_status != "adjusted":
            eligible_purchase_count += 1
            eligible_purchase_amount += p.net_amount or Decimal("0")
            if p.is_cross_branch:
                cross_branch_count += 1

    policy = db.execute(select(IncentivePolicy.is_calculation_enabled).where(IncentivePolicy.event_id == event.id)).scalar_one_or_none()
    inc_stmt = select(func.count(Incentive.id), func.coalesce(func.sum(Incentive.calculated_incentive_amount), 0)).where(
        Incentive.event_id == event.id
    )
    if scoped_branch_id is not None:
        inc_stmt = inc_stmt.where(Incentive.branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        inc_stmt = inc_stmt.where(Incentive.employee_id == scoped_emp_id)
    inc_count, inc_sum = db.execute(inc_stmt).one()

    total_customers = (
        len(scoped_customer_ids)
        if not unscoped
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
            "total_invited": len(inv_rows),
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
            "purchase_count": purchase_count,
            "eligible_purchase_count": eligible_purchase_count,
            "eligible_purchase_amount": float(eligible_purchase_amount),
            "cross_branch_purchase_count": cross_branch_count,
            "incentive_policy_enabled": bool(policy),
            "incentive_records_count": int(inc_count or 0),
            "incentive_total_calculated": (float(inc_sum or 0) if policy else None),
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


def _export_cell_value(val: Any) -> Any:
    if isinstance(val, (dict, list, tuple)):
        return json.dumps(val, default=str)
    if isinstance(val, Decimal):
        return float(val)
    return val


def _export_dataframe(rows: List[Dict[str, Any]], export: str, filename_base: str) -> Response:
    if export == "csv":
        sio = io.StringIO()
        if rows:
            headers = list(rows[0].keys())
            writer = csv.writer(sio, lineterminator="\n")
            writer.writerow(headers)
            for row in rows:
                writer.writerow(["" if row.get(h) is None else _export_cell_value(row.get(h)) for h in headers])
        else:
            sio.write("\n")
        return Response(
            content=sio.getvalue().encode("utf-8"),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.csv"'},
        )
    if export == "xlsx":
        buf = io.BytesIO()
        wb = Workbook(write_only=True)
        ws = wb.create_sheet(title="Report")
        if rows:
            headers = list(rows[0].keys())
            ws.append(headers)
            for row in rows:
                ws.append([_export_cell_value(row.get(h)) for h in headers])
        wb.save(buf)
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

    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, None)

    rows: List[Dict[str, Any]] = []
    if report_type in {"branch-wise", "employee-wise", "source-progress"}:
        dash = get_dashboard_summary(event_id=event_id, branch_id=branch_id, current=current, db=db)
        if report_type == "branch-wise":
            rows = dash["branch_progress"]
        elif report_type == "employee-wise":
            rows = dash["employee_performance"]
        else:
            rows = dash["source_progress"]
    elif report_type in {"invitations", "customer-responses", "attendance", "metal-summary"}:
        event = _resolve_dashboard_event(db, event_id)
        stmt = (
            select(
                Invitation.id.label("invitation_id"),
                Customer.external_customer_id,
                Customer.customer_name,
                Customer.mobile_number,
                Customer.customer_category,
                Invitation.source,
                Employee.employee_name.label("inviting_employee"),
                Invitation.original_inviter_name,
                Branch.branch_name.label("inviting_branch"),
                Invitation.invitation_status,
                Invitation.match_status,
                Customer.gold_weight,
                Customer.diamond_cts,
                Customer.silver_weight,
            )
            .join(Invitation.customer)
            .outerjoin(Invitation.inviting_employee)
            .outerjoin(Invitation.inviting_branch)
            .where(Invitation.is_active.is_(True), Customer.is_active.is_(True))
        )
        att_stmt = (
            select(
                EventAttendance.invitation_id,
                EventAttendance.event_date,
                EventAttendance.attendance_status,
                EventAttendance.time_slot,
            )
            .join(EventAttendance.invitation)
            .join(Invitation.customer)
            .where(Invitation.is_active.is_(True), Customer.is_active.is_(True))
        )
        if event is not None:
            stmt = stmt.where(Invitation.event_id == event.id)
            att_stmt = att_stmt.where(Invitation.event_id == event.id)
        if scoped_branch_id is not None:
            stmt = stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
            att_stmt = att_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
        if scoped_emp_id is not None:
            stmt = stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
            att_stmt = att_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)

        att_by_inv: Dict[int, List[str]] = {}
        for att in db.execute(att_stmt.order_by(EventAttendance.id)).all():
            att_by_inv.setdefault(att.invitation_id, []).append(
                f"{att.event_date}: {att.attendance_status} ({att.time_slot or '-'})"
            )

        for r in db.execute(stmt.order_by(Invitation.id.desc())).all():
            rows.append({
                "cust_id": r.external_customer_id,
                "customer_name": r.customer_name or "",
                "mobile_number": r.mobile_number,
                "customer_category": r.customer_category,
                "source": r.source,
                "inviting_employee": r.inviting_employee or r.original_inviter_name,
                "inviting_branch": r.inviting_branch,
                "invitation_status": r.invitation_status,
                "match_status": r.match_status,
                "gold_weight": float(r.gold_weight or 0),
                "diamond_cts": float(r.diamond_cts or 0),
                "silver_weight": float(r.silver_weight or 0),
                "attendance": ", ".join(att_by_inv.get(r.invitation_id, ())),
            })
    elif report_type == "purchase-attributions":
        OrigBranch = Branch.__table__.alias("orig_branch")
        PurchBranch = Branch.__table__.alias("purch_branch")
        stmt = (
            select(
                Purchase.invoice_number,
                Purchase.invoice_date,
                Customer.customer_name.label("cust_name"),
                Purchase.customer_name_raw,
                PurchBranch.c.branch_name.label("purchasing_branch"),
                OrigBranch.c.branch_name.label("original_inviting_branch"),
                Employee.employee_name.label("original_inviting_employee"),
                PurchaseAttribution.is_cross_branch,
                Purchase.net_amount,
                PurchaseAttribution.attribution_status,
            )
            .join(PurchaseAttribution.purchase)
            .outerjoin(Purchase.customer)
            .outerjoin(PurchaseAttribution.original_inviting_employee)
            .outerjoin(OrigBranch, OrigBranch.c.id == PurchaseAttribution.original_inviting_branch_id)
            .outerjoin(PurchBranch, PurchBranch.c.id == PurchaseAttribution.purchasing_branch_id)
        )
        if scoped_branch_id is not None:
            stmt = stmt.where(
                (PurchaseAttribution.original_inviting_branch_id == scoped_branch_id)
                | (PurchaseAttribution.purchasing_branch_id == scoped_branch_id)
            )
        if scoped_emp_id is not None:
            stmt = stmt.where(PurchaseAttribution.original_inviting_employee_id == scoped_emp_id)
        for a in db.execute(stmt).all():
            rows.append({
                "invoice_number": a.invoice_number,
                "invoice_date": str(a.invoice_date),
                "customer_name": a.cust_name if a.cust_name else a.customer_name_raw,
                "purchasing_branch": a.purchasing_branch,
                "original_inviting_branch": a.original_inviting_branch,
                "original_inviting_employee": a.original_inviting_employee,
                "is_cross_branch": a.is_cross_branch,
                "net_amount": float(a.net_amount),
                "attribution_status": a.attribution_status,
            })
    elif report_type == "incentives":
        stmt = (
            select(
                Incentive.id,
                Employee.employee_name,
                Branch.branch_name,
                Incentive.eligible_amount,
                Incentive.calculated_incentive_amount,
                Incentive.status,
            )
            .outerjoin(Incentive.employee)
            .outerjoin(Incentive.branch)
        )
        if scoped_branch_id is not None:
            stmt = stmt.where(Incentive.branch_id == scoped_branch_id)
        if scoped_emp_id is not None:
            stmt = stmt.where(Incentive.employee_id == scoped_emp_id)
        for inc in db.execute(stmt).all():
            rows.append({
                "incentive_id": inc.id,
                "employee_name": inc.employee_name,
                "branch_name": inc.branch_name,
                "eligible_amount": float(inc.eligible_amount),
                "calculated_incentive_amount": float(inc.calculated_incentive_amount) if inc.calculated_incentive_amount is not None else None,
                "status": inc.status,
            })
    else:
        raise BadRequestException(f"Unknown report type '{report_type}'")

    if export:
        return _export_dataframe(rows, export, f"pothys_hna_{report_type}")

    return {"report_type": report_type, "count": len(rows), "rows": rows}
