import asyncio
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.responses import StreamingResponse
from redis.exceptions import ConnectionError as RedisConnectionError

from backend.api import rate_limit
from backend.api.rate_limit import (
    AdmissionCircuitOpen,
    AdmissionMiddleware,
    RateDecision,
    RedisRateLimiter,
    _ip_bucket,
    rate_policy,
)
from backend.engines.access import access_engine


class RecordingLimiter:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    async def admit(self, policy, *, client_ip, user_id):
        self.calls.append((policy.name, client_ip, user_id))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def make_app(outcome=RateDecision()):
    app = FastAPI()
    app.state.rate_limiter = RecordingLimiter(outcome)
    app.add_middleware(AdmissionMiddleware)

    @app.post("/api/folders")
    @app.get("/api/health/live")
    def ok():
        return {"ok": True}

    return app


@pytest.mark.parametrize(
    ("outcome", "status_code", "retry_after", "code"),
    [
        (RateDecision(3), 429, "3", "RATE_LIMIT_EXCEEDED"),
        (RateDecision(1, global_limited=True), 503, "1", "RATE_CAPACITY_EXHAUSTED"),
        (RedisConnectionError("internal host"), 503, "5", "RATE_LIMIT_UNAVAILABLE"),
    ],
)
def test_admission_failure_headers_and_independent_health(outcome, status_code, retry_after, code):
    app = make_app(outcome)
    with TestClient(app) as client:
        response = client.post("/api/folders")
        assert response.status_code == status_code
        assert response.headers["retry-after"] == retry_after
        assert response.json()["error"]["code"] == code
        assert "internal host" not in response.text
        assert client.get("/api/health/live").status_code == 200
        assert len(app.state.rate_limiter.calls) == 1


def test_verified_subject_and_untrusted_forwarded_header(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "unit-test-jwt-key-long-enough-for-hs256")
    monkeypatch.delenv("DFMS_TRUST_X_REAL_IP", raising=False)
    app = make_app()
    user_id = uuid4()
    credential = access_engine.create_access_token(user_id, session_id=uuid4())
    with TestClient(app) as client:
        assert client.post("/api/folders", headers={
            "Authorization": f"Bearer {credential}", "X-Real-IP": "203.0.113.1",
        }).status_code == 200
        assert client.post("/api/folders", headers={
            "Authorization": f"Bearer {credential}invalid", "X-Real-IP": "203.0.113.2",
        }).status_code == 200
    first, second = app.state.rate_limiter.calls
    assert first == ("metadata-write", "testclient", user_id)
    assert second == ("metadata-write", "testclient", None)


def test_gateway_can_opt_in_to_overwritten_client_ip(monkeypatch):
    monkeypatch.setenv("DFMS_TRUST_X_REAL_IP", "true")
    app = make_app()
    with TestClient(app) as client:
        assert client.post("/api/folders", headers={"X-Real-IP": "203.0.113.1"}).status_code == 200
    assert app.state.rate_limiter.calls == [("metadata-write", "203.0.113.1", None)]


def test_rate_classes_are_bounded_and_ip_keys_are_normalized():
    assert rate_policy("POST", "/api/nodes").name == "admin-api"
    assert rate_policy("POST", "/api/files/id/versions/2/restore").transfer == "upload"
    assert rate_policy("PUT", "/api/uploads/id/parts/2").transfer == "upload"
    assert rate_policy("GET", "/api/files/id/download/").transfer == "download"
    assert rate_policy("GET", "/api/health/dependencies") is None
    assert _ip_bucket("203.0.113.1") == _ip_bucket("::ffff:203.0.113.1")
    assert _ip_bucket("2001:db8::1") == _ip_bucket("2001:db8::2")
    assert _ip_bucket("2001:db8:0:1::1") != _ip_bucket("2001:db8::1")
    assert _ip_bucket("::1") == _ip_bucket("::2")
    assert _ip_bucket("not an address") == "unknown"


