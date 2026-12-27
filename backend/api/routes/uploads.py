import hashlib
import os
import tempfile
from datetime import datetime, timezone
from typing import Annotated, BinaryIO, cast
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from minio.error import S3Error
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from urllib3.exceptions import HTTPError

if __package__ == "backend.api.routes":
    from ..dependencies import get_current_user, get_storage_registry
    from ...database.models import FileMetadata, FileVersion, Folder, UploadSession, User
    from ...database.session import get_db
    from ...engines.access import access_engine
    from ...engines.distribution import InsufficientHealthyNodesError, distribution_engine
    from ...engines.files import ChecksumMismatchError, FileEngine, MAX_RESUMABLE_UPLOAD_BYTES
    from ...engines.metadata import metadata_engine
    from ...engines.storage import StorageRegistry
    from ...engines.uploads import PART_SIZE, destination_key, part_key, upload_node, verify_staged_part
else:
    from api.dependencies import get_current_user, get_storage_registry
    from database.models import FileMetadata, FileVersion, Folder, UploadSession, User
    from database.session import get_db
    from engines.access import access_engine
    from engines.distribution import InsufficientHealthyNodesError, distribution_engine
    from engines.files import ChecksumMismatchError, FileEngine, MAX_RESUMABLE_UPLOAD_BYTES
    from engines.metadata import metadata_engine
    from engines.storage import StorageRegistry
    from engines.uploads import PART_SIZE, destination_key, part_key, upload_node, verify_staged_part

from .files import FileSummary, publish_version

router = APIRouter(prefix="/api/uploads", tags=["uploads"])
Database = Annotated[Session, Depends(get_db)]
Actor = Annotated[User, Depends(get_current_user)]
Storage = Annotated[StorageRegistry, Depends(get_storage_registry)]


class StartUpload(BaseModel):
    upload_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=MAX_RESUMABLE_UPLOAD_BYTES)
    mime_type: str = Field(default="application/octet-stream", max_length=255, pattern=r"^[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+$")
    folder_id: UUID | None = None
    target_file_id: UUID | None = None
    expected_version: int | None = Field(default=None, ge=1)


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


