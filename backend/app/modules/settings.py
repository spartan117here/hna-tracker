from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import ROLE_ADMIN, ROLE_AGM_AGS, ROLE_SUPER_ADMIN, CurrentUserContext, require_roles
from app.core.exceptions import NotFoundException
from app.database.session import get_db
from app.models.system import SystemSetting
from app.services.audit_service import log_audit

router = APIRouter(prefix="/settings", tags=["System Settings"])


class SettingUpdateRequest(BaseModel):
    setting_value: Dict[str, Any]
    description: str | None = None
    is_pending_confirmation: bool | None = None


@router.get("")
def list_settings(
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS)),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(SystemSetting).order_by(SystemSetting.id)).scalars().all()
    return [
        {
            "id": s.id,
            "setting_key": s.setting_key,
            "setting_value": s.setting_value,
            "description": s.description,
            "is_pending_confirmation": s.is_pending_confirmation,
            "updated_at": s.updated_at,
        }
        for s in rows
    ]


@router.patch("/{setting_key}")
def update_setting(
    setting_key: str,
    payload: SettingUpdateRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN)),
    db: Session = Depends(get_db),
):
    setting = db.execute(
        select(SystemSetting).where(SystemSetting.setting_key == setting_key)
    ).scalar_one_or_none()
    if not setting:
        raise NotFoundException("SystemSetting", setting_key)

    setting.setting_value = payload.setting_value
    if payload.description is not None:
        setting.description = payload.description
    if payload.is_pending_confirmation is not None:
        setting.is_pending_confirmation = payload.is_pending_confirmation
    setting.updated_by_user_id = current.id

    log_audit(
        db,
        user_id=current.id,
        action="setting_updated",
        module="settings",
        entity_type="system_setting",
        entity_id=setting.id,
        details={"setting_key": setting_key, "is_pending_confirmation": setting.is_pending_confirmation},
    )
    db.commit()
    db.refresh(setting)
    return {
        "id": setting.id,
        "setting_key": setting.setting_key,
        "setting_value": setting.setting_value,
        "description": setting.description,
        "is_pending_confirmation": setting.is_pending_confirmation,
        "updated_at": setting.updated_at,
    }
