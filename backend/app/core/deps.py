from typing import Iterable, Optional, Set

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.exceptions import ForbiddenException
from app.core.security import decode_access_token
from app.database.session import get_db
from app.models.auth import Permission, Role, RolePermission, User, UserRole

bearer_scheme = HTTPBearer(auto_error=False)

ROLE_SUPER_ADMIN = "super_admin"
ROLE_ADMIN = "admin"
ROLE_AGM_AGS = "agm_ags"
ROLE_BRANCH_MANAGER = "branch_manager"
ROLE_SALESPERSON = "salesperson"

MANAGEMENT_ROLES = {ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS}
ADMIN_ROLES = {ROLE_SUPER_ADMIN, ROLE_ADMIN}


class CurrentUserContext:
    """Authenticated user context with loaded roles, permissions, and scope."""

    def __init__(self, user: User, role_codes: Set[str], permission_codes: Set[str]):
        self.user = user
        self.id = user.id
        self.username = user.username
        self.branch_id = user.branch_id
        self.employee_id = user.employee_id
        self.role_codes = role_codes
        self.permission_codes = permission_codes

    def has_any_role(self, roles: Iterable[str]) -> bool:
        return bool(self.role_codes.intersection(set(roles)))

    @property
    def is_super_admin(self) -> bool:
        return ROLE_SUPER_ADMIN in self.role_codes

    @property
    def is_admin(self) -> bool:
        return self.has_any_role(ADMIN_ROLES)

    @property
    def is_management(self) -> bool:
        return self.has_any_role(MANAGEMENT_ROLES)

    @property
    def is_branch_scoped(self) -> bool:
        return not self.is_management and ROLE_BRANCH_MANAGER in self.role_codes

    @property
    def is_salesperson_scoped(self) -> bool:
        return not self.is_management and not self.is_branch_scoped and ROLE_SALESPERSON in self.role_codes


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> CurrentUserContext:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload.get("sub", ""))
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stmt = (
        select(User)
        .options(
            joinedload(User.user_roles).joinedload(UserRole.role).joinedload(Role.role_permissions).joinedload(RolePermission.permission),
            joinedload(User.branch),
            joinedload(User.employee),
        )
        .where(User.id == user_id)
    )
    settings = get_settings()
    user = db.execute(stmt).unique().scalar_one_or_none()
    expected_username = settings.SHARED_LOGIN_USERNAME.strip().upper()
    if not user or not user.is_active or user.username.upper() != expected_username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or no longer exists",
        )

    role_codes: Set[str] = set()
    permission_codes: Set[str] = set()
    for ur in user.user_roles:
        if ur.role:
            role_codes.add(ur.role.code)
            for rp in ur.role.role_permissions:
                if rp.permission:
                    permission_codes.add(rp.permission.code)

    return CurrentUserContext(user=user, role_codes=role_codes, permission_codes=permission_codes)


def require_roles(*allowed_roles: str):
    """FastAPI dependency enforcing that the caller holds at least one required role."""

    def _checker(current: CurrentUserContext = Depends(get_current_user)) -> CurrentUserContext:
        if not current.has_any_role(allowed_roles):
            raise ForbiddenException(
                f"Access denied. Required role: {', '.join(allowed_roles)}"
            )
        return current

    return _checker


def enforce_branch_access(current: CurrentUserContext, requested_branch_id: Optional[int]) -> Optional[int]:
    """Ensure branch-scoped users can only query/access their assigned branch."""
    if current.is_management:
        return requested_branch_id
    if current.is_branch_scoped:
        if current.branch_id is None:
            raise ForbiddenException("Branch manager account has no assigned branch")
        if requested_branch_id is not None and requested_branch_id != current.branch_id:
            raise ForbiddenException("Unauthorized access to another branch's records")
        return current.branch_id
    if current.is_salesperson_scoped:
        if requested_branch_id is not None and current.branch_id is not None and requested_branch_id != current.branch_id:
            raise ForbiddenException("Salesperson cannot access another branch's records")
        return current.branch_id
    raise ForbiddenException("No recognized access scope assigned")


def enforce_employee_access(current: CurrentUserContext, requested_employee_id: Optional[int]) -> Optional[int]:
    """Ensure salesperson users can only access their own employee records."""
    if current.is_management or current.is_branch_scoped:
        return requested_employee_id
    if current.is_salesperson_scoped:
        if current.employee_id is None:
            raise ForbiddenException("Salesperson account has no linked employee record")
        if requested_employee_id is not None and requested_employee_id != current.employee_id:
            raise ForbiddenException("Salesperson cannot access another employee's records")
        return current.employee_id
    raise ForbiddenException("No recognized access scope assigned")