def commit_upload(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        raise HTTPException(
            503,
            detail={
                "code": "UPLOAD_COMMIT_UNKNOWN",
                "message": "Upload progress could not be confirmed. Retry with the same upload ID.",
            },
            headers={"Retry-After": "1"},
        ) from exc


def state(upload: UploadSession) -> dict:
    return {
        "upload_id": upload.upload_id,
        "state": upload.state,
        "part_size": PART_SIZE,
        "next_part": len(upload.part_checksums),
    }


def get_upload(db: Session, user: User, upload_id: UUID, *, lock: bool = False) -> UploadSession:
    query = select(UploadSession).where(
        UploadSession.upload_id == upload_id, UploadSession.owner_id == user.user_id
    )
    upload = db.scalar(query.with_for_update() if lock else query)
    if upload is None:
        raise fail(404, "UPLOAD_NOT_FOUND", "Upload session not found.")
    return upload


def check_folder(db: Session, user: User, folder_id: UUID | None) -> None:
    if folder_id is not None and db.scalar(
        select(Folder.folder_id).where(
            Folder.folder_id == folder_id,
            Folder.owner_id == user.user_id,
            Folder.deleted_at.is_(None),
        ).with_for_update()
    ) is None:
        raise fail(404, "FOLDER_NOT_FOUND", "Destination folder not found.")


def target_file(db: Session, user: User, file_id: UUID, expected: int | None) -> FileMetadata:
    file = db.scalar(select(FileMetadata).where(
        FileMetadata.file_id == file_id, FileMetadata.deleted_at.is_(None),
        FileMetadata.purged_at.is_(None),
    ).with_for_update())
    if file is None or not access_engine.can_access_file(db, user=user, file_id=file_id, required_role="editor"):
        raise fail(404, "FILE_NOT_FOUND", "File not found.")
    if file.current_version != expected:
        raise fail(409, "VERSION_CONFLICT", "The current version changed. Reload and try again.")
    return file


@router.post("")
def start_upload(payload: StartUpload, db: Database, user: Actor, storage: Storage) -> dict:
    try:
        filename = FileEngine.sanitize_filename(payload.filename)
    except ValueError as exc:
        raise fail(400, "INVALID_FILENAME", str(exc)) from exc
    attributes = payload.model_dump()
    attributes.update(filename=filename, owner_id=user.user_id)
    existing = db.get(UploadSession, payload.upload_id)
    if existing is None:
        existing_file = db.get(FileMetadata, payload.upload_id)
        # A private existing file is invisible under RLS. Never reuse its object prefix.
        if existing_file is None and db.get_bind().dialect.name == "postgresql" and db.scalar(
            text("SELECT public.dfms_file_exists(:id)"), {"id": payload.upload_id},
        ):
            raise fail(404, "UPLOAD_NOT_FOUND", "Upload session not found.")
        if existing_file is not None:
            if existing_file.owner_id != user.user_id:
                raise fail(404, "UPLOAD_NOT_FOUND", "Upload session not found.")
            raise fail(409, "UPLOAD_CONFLICT", "Choose a new upload ID.")
        if payload.target_file_id is not None:
            if payload.folder_id is not None:
                raise fail(400, "INVALID_TARGET", "A version upload uses the existing file's folder.")
            target_file(db, user, payload.target_file_id, payload.expected_version)
        elif payload.expected_version is not None:
            raise fail(400, "INVALID_TARGET", "An expected version requires a file.")
        check_folder(db, user, payload.folder_id)
        try:
            primary = distribution_engine.select_targets(
                db, file_id=payload.target_file_id or payload.upload_id,
                replica_count=1, file_size_bytes=payload.size_bytes,
            )[0]
            storage.for_node(primary)
        except (InsufficientHealthyNodesError, ValueError) as exc:
            raise fail(503, "UPLOAD_STORAGE_UNAVAILABLE", "No trusted upload node is available.") from exc
        if db.get_bind().dialect.name == "postgresql":
            db.execute(pg_insert(UploadSession).values(
                **attributes, node_id=primary.node_id, part_checksums=[], state="PENDING",
            ).on_conflict_do_nothing(index_elements=[UploadSession.upload_id]))
            existing = db.get(UploadSession, payload.upload_id)
        else:
            existing = UploadSession(**attributes, node_id=primary.node_id)
            db.add(existing)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                existing = db.get(UploadSession, payload.upload_id)
    if existing is None or existing.owner_id != user.user_id:
        raise fail(404, "UPLOAD_NOT_FOUND", "Upload session not found.")
    if any(getattr(existing, key) != value for key, value in attributes.items()):
        raise fail(409, "UPLOAD_CONFLICT", "This upload ID belongs to a different request.")
    commit_upload(db)
    return state(existing)


@router.get("/{upload_id}")
def upload_status(upload_id: UUID, db: Database, user: Actor) -> dict:
    return state(get_upload(db, user, upload_id))


@router.put("/{upload_id}/parts/{index}")
def put_part(
    upload_id: UUID, index: int, db: Database, user: Actor, storage: Storage,
    part: UploadFile = File(...),
) -> dict:
    upload = get_upload(db, user, upload_id, lock=True)
    expected_size = min(PART_SIZE, upload.size_bytes - index * PART_SIZE)
    if upload.state != "PENDING" or index < 0 or index > len(upload.part_checksums) or expected_size <= 0:
        raise fail(409, "INVALID_UPLOAD_PART", "This part is outside the current upload sequence.")
    if upload.target_file_id is not None:
        target_file(db, user, upload.target_file_id, upload.expected_version)
    if part.size != expected_size:
        raise fail(400, "INVALID_PART_SIZE", "The part size does not match the upload.")
    digest = hashlib.sha256(part.file.read(expected_size + 1)).hexdigest()
    acknowledged = index < len(upload.part_checksums)
    if acknowledged and upload.part_checksums[index] != digest:
        raise fail(409, "PART_CONFLICT", "This part was already uploaded with different content.")
    try:
        config = upload_node(db, storage, upload)
        if acknowledged and verify_staged_part(config, upload, index, digest):
            return state(upload)
        part.file.seek(0)
        config.object_store.put_object(
            bucket=config.bucket, object_key=part_key(upload, index),
            data=cast(BinaryIO, part.file), size_bytes=expected_size,
            content_type="application/octet-stream", checksum=digest,
        )
        if not verify_staged_part(config, upload, index, digest):
            raise ChecksumMismatchError("The staged part failed integrity verification.")
    except (HTTPError, S3Error, OSError, ValueError) as exc:
        raise fail(503, "UPLOAD_STORAGE_UNAVAILABLE", "The part could not be stored. Retry the upload.") from exc
    if not acknowledged:
        upload.part_checksums = [*upload.part_checksums, digest]
    upload.updated_at = datetime.now(timezone.utc)
    commit_upload(db)
    return state(upload)


@router.post("/{upload_id}/complete")
def complete_upload(upload_id: UUID, request: Request, db: Database, user: Actor, storage: Storage) -> FileSummary:
    upload = get_upload(db, user, upload_id, lock=True)
    file_id = upload.target_file_id or upload.upload_id
    if upload.state in {"COMMITTED", "COMPLETE"}:
        result = db.get(FileMetadata, file_id)
        if result is None or not access_engine.can_access_file(db, user=user, file_id=file_id, required_role="viewer"):
            raise fail(404, "FILE_NOT_FOUND", "File not found.")
        return FileSummary.model_validate(result)
    if upload.state != "PENDING" or len(upload.part_checksums) * PART_SIZE < upload.size_bytes:
        raise fail(409, "UPLOAD_INCOMPLETE", "Upload all parts before completing the file.")
    file = None
    if upload.target_file_id is not None:
        file = target_file(db, user, upload.target_file_id, upload.expected_version)
    else:
        check_folder(db, user, upload.folder_id)
    version_number = file.current_version + 1 if file is not None else 1
    try:
        config = upload_node(db, storage, upload)
        engine = FileEngine(config.object_store, bucket=config.bucket, max_file_size_bytes=upload.size_bytes)
        with tempfile.TemporaryFile(mode="w+b") as spool:
            for index, expected in enumerate(upload.part_checksums):
                if not verify_staged_part(config, upload, index, expected, destination=cast(BinaryIO, spool)):
                    raise HTTPException(
                        409,
                        detail={
                            "code": "UPLOAD_PART_REPAIR_REQUIRED",
                            "message": f"Upload part {index + 1} must be sent again.",
                        },
                        headers={"X-Upload-Repair-Part": str(index)},
                    )
            spool.seek(0)
            stored = engine.store_content(
                file_id=file_id, version_number=version_number, source=spool,
                content_type=upload.mime_type, destination_key=destination_key(upload),
            )
    except (HTTPError, S3Error, OSError, ValueError) as exc:
        raise fail(503, "UPLOAD_NOT_VERIFIED", "The upload could not be verified. Retry or start a fresh upload.") from exc

    if file is None:
        file = metadata_engine.register_file(
            db, file_id=file_id, owner_id=user.user_id, filename=upload.filename,
            checksum=stored.checksum, file_size=stored.size_bytes, mime_type=upload.mime_type,
        )
        file.folder_id = upload.folder_id
        file.replication_factor = int(os.getenv("STORAGE_REPLICATION_FACTOR", "3"))
        version = db.scalar(select(FileVersion).where(
            FileVersion.file_id == file_id, FileVersion.version_number == version_number,
        ))
        if version is None:
            raise RuntimeError("Initial version was not persisted")
    else:
        version = FileVersion(
            file_id=file_id, version_number=version_number, checksum=stored.checksum,
            file_size=stored.size_bytes, created_by=user.user_id,
        )
        db.add(version)
        file.current_version = version_number
        file.checksum = stored.checksum
        file.file_size = stored.size_bytes
        # MIME is a file-level field in the existing schema. Preserve it across revisions.
    file.upload_state = "UPLOADED"
    publish_version(db, request, user, file, version, upload.node_id, stored, action="file_upload")
    upload.state = "COMMITTED"
    upload.updated_at = datetime.now(timezone.utc)
    commit_upload(db)
    return FileSummary.model_validate(file)


@router.delete("/{upload_id}", status_code=204)
def cancel_upload(upload_id: UUID, db: Database, user: Actor) -> Response:
    upload = get_upload(db, user, upload_id, lock=True)
    if upload.state == "PENDING":
        upload.state = "CANCELLED"
        upload.updated_at = datetime.now(timezone.utc)
        commit_upload(db)
    return Response(status_code=204)
