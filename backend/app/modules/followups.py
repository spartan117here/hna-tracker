from typing import List, Optional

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
from app.core.exceptions import ConflictException, ForbiddenException, NotFoundException
from app.database.session import get_db
from app.models.customers import Invitation
from app.models.followups import Followup, FollowupType
from app.models.organization import Employee
from app.schemas.customers import (
    FollowupCreate,
    FollowupOut,
    FollowupTypeCreate,
    FollowupTypeOut,
    FollowupTypeUpdate,
)
from app.services.audit_service import log_audit
from app.services.google_sheets_sync_service import mark_entity_manually_protected

router = APIRouter(prefix="/followups", tags=["Follow-ups"])


@router.get("/types", response_model=List[FollowupTypeOut])
def list_followup_types(
    current: CurrentUserContext = Depends(require_roles(
        ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON
    )),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(FollowupType).order_by(FollowupType.display_order, FollowupType.id)).scalars().all()
    return [FollowupTypeOut.model_validate(ft) for ft in rows]


@router.post("/types", response_model=FollowupTypeOut, status_code=201)
def create_followup_type(
    payload: FollowupTypeCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    code = payload.code.strip().lower()
    if db.execute(select(FollowupType).where(FollowupType.code == code)).scalar_one_or_none():
        raise ConflictException(f"Follow-up type code '{code}' already exists")

    ft = FollowupType(
        code=code,
        name=payload.name.strip(),
        description=payload.description,
        is_active=payload.is_active,
        is_system_placeholder=payload.is_system_placeholder,
        display_order=payload.display_order,
    )
    db.add(ft)
    db.flush()
    log_audit(
        db,
        user_id=current.id,
        action="followup_type_created",
        module="followups",
        entity_type="followup_type",
        entity_id=ft.id,
        details={"code": ft.code, "name": ft.name},
    )
    db.commit()
    db.refresh(ft)
    return FollowupTypeOut.model_validate(ft)


@router.patch("/types/{type_id}", response_model=FollowupTypeOut)
def update_followup_type(
    type_id: int,
    payload: FollowupTypeUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    ft = db.get(FollowupType, type_id)
    if not ft:
        raise NotFoundException("FollowupType", type_id)

    for field in ("name", "description", "is_active", "is_system_placeholder", "display_order"):
        val = getattr(payload, field)
        if val is not None:
            setattr(ft, field, val.strip() if isinstance(val, str) else val)

    log_audit(
        db,
        user_id=current.id,
        action="followup_type_updated",
        module="followups",
        entity_type="followup_type",
        entity_id=ft.id,
    )
    db.commit()
    db.refresh(ft)
    return FollowupTypeOut.model_validate(ft)


@router.get("", response_model=List[FollowupOut])
def list_followups(
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    employee_id: Optional[int] = Query(None),
    followup_type_id: Optional[int] = Query(None),
    response_status: Optional[str] = Query(None),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, employee_id)

    stmt = (
        select(Followup)
        .join(Followup.invitation)
        .options(
            joinedload(Followup.invitation).joinedload(Invitation.customer),
            joinedload(Followup.followup_type),
            joinedload(Followup.employee),
        )
    )
    if event_id is not None:
        stmt = stmt.where(Invitation.event_id == event_id)
    if scoped_branch_id is not None:
        stmt = stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        stmt = stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
    if followup_type_id is not None:
        stmt = stmt.where(Followup.followup_type_id == followup_type_id)
    if response_status:
        stmt = stmt.where(Followup.response_status == response_status)

    rows = db.execute(stmt.order_by(Followup.followup_date.desc(), Followup.id.desc())).unique().scalars().all()
    return [
        FollowupOut(
            id=f.id,
            invitation_id=f.invitation_id,
            customer_name=f.invitation.customer.customer_name if f.invitation and f.invitation.customer else None,
            external_customer_id=f.invitation.customer.external_customer_id if f.invitation and f.invitation.customer else None,
            followup_type_id=f.followup_type_id,
            followup_type_name=f.followup_type.name if f.followup_type else None,
            followup_date=f.followup_date,
            employee_id=f.employee_id,
            employee_name=f.employee.employee_name if f.employee else None,
            response_status=f.response_status,
            remarks=f.remarks,
            source_import_id=f.source_import_id,
            created_at=f.created_at,
        )
        for f in rows
    ]


@router.post("", response_model=FollowupOut, status_code=201)
def create_followup(
    payload: FollowupCreate,
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    inv = db.execute(
        select(Invitation).options(joinedload(Invitation.customer)).where(Invitation.id == payload.invitation_id)
    ).scalar_one_or_none()
    if not inv:
        raise NotFoundException("Invitation", payload.invitation_id)

    if current.is_branch_scoped and inv.inviting_branch_id != current.branch_id:
        raise ForbiddenException("Cannot log follow-ups for another branch's invitation")
    if current.is_salesperson_scoped and inv.inviting_employee_id != current.employee_id:
        raise ForbiddenException("Salesperson can only log follow-ups for their own invitations")

    ft = db.get(FollowupType, payload.followup_type_id)
    if not ft:
        raise NotFoundException("FollowupType", payload.followup_type_id)

    emp_id = payload.employee_id or current.employee_id or inv.inviting_employee_id
    if emp_id and not db.get(Employee, emp_id):
        raise NotFoundException("Employee", emp_id)

    f = Followup(
        invitation_id=inv.id,
        followup_type_id=ft.id,
        followup_date=payload.followup_date,
        employee_id=emp_id,
        response_status=payload.response_status.strip(),
        remarks=payload.remarks,
    )
    db.add(f)
    # Sync invitation status when follow-up provides an updated customer response
    if payload.response_status in {"No response", "Interested", "Confirmed", "Declined", "Follow-up needed"}:
        inv.invitation_status = payload.response_status
    db.flush()

    log_audit(
        db,
        user_id=current.id,
        action="followup_recorded",
        module="followups",
        entity_type="followup",
        entity_id=f.id,
        details={"invitation_id": inv.id, "followup_type": ft.name, "response_status": f.response_status},
    )
    mark_entity_manually_protected(db, "guest_tracker", inv.customer_id)
    db.commit()
    db.refresh(f)
    emp = db.get(Employee, f.employee_id) if f.employee_id else None
    return FollowupOut(
        id=f.id,
        invitation_id=f.invitation_id,
        customer_name=inv.customer.customer_name if inv.customer else None,
        external_customer_id=inv.customer.external_customer_id if inv.customer else None,
        followup_type_id=f.followup_type_id,
        followup_type_name=ft.name,
        followup_date=f.followup_date,
        employee_id=f.employee_id,
        employee_name=emp.employee_name if emp else None,
        response_status=f.response_status,
        remarks=f.remarks,
        source_import_id=f.source_import_id,
        created_at=f.created_at,
    )
