import asyncio
from collections.abc import Generator
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from google.auth.exceptions import TransportError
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
    FirebaseVerificationUnavailableError,
)
from backend.engines import firebase_auth as firebase_auth_engine
import backend.api.routes.auth as auth_routes
from backend.api.rate_limit import RateDecision
import backend.main as main_module
from backend.main import app


class AllowAllRateLimiter:
    async def admit(self, _policy, *, client_ip, user_id) -> RateDecision:
        return RateDecision()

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


def test_firebase_token_verifies_without_admin_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = "test-firebase-project"
    monkeypatch.setattr(
        firebase_auth_engine,
        "_ensure_firebase_app",
        lambda: SimpleNamespace(project_id=project_id),
    )
    monkeypatch.setattr(firebase_auth_engine, "_HAS_SERVICE_CREDENTIALS", False)
    verify_token = MagicMock(
        return_value={
            "sub": "firebase-user-id",
            "iss": f"https://securetoken.google.com/{project_id}",
            "email": "user@example.com",
            "email_verified": True,
        }
    )
    monkeypatch.setattr(
        firebase_auth_engine.google_id_token,
        "verify_token",
        verify_token,
    )

    identity = firebase_auth_engine.verify_firebase_id_token("test-id-token")

    assert identity == FirebaseIdentity(
        uid="firebase-user-id",
        email="user@example.com",
        email_verified=True,
    )
    assert verify_token.call_args.kwargs["audience"] == project_id
    assert verify_token.call_args.kwargs["certs_url"].endswith(
        "securetoken@system.gserviceaccount.com"
    )


def test_firebase_admin_credentials_keep_revocation_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_stub = SimpleNamespace(project_id="test-project")
    monkeypatch.setattr(firebase_auth_engine, "_ensure_firebase_app", lambda: app_stub)
    monkeypatch.setattr(firebase_auth_engine, "_HAS_SERVICE_CREDENTIALS", True)
    verify_token = MagicMock(
        return_value={
            "uid": "firebase-user-id",
            "email": "user@example.com",
            "email_verified": True,
        }
    )
    monkeypatch.setattr(
        firebase_auth_engine.firebase_auth,
        "verify_id_token",
        verify_token,
    )

    identity = firebase_auth_engine.verify_firebase_id_token("test-id-token")

    assert identity.uid == "firebase-user-id"
    verify_token.assert_called_once_with(
        "test-id-token",
        app=app_stub,
        check_revoked=True,
    )


def test_firebase_token_with_wrong_issuer_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        firebase_auth_engine,
        "_ensure_firebase_app",
        lambda: SimpleNamespace(project_id="test-project"),
    )
    monkeypatch.setattr(firebase_auth_engine, "_HAS_SERVICE_CREDENTIALS", False)
    monkeypatch.setattr(
        firebase_auth_engine.google_id_token,
        "verify_token",
        lambda *_args, **_kwargs: {
            "sub": "firebase-user-id",
            "iss": "https://securetoken.google.com/another-project",
        },
    )

    with pytest.raises(FirebaseTokenInvalidError, match="invalid identity claims"):
        firebase_auth_engine.verify_firebase_id_token("test-id-token")


def test_firebase_public_key_fetch_failure_is_actionable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        firebase_auth_engine,
        "_ensure_firebase_app",
        lambda: SimpleNamespace(project_id="test-project"),
    )
    monkeypatch.setattr(firebase_auth_engine, "_HAS_SERVICE_CREDENTIALS", False)

    def _raise_transport_error(*_args, **_kwargs):
        raise TransportError("network unavailable")

    monkeypatch.setattr(
        firebase_auth_engine.google_id_token,
        "verify_token",
        _raise_transport_error,
    )

    with pytest.raises(FirebaseVerificationUnavailableError, match="temporarily unavailable"):
        firebase_auth_engine.verify_firebase_id_token("test-id-token")


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/auth/firebase", {"id_token": "some-token"}),
        (
            "/api/auth/firebase/register",
            {"id_token": "some-token", "username": "new_member"},
        ),
    ],
)
def test_firebase_auth_routes_return_503_when_verification_is_unavailable(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    payload: dict[str, str],
) -> None:
    def _raise_unavailable(_token: str):
        raise FirebaseVerificationUnavailableError(
            "Firebase token verification is temporarily unavailable."
        )

    monkeypatch.setattr(auth_routes, "verify_firebase_id_token", _raise_unavailable)

    async def _post():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, json=payload)

    response = asyncio.run(_post())

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "FIREBASE_VERIFICATION_UNAVAILABLE"


def test_firebase_register_unconfigured_returns_actionable_503(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_unconfigured(_token: str):
        raise FirebaseNotConfiguredError(
            "Configure GOOGLE_APPLICATION_CREDENTIALS with a service-account JSON file."
        )

    monkeypatch.setattr(auth_routes, "verify_firebase_id_token", _raise_unconfigured)

    async def _register():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                "/api/auth/firebase/register",
                json={"id_token": "some-token", "username": "new_member"},
            )

    response = asyncio.run(_register())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "FIREBASE_NOT_CONFIGURED"
    assert "GOOGLE_APPLICATION_CREDENTIALS" in response.json()["error"]["message"]


