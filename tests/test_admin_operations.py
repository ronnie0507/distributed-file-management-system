from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.api.dependencies import get_current_user
from backend.api.routes import admin
from backend.database.base import Base
from backend.database.models import (
    FileMetadata, FileReplica, FileVersion, OutboxEvent, ReplicationJob, StorageNode, UploadSession, User,
)
from backend.database.session import get_db


@pytest.fixture
def operations_api():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(admin.router)

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    with TestClient(app) as client:
        yield app, client, engine
    engine.dispose()


def test_operations_requires_admin(operations_api):
    app, client, _ = operations_api
    assert client.get("/api/admin/operations").status_code == 401

    app.dependency_overrides[get_current_user] = lambda: User(role="viewer")
    assert client.get("/api/admin/operations").status_code == 403


def test_operations_aggregates_current_work(operations_api, monkeypatch):
    app, client, engine = operations_api
    app.dependency_overrides[get_current_user] = lambda: User(role="admin")
    now = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(admin, "datetime", FixedClock)
    earlier = now - timedelta(minutes=5)
    later = now + timedelta(minutes=10)
    owner_id, node_id, file_id, version_id, job_id = (uuid4() for _ in range(5))
    checksum = "1" * 64
    expired = OutboxEvent(job_id=job_id, event_key="expired", status="PUBLISHING",
                          available_at=earlier, locked_until=earlier)
    pending = OutboxEvent(job_id=job_id, event_key="due", status="PENDING",
                          available_at=now - timedelta(seconds=30))
    with Session(engine) as db:
        db.add_all([
            User(user_id=owner_id, username="owner", email="owner@example.com", password_hash="unused"),
            StorageNode(node_id=node_id, node_name="test", node_address="storage:9000"),
            FileMetadata(file_id=file_id, owner_id=owner_id, filename="example.txt", checksum=checksum, file_size=1),
            FileVersion(version_id=version_id, file_id=file_id, version_number=1,
                        checksum=checksum, file_size=1, created_by=owner_id),
            ReplicationJob(job_id=job_id, file_id=file_id, version_id=version_id,
                           target_count=1, idempotency_key="pending", status="PENDING"),
            FileReplica(file_id=file_id, version_id=version_id, node_id=node_id,
                        object_key="object", checksum=checksum, status="CORRUPT"),
            expired,
            pending,
            OutboxEvent(job_id=job_id, event_key="future", status="PENDING", available_at=later),
            OutboxEvent(job_id=job_id, event_key="claimed", status="PUBLISHING",
                        available_at=earlier, locked_until=later),
        ])
        db.add_all([
            ReplicationJob(file_id=file_id, version_id=version_id, target_count=1,
                           idempotency_key=state, status=state)
            for state in ("PROCESSING", "RETRY", "DEAD", "COMPLETED")
        ] + [
            UploadSession(upload_id=uuid4(), owner_id=owner_id, node_id=node_id, filename="upload.txt",
                          mime_type="text/plain", size_bytes=1, state=state)
            for state in ("PENDING", "COMMITTED")
        ])
        db.commit()

        response = client.get("/api/admin/operations")
        assert response.status_code == 200
        assert response.json() == {
            "outbox_waiting": 4,
            "outbox_oldest_due_lag_seconds": 300,
            "replication_jobs_retrying": 1,
            "replication_jobs_dead": 1,
            "replication_jobs_active": 3,
            "corrupt_replicas": 1,
            "pending_uploads": 1,
        }

        expired.status = "PUBLISHED"
        pending.status = "PUBLISHED"
        db.commit()
        no_due_work = client.get("/api/admin/operations").json()
        assert no_due_work["outbox_waiting"] == 2
        assert no_due_work["outbox_oldest_due_lag_seconds"] is None


def test_integrity_report_lists_unmapped_versions_but_excludes_purges(operations_api):
    app, client, engine = operations_api
    url = "/api/admin/integrity"
    assert client.get(url).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: User(role="viewer")
    assert client.get(url).status_code == 403
    app.dependency_overrides[get_current_user] = lambda: User(role="admin")
    now = datetime.now(timezone.utc)
    owner = uuid4()
    with Session(engine) as db:
        for index in range(4):
            fid, vid = uuid4(), uuid4()
            db.add(FileMetadata(file_id=fid, owner_id=owner, filename=str(index),
                checksum="a"*64, file_size=1, replication_factor=1,
                deleted_at=now if index >= 2 else None, purged_at=now if index == 3 else None))
            db.add(FileVersion(file_id=fid, version_id=vid, version_number=1,
                checksum="a"*64, file_size=1, created_by=owner))
            if index in (0, 1):
                db.add(FileReplica(file_id=fid, version_id=vid, node_id=uuid4(), object_key=str(index),
                    checksum="a"*64, status="VERIFIED" if index == 0 else "MISSING"))
        db.commit()
    rows = client.get(url).json()
    assert [(x["filename"], x["damaged"], x["in_trash"]) for x in rows] == [
        ("1", 1, False), ("2", 0, True)]
    assert client.get(url + "?limit=1&offset=1").json() == rows[1:]
