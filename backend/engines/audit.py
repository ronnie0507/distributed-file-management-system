from uuid import UUID

from sqlalchemy.orm import Session

if __package__ == "backend.engines":
    from ..database.models import AuditLog, FileReplica
else:
    from database.models import AuditLog, FileReplica


def record_audit_event(
    db: Session,
    *,
    action: str,
    resource_type: str,
    actor_user_id: UUID | None = None,
    resource_id: UUID | None = None,
    ip_address: str | None = None,
    request_id: str | None = None,
    details: dict | None = None,
) -> AuditLog:
    event_details = dict(details or {})
    if request_id:
        event_details["request_id"] = request_id
    event = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address=ip_address,
        details=event_details,
    )
    db.add(event)
    db.flush()
    return event


def record_integrity_failure(
    db: Session,
    replica: FileReplica,
    *,
    source: str,
    expected_checksum: str,
    reason: str = "content_mismatch",
    request_id: str | None = None,
    job_id: UUID | None = None,
) -> None:
    # System events with storage identifiers are visible only in the admin audit scope.
    details = {
        "source": source,
        "reason": reason,
        "replica_id": str(replica.replica_id),
        "node_id": str(replica.node_id),
        "version_id": str(replica.version_id),
        "object_key": replica.object_key,
        "expected_sha256": expected_checksum,
    }
    if job_id is not None:
        details["job_id"] = str(job_id)
    record_audit_event(
        db, action="replica_integrity_failed", resource_type="file",
        resource_id=replica.file_id, request_id=request_id, details=details,
    )
