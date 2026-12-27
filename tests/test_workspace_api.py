import asyncio
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from io import BytesIO
import sys
from typing import BinaryIO
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

try:
    import minio as _minio  # noqa: F401
    import minio.error as _minio_err  # noqa: F401
except OSError:
    class MockS3Error(Exception):
        def __init__(self, code, message, *_details):
            super().__init__(message)
            self.code = code

    _minio_mock = MagicMock()
    _minio_mock.__path__ = []
    sys.modules.setdefault("minio", _minio_mock)
    _minio_err_mock = MagicMock()
    _minio_err_mock.S3Error = MockS3Error
    sys.modules.setdefault("minio.error", _minio_err_mock)

from minio.error import S3Error

from backend.api.dependencies import get_storage_registry
from backend.database.base import Base
from backend.database.models import FileMetadata, OutboxEvent, ReplicationJob, StorageNode, User
from backend.database.session import get_db
from backend.engines.access import access_engine
from backend.engines.storage import ConfiguredStorageNode, StorageRegistry
from backend.api.rate_limit import RateDecision
import backend.main as main_module
from backend.main import app


class AllowAllRateLimiter:
    async def admit(self, _policy, *, client_ip, user_id) -> RateDecision:
        return RateDecision()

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
        content = self.objects.get(f"{bucket}/{object_key}")
        if content is None:
            raise S3Error("NoSuchKey", "Missing test object", None, None, None, MagicMock())
        return MemoryObjectReader(content)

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
    yield {"session_factory": test_session, "tokens": tokens, "storage": storage_registry, "stores": stores}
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

    assert asyncio.run(_req("POST", f"/api/files/{file_id}/star", bob)).status_code == 200
    bob_id = asyncio.run(_req("GET", "/api/auth/me", bob)).json()["user_id"]
    assert asyncio.run(_req("DELETE", f"/api/files/{file_id}/permissions/{bob_id}", alice)).status_code == 204
    assert asyncio.run(_req("GET", "/api/files/starred", bob)).json()["total"] == 0
    assert asyncio.run(_req("GET", f"/api/files/{file_id}/download", bob)).status_code == 404
    edit = {"filename": "plan.png", "expected_revision": r_detail.json()["revision"]}
    assert asyncio.run(_req("PATCH", f"/api/files/{file_id}", alice, json=edit)).status_code == 200
    assert asyncio.run(_req("PATCH", f"/api/files/{file_id}", alice, json=edit)).status_code == 409

    # Alice stars, trashes, restores, then permanently deletes.
    assert asyncio.run(_req("POST", f"/api/files/{file_id}/star", alice)).status_code == 200
    assert len(asyncio.run(_req("GET", "/api/files/starred", alice)).json()["items"]) == 1

    assert asyncio.run(_req("POST", f"/api/files/{file_id}/trash", alice)).status_code == 200
    assert len(asyncio.run(_req("GET", "/api/files/trash", alice)).json()["items"]) == 1

    r_restore = asyncio.run(_req("POST", f"/api/files/{file_id}/restore", alice))
    assert r_restore.status_code == 200
    assert r_restore.json()["deleted_at"] is None

    assert asyncio.run(_req("DELETE", f"/api/files/{file_id}/permanent", alice)).status_code == 409
    assert asyncio.run(_req("POST", f"/api/files/{file_id}/trash", alice)).status_code == 200
    assert asyncio.run(_req("DELETE", f"/api/files/{file_id}/permanent", alice)).status_code == 204
    assert len(asyncio.run(_req("GET", "/api/files/trash", alice)).json()["items"]) == 0

    with workspace_env["session_factory"]() as db:
        cleanup = db.scalar(
            select(ReplicationJob).where(
                ReplicationJob.file_id == UUID(file_id),
                ReplicationJob.job_type == "CLEANUP",
            )
        )
        assert cleanup is not None

    # Activity history & Admin replication jobs guard.
    assert asyncio.run(_req("GET", "/api/activity", alice)).status_code == 200
    assert asyncio.run(_req("GET", "/api/nodes/replication-jobs", alice)).status_code == 403
    assert asyncio.run(_req("GET", "/api/nodes/replication-jobs", admin)).status_code == 200


