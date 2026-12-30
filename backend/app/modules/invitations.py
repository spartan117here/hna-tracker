from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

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
from app.core.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.database.session import get_db
from app.models.customers import Customer, Invitation
from app.models.events import Event
from app.models.organization import Employee, EmployeeNameAlias
from app.schemas.common import PaginatedResponse
from app.schemas.customers import (
    AttendanceOut,
    InvitationCreate,
    InvitationOut,
    InvitationUpdate,
    ResolveEmployeeMatchRequest,
)
from app.services.audit_service import log_audit
from app.services.employee_matching_service import normalize_employee_name
from app.services.google_sheets_sync_service import mark_entity_manually_protected

router = APIRouter(prefix="/invitations", tags=["Invitations"])


def _to_invitation_out(inv: Invitation) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        event_id=inv.event_id,
        event_name=inv.event.event_name if inv.event else None,
        customer_id=inv.customer_id,
        external_customer_id=inv.customer.external_customer_id if inv.customer else None,
        customer_name=inv.customer.customer_name if inv.customer else "",
        mobile_number=inv.customer.mobile_number if inv.customer else None,
        customer_category=inv.customer.customer_category if inv.customer else None,
        gold_weight=inv.customer.gold_weight if inv.customer else 0,
        diamond_cts=inv.customer.diamond_cts if inv.customer else 0,
        silver_weight=inv.customer.silver_weight if inv.customer else 0,
        source=inv.source,
        inviting_employee_id=inv.inviting_employee_id,
        inviting_employee_name=inv.inviting_employee.employee_name if inv.inviting_employee else None,
        original_inviter_name=inv.original_inviter_name,
        inviting_branch_id=inv.inviting_branch_id,
        inviting_branch_name=inv.inviting_branch.branch_name if inv.inviting_branch else None,
        invitation_status=inv.invitation_status,
        match_status=inv.match_status,
        is_personal_invitation=inv.is_personal_invitation,
        is_active=inv.is_active,
        last_synced_at=inv.last_synced_at,
        attendance_records=[AttendanceOut.model_validate(a) for a in inv.attendance_records],
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


