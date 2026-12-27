"""Provision the restricted API login after applying migrations as database owner."""
import os

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url


def main():
    owner = make_url(os.environ["DATABASE_URL"])
    api = make_url(os.environ["DFMS_API_DATABASE_URL"])
    if (owner.host, owner.port, owner.database) != (api.host, api.port, api.database):
        raise ValueError("API and migration connections must target the same database")
    if api.username != "dfms_api" or not api.password or len(api.password) < 32:
        raise ValueError("Provide a dedicated dfms_api credential of at least 32 characters")
    with psycopg.connect(owner.set(drivername="postgresql").render_as_string(hide_password=False)) as conn:
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='dfms_api'").fetchone():
            verifier = conn.pgconn.encrypt_password(api.password.encode(), b"dfms_api", b"scram-sha-256")
            conn.execute(sql.SQL("CREATE ROLE dfms_api LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}").format(sql.Literal(verifier.decode())))
        elif conn.execute("""
            SELECT 1 FROM pg_roles WHERE rolname='dfms_api' AND
            (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication
             OR EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid))
        """).fetchone():
            raise RuntimeError("Refusing to use a privileged existing API role")
        conn.execute("GRANT USAGE ON SCHEMA public TO dfms_api")
        conn.execute("GRANT SELECT ON alembic_version TO dfms_api")
        conn.execute("""GRANT SELECT, INSERT, UPDATE ON users, refresh_sessions, folders,
            upload_sessions, legacy_upload_requests, file_versions, permissions, user_stars,
            file_replicas, replication_jobs, outbox_events, storage_nodes, node_health TO dfms_api""")
        conn.execute("GRANT SELECT, INSERT ON audit_logs, files TO dfms_api")
        conn.execute("GRANT DELETE ON permissions, user_stars TO dfms_api")
        columns = conn.execute("""SELECT attname FROM pg_attribute WHERE attrelid='public.files'::regclass
            AND attnum > 0 AND NOT attisdropped AND attname NOT IN ('file_id','owner_id')""")
        conn.execute(sql.SQL("GRANT UPDATE ({}) ON files TO dfms_api").format(
            sql.SQL(", ").join(sql.Identifier(name) for name, in columns)))
    with psycopg.connect(api.set(drivername="postgresql").render_as_string(hide_password=False)) as conn:
        if not conn.execute("SELECT row_security_active('public.files')").fetchone()[0]:
            raise RuntimeError("API login bypasses row security")


if __name__ == "__main__":
    main()
