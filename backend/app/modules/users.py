from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import ROLE_SUPER_ADMIN, CurrentUserContext, require_roles
from app.database.session import get_db
from app.models.system import AuditLog

router = APIRouter(tags=["Audit & Legacy User Guard"])


@router.api_route("/users", methods=["GET", "POST"])
@router.api_route("/users/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
@router.get("/roles")
def multi_user_management_disabled(current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN))):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Multi-user management is disabled. Application uses a single shared HNA Tracker account.",
    )


@router.get("/audit-logs")
def list_audit_logs(
    module: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, "admin")),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    count_stmt = select(func.count(AuditLog.id))
    if module:
        stmt = stmt.where(AuditLog.module == module)
        count_stmt = count_stmt.where(AuditLog.module == module)

    total = db.execute(count_stmt).scalar_one()
    rows = db.execute(
        stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "action": r.action,
                "module": r.module,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "details": r.details,
                "ip_address": r.ip_address,
                "created_at": r.created_at,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }
