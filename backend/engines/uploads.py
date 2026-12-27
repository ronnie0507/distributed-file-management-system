from datetime import datetime, timedelta, timezone
import hashlib
from math import ceil
import logging
from typing import BinaryIO

from minio.error import S3Error
from urllib3.exceptions import HTTPError

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

if __package__ == "backend.engines":
    from ..database.models import StorageNode, UploadSession
else:
    from database.models import StorageNode, UploadSession

from .storage import ConfiguredStorageNode, StorageRegistry


PART_SIZE = 8 * 1024 * 1024
UPLOAD_LIFETIME = timedelta(hours=24)


def part_key(upload: UploadSession, index: int) -> str:
    return f"upload-parts/{upload.upload_id}/{index}"


def destination_key(upload: UploadSession) -> str:
    return f"upload-versions/{upload.upload_id}"


def upload_node(db: Session, storage: StorageRegistry, upload: UploadSession) -> ConfiguredStorageNode:
    node = db.get(StorageNode, upload.node_id)
    if node is None:
        raise ValueError("Upload storage node no longer exists")
    return storage.for_node(node)


def verify_staged_part(
    config: ConfiguredStorageNode,
    upload: UploadSession,
    index: int,
    expected_checksum: str,
    *,
    destination: BinaryIO | None = None,
) -> bool:
    try:
        reader = config.object_store.get_object(
            bucket=config.bucket, object_key=part_key(upload, index),
        )
    except S3Error as exc:
        if exc.code == "NoSuchKey":
            return False
        raise
    expected_size = min(PART_SIZE, upload.size_bytes - index * PART_SIZE)
    digest = hashlib.sha256()
    remaining = expected_size
    try:
        while remaining:
            chunk = reader.read(min(remaining, 1024 * 1024))
            if not chunk or len(chunk) > remaining:
                return False
            remaining -= len(chunk)
            digest.update(chunk)
            if destination is not None:
                destination.write(chunk)
        return not reader.read(1) and digest.hexdigest() == expected_checksum
    finally:
        try:
            reader.close()
        finally:
            reader.release_conn()


def cleanup_upload(db: Session, storage: StorageRegistry) -> bool:
    now = datetime.now(timezone.utc)
    upload = db.scalar(
        select(UploadSession)
        .where(or_(
            UploadSession.state.in_(("COMMITTED", "CANCELLED")),
            (UploadSession.state == "PENDING") & (UploadSession.updated_at < now - UPLOAD_LIFETIME),
        ))
        .order_by(UploadSession.updated_at, UploadSession.upload_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if upload is None:
        return False

    try:
        config = upload_node(db, storage, upload)
        # Also remove a part whose object write succeeded before the database transaction failed.
        count = min(len(upload.part_checksums) + 1, ceil(upload.size_bytes / PART_SIZE))
        for index in range(count):
            config.object_store.remove_object(bucket=config.bucket, object_key=part_key(upload, index))
        if upload.state != "COMMITTED":
            config.object_store.remove_object(bucket=config.bucket, object_key=destination_key(upload))
    except (OSError, HTTPError, S3Error, ValueError):
        logging.getLogger(__name__).warning("Cleanup deferred for upload %s", upload.upload_id)
        if upload.state == "PENDING":
            upload.state = "CANCELLED"
        upload.updated_at = now
        db.commit()
        return False
    upload.state = "COMPLETE" if upload.state == "COMMITTED" else "EXPIRED"
    upload.updated_at = now
    db.commit()
    return True