@router.get("", response_model=PaginatedResponse[InvitationOut])
def list_invitations(
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    employee_id: Optional[int] = Query(None),
    invitation_status: Optional[str] = Query(None),
    match_status: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, employee_id)

    id_stmt = select(Invitation.id).join(Invitation.customer)
    if not include_inactive:
        id_stmt = id_stmt.where(Invitation.is_active.is_(True), Customer.is_active.is_(True))
    if event_id is not None:
        id_stmt = id_stmt.where(Invitation.event_id == event_id)
    if scoped_branch_id is not None:
        id_stmt = id_stmt.where(Invitation.inviting_branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        id_stmt = id_stmt.where(Invitation.inviting_employee_id == scoped_emp_id)
    if invitation_status:
        id_stmt = id_stmt.where(Invitation.invitation_status == invitation_status)
    if match_status:
        id_stmt = id_stmt.where(Invitation.match_status == match_status)
    if source:
        id_stmt = id_stmt.where(Invitation.source == source)
    if search:
        q = f"%{search.strip()}%"
        id_stmt = id_stmt.where(
            or_(
                Customer.customer_name.ilike(q),
                Customer.external_customer_id.ilike(q),
                Customer.mobile_number.ilike(q),
                Invitation.original_inviter_name.ilike(q),
            )
        )

    filtered_sq = id_stmt.subquery()
    total = db.execute(select(func.count()).select_from(filtered_sq)).scalar_one()
    start = (page - 1) * page_size
    page_ids = list(
        db.execute(
            id_stmt.order_by(Invitation.id.desc()).offset(start).limit(page_size)
        )
        .scalars()
        .all()
    )

    if page_ids:
        sliced = list(
            db.execute(
                select(Invitation)
                .options(
                    selectinload(Invitation.event),
                    selectinload(Invitation.customer),
                    selectinload(Invitation.inviting_employee),
                    selectinload(Invitation.inviting_branch),
                    selectinload(Invitation.attendance_records),
                )
                .where(Invitation.id.in_(page_ids))
                .order_by(Invitation.id.desc())
            )
            .scalars()
            .all()
        )
    else:
        sliced = []

    return PaginatedResponse(
        items=[_to_invitation_out(i) for i in sliced],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, (total + page_size - 1) // page_size),
    )


@router.post("", response_model=InvitationOut, status_code=201)
def create_invitation(
    payload: InvitationCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    if not db.get(Event, payload.event_id):
        raise NotFoundException("Event", payload.event_id)
    if not db.get(Customer, payload.customer_id):
        raise NotFoundException("Customer", payload.customer_id)

    if db.execute(
        select(Invitation).where(
            Invitation.event_id == payload.event_id,
            Invitation.customer_id == payload.customer_id,
        )
    ).scalar_one_or_none():
        raise ConflictException("Customer already has an invitation for this event")

    emp = None
    if payload.inviting_employee_id is not None:
        emp = db.get(Employee, payload.inviting_employee_id)
        if not emp:
            raise BadRequestException("Inviting employee not found")

    inv = Invitation(
        event_id=payload.event_id,
        customer_id=payload.customer_id,
        source=payload.source.strip(),
        inviting_employee_id=emp.id if emp else None,
        original_inviter_name=payload.original_inviter_name or (emp.employee_name if emp else None),
        inviting_branch_id=emp.current_branch_id if emp else None,
        invitation_status=payload.invitation_status,
        match_status="matched" if emp else "unmatched",
        is_personal_invitation=payload.is_personal_invitation,
    )
    db.add(inv)
    db.flush()
    log_audit(
        db,
        user_id=current.id,
        action="invitation_created",
        module="invitations",
        entity_type="invitation",
        entity_id=inv.id,
    )
    db.commit()

    refreshed = (
        db.execute(
            select(Invitation)
            .options(
                joinedload(Invitation.event),
                joinedload(Invitation.customer),
                joinedload(Invitation.inviting_employee),
                joinedload(Invitation.inviting_branch),
                joinedload(Invitation.attendance_records),
            )
            .where(Invitation.id == inv.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_invitation_out(refreshed)


@router.patch("/{invitation_id}", response_model=InvitationOut)
def update_invitation(
    invitation_id: int,
    payload: InvitationUpdate,
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_BRANCH_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    inv = db.get(Invitation, invitation_id)
    if not inv:
        raise NotFoundException("Invitation", invitation_id)
    if current.is_branch_scoped and inv.inviting_branch_id != current.branch_id:
        raise ForbiddenException("Cannot modify an invitation from another branch")

    sheet_fields_edited = False
    for field in ("source", "invitation_status", "is_personal_invitation"):
        val = getattr(payload, field)
        if val is not None:
            if field != "invitation_status":
                sheet_fields_edited = True
            setattr(inv, field, val.strip() if isinstance(val, str) else val)

    if payload.inviting_employee_id is not None:
        sheet_fields_edited = True
        emp = db.get(Employee, payload.inviting_employee_id)
        if not emp:
            raise BadRequestException("Selected employee not found")
        inv.inviting_employee_id = emp.id
        inv.inviting_branch_id = emp.current_branch_id
        inv.match_status = "matched"
        if not inv.original_inviter_name:
            inv.original_inviter_name = emp.employee_name

    log_audit(
        db,
        user_id=current.id,
        action="invitation_updated",
        module="invitations",
        entity_type="invitation",
        entity_id=inv.id,
        details=payload.model_dump(exclude_none=True),
    )
    if sheet_fields_edited:
        mark_entity_manually_protected(db, "guest_tracker", inv.customer_id)
    db.commit()

    refreshed = (
        db.execute(
            select(Invitation)
            .options(
                joinedload(Invitation.event),
                joinedload(Invitation.customer),
                joinedload(Invitation.inviting_employee),
                joinedload(Invitation.inviting_branch),
                joinedload(Invitation.attendance_records),
            )
            .where(Invitation.id == invitation_id)
        )
        .unique()
        .scalar_one()
    )
    return _to_invitation_out(refreshed)


@router.post("/{invitation_id}/resolve-employee", response_model=InvitationOut)
def resolve_employee_mismatch(
    invitation_id: int,
    payload: ResolveEmployeeMatchRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """
    Resolve an unmatched or ambiguous inviter name to a confirmed Employee record,
    preserving original_inviter_name and freezing inviting_branch_id to that employee's branch.
    """
    inv = db.get(Invitation, invitation_id)
    if not inv:
        raise NotFoundException("Invitation", invitation_id)
    emp = db.get(Employee, payload.employee_id)
    if not emp:
        raise NotFoundException("Employee", payload.employee_id)

    inv.inviting_employee_id = emp.id
    if inv.inviting_branch_id is None:
        inv.inviting_branch_id = emp.current_branch_id
    inv.match_status = "manually_resolved"

    if payload.save_alias and inv.original_inviter_name:
        norm = normalize_employee_name(inv.original_inviter_name)
        if norm:
            existing_alias = db.execute(
                select(EmployeeNameAlias).where(EmployeeNameAlias.normalized_alias == norm)
            ).scalar_one_or_none()
            if not existing_alias:
                db.add(
                    EmployeeNameAlias(
                        alias_name=inv.original_inviter_name.strip(),
                        normalized_alias=norm,
                        employee_id=emp.id,
                        resolved_by_user_id=current.id,
                    )
                )

    log_audit(
        db,
        user_id=current.id,
        action="invitation_employee_resolved",
        module="invitations",
        entity_type="invitation",
        entity_id=inv.id,
        details={
            "original_inviter_name": inv.original_inviter_name,
            "resolved_employee_id": emp.id,
            "resolved_branch_id": inv.inviting_branch_id,
        },
    )
    mark_entity_manually_protected(db, "guest_tracker", inv.customer_id)
    db.commit()

    refreshed = (
        db.execute(
            select(Invitation)
            .options(
                joinedload(Invitation.event),
                joinedload(Invitation.customer),
                joinedload(Invitation.inviting_employee),
                joinedload(Invitation.inviting_branch),
                joinedload(Invitation.attendance_records),
            )
            .where(Invitation.id == invitation_id)
        )
        .unique()
        .scalar_one()
    )
    return _to_invitation_out(refreshed)
