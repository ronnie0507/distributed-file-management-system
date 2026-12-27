from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import re
from typing import Literal
from urllib.parse import quote
from uuid import UUID, uuid4
from urllib3.exceptions import HTTPError

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from minio.error import S3Error
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...api.dependencies import get_current_user, get_storage_registry
    from ...database.models import (
        FileMetadata,
        FileReplica,
        FileVersion,
        Folder,
        LegacyUploadRequest,
        Permission,
        StorageNode,
        User,
        UserStar,
    )
    from ...database.session import get_db
    from ...engines.access import access_engine
    from ...engines.audit import record_audit_event, record_integrity_failure
    from ...engines.distribution import (
        InsufficientHealthyNodesError,
        distribution_engine,
    )
    from ...engines.files import (
        ChecksumMismatchError,
        FileEngine,
        FileTooLargeError,
        MAX_FILE_SIZE_BYTES,
        StoredContent,
    )
    from ...engines.metadata import metadata_engine
    from ...engines.replication import replication_engine
    from ...engines.storage import StorageRegistry
else:
    from api.dependencies import get_current_user, get_storage_registry
    from database.models import (
        FileMetadata,
        FileReplica,
        FileVersion,
        Folder,
        LegacyUploadRequest,
        Permission,
        StorageNode,
        User,
        UserStar,
    )
    from database.session import get_db
    from engines.access import access_engine
    from engines.audit import record_audit_event, record_integrity_failure
    from engines.distribution import InsufficientHealthyNodesError, distribution_engine
    from engines.files import ChecksumMismatchError, FileEngine, FileTooLargeError
    from engines.files import MAX_FILE_SIZE_BYTES, StoredContent
    from engines.metadata import metadata_engine
    from engines.replication import replication_engine
    from engines.storage import StorageRegistry


router = APIRouter(prefix="/api/files", tags=["files"])


class FileSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    file_id: UUID
    folder_id: UUID | None = None
    filename: str
    checksum: str
    file_size: int
    mime_type: str | None
    current_version: int
    revision: int
    upload_state: str
    availability_state: str
    replication_factor: int
    created_at: datetime | None = None
    updated_at: datetime | None = None
    deleted_at: datetime | None = None
    is_starred: bool = False


class UpdateFileRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=1)
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    folder_id: UUID | None = None
    move_to_root: bool = False


class SharePermissionRequest(BaseModel):
    email: EmailStr
    role: Literal["viewer", "editor"] = "viewer"
    expires_at: datetime | None = None


class RestoreVersionRequest(BaseModel):
    expected_version: int = Field(ge=1)


def _user_starred_ids(db: Session, user_id: UUID) -> set[UUID]:
    return set(
        db.scalars(select(UserStar.file_id).where(UserStar.user_id == user_id))
    )


def _serialize_file(
    file: FileMetadata,
    *,
    starred_ids: set[UUID],
    extra: dict | None = None,
) -> dict:
    payload = FileSummary.model_validate(file).model_dump()
    payload["is_starred"] = file.file_id in starred_ids
    if extra:
        payload.update(extra)
    return payload


def publish_version(
    db: Session, request: Request, actor: User, file: FileMetadata,
    version: FileVersion, node_id: UUID, stored: StoredContent,
    *, action: str = "file_upload",
) -> None:
    db.flush()
    db.add(FileReplica(
        file_id=file.file_id, version_id=version.version_id, node_id=node_id,
        object_key=stored.object_key, checksum=stored.checksum, status="VERIFIED",
        checksum_verified_at=datetime.now(timezone.utc),
    ))
    file.availability_state = "AVAILABLE" if file.replication_factor == 1 else "DEGRADED"
    if version.version_number > 1:
        file.revision += 1
    replication_engine.enqueue(
        db, file_id=file.file_id, version_id=version.version_id,
        target_count=file.replication_factor,
        idempotency_key=f"file:{file.file_id}:version:{version.version_number}:replicas:{file.replication_factor}",
    )
    record_audit_event(
        db, action=action, resource_type="file", actor_user_id=actor.user_id,
        resource_id=file.file_id, ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
        details={"size_bytes": stored.size_bytes, "outcome": "accepted", "version": version.version_number},
    )


