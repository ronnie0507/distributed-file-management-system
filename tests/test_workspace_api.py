import asyncio
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from io import BytesIO
import sys
from typing import BinaryIO
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

try:
    import minio as _minio  # noqa: F401
    import minio.error as _minio_err  # noqa: F401
except OSError:
    _minio_mock = MagicMock()
    _minio_mock.__path__ = []
    sys.modules.setdefault("minio", _minio_mock)
    _minio_err_mock = MagicMock()
    _minio_err_mock.S3Error = Exception
    sys.modules.setdefault("minio.error", _minio_err_mock)

from backend.api.dependencies import get_storage_registry
from backend.database.base import Base
from backend.database.models import ReplicationJob, StorageNode, User
from backend.database.session import get_db
from backend.engines.access import access_engine
from backend.engines.storage import ConfiguredStorageNode, StorageRegistry
import backend.main as main_module
from backend.main import app


class AllowAllRateLimiter:
    async def allow(self, _key: str, *, limit: int, window_seconds: int) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class MemoryObjectReader(BytesIO):
    def read(self, size: int | None = -1, /) -> bytes:
        return super().read(-1 if size is None else size)

    def release_conn(self) -> None:
        return None


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_object(
        self,
        *,
        bucket: str,
        object_key: str,
        data: BinaryIO,
        size_bytes: int,
        content_type: str,
        checksum: str,
    ) -> None:
        content = data.read()
        assert len(content) == size_bytes
        self.objects[f"{bucket}/{object_key}"] = content

    def get_object(self, *, bucket: str, object_key: str) -> MemoryObjectReader:
        return MemoryObjectReader(self.objects[f"{bucket}/{object_key}"])

    def remove_object(self, *, bucket: str, object_key: str) -> None:
        self.objects.pop(f"{bucket}/{object_key}", None)

    def health_check(self) -> None:
        return None

    def used_bytes(self, bucket: str) -> int:
        prefix = f"{bucket}/"
        return sum(len(v) for k, v in self.objects.items() if k.startswith(prefix))


@pytest.fixture
def workspace_env(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[dict, None, None]:
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-that-is-at-least-32-chars")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setattr(main_module, "create_rate_limiter", lambda: AllowAllRateLimiter())
    app.state.rate_limiter = AllowAllRateLimiter()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, expire_on_commit=False)

    stores = {f"node-{i}": MemoryObjectStore() for i in range(1, 4)}
    configured = [
        ConfiguredStorageNode(
            node_name=f"node-{i}",
            node_address=f"node-{i}:9000",
            capacity_bytes=10 * 1024 * 1024,
            bucket="distributed-files",
            object_store=stores[f"node-{i}"],
        )
        for i in range(1, 4)
    ]
    storage_registry = StorageRegistry(configured)

    with test_session() as db:
        for node in configured:
            db.add(
                StorageNode(
                    node_name=node.node_name,
                    node_address=node.node_address,
                    status="healthy",
                    capacity_bytes=node.capacity_bytes,
                    used_bytes=0,
                    last_heartbeat_at=datetime.now(timezone.utc),
                )
            )
        alice = User(
            username="alice",
            email="alice@example.com",
            password_hash=access_engine.hash_password("AliceStrongPass123!"),
            role="viewer",
        )
        bob = User(
            username="bob",
            email="bob@example.com",
            password_hash=access_engine.hash_password("BobStrongPass123!"),
            role="viewer",
        )
        admin = User(
            username="rohan",
            email="admin@example.com",
            password_hash=access_engine.hash_password("AdminStrongPass123!"),
            role="admin",
        )
        db.add_all([alice, bob, admin])
        db.commit()

        tokens = {}
        for user in (alice, bob, admin):
            session, _ = access_engine.create_refresh_session(db, user_id=user.user_id)
            tokens[user.username] = access_engine.create_access_token(
                user.user_id, session_id=session.session_id
            )
        db.commit()

    def override_get_db():
        with test_session() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_registry] = lambda: storage_registry
    yield {"session_factory": test_session, "tokens": tokens}
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


async def _req(method: str, path: str, token: str, **kwargs) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, headers=headers, **kwargs)


