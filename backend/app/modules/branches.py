from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import (
    ROLE_ADMIN,
    ROLE_SUPER_ADMIN,
    CurrentUserContext,
    enforce_branch_access,
    get_current_user,
    require_roles,
)
from app.core.exceptions import ConflictException, NotFoundException
from app.database.session import get_db
from app.models.organization import Branch
from app.schemas.organization import BranchCreate, BranchOut, BranchUpdate
from app.services.audit_service import log_audit

router = APIRouter(prefix="/branches", tags=["Branches"])


@router.get("", response_model=List[BranchOut])
def list_branches(
    participating_only: bool = Query(False),
    active_only: bool = Query(False),
    search: Optional[str] = Query(None),
    current: CurrentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Branch)
    if current.is_branch_scoped or current.is_salesperson_scoped:
        scoped_branch_id = enforce_branch_access(current, current.branch_id)
        if scoped_branch_id is not None:
            # Allow seeing participating branch reference or own branch; branch manager only gets own branch by default
            if current.is_branch_scoped:
                stmt = stmt.where(Branch.id == scoped_branch_id)
    if participating_only:
        stmt = stmt.where(Branch.is_participating.is_(True))
    if active_only:
        stmt = stmt.where(Branch.is_active.is_(True))
    if search:
        q = f"%{search.strip()}%"
        stmt = stmt.where((Branch.branch_name.ilike(q)) | (Branch.branch_code.ilike(q)))

    branches = db.execute(stmt.order_by(Branch.is_participating.desc(), Branch.id)).scalars().all()
    return [BranchOut.model_validate(b) for b in branches]


@router.post("", response_model=BranchOut, status_code=201)
def create_branch(
    payload: BranchCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    code = payload.branch_code.strip().upper()
    if db.execute(select(Branch).where(Branch.branch_code == code)).scalar_one_or_none():
        raise ConflictException(f"Branch with code '{code}' already exists")

    branch = Branch(
        branch_code=code,
        branch_name=payload.branch_name.strip(),
        location=payload.location.strip() if payload.location else None,
        city=payload.city.strip() if payload.city else None,
        is_participating=payload.is_participating,
        is_active=payload.is_active,
    )
    db.add(branch)
    db.flush()
    log_audit(
        db,
        user_id=current.id,
        action="branch_created",
        module="branches",
        entity_type="branch",
        entity_id=branch.id,
        details={"branch_code": branch.branch_code, "is_participating": branch.is_participating},
    )
    db.commit()
    db.refresh(branch)
    return BranchOut.model_validate(branch)


@router.patch("/{branch_id}", response_model=BranchOut)
def update_branch(
    branch_id: int,
    payload: BranchUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    branch = db.get(Branch, branch_id)
    if not branch:
        raise NotFoundException("Branch", branch_id)

    for field in ("branch_name", "location", "city", "is_participating", "is_active"):
        val = getattr(payload, field)
        if val is not None:
            setattr(branch, field, val.strip() if isinstance(val, str) else val)

    log_audit(
        db,
        user_id=current.id,
        action="branch_updated",
        module="branches",
        entity_type="branch",
        entity_id=branch.id,
        details=payload.model_dump(exclude_none=True),
    )
    db.commit()
    db.refresh(branch)
    return BranchOut.model_validate(branch)
