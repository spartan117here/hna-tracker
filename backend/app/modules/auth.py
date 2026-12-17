from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.deps import CurrentUserContext, get_current_user
from app.core.rate_limit import login_rate_limiter
from app.core.security import create_access_token, hash_password, verify_password
from app.database.session import get_db
from app.models.auth import Role, RolePermission, User, UserRole
from app.models.system import SystemSetting
from app.schemas.auth import ChangePasswordRequest, LoginRequest, RoleOut, TokenResponse, UserOut
from app.services.audit_service import log_audit

router = APIRouter(prefix="/auth", tags=["Authentication"])


def build_user_out(user: User) -> UserOut:
    roles = []
    perm_codes = set()
    for ur in user.user_roles:
        if ur.role:
            roles.append(RoleOut.model_validate(ur.role))
            for rp in ur.role.role_permissions:
                if rp.permission:
                    perm_codes.add(rp.permission.code)
    return UserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        branch_id=user.branch_id,
        branch_name=user.branch.branch_name if user.branch else None,
        employee_id=user.employee_id,
        employee_name=user.employee.employee_name if user.employee else None,
        is_active=user.is_active,
        roles=roles,
        permissions=sorted(perm_codes),
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """
    Authenticate with the single shared HNA Tracker account.
    Supports concurrent sessions across multiple devices via stateless JWTs.
    """
    settings = get_settings()
    login_rate_limiter.check_allowed(
        request,
        max_attempts=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
    )

    expected_username = settings.SHARED_LOGIN_USERNAME.strip()
    entered_username = payload.username.strip()
    if entered_username.upper() != expected_username.upper():
        login_rate_limiter.record_failure(request, settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    stmt = (
        select(User)
        .options(
            joinedload(User.user_roles).joinedload(UserRole.role).joinedload(Role.role_permissions).joinedload(RolePermission.permission),
            joinedload(User.branch),
            joinedload(User.employee),
        )
        .where(func.upper(User.username) == expected_username.upper())
    )
    user = db.execute(stmt).unique().scalar_one_or_none()
    if not user or not user.is_active or not verify_password(payload.password, user.hashed_password):
        login_rate_limiter.record_failure(request, settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    login_rate_limiter.reset_failures(request)
    user.last_login_at = datetime.now(timezone.utc)
    log_audit(
        db,
        user_id=user.id,
        action="login_success",
        module="auth",
        entity_type="user",
        entity_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(user)

    role_codes = [ur.role.code for ur in user.user_roles if ur.role]
    token = create_access_token(
        subject=str(user.id),
        extra_claims={"username": user.username, "roles": role_codes, "branch_id": user.branch_id},
    )
    return TokenResponse(
        access_token=token,
        expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
        user=build_user_out(user),
    )


@router.post("/logout")
def logout(
    request: Request,
    current: CurrentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record user logout event for audit trail (JWT session cleared client-side)."""
    log_audit(
        db,
        user_id=current.id,
        action="logout",
        module="auth",
        entity_type="user",
        entity_id=current.id,
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return {"message": "Signed out successfully"}


@router.get("/me", response_model=UserOut)
def get_me(current: CurrentUserContext = Depends(get_current_user)):
    """Return the authenticated shared user's session profile."""
    return build_user_out(current.user)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current: CurrentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update the shared account password after verifying the current password."""
    user = current.user
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    user.hashed_password = hash_password(payload.new_password)

    flag = db.execute(
        select(SystemSetting).where(SystemSetting.setting_key == "shared_password_customized")
    ).scalar_one_or_none()
    if flag:
        flag.setting_value = {"customized": True}
        flag.is_pending_confirmation = False
        flag.updated_by_user_id = user.id
    else:
        db.add(
            SystemSetting(
                setting_key="shared_password_customized",
                setting_value={"customized": True},
                description="Tracks whether the shared account password was updated in Settings.",
                is_pending_confirmation=False,
                updated_by_user_id=user.id,
            )
        )

    log_audit(
        db,
        user_id=user.id,
        action="password_changed",
        module="auth",
        entity_type="user",
        entity_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return {"message": "Password updated successfully"}
