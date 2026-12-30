from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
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
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.database.session import get_db
from app.models.organization import Branch, Employee, EmployeeBranchHistory, EmployeeNameAlias
from app.schemas.common import PaginatedResponse
from app.schemas.organization import (
    EmployeeBranchHistoryOut,
    EmployeeCreate,
    EmployeeOut,
    EmployeeTransferRequest,
    EmployeeUpdate,
)
from app.services.audit_service import log_audit
from app.services.employee_matching_service import normalize_employee_name
from app.services.google_sheets_sync_service import mark_entity_manually_protected

router = APIRouter(prefix="/employees", tags=["Employees"])


def _to_employee_out(emp: Employee) -> EmployeeOut:
    history = [
        EmployeeBranchHistoryOut(
            id=h.id,
            employee_id=h.employee_id,
            branch_id=h.branch_id,
            branch_name=h.branch.branch_name if h.branch else None,
            effective_from=h.effective_from,
            effective_to=h.effective_to,
            transfer_reason=h.transfer_reason,
            created_at=h.created_at,
        )
        for h in emp.branch_history
    ]
    return EmployeeOut(
        id=emp.id,
        employee_code=emp.employee_code,
        employee_name=emp.employee_name,
        normalized_name=emp.normalized_name,
        current_branch_id=emp.current_branch_id,
        current_branch_name=emp.current_branch.branch_name if emp.current_branch else None,
        designation=emp.designation,
        mobile_number=emp.mobile_number,
        is_active=emp.is_active,
        branch_history=history,
        created_at=emp.created_at,
        updated_at=emp.updated_at,
    )


