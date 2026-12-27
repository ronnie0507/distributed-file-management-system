import os
from functools import lru_cache
from pathlib import Path
from datetime import datetime, timedelta, timezone

from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...database.models import StorageNode
    from ...database.session import get_db
else:
    from database.models import StorageNode
    from database.session import get_db

from ..dependencies import get_storage_registry


router = APIRouter(prefix="/api", tags=["health"])


@lru_cache(maxsize=1)
def expected_heads() -> frozenset[str]:
    directory = Path(__file__).resolve().parents[2] / "migrations"
    return frozenset(ScriptDirectory(str(directory)).get_heads())


@router.get("/health")
@router.get("/health/live")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "backend",
    }


@router.get("/health/ready")
def readiness(db: Session = Depends(get_db)) -> dict:
    try:
        revisions = db.execute(text("SELECT version_num FROM alembic_version")).scalars()
        current = frozenset(revisions)
        compatible = bool(current) and current == expected_heads()
    except SQLAlchemyError:
        compatible = False
    if not compatible:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": "5"},
            detail={
                "code": "NOT_READY",
                "message": "The service is temporarily unavailable.",
            },
        )
    return {"status": "ready", "service": "backend"}


def observed_dependencies(db: Session = Depends(get_db)) -> tuple[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return "unavailable", "unknown"

    try:
        configured = {
            (node.node_name, node.node_address)
            for node in get_storage_registry().configured_nodes
        }
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=int(os.getenv("STORAGE_HEARTBEAT_TTL_SECONDS", "60"))
        )
        required = int(os.getenv("STORAGE_REPLICATION_FACTOR", "3"))
        heartbeats = db.execute(
            select(StorageNode.node_name, StorageNode.node_address)
            .where(StorageNode.status == "healthy", StorageNode.last_heartbeat_at >= cutoff)
        )
        healthy = sum((name, address) in configured for name, address in heartbeats)
        storage = "healthy" if required > 0 and healthy >= required else "degraded"
    except (RuntimeError, ValueError, SQLAlchemyError):
        storage = "unknown"
    return "healthy", storage


@router.get("/health/dependencies", include_in_schema=False)
async def dependency_health(
    request: Request,
    response: Response,
    observed: tuple[str, str] = Depends(observed_dependencies),
) -> dict:
    database, storage = observed
    redis_status = "unknown"
    ping = getattr(getattr(request.app.state, "rate_limiter", None), "ping", None)
    if ping is not None:
        try:
            redis_status = "healthy" if await ping() else "unavailable"
        except (RedisError, OSError, TimeoutError):
            redis_status = "unavailable"
    dependencies = {
        "metadata_database": database,
        "admission_store": redis_status,
        "storage_heartbeats": storage,
    }
    if database == "unavailable":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        response.headers["Retry-After"] = "5"
        overall = "unavailable"
    else:
        all_healthy = all(value == "healthy" for value in dependencies.values())
        overall = "healthy" if all_healthy else "degraded"
    return {"status": overall, "dependencies": dependencies}