def _legacy_upload_checksum(file: UploadFile) -> str:
    digest = hashlib.sha256()
    size = 0
    while chunk := file.file.read(1024 * 1024):
        size += len(chunk)
        if size > MAX_FILE_SIZE_BYTES:
            raise HTTPException(
                status_code=413,
                detail={"code": "FILE_TOO_LARGE", "message": f"File exceeds the {MAX_FILE_SIZE_BYTES}-byte limit."},
            )
        digest.update(chunk)
    if size == 0:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_FILE", "message": "file content must not be empty"},
        )
    file.file.seek(0)
    return digest.hexdigest()


def _claim_legacy_upload(
    db: Session, actor_id: UUID, key_digest: str, request_digest: str, candidate_id: UUID,
) -> FileSummary | None:
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    claim = insert(LegacyUploadRequest).values(
        actor_id=actor_id, key_digest=key_digest, request_digest=request_digest, file_id=candidate_id,
    ).on_conflict_do_nothing(
        index_elements=[LegacyUploadRequest.actor_id, LegacyUploadRequest.key_digest],
    ).returning(LegacyUploadRequest.file_id)
    if db.scalar(claim) is not None:
        return None

    previous = db.get(LegacyUploadRequest, (actor_id, key_digest))
    if previous is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "UPLOAD_COMMIT_UNKNOWN", "message": "Retry with the same Idempotency-Key."},
            headers={"Retry-After": "1"},
        )
    if previous.request_digest != request_digest:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "This Idempotency-Key was already used for a different upload.",
            },
        )
    file = db.get(FileMetadata, previous.file_id) if previous.file_id is not None else None
    if file is None or file.owner_id != actor_id or file.deleted_at is not None or file.purged_at is not None:
        raise HTTPException(
            status_code=410,
            detail={"code": "UPLOAD_FILE_GONE", "message": "The file created by this upload is no longer available."},
        )
    return FileSummary.model_validate(file)


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload_file(
    request: Request,
    file: UploadFile = File(...),
    folder_id: UUID | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageRegistry = Depends(get_storage_registry),
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", description="Reuse this key when retrying the same upload.",
    ),
) -> FileSummary:
    file_id = uuid4()
    try:
        filename = FileEngine.sanitize_filename(file.filename)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_FILENAME", "message": str(exc)},
        ) from exc

    if file.size is not None and file.size > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "FILE_TOO_LARGE",
                "message": f"File exceeds the {MAX_FILE_SIZE_BYTES}-byte limit",
            },
        )

    resolved_content_type = (file.content_type or "application/octet-stream").split(";")[0].strip()
    if len(resolved_content_type) > 255 or not re.fullmatch(r"[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+", resolved_content_type):
        resolved_content_type = "application/octet-stream"
    content_checksum = None
    if idempotency_key is not None:
        if not re.fullmatch(r"[\x21-\x7e]{1,128}", idempotency_key):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "INVALID_IDEMPOTENCY_KEY",
                    "message": "Idempotency-Key must have 1 to 128 visible ASCII characters.",
                },
            )
        try:
            content_checksum = _legacy_upload_checksum(file)
        except OSError as exc:
            raise HTTPException(
                status_code=503,
                detail={"code": "UPLOAD_UNAVAILABLE", "message": "The uploaded content could not be read."},
            ) from exc
        key_digest = hashlib.sha256(idempotency_key.encode("ascii")).hexdigest()
        fingerprint = json.dumps([filename, str(folder_id) if folder_id else None, resolved_content_type, content_checksum])
        request_digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
        replay = _claim_legacy_upload(db, current_user.user_id, key_digest, request_digest, file_id)
        if replay is not None:
            return replay

    if folder_id is not None:
        folder = db.scalar(
            select(Folder).where(
                Folder.folder_id == folder_id,
                Folder.owner_id == current_user.user_id,
                Folder.deleted_at.is_(None),
            )
        )
        if folder is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "FOLDER_NOT_FOUND", "message": "Destination folder not found."},
            )

    try:
        targets = distribution_engine.select_targets(
            db,
            file_id=file_id,
            replica_count=int(os.getenv("STORAGE_REPLICATION_FACTOR", "3")),
            file_size_bytes=file.size or 0,
        )
    except InsufficientHealthyNodesError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "STORAGE_NODES_UNAVAILABLE",
                "message": "There are not enough healthy storage nodes to accept this file.",
            },
        ) from exc

    try:
        primary_config = storage.for_node(targets[0])
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "STORAGE_CONFIGURATION_ERROR",
                "message": "The selected storage node is not trusted by this service.",
            },
        ) from exc

    try:
        file_engine = FileEngine(
            primary_config.object_store,
            bucket=primary_config.bucket,
        )
        stored = file_engine.store_content(
            file_id=file_id,
            version_number=1,
            source=file.file,
            content_type=resolved_content_type,
            expected_checksum=content_checksum,
        )
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={"code": "FILE_TOO_LARGE", "message": str(exc)},
        ) from exc
    except ChecksumMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "STORAGE_CHECKSUM_MISMATCH",
                "message": "Stored content failed checksum verification.",
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_FILE", "message": str(exc)},
        ) from exc
    except (HTTPError, S3Error, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "OBJECT_STORAGE_UNAVAILABLE",
                "message": "File content could not be stored.",
            },
        ) from exc

    try:
        record = metadata_engine.register_file(
            db,
            file_id=file_id,
            owner_id=current_user.user_id,
            filename=filename,
            checksum=stored.checksum,
            file_size=stored.size_bytes,
            mime_type=resolved_content_type,
        )
        record.folder_id = folder_id
        record.replication_factor = len(targets)
        metadata_engine.transition_upload_state(
            db,
            owner_id=current_user.user_id,
            file_id=file_id,
            new_state="UPLOADED",
        )
        version = db.scalar(
            select(FileVersion).where(
                FileVersion.file_id == file_id,
                FileVersion.version_number == 1,
            )
        )
        if version is None:
            raise RuntimeError("The initial file version was not persisted")
        publish_version(db, request, current_user, record, version, targets[0].node_id, stored)
        db.flush()
    except SQLAlchemyError as database_error:
        db.rollback()
        try:
            file_engine.delete_content(stored.object_key)
        except (HTTPError, S3Error, OSError):
            logging.getLogger(__name__).warning("Upload object cleanup failed for file %s", file_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "METADATA_UNAVAILABLE",
                "message": "File metadata could not be committed.",
            },
        ) from database_error
    try:
        db.commit()
    except SQLAlchemyError as database_error:
        # A lost commit response can leave committed metadata referencing the object.
        logging.getLogger(__name__).warning("Upload commit outcome unknown for file %s", file_id)
        retry_message = (
            "The upload could not be confirmed. Retry with the same Idempotency-Key."
            if idempotency_key is not None
            else "The upload could not be confirmed. Check your files before retrying."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "UPLOAD_COMMIT_UNKNOWN",
                "message": retry_message,
            },
            headers={"Retry-After": "1"} if idempotency_key is not None else None,
        ) from database_error
    return FileSummary.model_validate(record)


