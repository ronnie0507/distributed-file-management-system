from datetime import datetime, timedelta, timezone
import os
from typing import Literal
from urllib.parse import quote
from uuid import UUID, uuid4
from urllib3.exceptions import HTTPError

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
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
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...api.dependencies import get_current_user, get_storage_registry
    from ...database.models import (
        FileMetadata,
        FileReplica,
        FileVersion,
        Folder,
        Permission,
        StorageNode,
        User,
        UserStar,
    )
    from ...database.session import get_db
    from ...engines.access import access_engine
    from ...engines.audit import record_audit_event
    from ...engines.distribution import (
        InsufficientHealthyNodesError,
        distribution_engine,
    )
    from ...engines.files import (
        ChecksumMismatchError,
        FileEngine,
        FileTooLargeError,
        MAX_FILE_SIZE_BYTES,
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
        Permission,
        StorageNode,
        User,
        UserStar,
    )
    from database.session import get_db
    from engines.access import access_engine
    from engines.audit import record_audit_event
    from engines.distribution import InsufficientHealthyNodesError, distribution_engine
    from engines.files import ChecksumMismatchError, FileEngine, FileTooLargeError
    from engines.files import MAX_FILE_SIZE_BYTES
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
    upload_state: str
    availability_state: str
    replication_factor: int
    created_at: datetime | None = None
    updated_at: datetime | None = None
    deleted_at: datetime | None = None
    is_starred: bool = False


class UpdateFileRequest(BaseModel):
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    folder_id: UUID | None = None
    move_to_root: bool = False


class SharePermissionRequest(BaseModel):
    email: EmailStr
    role: Literal["viewer", "editor"] = "viewer"
    expires_at: datetime | None = None


class RestoreRequest(BaseModel):
    version_number: int = Field(default=1, ge=1)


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


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload_file(
    request: Request,
    file: UploadFile = File(...),
    folder_id: UUID | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageRegistry = Depends(get_storage_registry),
) -> FileSummary:
    file_id = uuid4()
    try:
        filename = FileEngine.sanitize_filename(file.filename)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_FILENAME", "message": str(exc)},
        ) from exc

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

    if file.size is not None and file.size > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "FILE_TOO_LARGE",
                "message": f"File exceeds the {MAX_FILE_SIZE_BYTES}-byte limit",
            },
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

    resolved_content_type = (file.content_type or "application/octet-stream").strip()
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
    except (HTTPError, S3Error) as exc:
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
        db.add(
            FileReplica(
                file_id=file_id,
                version_id=version.version_id,
                node_id=targets[0].node_id,
                object_key=stored.object_key,
                checksum=stored.checksum,
                status="VERIFIED",
                checksum_verified_at=datetime.now(timezone.utc),
            )
        )
        record.availability_state = "DEGRADED"
        replication_engine.enqueue(
            db,
            file_id=file_id,
            version_id=version.version_id,
            target_count=len(targets),
            idempotency_key=f"file:{file_id}:version:1:replicas:{len(targets)}",
        )
        record_audit_event(
            db,
            action="file_upload",
            resource_type="file",
            actor_user_id=current_user.user_id,
            resource_id=file_id,
            ip_address=getattr(request.state, "client_ip", None),
            request_id=getattr(request.state, "request_id", None),
            details={"size_bytes": stored.size_bytes, "outcome": "accepted", "filename": filename},
        )
        db.commit()
    except SQLAlchemyError as database_error:
        db.rollback()
        try:
            file_engine.delete_content(stored.object_key)
        except (HTTPError, S3Error) as cleanup_error:
            raise ExceptionGroup(
                "Metadata commit failed and uploaded object cleanup also failed",
                [database_error, cleanup_error],
            ) from database_error
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "METADATA_UNAVAILABLE",
                "message": "File metadata could not be committed.",
            },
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
    if mime_prefix:
        filters.append(FileMetadata.mime_type.ilike(f"{mime_prefix.strip()}%"))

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
            pattern = f"%{search_term}%"
            search_filter = or_(
                FileMetadata.filename.ilike(pattern),
                User.email.ilike(pattern),
                User.username.ilike(pattern),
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
        filters.append(FileMetadata.filename.ilike(f"%{search_term}%"))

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
    starred_ids = _user_starred_ids(db, current_user.user_id)
    return _serialize_file(
        file,
        starred_ids=starred_ids,
        extra={
            "owner_id": str(file.owner_id),
            "owner_username": owner.username if owner else None,
            "owner_email": owner.email if owner else None,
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
        )
    )
    if file is None or not access_engine.can_access_file(
        db, user=current_user, file_id=file_id, required_role="editor"
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )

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
        )
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    now = datetime.now(timezone.utc)
    file.deleted_at = now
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
        )
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "Trashed file not found."},
        )
    file.deleted_at = None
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
        )
    )
    if file is None or (file.owner_id != current_user.user_id and current_user.role != "admin"):
        raise HTTPException(
            status_code=404,
            detail={"code": "FILE_NOT_FOUND", "message": "File not found."},
        )
    now = datetime.now(timezone.utc)
    if file.deleted_at is None:
        file.deleted_at = now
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
        )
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
        )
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
            FileVersion.version_number == file.current_version,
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
    heartbeat_cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=int(os.getenv("STORAGE_HEARTBEAT_TTL_SECONDS", "60"))
    )
    replicas = list(
        db.scalars(
            select(FileReplica)
            .join(StorageNode, StorageNode.node_id == FileReplica.node_id)
            .where(
                FileReplica.version_id == version.version_id,
                FileReplica.status == "VERIFIED",
                StorageNode.status == "healthy",
                StorageNode.last_heartbeat_at >= heartbeat_cutoff,
            )
            .order_by(FileReplica.checksum_verified_at, StorageNode.node_name)
        )
    )
    verified_content = None
    storage_failures: list[Exception] = []
    for replica in replicas:
        node = db.get(StorageNode, replica.node_id)
        if node is None:
            continue
        try:
            configured = storage.for_node(node)
        except ValueError as exc:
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
            )
            break
        except ChecksumMismatchError as exc:
            replica.status = "CORRUPT"
            replica.error_message = str(exc)
            storage_failures.append(exc)
            replication_engine.refresh_availability(db, file=file)
            db.commit()
        except (HTTPError, S3Error, OSError) as exc:
            distribution_engine.record_heartbeat(
                db,
                node_id=node.node_id,
                status="offline",
                latency_ms=None,
                used_bytes=None,
            )
            storage_failures.append(exc)
            replication_engine.refresh_availability(db, file=file)
            db.commit()

    if verified_content is None:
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
    db.commit()

    def content_stream():
        try:
            while chunk := verified_content.read(1024 * 1024):
                yield chunk
        finally:
            verified_content.close()

    return StreamingResponse(
        content_stream(),
        media_type=file.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(file.filename, safe='')}"
            )
        },
    )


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