def test_firebase_register_creates_viewer_user(
    firebase_env: sessionmaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "admin@example.com")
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
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setattr(
        auth_routes,
        "verify_firebase_id_token",
        lambda _token: FirebaseIdentity(
            uid="fb-uid-fixed-admin",
            email="admin@example.com",
            email_verified=True,
        ),
    )

    resp = asyncio.run(_post_firebase("fixed-admin-token"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["email"] == "admin@example.com"
    assert body["user"]["role"] == "admin"


def test_firebase_admin_requires_verified_email_and_bound_uid(
    firebase_env: sessionmaker, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_routes, "verify_firebase_id_token",
        lambda token: FirebaseIdentity(uid=token, email="admin@dfms.local", email_verified=token != "unverified"),
    )
    assert asyncio.run(_post_firebase("unverified")).status_code == 403
    assert asyncio.run(_post_firebase("original")).status_code == 200
    assert asyncio.run(_post_firebase("other")).status_code == 403


def test_local_admin_bootstrap_is_scoped_and_binds_uid(firebase_env, monkeypatch):
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "local@example.com,other@example.com")
    monkeypatch.setenv("DFMS_LOCAL_ADMIN_EMAIL", "local@example.com")
    monkeypatch.setattr(
        auth_routes, "verify_firebase_id_token",
        lambda token: FirebaseIdentity(uid=token, email="other@example.com" if token == "other" else "local@example.com", email_verified=False),
    )
    monkeypatch.setenv("APP_ENV", "production")
    assert asyncio.run(_post_firebase("first")).status_code == 403
    monkeypatch.setenv("APP_ENV", "development")
    assert asyncio.run(_post_firebase("other")).status_code == 403
    assert asyncio.run(_post_firebase("first")).json()["user"]["role"] == "admin"
    assert asyncio.run(_post_firebase("first")).status_code == 200
    assert asyncio.run(_post_firebase("replacement")).status_code == 403


def test_recovery_preserves_firebase_links_and_roles(firebase_env, monkeypatch):
    monkeypatch.setenv("DFMS_RECOVERY_MODE", "read-only")
    monkeypatch.setattr(app, "middleware_stack", None)
    monkeypatch.setenv("DFMS_ADMIN_EMAILS", "new@example.com,user@dfms.local")
    monkeypatch.setattr(
        auth_routes, "verify_firebase_id_token",
        lambda email: FirebaseIdentity(uid="existing-uid", email=email, email_verified=True),
    )
    for email in ("new@example.com", "user@dfms.local"):
        response = asyncio.run(_post_firebase(email))
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "RECOVERY_READ_ONLY"
    with firebase_env() as db:
        assert db.query(User).count() == 2
        viewer = db.query(User).filter_by(role="viewer").one()
        assert viewer.firebase_uid is None
        viewer.firebase_uid = "existing-uid"
        db.commit()
    response = asyncio.run(_post_firebase("user@dfms.local"))
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "viewer"


@pytest.mark.parametrize("action", ["", "/register", "/reset"])
def test_password_gateway_keeps_provider_secrets_on_server(firebase_env, monkeypatch, action):
    monkeypatch.setenv("FIREBASE_API_KEY", "server-only-test-key")
    upstream = MagicMock()
    upstream.status = 200
    upstream.read.return_value = b'{"idToken":"provider-token","refreshToken":"private-refresh"}'
    connection = MagicMock()
    connection.getresponse.return_value = upstream
    monkeypatch.setattr(auth_routes.http.client, "HTTPSConnection", lambda *a, **kw: connection)
    email = "new@example.org" if action == "/register" else "user@dfms.local"
    verify = MagicMock(return_value=FirebaseIdentity(uid="verified", email=email, email_verified=True))
    monkeypatch.setattr(auth_routes, "verify_firebase_id_token", verify)

    async def submit():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            payload = {"email": "new@example.org" if action == "/register" else "user@example.org",
                       "password": "browser-password", "username": "newuser"}
            return await client.post("/api/auth/password" + action, json=payload)

    response = asyncio.run(submit())
    assert response.status_code == {"": 200, "/register": 201, "/reset": 204}[action]
    assert "server-only-test-key" in connection.request.call_args.args[1]
    if action != "/reset":
        verify.assert_called_once_with("provider-token")
        assert response.json()["access_token"]
        assert "Max-Age" not in response.headers["set-cookie"]
    for secret in ("server-only-test-key", "provider-token", "private-refresh", "browser-password"):
        assert secret not in response.text + str(response.headers)

    upstream.status = 403
    upstream.read.return_value = b'{"error":{"message":"server-only-test-key"}}'
    failure = asyncio.run(submit())
    assert failure.status_code == 503
    assert "server-only-test-key" not in failure.text