@router.get("")
def list_files(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=200),
    owner_id: UUID | None = Query(default=None),
    folder_id: UUID | None = Query(default=None),
    root_only: bool = Query(default=False),
    checksum: str | None = Query(default=None, pattern="^[0-9a-f]{64}$"),
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    mime_prefix: str | None = Query(default=None, max_length=64),
    sort_by: Literal["created_at", "updated_at", "filename", "file_size"] = Query(
        default="created_at"
    ),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    search_term = q.strip() if q else ""
    starred_ids = _user_starred_ids(db, current_user.user_id)

    sort_columns = {
        "created_at": FileMetadata.created_at,
        "updated_at": FileMetadata.updated_at,
        "filename": FileMetadata.filename,
        "file_size": FileMetadata.file_size,
    }
    order_col = sort_columns[sort_by]
    order_expr = order_col.asc() if sort_dir == "asc" else order_col.desc()

    filters = [
        FileMetadata.deleted_at.is_(None),
        FileMetadata.purged_at.is_(None),
    ]
    if folder_id is not None:
        filters.append(FileMetadata.folder_id == folder_id)
    elif root_only:
        filters.append(FileMetadata.folder_id.is_(None))
    if checksum:
        filters.append(FileMetadata.checksum == checksum)
    if created_after:
        filters.append(FileMetadata.created_at >= created_after)
    if created_before:
        filters.append(FileMetadata.created_at < created_before)
    if mime_prefix:
        filters.append(FileMetadata.mime_type.istartswith(mime_prefix.strip(), autoescape=True))

    if current_user.role == "admin":
        if owner_id is not None:
            filters.append(FileMetadata.owner_id == owner_id)
        stmt = (
            select(FileMetadata, User)
            .join(User, FileMetadata.owner_id == User.user_id)
            .where(*filters)
        )
        count_stmt = (
            select(func.count())
            .select_from(FileMetadata)
            .join(User, FileMetadata.owner_id == User.user_id)
            .where(*filters)
        )
        if search_term:
            search_filter = or_(
                FileMetadata.filename.icontains(search_term, autoescape=True),
                User.email.icontains(search_term, autoescape=True),
                User.username.icontains(search_term, autoescape=True),
            )
            stmt = stmt.where(search_filter)
            count_stmt = count_stmt.where(search_filter)

        total = int(db.scalar(count_stmt) or 0)
        rows = db.execute(
            stmt.order_by(order_expr, FileMetadata.file_id)
            .limit(limit)
            .offset(offset)
        ).all()
        items = [
            _serialize_file(
                file,
                starred_ids=starred_ids,
                extra={
                    "owner_id": str(owner.user_id),
                    "owner_username": owner.username,
                    "owner_email": owner.email,
                },
            )
            for file, owner in rows
        ]
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "total": total,
        }

    filters.append(FileMetadata.owner_id == current_user.user_id)
    if search_term:
        filters.append(FileMetadata.filename.icontains(search_term, autoescape=True))

    total = int(
        db.scalar(select(func.count()).select_from(FileMetadata).where(*filters)) or 0
    )
    files = list(
        db.scalars(
            select(FileMetadata)
            .where(*filters)
            .order_by(order_expr, FileMetadata.file_id)
            .limit(limit)
            .offset(offset)
        )
    )
    return {
        "items": [_serialize_file(file, starred_ids=starred_ids) for file in files],
        "limit": limit,
        "offset": offset,
        "total": total,
    }