def test_resumable_upload_version_history_and_ranges(workspace_env: dict) -> None:
    from backend.engines.uploads import PART_SIZE, cleanup_upload

    async def exercise() -> None:
        alice, bob = (workspace_env["tokens"][name] for name in ("alice", "bob"))
        upload_id = str(uuid4())
        url = f"/api/uploads/{upload_id}"
        payload = {"upload_id": upload_id, "filename": "records.txt", "size_bytes": PART_SIZE + 3}
        assert (await _req("POST", "/api/uploads", alice, json=payload)).status_code == 200
        assert (await _req("GET", url, bob)).status_code == 404
        assert (await _req("POST", f"{url}/complete", alice)).status_code == 409
        first = {"part": ("part", b"a" * PART_SIZE)}
        assert (await _req("PUT", f"{url}/parts/0", alice, files=first)).json()["next_part"] == 1
        assert (await _req("POST", "/api/uploads", alice, json=payload)).json()["next_part"] == 1
        assert (await _req("PUT", f"{url}/parts/0", alice, files=first)).json()["next_part"] == 1
        assert (await _req("PUT", f"{url}/parts/1", alice, files={"part": ("part", b"end")})).status_code == 200
        response = await _req("POST", f"{url}/complete", alice)
        assert response.status_code == 200, response.text
        file_id = response.json()["file_id"]
        result = await _req("GET", f"/api/files/{file_id}/download", alice, headers={"Range": "bytes=-3"})
        assert result.status_code == 206 and result.content == b"end"
        assert result.headers["content-range"] == f"bytes {PART_SIZE}-{PART_SIZE + 2}/{PART_SIZE + 3}"
        assert (await _req("GET", f"/api/files/{file_id}/download", bob)).status_code == 404

        replacement = str(uuid4())
        payload = {
            "upload_id": replacement, "filename": "records.txt", "size_bytes": 3,
            "target_file_id": file_id, "expected_version": 1,
        }
        assert (await _req("POST", "/api/uploads", alice, json=payload)).status_code == 200
        assert (await _req("PUT", f"/api/uploads/{replacement}/parts/0", alice, files={"part": ("part", b"new")})).status_code == 200
        replaced = await _req("POST", f"/api/uploads/{replacement}/complete", alice)
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["current_version"] == 2
        assert (await _req("POST", "/api/uploads", alice, json={**payload, "upload_id": str(uuid4())})).status_code == 409
        restored = await _req("POST", f"/api/files/{file_id}/versions/1/restore", alice, json={"expected_version": 2})
        assert restored.status_code == 200, restored.text
        assert restored.json()["current_version"] == 3
        result = await _req("GET", f"/api/files/{file_id}/download?version_number=2", alice)
        assert result.content == b"new"
        assert (await _req("POST", f"{url}/complete", alice)).json()["file_id"] == file_id

        with workspace_env["session_factory"]() as db:
            assert cleanup_upload(db, workspace_env["storage"])
            assert cleanup_upload(db, workspace_env["storage"])
        assert not any("/upload-parts/" in key for store in workspace_env["stores"].values() for key in store.objects)
        result = await _req("GET", f"/api/files/{file_id}/download", alice, headers={"Range": "bytes=-3"})
        assert result.content == b"end"

    asyncio.run(exercise())


@pytest.mark.parametrize("missing", [False, True])
def test_resumable_upload_repairs_acknowledged_part(workspace_env: dict, missing: bool) -> None:
    async def exercise() -> None:
        actor = workspace_env["tokens"]["alice"]
        upload = str(uuid4())
        path = f"/api/uploads/{upload}"
        payload = {"upload_id": upload, "filename": "records.txt", "size_bytes": 3}
        part = {"part": ("part", b"one")}
        assert (await _req("POST", "/api/uploads", actor, json=payload)).status_code == 200
        assert (await _req("PUT", path + "/parts/0", actor, files=part)).json()["next_part"] == 1

        key = f"distributed-files/upload-parts/{upload}/0"
        store = next(s for s in workspace_env["stores"].values() if key in s.objects)
        if missing:
            del store.objects[key]
        else:
            store.objects[key] = b"bad"

        complete = await _req("POST", path + "/complete", actor)
        assert complete.status_code == 409
        assert complete.json()["error"]["code"] == "UPLOAD_PART_REPAIR_REQUIRED"
        assert complete.headers["X-Upload-Repair-Part"] == "0"
        with workspace_env["session_factory"]() as db:
            assert db.get(FileMetadata, UUID(upload)) is None

        changed = await _req("PUT", path + "/parts/0", actor, files={"part": ("part", b"two")})
        assert changed.status_code == 409
        assert (await _req("PUT", path + "/parts/0", actor, files=part)).json()["next_part"] == 1
        assert (await _req("POST", path + "/complete", actor)).status_code == 200
        download = await _req("GET", f"/api/files/{upload}/download", actor)
        assert download.content == b"one"

    asyncio.run(exercise())