def test_recovery_mode_allows_reads_and_login_but_blocks_application_writes(monkeypatch):
    monkeypatch.setenv("DFMS_RECOVERY_MODE", "read-only")
    app = make_app()

    @app.get("/api/folders")
    @app.post("/api/auth/login")
    def available():
        return {"ok": True}

    with TestClient(app) as client:
        response = client.post("/api/folders")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "RECOVERY_READ_ONLY"
        assert app.state.rate_limiter.calls == []
        assert client.get("/api/folders").status_code == 200
        assert client.post("/api/auth/login").status_code == 200


def test_admission_circuit_allows_one_recovery_probe(monkeypatch):
    now = 10.0
    monkeypatch.setattr(rate_limit, "monotonic", lambda: now)

    async def exercise():
        probe_started = asyncio.Event()
        finish_probe = asyncio.Event()
        attempts = 0

        class Redis:
            def register_script(self, _script):
                async def reserve(**_kwargs):
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        raise RedisConnectionError("unavailable")
                    if attempts == 2:
                        probe_started.set()
                        await finish_probe.wait()
                    return [0, 0]

                return reserve

        limiter = RedisRateLimiter(Redis(), cooldown=2)

        async def admit():
            return await limiter.admit(rate_policy("GET", "/api/files"), client_ip=None, user_id=None)

        with pytest.raises(RedisConnectionError):
            await admit()
        with pytest.raises(AdmissionCircuitOpen):
            await admit()
        assert attempts == 1

        nonlocal now
        now += 3
        probe = asyncio.create_task(admit())
        await probe_started.wait()
        with pytest.raises(AdmissionCircuitOpen):
            await admit()
        finish_probe.set()
        assert await probe == RateDecision()
        assert await admit() == RateDecision()
        assert attempts == 3

    asyncio.run(exercise())


def test_redis_reserves_route_peer_and_subject_in_one_operation():
    class FakeRedis:
        def register_script(self, script):
            self.keys = []

            async def reserve(*, keys, args):
                self.keys.append((keys, args))
                return [2, 1]

            return reserve

    redis = FakeRedis()
    limiter = RedisRateLimiter(redis)
    policy = rate_policy("POST", "/api/folders")
    user_id = uuid4()
    assert asyncio.run(limiter.admit(policy, client_ip="192.0.2.1", user_id=user_id)) == RateDecision(2, True)
    [(keys, args)] = redis.keys
    assert keys == [
        "dfms:rate:v2:{metadata-write}:global",
        f"dfms:rate:v2:{{metadata-write}}:ip:{_ip_bucket('192.0.2.1')}",
        f"dfms:rate:v2:{{metadata-write}}:user:{user_id}",
    ]
    assert args == [60_000, 1200, 240, 60]


def test_download_slots_remain_reserved_until_stream_finishes():
    async def run():
        app = make_app()
        streams_started = asyncio.Event()
        release_streams = asyncio.Event()
        started = 0

        @app.get("/api/files/{file_id}/download")
        def download(file_id: str):
            async def data():
                nonlocal started
                started += 1
                if started == 8:
                    streams_started.set()
                yield b"initial"
                await release_streams.wait()
                yield b" remainder"

            return StreamingResponse(data())

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app") as client:
            downloads = [asyncio.create_task(client.get(f"/api/files/{i}/download")) for i in range(8)]
            try:
                await asyncio.wait_for(streams_started.wait(), timeout=5)
                overflow = await client.get("/api/files/overflow/download")
                assert overflow.status_code == 503
                assert overflow.json()["error"]["code"] == "TRANSFER_CAPACITY_EXHAUSTED"
                assert (await client.post("/api/folders")).status_code == 200
            finally:
                release_streams.set()
                responses = await asyncio.gather(*downloads)
            assert all(response.content == b"initial remainder" for response in responses)
            assert (await client.get("/api/files/after/download")).status_code == 200

    asyncio.run(run())
