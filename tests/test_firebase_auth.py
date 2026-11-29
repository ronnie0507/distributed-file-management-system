import asyncio
from collections.abc import Generator
import sys
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Guard against environments where pycryptodome's native _cpuid_c.pyd cannot load
# when importing minio transitively via backend.api.dependencies.
try:
    import minio as _minio  # noqa: F401
except OSError:
    _minio_mock = MagicMock()
    _minio_mock.__path__ = []
    sys.modules.setdefault("minio", _minio_mock)
    sys.modules.setdefault("minio.error", MagicMock())

from backend.database.base import Base
from backend.database.models import AuditLog, User
from backend.database.session import get_db
from backend.engines.access import access_engine
from backend.engines.firebase_auth import (
    FirebaseIdentity,
    FirebaseNotConfiguredError,
    FirebaseTokenInvalidError,
)
import backend.api.routes.auth as auth_routes
import backend.main as main_module
from backend.main import app


class AllowAllRateLimiter:
    async def allow(self, _key: str, *, limit: int, window_seconds: int) -> bool:
        return True

    async def aclose(self) -> None:
        return None


@pytest.fixture
def firebase_env(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[sessionmaker, None, None]:
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-that-is-at-least-32-chars")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setattr(
        main_module,
        "create_rate_limiter",
        lambda: AllowAllRateLimiter(),
    )
    app.state.rate_limiter = AllowAllRateLimiter()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, expire_on_commit=False)

    with test_session() as db:
        db.add(
            User(
                username="regular_user",
                email="user@dfms.local",
                password_hash=access_engine.hash_password("StrongPassword123!"),
                role="viewer",
            )
        )
        db.add(
            User(
                username="admin_user",
                email="admin@dfms.local",
                password_hash=access_engine.hash_password("StrongAdminPass123!"),
                role="admin",
            )
        )
        db.commit()

    def override_get_db():
        with test_session() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    yield test_session
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


async def _post_firebase(id_token: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/auth/firebase", json={"id_token": id_token})


async def _get_me(access_token: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )


def test_firebase_login_regular_user_returns_viewer_role(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-user",
            email="user@dfms.local",
            email_verified=True,
        ),
    )

    resp = asyncio.run(_post_firebase("valid-user-token"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["email"] == "user@dfms.local"
    assert body["user"]["role"] == "viewer"
    assert body["access_token"]
    assert "dfms_refresh" in resp.cookies

    me_resp = asyncio.run(_get_me(body["access_token"]))
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == "viewer"


def test_firebase_login_admin_user_returns_admin_role(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-admin",
            email="admin@dfms.local",
            email_verified=True,
        ),
    )

    resp = asyncio.run(_post_firebase("valid-admin-token"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["role"] == "admin"
    assert body["access_token"]


def test_firebase_login_unauthorized_account_denied(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-unknown",
            email="outsider@dfms.local",
            email_verified=True,
        ),
    )

    resp = asyncio.run(_post_firebase("valid-outsider-token"))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACCOUNT_NOT_AUTHORIZED"

    with firebase_env() as db:
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "firebase_login_denied")
        )
        assert audit is not None


def test_firebase_login_invalid_token_returns_401(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_invalid(_token: str):
        raise FirebaseTokenInvalidError("invalid")

    monkeypatch.setattr(auth_routes, "verify_firebase_id_token", _raise_invalid)

    resp = asyncio.run(_post_firebase("expired-token"))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_FIREBASE_TOKEN"


def test_firebase_login_unconfigured_returns_503(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_unconfigured(_token: str):
        raise FirebaseNotConfiguredError("missing")

    monkeypatch.setattr(auth_routes, "verify_firebase_id_token", _raise_unconfigured)

    resp = asyncio.run(_post_firebase("some-token"))
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "FIREBASE_NOT_CONFIGURED"


def test_firebase_register_creates_viewer_user(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "rohanbaddur46@gmail.com")
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-new",
            email="newuser@dfms.local",
            email_verified=True,
        ),
    )

    async def _register():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                "/api/auth/firebase/register",
                json={"id_token": "new-token", "username": "new_member"},
            )

    resp = asyncio.run(_register())
    assert resp.status_code == 201
    body = resp.json()
    assert body["user"]["username"] == "new_member"
    assert body["user"]["email"] == "newuser@dfms.local"
    assert body["user"]["role"] == "viewer"
    assert body["access_token"]


def test_configured_admin_email_resolves_to_admin_role(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "rohanbaddur46@gmail.com")
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-fixed-admin",
            email="rohanbaddur46@gmail.com",
            email_verified=True,
        ),
    )

    resp = asyncio.run(_post_firebase("fixed-admin-token"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["email"] == "rohanbaddur46@gmail.com"
    assert body["user"]["role"] == "admin"