@pytest.mark.parametrize("upload_kind", ["legacy", "keyed", "resumable"])
def test_upload_preserves_committed_content_when_commit_receipt_is_lost(
    workspace_env: dict, monkeypatch: pytest.MonkeyPatch, upload_kind: str,
) -> None:
    async def exercise() -> None:
        actor = workspace_env["tokens"]["alice"]
        upload = str(uuid4())
        complete_path = f"/api/uploads/{upload}/complete"
        if upload_kind == "resumable":
            payload = {"upload_id": upload, "filename": "receipt.txt", "size_bytes": 3}
            assert (await _req("POST", "/api/uploads", actor, json=payload)).status_code == 200
            part = {"part": ("part", b"one")}
            assert (await _req("PUT", f"/api/uploads/{upload}/parts/0", actor, files=part)).status_code == 200

        session_type = workspace_env["session_factory"].class_
        original_commit = session_type.commit
        headers = {"Idempotency-Key": "upload-receipt"} if upload_kind == "keyed" else {}
        legacy_kwargs = {"files": {"file": ("receipt.txt", b"one")}}

        def commit_then_lose_receipt(db):
            original_commit(db)
            raise OperationalError(None, None, OSError("database connection lost"))

        with monkeypatch.context() as patches:
            patches.setattr(session_type, "commit", commit_then_lose_receipt)
            if upload_kind == "resumable":
                response = await _req("POST", complete_path, actor)
            else:
                response = await _req(
                    "POST", "/api/files/upload", actor, headers=headers.copy(), **legacy_kwargs,
                )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "UPLOAD_COMMIT_UNKNOWN"

        if upload_kind == "resumable":
            replay = await _req("POST", complete_path, actor)
            assert replay.status_code == 200
            assert replay.json()["file_id"] == upload
        elif upload_kind == "keyed":
            assert response.headers["Retry-After"] == "1"
            replay = await _req("POST", "/api/files/upload", actor, headers=headers.copy(), **legacy_kwargs)
            assert replay.status_code == 201
            assert sum(len(store.objects) for store in workspace_env["stores"].values()) == 1

        with workspace_env["session_factory"]() as db:
            files = list(db.scalars(select(FileMetadata)))
            assert len(files) == 1
            file_id = files[0].file_id
            assert len(list(db.scalars(select(OutboxEvent)))) == 1
        download = await _req("GET", f"/api/files/{file_id}/download", actor)
        assert download.content == b"one"

    asyncio.run(exercise())


