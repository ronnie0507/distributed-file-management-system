import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

from backend.database.models import FileMetadata
from test_workspace_api import _req, workspace_env  # noqa: F401


def test_private_file_folder_and_upload_ids_are_owner_scoped(workspace_env: dict) -> None:
    async def exercise() -> None:
        alice = workspace_env["tokens"]["alice"]
        bob = workspace_env["tokens"]["bob"]
        parent = await _req("POST", "/api/folders", alice, json={"name": "Alice private"})
        assert parent.status_code == 201
        folder_id = parent.json()["folder_id"]
        file_created = await _req(
            "POST", "/api/files/upload", alice, data={"folder_id": folder_id},
            files={"file": ("private.txt", b"private", "text/plain")},
        )
        assert file_created.status_code == 201
        file_id = file_created.json()["file_id"]
        file_path = f"/api/files/{file_id}"
        upload_id = str(uuid4())
        upload_path = f"/api/uploads/{upload_id}"
        payload = {"upload_id": upload_id, "filename": "pending.txt", "size_bytes": 3}
        pending = await _req("POST", "/api/uploads", alice, json=payload)
        assert pending.status_code == 200

        cases = [
            ("GET", file_path, {}),
            ("GET", file_path + "/download", {}),
            ("GET", file_path + "/versions", {}),
            ("PATCH", file_path, {"json": {"filename": "changed.txt"}}),
            ("DELETE", file_path, {}),
            ("GET", file_path + "/permissions", {}),
            ("PATCH", f"/api/folders/{folder_id}", {"json": {"name": "changed"}}),
            ("DELETE", f"/api/folders/{folder_id}", {}),
            ("POST", "/api/folders", {"json": {"name": "Child", "parent_id": folder_id}}),
            ("GET", upload_path, {}),
            ("DELETE", upload_path, {}),
            ("POST", upload_path + "/complete", {}),
            ("PUT", upload_path + "/parts/0", {"files": {"part": ("part", b"new")}}),
            ("POST", "/api/uploads", {"json": payload}),
            ("POST", "/api/uploads", {"json": {**payload, "upload_id": file_id}}),
            ("POST", "/api/uploads", {"json": {**payload, "upload_id": str(uuid4()), "folder_id": folder_id}}),
        ]
        for method, path, kwargs in cases:
            denied = await _req(method, path, bob, **kwargs)
            assert denied.status_code == 404, (method, path, denied.text)

        folder_listing = await _req("GET", f"/api/folders?parent_id={folder_id}", bob)
        assert folder_listing.json() == {"items": [], "breadcrumbs": []}
        assert (await _req("GET", file_path, alice)).json()["filename"] == "private.txt"
        untouched = await _req("GET", upload_path, alice)
        assert untouched.json()["state"] == "PENDING"
        assert untouched.json()["next_part"] == 0

    asyncio.run(exercise())


def test_sharing_respects_current_permissions_on_each_upload_part(workspace_env: dict) -> None:
    async def exercise() -> None:
        alice = workspace_env["tokens"]["alice"]
        bob = workspace_env["tokens"]["bob"]
        created = await _req("POST", "/api/files/upload", alice, files={"file": ("report.txt", b"original")})
        assert created.status_code == 201
        file_id = created.json()["file_id"]
        file_path = f"/api/files/{file_id}"
        permission_path = file_path + "/permissions"
        grant = await _req("POST", permission_path, alice, json={"email": "bob@example.com", "role": "viewer"})
        assert grant.status_code == 201
        bob_id = grant.json()["user_id"]

        assert (await _req("GET", file_path + "/download", bob)).content == b"original"
        assert (await _req("PATCH", file_path, bob, json={"filename": "changed.txt"})).status_code == 404
        payload = {
            "upload_id": str(uuid4()), "filename": "report.txt", "size_bytes": 3,
            "target_file_id": file_id, "expected_version": 1,
        }
        assert (await _req("POST", "/api/uploads", bob, json=payload)).status_code == 404

        editor = await _req("POST", permission_path, alice, json={"email": "bob@example.com", "role": "editor"})
        assert editor.status_code == 201
        assert (await _req("POST", "/api/uploads", bob, json=payload)).status_code == 200
        upload_path = f"/api/uploads/{payload['upload_id']}"
        part = {"part": ("part", b"new")}
        assert (await _req("PUT", upload_path + "/parts/0", bob, files=part)).status_code == 200

        revoked = await _req("DELETE", f"{permission_path}/{bob_id}", alice)
        assert revoked.status_code == 204
        assert (await _req("PUT", upload_path + "/parts/0", bob, files=part)).status_code == 404
        assert (await _req("POST", upload_path + "/complete", bob)).status_code == 404
        assert (await _req("GET", file_path + "/download", alice)).content == b"original"

        with workspace_env["session_factory"]() as db:
            db.get(FileMetadata, UUID(file_id)).purged_at = datetime.now(timezone.utc)
            db.commit()
        assert (await _req("GET", file_path + "/versions", alice)).status_code == 404

    asyncio.run(exercise())
