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
    require_roles,
)
from app.core.exceptions import ConflictException, ForbiddenException, NotFoundException
from app.database.session import get_db
from app.models.customers import Customer, Invitation
from app.models.followups import Followup
from app.schemas.common import PaginatedResponse
from app.schemas.customers import (
    AttendanceOut,
    CustomerCreate,
    CustomerOut,
    CustomerUpdate,
    FollowupOut,
    InvitationBriefOut,
)
from app.services.audit_service import log_audit
from app.services.google_sheets_sync_service import mark_entity_manually_protected

router = APIRouter(prefix="/customers", tags=["Customers"])


def _to_customer_out(cust: Customer, include_inactive: bool = False) -> CustomerOut:
    inv_briefs = []
    for inv in cust.invitations:
        if not include_inactive and not inv.is_active:
            continue
        inv_briefs.append(
            InvitationBriefOut(
                id=inv.id,
                event_id=inv.event_id,
                event_name=inv.event.event_name if inv.event else None,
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
                attendance_records=[AttendanceOut.model_validate(a) for a in inv.attendance_records],
                followups=[
                    FollowupOut(
                        id=f.id,
                        invitation_id=f.invitation_id,
                        customer_name=cust.customer_name,
                        external_customer_id=cust.external_customer_id,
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
                    for f in inv.followups
                ],
            )
        )

    return CustomerOut(
        id=cust.id,
        external_customer_id=cust.external_customer_id,
        customer_name=cust.customer_name,
        mobile_number=cust.mobile_number,
        customer_category=cust.customer_category,
        gold_weight=cust.gold_weight,
        diamond_cts=cust.diamond_cts,
        silver_weight=cust.silver_weight,
        notes=cust.notes,
        is_active=cust.is_active,
        sheet_sync_status=cust.sheet_sync_status,
        last_synced_at=cust.last_synced_at,
        invitations=inv_briefs,
        created_at=cust.created_at,
        updated_at=cust.updated_at,
    )


def _apply_scope_filter(stmt, current: CurrentUserContext, include_inactive: bool = False):
    if current.is_branch_scoped:
        if current.branch_id is None:
            raise ForbiddenException("Branch manager has no assigned branch")
        stmt = stmt.join(Customer.invitations).where(Invitation.inviting_branch_id == current.branch_id)
        if not include_inactive:
            stmt = stmt.where(Invitation.is_active.is_(True))
        return stmt
    if current.is_salesperson_scoped:
        if current.employee_id is None:
            raise ForbiddenException("Salesperson has no linked employee profile")
        stmt = stmt.join(Customer.invitations).where(Invitation.inviting_employee_id == current.employee_id)
        if not include_inactive:
            stmt = stmt.where(Invitation.is_active.is_(True))
        return stmt
    return stmt


@router.get("", response_model=PaginatedResponse[CustomerOut])
def list_customers(
    search: Optional[str] = Query(None),
    customer_category: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    inviting_employee_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    if current.is_branch_scoped and branch_id is not None and branch_id != current.branch_id:
        raise ForbiddenException("Cannot query another branch's customers")
    if current.is_salesperson_scoped and inviting_employee_id is not None and inviting_employee_id != current.employee_id:
        raise ForbiddenException("Cannot query another salesperson's customers")

    id_stmt = select(Customer.id)

    if not include_inactive:
        id_stmt = id_stmt.where(Customer.is_active.is_(True))

    joined_inv = False
    if current.is_branch_scoped or current.is_salesperson_scoped:
        id_stmt = _apply_scope_filter(id_stmt, current, include_inactive=include_inactive)
        joined_inv = True

    if source or inviting_employee_id is not None or branch_id is not None:
        if not joined_inv:
            id_stmt = id_stmt.join(Customer.invitations)
            if not include_inactive:
                id_stmt = id_stmt.where(Invitation.is_active.is_(True))
            joined_inv = True
        if source:
            id_stmt = id_stmt.where(Invitation.source == source)
        if inviting_employee_id is not None:
            id_stmt = id_stmt.where(Invitation.inviting_employee_id == inviting_employee_id)
        if branch_id is not None:
            id_stmt = id_stmt.where(Invitation.inviting_branch_id == branch_id)

    if customer_category:
        id_stmt = id_stmt.where(Customer.customer_category == customer_category)
    if search:
        q = f"%{search.strip()}%"
        id_stmt = id_stmt.where(
            or_(
                Customer.customer_name.ilike(q),
                Customer.external_customer_id.ilike(q),
                Customer.mobile_number.ilike(q),
            )
        )

    if joined_inv:
        id_stmt = id_stmt.distinct()

    filtered_ids_sq = id_stmt.subquery()
    total = db.execute(select(func.count()).select_from(filtered_ids_sq)).scalar_one()
    start = (page - 1) * page_size
    page_ids = list(
        db.execute(
            select(filtered_ids_sq.c.id)
            .order_by(filtered_ids_sq.c.id.desc())
            .offset(start)
            .limit(page_size)
        )
        .scalars()
        .all()
    )

    if page_ids:
        sliced = list(
            db.execute(
                select(Customer)
                .options(
                    selectinload(Customer.invitations).selectinload(Invitation.event),
                    selectinload(Customer.invitations).selectinload(Invitation.inviting_employee),
                    selectinload(Customer.invitations).selectinload(Invitation.inviting_branch),
                    selectinload(Customer.invitations).selectinload(Invitation.attendance_records),
                    selectinload(Customer.invitations).selectinload(Invitation.followups).selectinload(Followup.followup_type),
                    selectinload(Customer.invitations).selectinload(Invitation.followups).selectinload(Followup.employee),
                )
                .where(Customer.id.in_(page_ids))
                .order_by(Customer.id.desc())
            )
            .scalars()
            .all()
        )
    else:
        sliced = []

    return PaginatedResponse(
        items=[_to_customer_out(c, include_inactive=include_inactive) for c in sliced],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, (total + page_size - 1) // page_size),
    )


@router.get("/{customer_id}", response_model=CustomerOut)
def get_customer(
    customer_id: int,
    include_inactive: bool = Query(False),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Customer)
        .options(
            joinedload(Customer.invitations).joinedload(Invitation.event),
            joinedload(Customer.invitations).joinedload(Invitation.inviting_employee),
            joinedload(Customer.invitations).joinedload(Invitation.inviting_branch),
            joinedload(Customer.invitations).joinedload(Invitation.attendance_records),
            joinedload(Customer.invitations).joinedload(Invitation.followups).joinedload(Followup.followup_type),
            joinedload(Customer.invitations).joinedload(Invitation.followups).joinedload(Followup.employee),
        )
        .where(Customer.id == customer_id)
    )
    cust = db.execute(stmt).unique().scalar_one_or_none()
    if not cust:
        raise NotFoundException("Customer", customer_id)

    if current.is_branch_scoped:
        if not any(i.inviting_branch_id == current.branch_id for i in cust.invitations):
            raise ForbiddenException("Customer does not belong to your branch")
    elif current.is_salesperson_scoped:
        if not any(i.inviting_employee_id == current.employee_id for i in cust.invitations):
            raise ForbiddenException("Customer is not attributed to you")

    return _to_customer_out(cust, include_inactive=include_inactive)


@router.post("", response_model=CustomerOut, status_code=201)
def create_customer(
    payload: CustomerCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    ext_id = payload.external_customer_id.strip() if payload.external_customer_id else None
    if ext_id:
        if db.execute(select(Customer).where(Customer.external_customer_id == ext_id)).scalar_one_or_none():
            raise ConflictException(f"Customer with external ID '{ext_id}' already exists")

    cust = Customer(
        external_customer_id=ext_id,
        customer_name=payload.customer_name.strip(),
        mobile_number=payload.mobile_number.strip() if payload.mobile_number else None,
        customer_category=payload.customer_category.strip() if payload.customer_category else None,
        gold_weight=payload.gold_weight,
        diamond_cts=payload.diamond_cts,
        silver_weight=payload.silver_weight,
        notes=payload.notes,
    )
    db.add(cust)
    db.flush()
    log_audit(
        db,
        user_id=current.id,
        action="customer_created",
        module="customers",
        entity_type="customer",
        entity_id=cust.id,
        details={"external_customer_id": ext_id},
    )
    db.commit()
    db.refresh(cust)
    return _to_customer_out(cust)


@router.patch("/{customer_id}", response_model=CustomerOut)
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    cust = db.get(Customer, customer_id)
    if not cust:
        raise NotFoundException("Customer", customer_id)

    sheet_fields_edited = False
    for field in ("customer_name", "mobile_number", "customer_category", "gold_weight", "diamond_cts", "silver_weight", "notes"):
        val = getattr(payload, field)
        if val is not None:
            if field != "notes":
                sheet_fields_edited = True
            setattr(cust, field, val.strip() if isinstance(val, str) else val)

    log_audit(
        db,
        user_id=current.id,
        action="customer_updated",
        module="customers",
        entity_type="customer",
        entity_id=cust.id,
    )
    if sheet_fields_edited:
        mark_entity_manually_protected(db, "guest_tracker", cust.id)
    db.commit()
    return get_customer(customer_id=customer_id, include_inactive=True, current=current, db=db)