@router.get("/starred")
def list_starred_files(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    filters = (
        UserStar.user_id == current_user.user_id,
        FileMetadata.deleted_at.is_(None),
        FileMetadata.purged_at.is_(None),
    )
    if current_user.role != "admin":
        visible_shares = select(Permission.file_id).where(
            Permission.user_id == current_user.user_id,
            or_(Permission.expires_at.is_(None), Permission.expires_at > datetime.now(timezone.utc)),
        )
        filters += (or_(FileMetadata.owner_id == current_user.user_id, FileMetadata.file_id.in_(visible_shares)),)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(UserStar)
            .join(FileMetadata, FileMetadata.file_id == UserStar.file_id)
            .where(*filters)
        )
        or 0
    )
    files = list(
        db.scalars(
            select(FileMetadata)
            .join(UserStar, UserStar.file_id == FileMetadata.file_id)
            .where(*filters)
            .order_by(UserStar.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    starred_ids = {f.file_id for f in files}
    return {
        "items": [_serialize_file(file, starred_ids=starred_ids) for file in files],
        "limit": limit,
        "offset": offset,
        "total": total,
    }


@router.get("/shared-with-me")
def list_shared_with_me(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    now = datetime.now(timezone.utc)
    starred_ids = _user_starred_ids(db, current_user.user_id)
    filters = (
        Permission.user_id == current_user.user_id,
        FileMetadata.deleted_at.is_(None),
        FileMetadata.purged_at.is_(None),
        or_(Permission.expires_at.is_(None), Permission.expires_at > now),
    )
    total = int(
        db.scalar(
            select(func.count())
            .select_from(Permission)
            .join(FileMetadata, FileMetadata.file_id == Permission.file_id)
            .where(*filters)
        )
        or 0
    )
    rows = db.execute(
        select(FileMetadata, Permission, User)
        .join(Permission, Permission.file_id == FileMetadata.file_id)
        .join(User, User.user_id == FileMetadata.owner_id)
        .where(*filters)
        .order_by(Permission.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        _serialize_file(
            file,
            starred_ids=starred_ids,
            extra={
                "owner_id": str(owner.user_id),
                "owner_username": owner.username,
                "owner_email": owner.email,
                "permission_role": perm.role,
                "shared_at": perm.created_at,
                "expires_at": perm.expires_at,
            },
        )
        for file, perm, owner in rows
    ]
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total": total,
    }


@router.get("/trash")
def list_trash(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    filters = [
        FileMetadata.deleted_at.is_not(None),
        FileMetadata.purged_at.is_(None),
    ]
    if current_user.role != "admin":
        filters.append(FileMetadata.owner_id == current_user.user_id)

    total = int(
        db.scalar(select(func.count()).select_from(FileMetadata).where(*filters)) or 0
    )
    files = list(
        db.scalars(
            select(FileMetadata)
            .where(*filters)
            .order_by(FileMetadata.deleted_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return {
        "items": [_serialize_file(file, starred_ids=set()) for file in files],
        "limit": limit,
        "offset": offset,
        "total": total,
    }


@router.get("/{file_id}")
def get_file_metadata(
    file_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        )
    )
    if file is None or not access_engine.can_access_file(
        db,
        user=current_user,
        file_id=file_id,
        required_role="viewer",
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )

    owner = db.get(User, file.owner_id)
    version = db.scalar(
        select(FileVersion).where(
            FileVersion.file_id == file.file_id,
            FileVersion.version_number == file.current_version,
        )
    )
    replica_rows = (
        db.execute(
            select(FileReplica, StorageNode.node_name)
            .join(StorageNode, StorageNode.node_id == FileReplica.node_id)
            .where(FileReplica.version_id == version.version_id)
            .order_by(StorageNode.node_name)
        ).all()
        if version is not None
        else []
    )
    can_edit = access_engine.can_access_file(db, user=current_user, file_id=file_id, required_role="editor")
    duplicate_count = db.scalar(select(func.count()).select_from(FileMetadata).where(
        FileMetadata.owner_id == current_user.user_id, FileMetadata.file_id != file_id,
        FileMetadata.checksum == file.checksum, FileMetadata.deleted_at.is_(None),
    ))
    record_audit_event(db, action="file_viewed", resource_type="file",
                       actor_user_id=current_user.user_id, resource_id=file_id)
    db.commit()
    starred_ids = _user_starred_ids(db, current_user.user_id)
    return _serialize_file(
        file,
        starred_ids=starred_ids,
        extra={
            "owner_id": str(file.owner_id),
            "owner_username": owner.username if owner else None,
            "owner_email": owner.email if owner else None,
            "can_edit": can_edit,
            "duplicate_count": duplicate_count,
            "replicas": [
                {
                    "replica_id": str(replica.replica_id),
                    "node_name": node_name,
                    "status": replica.status,
                    "checksum_verified_at": replica.checksum_verified_at,
                }
                for replica, node_name in replica_rows
            ],
        },
    )


@router.patch("/{file_id}", response_model=FileSummary)
def update_file(
    file_id: UUID,
    request: Request,
    payload: UpdateFileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileSummary:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="editor"
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )

    if payload.expected_revision is not None and payload.expected_revision != file.revision:
        raise HTTPException(409, detail={"code": "EDIT_CONFLICT", "message": "This file changed. Refresh before editing."})
    file.revision += 1
    if payload.filename is not None:
        try:
            file.filename = FileEngine.sanitize_filename(payload.filename)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "INVALID_FILENAME", "message": str(exc)},
            ) from exc

    if payload.move_to_root:
        if file.owner_id != current_user.user_id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Only the owner can move this file."})
        file.folder_id = None
    elif payload.folder_id is not None:
        if file.owner_id != current_user.user_id and current_user.role != "admin":
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Only the owner can move this file."})
        target_folder = db.scalar(
            select(Folder).where(
                Folder.folder_id == payload.folder_id,
                Folder.owner_id == file.owner_id,
                Folder.deleted_at.is_(None),
            )
        )
        if target_folder is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "FOLDER_NOT_FOUND", "message": "Destination folder not found."},
            )
        file.folder_id = payload.folder_id

    file.updated_at = datetime.now(timezone.utc)
    record_audit_event(
        db,
        action="file_updated",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
        details={"filename": file.filename, "folder_id": str(file.folder_id) if file.folder_id else None},
    )
    db.commit()
    db.refresh(file)
    return FileSummary.model_validate(file)


@router.post("/{file_id}/star", status_code=status.HTTP_200_OK)
def star_file(
    file_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="viewer"
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    existing = db.scalar(
        select(UserStar).where(
            UserStar.user_id == current_user.user_id,
            UserStar.file_id == file_id,
        )
    )
    if existing is None:
        db.add(UserStar(user_id=current_user.user_id, file_id=file_id))
        db.commit()
    return {"file_id": str(file_id), "is_starred": True}


@router.delete("/{file_id}/star", status_code=status.HTTP_200_OK)
def unstar_file(
    file_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    existing = db.scalar(
        select(UserStar).where(
            UserStar.user_id == current_user.user_id,
            UserStar.file_id == file_id,
        )
    )
    if existing is not None:
        db.delete(existing)
        db.commit()
    return {"file_id": str(file_id), "is_starred": False}


@router.post("/{file_id}/trash", status_code=status.HTTP_200_OK)
def move_to_trash(
    file_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    now = datetime.now(timezone.utc)
    file.deleted_at = now
    file.revision += 1
    file.updated_at = now
    record_audit_event(
        db,
        action="file_trashed",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return {"file_id": str(file_id), "deleted_at": file.deleted_at}


@router.post("/{file_id}/restore", status_code=status.HTTP_200_OK, response_model=FileSummary)
def restore_file(
    file_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileSummary:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_not(None),
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "Trashed file not found."},
        )
    file.deleted_at = None
    file.revision += 1
    file.updated_at = datetime.now(timezone.utc)
    record_audit_event(
        db,
        action="file_restored",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    db.refresh(file)
    return FileSummary.model_validate(file)


@router.delete("/{file_id}/permanent", status_code=status.HTTP_204_NO_CONTENT)
def permanent_delete_file(
    file_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    now = datetime.now(timezone.utc)
    if file.deleted_at is None:
        raise HTTPException(409, detail={"code": "TRASH_REQUIRED", "message": "Move this file to trash first."})
    deleted = file.deleted_at
    if deleted.tzinfo is None:
        deleted = deleted.replace(tzinfo=timezone.utc)
    if now < deleted + timedelta(days=int(os.getenv("TRASH_RETENTION_DAYS", "0"))):
        raise HTTPException(409, detail={"code": "RETENTION_ACTIVE", "message": "This file is still in its retention window."})
    file.purged_at = now
    file.updated_at = now

    versions = db.scalars(
        select(FileVersion).where(FileVersion.file_id == file_id)
    )
    for version in versions:
        replication_engine.enqueue(
            db,
            file_id=file_id,
            version_id=version.version_id,
            target_count=1,
            idempotency_key=(
                f"file:{file_id}:version:{version.version_number}:cleanup"
            ),
            job_type="CLEANUP",
        )
    record_audit_event(
        db,
        action="file_permanently_deleted",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_file(
    file_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    if not metadata_engine.soft_delete(
        db,
        owner_id=current_user.user_id,
        file_id=file_id,
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    record_audit_event(
        db,
        action="file_delete",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{file_id}/permissions")
def list_file_permissions(
    file_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        )
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    rows = db.execute(
        select(Permission, User)
        .join(User, User.user_id == Permission.user_id)
        .where(Permission.file_id == file_id)
        .order_by(Permission.created_at.desc())
    ).all()
    return {
        "file_id": str(file_id),
        "items": [
            {
                "permission_id": str(perm.permission_id),
                "user_id": str(target.user_id),
                "username": target.username,
                "email": target.email,
                "role": perm.role,
                "expires_at": perm.expires_at,
                "created_at": perm.created_at,
            }
            for perm, target in rows
        ],
    }


@router.post("/{file_id}/permissions", status_code=status.HTTP_201_CREATED)
def share_file(
    file_id: UUID,
    request: Request,
    payload: SharePermissionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )

    target_user = db.scalar(
        select(User).where(User.email == str(payload.email).strip().lower())
    )
    if target_user is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "USER_NOT_FOUND",
                "message": "No registered DFMS user exists with that email address.",
            },
        )
    if target_user.user_id == file.owner_id:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_SHARE_TARGET",
                "message": "You cannot share a file with its owner.",
            },
        )

    permission = access_engine.grant_file_permission(
        db,
        owner_id=file.owner_id,
        user_id=target_user.user_id,
        file_id=file_id,
        role=payload.role,
        expires_at=payload.expires_at,
    )
    record_audit_event(
        db,
        action="file_shared",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
        details={"target_email": target_user.email, "role": payload.role},
    )
    db.commit()
    return {
        "permission_id": str(permission.permission_id),
        "user_id": str(target_user.user_id),
        "username": target_user.username,
        "email": target_user.email,
        "role": permission.role,
        "expires_at": permission.expires_at,
        "created_at": permission.created_at,
    }


@router.delete("/{file_id}/permissions/{target_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_file_permission(
    file_id: UUID,
    target_user_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        ).with_for_update()
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    permission = db.scalar(
        select(Permission).where(
            Permission.file_id == file_id,
            Permission.user_id == target_user_id,
        )
    )
    if permission is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "PERMISSION_NOT_FOUND", "message": "Share permission not found."},
        )
    db.delete(permission)
    record_audit_event(
        db,
        action="file_permission_revoked",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
        details={"target_user_id": str(target_user_id)},
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{file_id}/download")
def download_file(
    file_id: UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageRegistry = Depends(get_storage_registry),
    version_number: int | None = Query(default=None, ge=1),
) -> Response:
    if not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="viewer"
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    file = db.scalar(
        select(FileMetadata).where(
            FileMetadata.file_id == file_id,
            FileMetadata.deleted_at.is_(None),
            FileMetadata.purged_at.is_(None),
        )
    )
    if file is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    if file.upload_state != "UPLOADED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "FILE_NOT_READY",
                "message": "The file is not available for download.",
            },
        )
    version = db.scalar(
        select(FileVersion).where(
            FileVersion.file_id == file.file_id,
            FileVersion.version_number == (version_number or file.current_version),
        )
    )
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FILE_UNAVAILABLE",
                "message": "No current file version is available.",
            },
        )
    byte_range = parse_range(request.headers.get("range"), version.file_size)
    recovery_read_only = getattr(request.state, "recovery_read_only", False)
    may_update_health = not recovery_read_only and (
        current_user.role == "admin" or current_user.user_id == file.owner_id
    )
    replica_query = (
        select(FileReplica)
        .join(StorageNode, StorageNode.node_id == FileReplica.node_id)
        .where(
            FileReplica.version_id == version.version_id,
            FileReplica.status == "VERIFIED",
            StorageNode.status == "healthy",
            StorageNode.last_heartbeat_at.is_not(None),
        )
        .order_by(FileReplica.checksum_verified_at, StorageNode.node_name)
    )
    if not recovery_read_only:
        heartbeat_cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=int(os.getenv("STORAGE_HEARTBEAT_TTL_SECONDS", "60"))
        )
        replica_query = replica_query.where(StorageNode.last_heartbeat_at >= heartbeat_cutoff)
    verified_content = None
    storage_failures: list[Exception] = []
    for replica in list(db.scalars(replica_query)):
        node = db.get(StorageNode, replica.node_id)
        if node is None:
            continue
        try:
            configured = storage.for_node(node)
        except ValueError as exc:
            if recovery_read_only:
                storage_failures.append(exc)
                continue
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "STORAGE_CONFIGURATION_ERROR",
                    "message": "A verified replica is not in the trusted storage configuration.",
                },
            ) from exc
        try:
            file_engine = FileEngine(
                configured.object_store,
                bucket=configured.bucket,
            )
            verified_content = file_engine.open_verified_content(
                replica.object_key,
                version.checksum,
                expected_size=version.file_size,
            )
            break
        except ChecksumMismatchError as exc:
            storage_failures.append(exc)
            record_integrity_failure(
                db, replica, source="recovery_download" if recovery_read_only else "download",
                expected_checksum=version.checksum,
                request_id=getattr(request.state, "request_id", None),
            )
            if may_update_health:
                replica.status = "CORRUPT"
                replica.error_message = str(exc)
                replication_engine.refresh_availability(db, file=file)
            db.commit()
        except (HTTPError, S3Error, OSError) as exc:
            storage_failures.append(exc)
            if may_update_health:
                distribution_engine.record_heartbeat(
                    db,
                    node_id=node.node_id,
                    status="offline",
                    latency_ms=None,
                    used_bytes=None,
                )
                replication_engine.refresh_availability(db, file=file)
                db.commit()

    if verified_content is None:
        if may_update_health:
            replication_engine.refresh_availability(db, file=file)
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FILE_UNAVAILABLE",
                "message": "No verified healthy replica is currently readable.",
            },
        ) from (storage_failures[0] if storage_failures else None)

    record_audit_event(
        db,
        action="file_download_started",
        resource_type="file",
        actor_user_id=current_user.user_id,
        resource_id=file_id,
        ip_address=getattr(request.state, "client_ip", None),
        request_id=getattr(request.state, "request_id", None),
    )
    try:
        db.commit()
    except SQLAlchemyError:
        verified_content.close()
        raise

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.filename, safe='')}",
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
    }
    start, end = byte_range or (0, version.file_size - 1)
    length = end - start + 1
    headers["Content-Length"] = str(length)
    if byte_range is not None:
        headers["Content-Range"] = f"bytes {start}-{end}/{version.file_size}"

    def content_stream():
        try:
            verified_content.seek(start)
            remaining = length
            while remaining and (chunk := verified_content.read(min(remaining, 1024 * 1024))):
                remaining -= len(chunk)
                yield chunk
        finally:
            verified_content.close()

    return StreamingResponse(
        content_stream(), status_code=206 if byte_range is not None else 200,
        media_type=file.mime_type or "application/octet-stream", headers=headers,
    )


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    if header is None:
        return None
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", header)
    if match is not None and size > 0:
        first, last = match.groups()
        if first:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
            if start <= end:
                return start, end
        elif last and int(last) > 0:
            return max(size - int(last), 0), size - 1
    raise HTTPException(
        status_code=416, headers={"Content-Range": f"bytes */{size}"},
        detail={"code": "INVALID_RANGE", "message": "A single satisfiable byte range is required."},
    )


