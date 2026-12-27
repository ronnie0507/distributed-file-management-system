from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.routes import admin, nodes
from backend.database.base import Base
from backend.database.models import User
from backend.database.session import get_db
from backend.engines.access import access_engine


@pytest.fixture
def admin_client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-at-least-32-characters-long")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def test_db():
        with sessions() as db:
            yield db

    def create_account(role):
        with sessions() as db:
            user_id = uuid4()
            user = User(
                user_id=user_id, username=str(user_id),
                email=f"{user_id}@example.com", password_hash="unused", role=role,
            )
            db.add(user)
            db.flush()
            session, _ = access_engine.create_refresh_session(db, user_id=user_id)
            token = access_engine.create_access_token(user_id, session_id=session.session_id)
            db.commit()
        return user_id, {"Authorization": f"Bearer {token}"}

    app = FastAPI()
    app.dependency_overrides[get_db] = test_db
    app.include_router(admin.router)
    app.include_router(nodes.router)
    try:
        with TestClient(app) as client:
            yield client, sessions, create_account
    finally:
        engine.dispose()


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/admin/operations", None),
    ("GET", "/api/admin/users", None),
    ("PATCH", f"/api/admin/users/{uuid4()}", {"role": "editor"}),
    ("GET", "/api/nodes/health", None),
    ("POST", "/api/nodes", {"node_name": "test", "node_address": "test:9000"}),
    ("POST", f"/api/nodes/{uuid4()}/heartbeat", {"status": "healthy"}),
    ("GET", "/api/nodes/replication-jobs", None),
    ("POST", f"/api/nodes/replication-jobs/{uuid4()}/retry", None),
])
def test_admin_and_node_routes_reject_anonymous_and_regular_users(admin_client, method, path, body):
    client, _, create_account = admin_client
    _, headers = create_account("viewer")

    anonymous = client.request(method, path, json=body)
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"
    denied = client.request(method, path, json=body, headers=headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "FORBIDDEN"


def test_existing_admin_token_loses_access_after_database_role_is_revoked(admin_client):
    client, sessions, create_account = admin_client
    user_id, headers = create_account("admin")
    assert client.get("/api/admin/users", headers=headers).status_code == 200
    assert client.get("/api/nodes/health", headers=headers).status_code == 200

    with sessions() as db:
        user = db.get(User, user_id)
        user.role = "manager"
        db.commit()

    assert client.get("/api/admin/users", headers=headers).status_code == 403
    assert client.get("/api/nodes/health", headers=headers).status_code == 403
