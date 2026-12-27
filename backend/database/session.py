import os
from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker


def read_only_recovery() -> bool:
    mode = os.getenv("DFMS_RECOVERY_MODE", "normal")
    if mode not in {"normal", "read-only"}:
        raise ValueError("DFMS_RECOVERY_MODE must be normal or read-only")
    return mode == "read-only"


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker[Session]:
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://fileadmin:change-me@localhost:5432/file_metadata",
    )
    engine_options: dict[str, object] = {"pool_pre_ping": True}
    url = make_url(database_url)
    if url.get_backend_name() == "postgresql":
        statement_timeout = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "30000"))
        lock_timeout = int(os.getenv("DB_LOCK_TIMEOUT_MS", "5000"))
        connect_timeout = int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "5"))
        pool_timeout = int(os.getenv("DB_POOL_TIMEOUT_SECONDS", "5"))
        pool_size = int(os.getenv("DB_POOL_SIZE", "10"))
        max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "10"))
        if min(statement_timeout, lock_timeout, connect_timeout, pool_timeout, pool_size) <= 0:
            raise ValueError("PostgreSQL timeouts and pool size must be positive")
        if max_overflow < 0:
            raise ValueError("DB_MAX_OVERFLOW cannot be negative")
        options = " ".join(url.normalized_query.get("options", ()))
        engine_options.update(
            {
                "pool_size": pool_size,
                "max_overflow": max_overflow,
                "pool_timeout": pool_timeout,
                "pool_recycle": int(os.getenv("DB_POOL_RECYCLE_SECONDS", "1800")),
                "connect_args": {
                    "connect_timeout": connect_timeout,
                    "options": (
                        f"{options} -c statement_timeout={statement_timeout} "
                        f"-c lock_timeout={lock_timeout}"
                    ).strip(),
                },
            }
        )
    engine = create_engine(url, **engine_options)
    if os.getenv("DFMS_REQUIRE_RLS", "false").lower() == "true":
        @event.listens_for(engine, "checkout")
        def require_rls(connection, record, proxy):
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT current_user = 'dfms_api' AND bool_and(row_security_active(t::regclass))
                    FROM unnest(ARRAY['public.files','public.folders','public.permissions',
                        'public.file_versions','public.file_replicas','public.upload_sessions',
                        'public.audit_logs','public.user_stars','public.legacy_upload_requests',
                        'public.replication_jobs','public.outbox_events']) AS t
                """)
                allowed = cursor.fetchone()[0]
            connection.rollback()
            if not allowed:
                raise RuntimeError("API database role must enforce workspace row security")
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def bind_actor(db: Session, user_id, session_id) -> None:
    """Set trusted request context locally, including transactions after commit."""
    if db.get_bind().dialect.name != "postgresql":
        return
    statement = text(
        "SELECT set_config('dfms.actor', :actor, true), "
        "set_config('dfms.session', :session, true)"
    )
    values = {"actor": str(user_id), "session": str(session_id)}
    db.execute(statement, values)

    @event.listens_for(db, "after_begin")
    def rebind(session, transaction, connection):
        if not transaction.nested:
            connection.execute(statement, values)


def get_db() -> Generator[Session, None, None]:
    db = _session_factory()()
    try:
        yield db
    finally:
        db.close()


def get_session_factory() -> sessionmaker[Session]:
    return _session_factory()
