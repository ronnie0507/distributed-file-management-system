from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ..dependencies import require_admin
    from ...database.models import User
    from ...database.session import get_db
    from ...engines.access import access_engine
    from ...engines.audit import record_audit_event
    from ...engines.firebase_auth import is_configured_admin_email
else:
    from api.dependencies import require_admin
    from database.models import User
    from database.session import get_db
    from engines.access import access_engine
    from engines.audit import record_audit_event
    from engines.firebase_auth import is_configured_admin_email


router = APIRouter(prefix="/api/admin", tags=["administration"])
Database = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    user_id: UUID
    email: str
    username: str
    role: str
    suspended_at: datetime | None


class AccountUpdate(BaseModel):
    role: Literal["viewer", "editor", "manager"] | None = None
    suspended: bool | None = None
    revoke_sessions: bool = False


class AccountPage(BaseModel):
    items: list[Account]
    total: int


@router.get("/users", response_model=AccountPage)
def list_users(
    db: Database, admin: Admin, q: str = Query(default="", max_length=100),
    limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0),
) -> AccountPage:
    query = select(User)
    if q:
        query = query.where(or_(User.email.icontains(q, autoescape=True), User.username.icontains(q, autoescape=True)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(User.username, User.user_id).offset(offset).limit(limit))
    return AccountPage(items=[Account.model_validate(row) for row in rows], total=total)


@router.patch("/users/{user_id}", response_model=Account)
def update_user(user_id: UUID, change: AccountUpdate, request: Request, db: Database, admin: Admin) -> Account:
    user = db.scalar(select(User).where(User.user_id == user_id).with_for_update())
    if user is None:
        raise HTTPException(404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "Account not found."})
    if user.role == "admin" or is_configured_admin_email(user.email):
        raise HTTPException(403, detail={"code": "PROTECTED_ACCOUNT", "message": "Administrator accounts are managed outside this console."})
    now = datetime.now(timezone.utc)
    if change.role is not None:
        user.role = change.role
    if change.suspended is not None:
        user.suspended_at = (user.suspended_at or now) if change.suspended else None
    revoked = 0
    if change.revoke_sessions or change.suspended or change.role is not None:
        revoked = access_engine.revoke_user_sessions(db, user_id=user_id)
    record_audit_event(
        db, action="admin_account_updated", resource_type="user", actor_user_id=admin.user_id,
        resource_id=user_id, ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
        details={"role": user.role, "suspended": user.suspended_at is not None,
                 "sessions_revoked": revoked},
    )
    db.commit()
    return Account.model_validate(user)