@router.post("/{file_id}/versions/{version_number}/restore", response_model=FileSummary)
def restore_version(
    file_id: UUID, version_number: int, payload: RestoreVersionRequest, request: Request,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
    storage: StorageRegistry = Depends(get_storage_registry),
) -> FileSummary:
    file = db.scalar(select(FileMetadata).where(
        FileMetadata.file_id == file_id, FileMetadata.deleted_at.is_(None),
        FileMetadata.purged_at.is_(None),
    ).with_for_update())
    if file is None or not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="editor",
    ):
        raise HTTPException(404, detail={"code": "FILE_NOT_FOUND", "message": "File not found."})
    if file.current_version != payload.expected_version:
        raise HTTPException(409, detail={"code": "VERSION_CONFLICT", "message": "The current version changed."})
    if file.current_version == version_number:
        return FileSummary.model_validate(file)
    source = db.scalar(select(FileVersion).where(
        FileVersion.file_id == file_id, FileVersion.version_number == version_number,
    ))
    if source is None:
        raise HTTPException(404, detail={"code": "VERSION_NOT_FOUND", "message": "Version not found."})
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=int(os.getenv("STORAGE_HEARTBEAT_TTL_SECONDS", "60")))
    replicas = db.scalars(select(FileReplica).join(StorageNode).where(
        FileReplica.version_id == source.version_id, FileReplica.status == "VERIFIED",
        StorageNode.status == "healthy", StorageNode.last_heartbeat_at >= cutoff,
    ).order_by(FileReplica.checksum_verified_at.desc()))
    version = FileVersion(
        file_id=file_id, version_number=file.current_version + 1, checksum=source.checksum,
        file_size=source.file_size, created_by=current_user.user_id,
    )
    db.add(version)
    file.current_version = version.version_number
    file.checksum = source.checksum
    file.file_size = source.file_size
    for replica in replicas:
        try:
            config = storage.for_node(db.get(StorageNode, replica.node_id))
            engine = FileEngine(config.object_store, bucket=config.bucket, max_file_size_bytes=source.file_size)
            with engine.open_verified_content(
                replica.object_key, source.checksum, expected_size=source.file_size,
            ) as content:
                restored = engine.store_content(
                    file_id=file_id, version_number=version.version_number, source=content,
                    content_type=file.mime_type, expected_checksum=source.checksum,
                )
            break
        except (ChecksumMismatchError, HTTPError, S3Error, OSError, ValueError):
            continue
    else:
        raise HTTPException(503, detail={"code": "VERSION_UNAVAILABLE", "message": "This version could not be restored from storage."})
    publish_version(
        db, request, current_user, file, version, replica.node_id, restored,
        action="file_version_restored",
    )
    db.commit()
    return FileSummary.model_validate(file)


@router.get("/{file_id}/versions")
def list_versions(
    file_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="viewer"
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    versions = db.scalars(
        select(FileVersion)
        .where(FileVersion.file_id == file_id)
        .order_by(FileVersion.version_number)
    )
    return {
        "file_id": file_id,
        "items": [
            {
                "version_id": version.version_id,
                "version_number": version.version_number,
                "checksum": version.checksum,
                "file_size": version.file_size,
                "created_at": version.created_at,
            }
            for version in versions
        ],
    }
