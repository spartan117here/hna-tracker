from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.models.system import AuditLog


def log_audit(
    db: Session,
    *,
    user_id: Optional[int],
    action: str,
    module: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[int] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
) -> AuditLog:
    """Record an immutable audit log entry in the current database transaction."""
    entry = AuditLog(
        user_id=user_id,
        action=action,
        module=module,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        ip_address=ip_address,
    )
    db.add(entry)
    return entry
