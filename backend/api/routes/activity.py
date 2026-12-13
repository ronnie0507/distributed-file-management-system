from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...api.dependencies import get_current_user
    from ...database.models import AuditLog, User
    from ...database.session import get_db
else:
    from api.dependencies import get_current_user
    from database.models import AuditLog, User
    from database.session import get_db


router = APIRouter(prefix="/api/activity", tags=["activity"])


@router.get("")
def list_activity(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=100),
    resource_id: UUID | None = Query(default=None),
    scope: str = Query(default="mine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    filters = []
    if not (current_user.role == "admin" and scope == "all"):
        filters.append(AuditLog.actor_user_id == current_user.user_id)
    if action:
        filters.append(AuditLog.action == action.strip())
    if resource_id is not None:
        filters.append(AuditLog.resource_id == resource_id)

    total = int(
        db.scalar(select(func.count()).select_from(AuditLog).where(*filters)) or 0
    )
    rows = db.execute(
        select(AuditLog, User.email, User.username)
        .outerjoin(User, AuditLog.actor_user_id == User.user_id)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return {
        "items": [
            {
                "audit_id": str(log.audit_id),
                "action": log.action,
                "resource_type": log.resource_type,
                "resource_id": str(log.resource_id) if log.resource_id else None,
                "actor_user_id": (
                    str(log.actor_user_id) if log.actor_user_id else None
                ),
                "actor_email": email,
                "actor_username": username,
                "details": log.details,
                "created_at": log.created_at,
            }
            for log, email, username in rows
        ],
        "limit": limit,
        "offset": offset,
        "total": total,
    }
