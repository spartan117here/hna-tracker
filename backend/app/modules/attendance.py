from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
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
from app.core.exceptions import ForbiddenException, NotFoundException
from app.database.session import get_db
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.organization import Branch, Employee
from app.schemas.customers import AttendanceOut, AttendanceUpsertRequest
from app.services.audit_service import log_audit
from app.services.google_sheets_sync_service import mark_entity_manually_protected

router = APIRouter(prefix="/attendance", tags=["Attendance"])


@router.get("")
def list_attendance(
    event_id: Optional[int] = Query(None),
    event_date: Optional[date] = Query(None),
    branch_id: Optional[int] = Query(None),
    attendance_status: Optional[str] = Query(None),
    time_slot: Optional[str] = Query(None),
    limit: Optional[int] = Query(None, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, None)

    stmt = (
        select(
            EventAttendance.id,
            EventAttendance.invitation_id,
            Invitation.event_id,
            Invitation.customer_id,
            Customer.external_customer_id,
            Customer.customer_name,
            Invitation.source,
            Employee.employee_name.label("inviting_employee_name"),
            Invitation.original_inviter_name,
            Branch.branch_name.label("inviting_branch_name"),
            EventAttendance.event_date,
            EventAttendance.attendance_status,
            EventAttendance.time_slot,
            EventAttendance.remarks,
            EventAttendance.updated_at,
        )
        .join(EventAttendance.invitation)
        .outerjoin(Invitation.customer)
        .outerjoin(Invitation.inviting_employee)
        .outerjoin(Invitation.inviting_branch)
    )
    if event_id is not None:
        stmt = stmt.where(Invitation.event_id == event_id)
    if event_date is not None:
        stmt = stmt.where(EventAttendance.event_date == event_date)
    if scoped_branch_id is not None:
        stmt = stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        stmt = stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
    if attendance_status:
        stmt = stmt.where(EventAttendance.attendance_status == attendance_status)
    if time_slot:
        stmt = stmt.where(EventAttendance.time_slot == time_slot)

    stmt = stmt.order_by(EventAttendance.event_date, EventAttendance.id.desc())
    if offset:
        stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)

    rows = db.execute(stmt).all()
    return [
        {
            "id": r.id,
            "invitation_id": r.invitation_id,
            "event_id": r.event_id,
            "customer_id": r.customer_id,
            "external_customer_id": r.external_customer_id,
            "customer_name": r.customer_name or "",
            "source": r.source,
            "inviting_employee_name": r.inviting_employee_name or r.original_inviter_name,
            "inviting_branch_name": r.inviting_branch_name,
            "event_date": r.event_date,
            "attendance_status": r.attendance_status,
            "time_slot": r.time_slot,
            "remarks": r.remarks,
            "updated_at": r.updated_at,
        }
        for r in rows
    ]


@router.put("", response_model=AttendanceOut)
def upsert_attendance(
    payload: AttendanceUpsertRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_BRANCH_MANAGER)),
    db: Session = Depends(get_db),
):
    inv = db.get(Invitation, payload.invitation_id)
    if not inv:
        raise NotFoundException("Invitation", payload.invitation_id)
    if current.is_branch_scoped and inv.inviting_branch_id != current.branch_id:
        raise ForbiddenException("Cannot record attendance for another branch's invitation")

    existing = db.execute(
        select(EventAttendance).where(
            EventAttendance.invitation_id == payload.invitation_id,
            EventAttendance.event_date == payload.event_date,
        )
    ).scalar_one_or_none()

    if existing:
        existing.attendance_status = payload.attendance_status
        existing.time_slot = payload.time_slot
        existing.remarks = payload.remarks
        existing.recorded_by_user_id = current.id
        record = existing
    else:
        record = EventAttendance(
            invitation_id=payload.invitation_id,
            event_date=payload.event_date,
            attendance_status=payload.attendance_status,
            time_slot=payload.time_slot,
            remarks=payload.remarks,
            recorded_by_user_id=current.id,
        )
        db.add(record)
        db.flush()

    log_audit(
        db,
        user_id=current.id,
        action="attendance_recorded",
        module="attendance",
        entity_type="event_attendance",
        entity_id=record.id,
        details={
            "invitation_id": payload.invitation_id,
            "event_date": str(payload.event_date),
            "attendance_status": payload.attendance_status,
            "time_slot": payload.time_slot,
        },
    )
    mark_entity_manually_protected(db, "guest_tracker", inv.customer_id)
    db.commit()
    db.refresh(record)
    return AttendanceOut.model_validate(record)
