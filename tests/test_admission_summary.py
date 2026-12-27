import asyncio

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from backend.api.dependencies import get_current_user
from backend.api.rate_limit import AdmissionMiddleware, RateDecision
from backend.api.routes import admin
from backend.database.models import User
from backend.database.session import get_db


def test_admission_summary_requires_admin():
    app = FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[get_db] = lambda: None
    with TestClient(app) as client:
        assert client.get("/api/admin/admission").status_code == 401

        app.dependency_overrides[get_current_user] = lambda: User(role="viewer")
        assert client.get("/api/admin/admission").status_code == 403

        app.dependency_overrides[get_current_user] = lambda: User(role="admin")
        snapshot = client.get("/api/admin/admission")
        assert snapshot.status_code == 200
        assert snapshot.json()["transfer_slots"] == []


def test_admission_summary_shows_rejections_and_active_streams_without_extra_limiter_queries(monkeypatch):
    monkeypatch.setenv("DFMS_RECOVERY_MODE", "normal")
    monkeypatch.setenv("UPLOAD_USER_BYTE_CAPACITY", "0")

    async def run():
        calls = []
        started = asyncio.Event()
        release = asyncio.Event()

        class Limiter:
            async def admit(self, policy, *, client_ip, user_id):
                calls.append(policy.name)
                if policy.name == "metadata-read":
                    return RateDecision(retry_after=5)
                return RateDecision()

        app = FastAPI()
        app.add_middleware(AdmissionMiddleware)
        app.state.rate_limiter = Limiter()
        app.include_router(admin.router)
        app.dependency_overrides[get_current_user] = lambda: User(role="admin")

        @app.get("/api/files/demo/download")
        async def download():
            async def chunks():
                started.set()
                yield b"start"
                await release.wait()
                yield b"end"

            return StreamingResponse(chunks())

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app") as client:
            assert (await client.get("/api/files")).status_code == 429
            stream = asyncio.create_task(client.get("/api/files/demo/download"))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                response = await client.get("/api/admin/admission")
                assert response.status_code == 200
                snapshot = response.json()
                assert snapshot["scope"] == "process"
                counts = {
                    (row["policy"], row["outcome"]): row["count"] for row in snapshot["decisions"]
                }
                assert counts["metadata-read", "rate_limit_exceeded"] >= 1
                assert {"transfer": "download", "active": 1, "limit": 8} in snapshot["transfer_slots"]
                assert calls == ["metadata-read", "download", "admin-api"]
            finally:
                release.set()
                await stream
            finished = (await client.get("/api/admin/admission")).json()
            assert {"transfer": "download", "active": 0, "limit": 8} in finished["transfer_slots"]

    asyncio.run(run())
