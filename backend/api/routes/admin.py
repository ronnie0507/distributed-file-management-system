from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ..dependencies import require_admin
    from ..rate_limit import (
        AdmissionDecisionCount, TransferSlotUsage, admission_decision_counts,
    )
    from ...database.models import FileMetadata, FileVersion, FileReplica, OutboxEvent, ReplicationJob, UploadSession, User
    from ...database.session import get_db
    from ...engines.access import access_engine
    from ...engines.audit import record_audit_event
    from ...engines.firebase_auth import is_configured_admin_email
else:
    from api.dependencies import require_admin
    from api.rate_limit import (
        AdmissionDecisionCount, TransferSlotUsage, admission_decision_counts,
    )
    from database.models import FileMetadata, FileVersion, FileReplica, OutboxEvent, ReplicationJob, UploadSession, User
    from database.session import get_db
    from engines.access import access_engine
    from engines.audit import record_audit_event
    from engines.firebase_auth import is_configured_admin_email


router = APIRouter(
    prefix="/api/admin", tags=["administration"], dependencies=[Depends(require_admin)],
)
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


class AdmissionSummary(BaseModel):
    scope: Literal["process"] = "process"
    decisions: list[AdmissionDecisionCount]
    transfer_slots: list[TransferSlotUsage]


@router.get("/admission", response_model=AdmissionSummary)
async def admission_summary(request: Request) -> AdmissionSummary:
    read_slots = getattr(request.state, "admission_slots", None)
    return AdmissionSummary(
        decisions=admission_decision_counts(),
        transfer_slots=read_slots() if read_slots is not None else [],
    )


class OperationsSummary(BaseModel):
    outbox_waiting: int
    outbox_oldest_due_lag_seconds: int | None
    replication_jobs_retrying: int
    replication_jobs_dead: int
    replication_jobs_active: int
    corrupt_replicas: int
    pending_uploads: int


@router.get("/operations", response_model=OperationsSummary)
def operations_summary(db: Database) -> OperationsSummary:
    now = datetime.now(timezone.utc)
    due_at = case(
        (
            (OutboxEvent.status == "PENDING") & (OutboxEvent.available_at <= now),
            OutboxEvent.available_at,
        ),
        (
            (OutboxEvent.status == "PUBLISHING") & (OutboxEvent.locked_until <= now),
            OutboxEvent.locked_until,
        ),
    )
    waiting, oldest_due_at = db.execute(
        select(func.count(), func.min(due_at)).where(
            OutboxEvent.status.in_(("PENDING", "PUBLISHING"))
        )
    ).one()
    oldest_due_lag = None
    if oldest_due_at is not None:
        if oldest_due_at.tzinfo is None:
            oldest_due_at = oldest_due_at.replace(tzinfo=timezone.utc)
        oldest_due_lag = int((now - oldest_due_at).total_seconds())

    active_states = ("PENDING", "PROCESSING", "RETRY")
    job_counts = dict(db.execute(
        select(ReplicationJob.status, func.count())
        .where(ReplicationJob.status.in_((*active_states, "DEAD")))
        .group_by(ReplicationJob.status)
    ).all())
    return OperationsSummary(
        outbox_waiting=waiting,
        outbox_oldest_due_lag_seconds=oldest_due_lag,
        replication_jobs_retrying=job_counts.get("RETRY", 0),
        replication_jobs_dead=job_counts.get("DEAD", 0),
        replication_jobs_active=sum(job_counts.get(state, 0) for state in active_states),
        corrupt_replicas=db.scalar(select(func.count()).where(FileReplica.status == "CORRUPT")),
        pending_uploads=db.scalar(select(func.count()).where(UploadSession.state == "PENDING")),
    )


@router.get("/users", response_model=AccountPage)
def list_users(
    db: Database, q: str = Query(default="", max_length=100),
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


class IntegrityIssue(BaseModel):
    file_id: UUID
    filename: str
    version_number: int
    verified: int
    damaged: int
    required: int
    in_trash: bool


@router.get("/integrity", response_model=list[IntegrityIssue])
def integrity_report(
    db: Database,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> list[IntegrityIssue]:
    # Include versions with no mapping at all and retain trashed versions until purge.
    verified = func.count(case((FileReplica.status == "VERIFIED", 1)))
    damaged = func.count(case((FileReplica.status.in_(("MISSING", "CORRUPT")), 1)))
    query = (
        select(
            FileMetadata.file_id, FileMetadata.filename, FileVersion.version_number,
            verified.label("verified"), damaged.label("damaged"),
            FileMetadata.replication_factor.label("required"),
            FileMetadata.deleted_at.is_not(None).label("in_trash"),
        )
        .select_from(FileVersion)
        .join(FileMetadata, FileMetadata.file_id == FileVersion.file_id)
        .outerjoin(FileReplica, FileReplica.version_id == FileVersion.version_id)
        .where(FileMetadata.purged_at.is_(None))
        .group_by(FileMetadata.file_id, FileMetadata.filename, FileVersion.version_id,
                  FileVersion.version_number, FileMetadata.replication_factor, FileMetadata.deleted_at)
        .having(or_(verified < FileMetadata.replication_factor, damaged > 0))
        .order_by(verified, damaged.desc(), FileVersion.version_id)
        .offset(offset).limit(limit)
    )
    return [IntegrityIssue.model_validate(row) for row in db.execute(query).mappings()]