def test_legacy_upload_idempotency_is_scoped_to_actor_and_request(
    workspace_env: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def exercise() -> None:
        alice = workspace_env["tokens"]["alice"]
        bob = workspace_env["tokens"]["bob"]
        path = "/api/files/upload"
        headers = {"Idempotency-Key": "same-key"}
        file = {"file": ("report.txt", b"one", "text/plain")}
        folder = await _req("POST", "/api/folders", alice, json={"name": "Projects"})
        assert folder.status_code == 201

        invalid = await _req("POST", path, alice, headers={"Idempotency-Key": " "}, files=file)
        assert invalid.status_code == 400
        original = await _req("POST", path, alice, headers=headers.copy(), files=file)
        assert original.status_code == 201
        original_id = original.json()["file_id"]

        def reject_storage(*_args, **_kwargs):
            raise AssertionError("An idempotent replay must not write to storage.")

        with monkeypatch.context() as patches:
            patches.setattr(MemoryObjectStore, "put_object", reject_storage)
            replay = await _req("POST", path, alice, headers=headers.copy(), files=file)
            assert replay.status_code == 201
            assert replay.json()["file_id"] == original_id
            for different in [
                {"files": {"file": ("report.txt", b"two", "text/plain")}},
                {"files": {"file": ("other.txt", b"one", "text/plain")}},
                {"files": {"file": ("report.txt", b"one", "application/json")}},
                {"files": file, "data": {"folder_id": folder.json()["folder_id"]}},
            ]:
                conflict = await _req("POST", path, alice, headers=headers.copy(), **different)
                assert conflict.status_code == 409
                assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        independent = await _req("POST", path, bob, headers=headers.copy(), files=file)
        assert independent.status_code == 201
        assert independent.json()["file_id"] != original_id
        assert sum(len(store.objects) for store in workspace_env["stores"].values()) == 2

        trashed = await _req("DELETE", f"/api/files/{original_id}", alice)
        assert trashed.status_code == 204
        gone = await _req("POST", path, alice, headers=headers.copy(), files=file)
        assert gone.status_code == 410
        assert sum(len(store.objects) for store in workspace_env["stores"].values()) == 2

    asyncio.run(exercise())


def test_legacy_upload_cleans_storage_when_metadata_preparation_fails(
    workspace_env: dict, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.routes import files as file_routes

    def fail_before_commit(*_args, **_kwargs):
        raise OperationalError(None, None, OSError("database connection lost"))

    monkeypatch.setattr(file_routes, "publish_version", fail_before_commit)
    response = asyncio.run(_req(
        "POST", "/api/files/upload", workspace_env["tokens"]["alice"],
        files={"file": ("receipt.txt", b"one")},
    ))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "METADATA_UNAVAILABLE"
    with workspace_env["session_factory"]() as db:
        assert db.scalars(select(FileMetadata)).first() is None
        assert db.scalars(select(OutboxEvent)).first() is None
    assert all(not store.objects for store in workspace_env["stores"].values())


def test_admin_suspension_revokes_existing_access(workspace_env: dict) -> None:
    async def exercise() -> None:
        alice = workspace_env["tokens"]["alice"]
        admin = workspace_env["tokens"]["rohan"]
        assert (await _req("GET", "/api/admin/users", alice)).status_code == 403
        accounts = (await _req("GET", "/api/admin/users?q=alice", admin)).json()["items"]
        assert len(accounts) == 1 and "password_hash" not in accounts[0]
        user_id = accounts[0]["user_id"]
        response = await _req("PATCH", f"/api/admin/users/{user_id}", admin, json={"suspended": True})
        assert response.status_code == 200, response.text
        assert (await _req("GET", "/api/auth/me", alice)).status_code == 401
        assert (await _req("PATCH", f"/api/admin/users/{user_id}", admin, json={"suspended": False})).status_code == 200
        assert (await _req("GET", "/api/auth/me", alice)).status_code == 401

    asyncio.run(exercise())


def test_expiry_only_removes_abandoned_upload_data(workspace_env: dict) -> None:
    from backend.database.models import UploadSession
    from backend.engines.uploads import cleanup_upload

    actor = workspace_env["tokens"]["alice"]
    upload = uuid4()
    path = f"/api/uploads/{upload}"
    payload = {"upload_id": str(upload), "filename": "parts.txt", "size_bytes": 3}
    assert asyncio.run(_req("POST", "/api/uploads", actor, json=payload)).status_code == 200
    part = {"part": ("part", b"one")}
    assert asyncio.run(_req("PUT", path + "/parts/0", actor, files=part)).status_code == 200
    conflict = {"part": ("part", b"two")}
    assert asyncio.run(_req("PUT", path + "/parts/0", actor, files=conflict)).status_code == 409
    with workspace_env["session_factory"]() as db:
        assert not cleanup_upload(db, workspace_env["storage"])
        session = db.get(UploadSession, upload)
        session.updated_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
        assert cleanup_upload(db, workspace_env["storage"])
        assert session.state == "EXPIRED"
    assert all(not store.objects for store in workspace_env["stores"].values())
    assert asyncio.run(_req("POST", path + "/complete", actor)).status_code == 409
