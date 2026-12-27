from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from backend.api.rate_limit import RateDecision
from backend.api.routes import health
from backend.database.base import Base
from backend.database.models import StorageNode
from backend.database.session import get_db
from backend.main import app


class BrokenDatabase:
    def execute(self, _statement):
        raise PoolTimeoutError("private connection information")


class BrokenRedis:
    async def ping(self):
        raise RedisConnectionError("private connection information")


def test_readiness_requires_the_deployed_migration_heads(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with Session(engine) as db:
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
        client = TestClient(app)
        assert client.get("/api/health/ready").status_code == 503
        db.rollback()
        db.execute(text("CREATE TABLE alembic_version (version_num TEXT PRIMARY KEY)"))
        db.execute(text("INSERT INTO alembic_version VALUES ('outdated')"))
        assert client.get("/api/health/ready").status_code == 503
        assert client.get("/api/health/live").status_code == 200
        db.execute(text("DELETE FROM alembic_version"))
        for head in health.expected_heads():
            db.execute(text("INSERT INTO alembic_version VALUES (:head)"), {"head": head})
        assert client.get("/api/health/ready").status_code == 200
    engine.dispose()


def test_metadata_outage_preserves_liveness_and_fails_readiness(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: BrokenDatabase())
    monkeypatch.setattr(app.state, "rate_limiter", BrokenRedis(), raising=False)

    client = TestClient(app)
    assert client.get("/api/health/live").status_code == 200
    ready = client.get("/api/health/ready")
    assert ready.status_code == 503
    assert ready.headers["Retry-After"] == "5"
    assert "private" not in ready.text

    dependencies = client.get("/api/health/dependencies")
    assert dependencies.status_code == 503
    assert dependencies.json() == {
        "status": "unavailable",
        "dependencies": {
            "metadata_database": "unavailable",
            "admission_store": "unavailable",
            "storage_heartbeats": "unknown",
        },
    }


def test_dependency_health_ignores_stale_and_untrusted_heartbeats(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("STORAGE_REPLICATION_FACTOR", "2")
    monkeypatch.setenv("STORAGE_HEARTBEAT_TTL_SECONDS", "60")
    monkeypatch.setattr(health, "get_storage_registry", lambda: SimpleNamespace(
        configured_nodes=[SimpleNamespace(node_name=name, node_address=f"{name}:9000")
                          for name in ("one", "two")],
    ))
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        db.add_all([
            StorageNode(node_name="one", node_address="one:9000", status="healthy", last_heartbeat_at=now),
            StorageNode(node_name="two", node_address="two:9000", status="healthy", last_heartbeat_at=now - timedelta(minutes=5)),
            StorageNode(node_name="three", node_address="three:9000", status="healthy", last_heartbeat_at=now),
        ])
        db.commit()
        assert health.observed_dependencies(db) == ("healthy", "degraded")
        db.query(StorageNode).filter_by(node_name="two").update({"last_heartbeat_at": now})
        assert health.observed_dependencies(db) == ("healthy", "healthy")
    engine.dispose()


def test_database_failure_on_normal_api_path_provides_safe_retry_hint(monkeypatch):
    class AllowAdmission:
        async def admit(self, *_args, **_kwargs):
            return RateDecision()

    def connect_failed():
        raise OperationalError("SELECT private", None, OSError("private host information"))

    monkeypatch.setitem(app.dependency_overrides, get_db, connect_failed)
    monkeypatch.setattr(app.state, "rate_limiter", AllowAdmission(), raising=False)
    response = TestClient(app).get("/api/auth/me")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert response.json()["error"]["code"] == "SERVICE_TEMPORARILY_UNAVAILABLE"
    assert "private" not in response.text
