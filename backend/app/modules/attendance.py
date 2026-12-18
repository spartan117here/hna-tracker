from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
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
from app.core.exceptions import ForbiddenException, NotFoundException
from app.database.session import get_db
from app.models.customers import EventAttendance, Invitation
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
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, None)

    stmt = (
        select(EventAttendance)
        .join(EventAttendance.invitation)
        .options(
            joinedload(EventAttendance.invitation).joinedload(Invitation.customer),
            joinedload(EventAttendance.invitation).joinedload(Invitation.inviting_employee),
            joinedload(EventAttendance.invitation).joinedload(Invitation.inviting_branch),
        )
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

    rows = db.execute(stmt.order_by(EventAttendance.event_date, EventAttendance.id.desc())).unique().scalars().all()
    return [
        {
            "id": a.id,
            "invitation_id": a.invitation_id,
            "event_id": a.invitation.event_id,
            "customer_id": a.invitation.customer_id,
            "external_customer_id": a.invitation.customer.external_customer_id if a.invitation.customer else None,
            "customer_name": a.invitation.customer.customer_name if a.invitation.customer else "",
            "source": a.invitation.source,
            "inviting_employee_name": a.invitation.inviting_employee.employee_name if a.invitation.inviting_employee else a.invitation.original_inviter_name,
            "inviting_branch_name": a.invitation.inviting_branch.branch_name if a.invitation.inviting_branch else None,
            "event_date": a.event_date,
            "attendance_status": a.attendance_status,
            "time_slot": a.time_slot,
            "remarks": a.remarks,
            "updated_at": a.updated_at,
        }
        for a in rows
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