@router.get("", response_model=PaginatedResponse[EmployeeOut])
def list_employees(
    search: Optional[str] = Query(None),
    branch_id: Optional[int] = Query(None),
    active_only: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_employee_id = enforce_employee_access(current, None)

    base_filter = select(Employee.id)
    if scoped_branch_id is not None:
        base_filter = base_filter.where(Employee.current_branch_id == scoped_branch_id)
    if scoped_employee_id is not None:
        base_filter = base_filter.where(Employee.id == scoped_employee_id)
    if active_only:
        base_filter = base_filter.where(Employee.is_active.is_(True))
    if search:
        q = f"%{search.strip()}%"
        base_filter = base_filter.where(or_(Employee.employee_name.ilike(q), Employee.employee_code.ilike(q)))

    filtered_sq = base_filter.subquery()
    total = db.execute(select(func.count()).select_from(filtered_sq)).scalar_one()
    start = (page - 1) * page_size
    page_ids = list(
        db.execute(
            base_filter.order_by(Employee.employee_name, Employee.id).offset(start).limit(page_size)
        )
        .scalars()
        .all()
    )
    if page_ids:
        sliced = list(
            db.execute(
                select(Employee)
                .options(
                    selectinload(Employee.current_branch),
                    selectinload(Employee.branch_history).selectinload(EmployeeBranchHistory.branch),
                )
                .where(Employee.id.in_(page_ids))
                .order_by(Employee.employee_name, Employee.id)
            )
            .scalars()
            .all()
        )
    else:
        sliced = []

    return PaginatedResponse(
        items=[_to_employee_out(e) for e in sliced],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, (total + page_size - 1) // page_size),
    )


@router.post("", response_model=EmployeeOut, status_code=201)
def create_employee(
    payload: EmployeeCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    code = payload.employee_code.strip().upper()
    if db.execute(select(Employee).where(Employee.employee_code == code)).scalar_one_or_none():
        raise ConflictException(f"Employee code '{code}' already exists")

    if payload.current_branch_id is not None and not db.get(Branch, payload.current_branch_id):
        raise BadRequestException("Assigned branch does not exist")

    emp = Employee(
        employee_code=code,
        employee_name=payload.employee_name.strip(),
        normalized_name=normalize_employee_name(payload.employee_name),
        current_branch_id=payload.current_branch_id,
        designation=payload.designation.strip() if payload.designation else None,
        mobile_number=payload.mobile_number.strip() if payload.mobile_number else None,
        is_active=payload.is_active,
    )
    db.add(emp)
    try:
        db.flush()

        if payload.current_branch_id is not None:
            db.add(
                EmployeeBranchHistory(
                    employee_id=emp.id,
                    branch_id=payload.current_branch_id,
                    effective_from=date.today(),
                    transfer_reason="Initial employee onboarding",
                )
            )

        log_audit(
            db,
            user_id=current.id,
            action="employee_created",
            module="employees",
            entity_type="employee",
            entity_id=emp.id,
            details={"employee_code": emp.employee_code, "branch_id": emp.current_branch_id},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException(f"Employee code '{code}' already exists") from exc

    created = db.execute(
        select(Employee)
        .options(
            joinedload(Employee.current_branch),
            joinedload(Employee.branch_history).joinedload(EmployeeBranchHistory.branch),
        )
        .where(Employee.id == emp.id)
    ).unique().scalar_one()
    return _to_employee_out(created)


@router.patch("/{employee_id}", response_model=EmployeeOut)
def update_employee(
    employee_id: int,
    payload: EmployeeUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    emp = db.get(Employee, employee_id)
    if not emp:
        raise NotFoundException("Employee", employee_id)

    if payload.employee_name is not None:
        emp.employee_name = payload.employee_name.strip()
        emp.normalized_name = normalize_employee_name(payload.employee_name)
    if payload.designation is not None:
        emp.designation = payload.designation.strip()
    if payload.mobile_number is not None:
        emp.mobile_number = payload.mobile_number.strip()
    if payload.is_active is not None:
        emp.is_active = payload.is_active

    log_audit(
        db,
        user_id=current.id,
        action="employee_updated",
        module="employees",
        entity_type="employee",
        entity_id=emp.id,
    )
    mark_entity_manually_protected(db, "employees", emp.id)
    db.commit()

    refreshed = db.execute(
        select(Employee)
        .options(
            joinedload(Employee.current_branch),
            joinedload(Employee.branch_history).joinedload(EmployeeBranchHistory.branch),
        )
        .where(Employee.id == employee_id)
    ).unique().scalar_one()
    return _to_employee_out(refreshed)


@router.post("/{employee_id}/transfer", response_model=EmployeeOut)
def transfer_employee(
    employee_id: int,
    payload: EmployeeTransferRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """
    Transfer an employee to a new branch while preserving full branch history.
    Existing invitations retain their original inviting_branch_id.
    """
    emp = db.get(Employee, employee_id)
    if not emp:
        raise NotFoundException("Employee", employee_id)
    new_branch = db.get(Branch, payload.new_branch_id)
    if not new_branch:
        raise NotFoundException("Branch", payload.new_branch_id)
    if emp.current_branch_id == payload.new_branch_id:
        raise BadRequestException("Employee is already assigned to this branch")

    open_hist = db.execute(
        select(EmployeeBranchHistory).where(
            EmployeeBranchHistory.employee_id == employee_id,
            EmployeeBranchHistory.effective_to.is_(None),
        )
    ).scalars().all()
    for hist in open_hist:
        hist.effective_to = payload.effective_from - timedelta(days=1)

    previous_branch_id = emp.current_branch_id
    emp.current_branch_id = payload.new_branch_id
    db.add(
        EmployeeBranchHistory(
            employee_id=emp.id,
            branch_id=payload.new_branch_id,
            effective_from=payload.effective_from,
            effective_to=None,
            transfer_reason=payload.transfer_reason or "Branch transfer",
        )
    )
    log_audit(
        db,
        user_id=current.id,
        action="employee_transferred",
        module="employees",
        entity_type="employee",
        entity_id=emp.id,
        details={
            "previous_branch_id": previous_branch_id,
            "new_branch_id": payload.new_branch_id,
            "effective_from": str(payload.effective_from),
            "note": "Historical invitation attributions preserved",
        },
    )
    mark_entity_manually_protected(db, "employees", emp.id)
    db.commit()

    refreshed = db.execute(
        select(Employee)
        .options(
            joinedload(Employee.current_branch),
            joinedload(Employee.branch_history).joinedload(EmployeeBranchHistory.branch),
        )
        .where(Employee.id == employee_id)
    ).unique().scalar_one()
    return _to_employee_out(refreshed)


@router.get("/aliases")
def list_employee_aliases(
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(EmployeeNameAlias).options(joinedload(EmployeeNameAlias.employee)).order_by(EmployeeNameAlias.id.desc())
    ).scalars().all()
    return [
        {
            "id": a.id,
            "alias_name": a.alias_name,
            "normalized_alias": a.normalized_alias,
            "employee_id": a.employee_id,
            "employee_name": a.employee.employee_name if a.employee else None,
            "created_at": a.created_at,
        }
        for a in rows
    ]