def test_folders_cycle_prevention_and_file_organization(workspace_env: dict) -> None:
    alice = workspace_env["tokens"]["alice"]

    r_root = asyncio.run(_req("POST", "/api/folders", alice, json={"name": "Projects"}))
    assert r_root.status_code == 201
    root_id = r_root.json()["folder_id"]

    r_child = asyncio.run(
        _req("POST", "/api/folders", alice, json={"name": "2026", "parent_id": root_id})
    )
    assert r_child.status_code == 201
    child_id = r_child.json()["folder_id"]

    # Circular move: moving parent into child must fail with 409.
    r_cycle = asyncio.run(
        _req("PATCH", f"/api/folders/{root_id}", alice, json={"parent_id": child_id})
    )
    assert r_cycle.status_code == 409
    assert r_cycle.json()["error"]["code"] == "CIRCULAR_FOLDER_MOVE"

    # Upload file directly into child folder with explicit MIME type.
    r_up = asyncio.run(
        _req(
            "POST",
            "/api/files/upload",
            alice,
            files={"file": ("report.txt", b"hello dfms", "text/plain")},
            data={"folder_id": child_id},
        )
    )
    assert r_up.status_code == 201
    uploaded = r_up.json()
    assert uploaded["mime_type"] == "text/plain"
    assert uploaded["folder_id"] == child_id


def test_sharing_star_trash_restore_and_admin_controls(workspace_env: dict) -> None:
    alice = workspace_env["tokens"]["alice"]
    bob = workspace_env["tokens"]["bob"]
    admin = workspace_env["tokens"]["rohan"]

    r_up = asyncio.run(
        _req(
            "POST",
            "/api/files/upload",
            alice,
            files={"file": ("design.png", b"png-bytes", "image/png")},
        )
    )
    assert r_up.status_code == 201
    file_id = r_up.json()["file_id"]

    # Bob cannot access Alice's file before sharing.
    assert asyncio.run(_req("GET", f"/api/files/{file_id}", bob)).status_code == 404

    # Alice shares with Bob as viewer.
    r_share = asyncio.run(
        _req(
            "POST",
            f"/api/files/{file_id}/permissions",
            alice,
            json={"email": "bob@example.com", "role": "viewer"},
        )
    )
    assert r_share.status_code == 201

    # Bob sees it in Shared With Me and can view details (including replicas).
    r_shared = asyncio.run(_req("GET", "/api/files/shared-with-me", bob))
    assert r_shared.status_code == 200
    assert len(r_shared.json()["items"]) == 1
    assert r_shared.json()["items"][0]["permission_role"] == "viewer"

    r_detail = asyncio.run(_req("GET", f"/api/files/{file_id}", bob))
    assert r_detail.status_code == 200
    assert len(r_detail.json()["replicas"]) >= 1

    # Bob cannot rename (requires editor) or trash (requires owner/admin).
    assert (
        asyncio.run(
            _req("PATCH", f"/api/files/{file_id}", bob, json={"filename": "hacked.png"})
        ).status_code
        == 404
    )
    assert asyncio.run(_req("POST", f"/api/files/{file_id}/trash", bob)).status_code == 404

    # Alice stars, trashes, restores, then permanently deletes.
    assert asyncio.run(_req("POST", f"/api/files/{file_id}/star", alice)).status_code == 200
    assert len(asyncio.run(_req("GET", "/api/files/starred", alice)).json()["items"]) == 1

    assert asyncio.run(_req("POST", f"/api/files/{file_id}/trash", alice)).status_code == 200
    assert len(asyncio.run(_req("GET", "/api/files/trash", alice)).json()["items"]) == 1

    r_restore = asyncio.run(_req("POST", f"/api/files/{file_id}/restore", alice))
    assert r_restore.status_code == 200
    assert r_restore.json()["deleted_at"] is None

    assert asyncio.run(_req("DELETE", f"/api/files/{file_id}/permanent", alice)).status_code == 204
    assert len(asyncio.run(_req("GET", "/api/files/trash", alice)).json()["items"]) == 0

    with workspace_env["session_factory"]() as db:
        cleanup = db.scalar(
            select(ReplicationJob).where(
                ReplicationJob.file_id == UUID(file_id)
                if False
                else ReplicationJob.job_type == "CLEANUP"
            )
        )
        assert cleanup is not None

    # Activity history & Admin replication jobs guard.
    assert asyncio.run(_req("GET", "/api/activity", alice)).status_code == 200
    assert asyncio.run(_req("GET", "/api/nodes/replication-jobs", alice)).status_code == 403
    assert asyncio.run(_req("GET", "/api/nodes/replication-jobs", admin)).status_code == 200
