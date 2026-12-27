import asyncio
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.rate_limit import (
    AdmissionMiddleware,
    RateDecision,
    RedisRateLimiter,
    UploadByteCharge,
    rate_policy,
)
from backend.engines.access import access_engine


@pytest.fixture
def upload_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "upload-byte-admission-test-key-of-32-bytes")
    monkeypatch.setenv("DFMS_RECOVERY_MODE", "normal")
    app = FastAPI()
    app.add_middleware(AdmissionMiddleware)

    @app.post("/api/files/upload")
    @app.post("/api/uploads/upload-id/complete")
    @app.put("/api/uploads/upload-id/parts/0")
    def upload():
        return {"ok": True}

    user_id = uuid4()
    token = access_engine.create_access_token(user_id, session_id=uuid4())
    return app, user_id, {"Authorization": f"Bearer {token}"}


def test_enabled_budget_requires_length_and_distinguishes_permanent_and_temporary_rejections(
    upload_api, monkeypatch,
):
    monkeypatch.setenv("UPLOAD_USER_BYTE_CAPACITY", "10")
    monkeypatch.setenv("UPLOAD_USER_BYTE_REFILL_SECONDS", "90")
    app, user_id, headers = upload_api
    charges = []

    class Limiter:
        async def admit(self, policy, *, client_ip, user_id, byte_charge=None):
            charges.append((policy.name, user_id, byte_charge))
            if byte_charge and len(charges) <= 5:
                return RateDecision(retry_after=17, byte_limited=True)
            return RateDecision()

    app.state.rate_limiter = Limiter()
    with TestClient(app) as client:
        too_large = client.post("/api/files/upload", content=b"X" * 11, headers=headers)
        assert too_large.status_code == 413
        assert "retry-after" not in too_large.headers
        assert too_large.json()["error"]["code"] == "UPLOAD_BYTE_CAPACITY_EXCEEDED"
        chunked = client.post("/api/files/upload", content=iter([b"X"]), headers=headers)
        assert chunked.status_code == 411
        assert chunked.json()["error"]["code"] == "UPLOAD_LENGTH_REQUIRED"
        assert charges == []

        for _ in range(5):
            budget_exhausted = client.post("/api/files/upload", content=b"X" * 3, headers=headers)
            assert budget_exhausted.status_code == 429
            assert budget_exhausted.headers["retry-after"] == "17"
            assert budget_exhausted.json()["error"]["code"] == "UPLOAD_BYTE_RATE_EXCEEDED"
        assert charges == [("upload", user_id, UploadByteCharge(10, 90, 3))] * 5

        part = client.put("/api/uploads/upload-id/parts/0", content=b"ab", headers=headers)
        assert part.status_code == 200
        assert charges[-1] == ("upload-transfer", user_id, UploadByteCharge(10, 90, 2))
        assert client.post("/api/uploads/upload-id/complete", headers=headers).status_code == 200
        assert charges[-1] == ("upload-transfer", user_id, None)


def test_disabled_budget_preserves_upload_with_streamed_length_and_existing_limiter(upload_api, monkeypatch):
    monkeypatch.setenv("UPLOAD_USER_BYTE_CAPACITY", "0")
    app, _, headers = upload_api

    class ExistingLimiter:
        async def admit(self, policy, *, client_ip, user_id):
            return RateDecision()

    app.state.rate_limiter = ExistingLimiter()
    with TestClient(app) as client:
        assert client.post("/api/files/upload", content=iter([b"X"]), headers=headers).status_code == 200


def test_redis_reserves_the_same_subject_byte_bucket_for_both_upload_paths():
    calls = []

    class FakeRedis:
        def register_script(self, _script):
            async def reserve(*, keys, args):
                calls.append((keys, args))
                return [4, 0, 1]

            return reserve

    user_id = uuid4()
    limiter = RedisRateLimiter(FakeRedis())
    charge = UploadByteCharge(100, 60, 40)
    for method, path in [("POST", "/api/files/upload"), ("PUT", "/api/uploads/id/parts/0")]:
        policy = rate_policy(method, path)
        decision = asyncio.run(limiter.admit(policy, client_ip=None, user_id=user_id, byte_charge=charge))
        assert decision == RateDecision(4, False, True)
    assert [keys[-1] for keys, _ in calls] == [f"dfms:rate:v2:{{upload-ingress}}:bytes:{user_id}"] * 2
    for keys, args in calls:
        assert all("{upload-ingress}" in key for key in keys)
        assert args[-3:] == [100, 60_000, 40]
