"""Restrict workspace rows to the authenticated API session on PostgreSQL."""

from alembic import op

revision = "0009_workspace_rls"
down_revision = "0008_maintenance_jobs_index"
branch_labels = None
depends_on = None

ACTOR = "(SELECT public.dfms_actor())"
ADMIN = f"EXISTS (SELECT 1 FROM public.users u WHERE u.user_id = {ACTOR} AND u.role = 'admin')"
OWNER = f"(owner_id = {ACTOR} OR {ADMIN})"
SHARE = "(deleted_at IS NULL AND purged_at IS NULL AND public.dfms_share(file_id, false))"
EDIT = SHARE.replace("false", "true")
TABLES = {
    "files": (f"{OWNER} OR {SHARE}", f"{OWNER} OR {EDIT}"),
    "folders": (OWNER, OWNER),
    "upload_sessions": (OWNER, OWNER),
    "legacy_upload_requests": (f"actor_id = {ACTOR}", f"actor_id = {ACTOR}"),
    "user_stars": (f"user_id = {ACTOR}", f"user_id = {ACTOR}"),
    "permissions": (
        f"user_id = {ACTOR} OR file_id IN (SELECT file_id FROM public.files WHERE {OWNER})",
        f"file_id IN (SELECT file_id FROM public.files WHERE {OWNER})",
    ),
    "audit_logs": (f"actor_user_id = {ACTOR} OR {ADMIN}", "true"),
    "outbox_events": (
        "job_id IN (SELECT job_id FROM public.replication_jobs)",
        "job_id IN (SELECT job_id FROM public.replication_jobs)",
    ),
}
for child in ("file_versions", "file_replicas", "replication_jobs"):
    TABLES[child] = (
        "file_id IN (SELECT file_id FROM public.files)",
        f"file_id IN (SELECT file_id FROM public.files WHERE {OWNER} OR {EDIT})",
    )


def upgrade():
    if op.get_context().dialect.name != "postgresql":
        return
    op.execute("""
        CREATE FUNCTION public.dfms_actor() RETURNS uuid
        LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
          SELECT s.user_id FROM public.refresh_sessions s JOIN public.users u USING (user_id)
          WHERE s.user_id = nullif(current_setting('dfms.actor', true), '')::uuid
            AND s.session_id = nullif(current_setting('dfms.session', true), '')::uuid
            AND s.revoked_at IS NULL AND s.expires_at > statement_timestamp()
            AND u.suspended_at IS NULL
        $$
    """)
    # Fixed paths and boolean-only results avoid recursive permissions/files policies.
    op.execute("""
        CREATE FUNCTION public.dfms_share(target uuid, editing boolean) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
          SELECT EXISTS (SELECT 1 FROM public.permissions p
            WHERE p.file_id = target AND p.user_id = public.dfms_actor()
            AND (p.expires_at IS NULL OR p.expires_at > statement_timestamp())
            AND (NOT editing OR p.role IN ('editor','owner')))
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.dfms_file_exists(target uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
          SELECT EXISTS (SELECT 1 FROM public.files WHERE file_id = target)
        $$
    """)
    for table, (read, write) in TABLES.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY workspace_read ON public.{table} FOR SELECT USING ({read})")
        insert = OWNER if table == "files" else write
        op.execute(f"CREATE POLICY workspace_insert ON public.{table} FOR INSERT WITH CHECK ({insert})")
        if table != "audit_logs":
            op.execute(f"CREATE POLICY workspace_update ON public.{table} FOR UPDATE USING ({write}) WITH CHECK ({write})")
        if table in ("permissions", "user_stars"):
            op.execute(f"CREATE POLICY workspace_delete ON public.{table} FOR DELETE USING ({write})")


def downgrade():
    if op.get_context().dialect.name != "postgresql":
        return
    for table in TABLES:
        for action in ("read", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS workspace_{action} ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION public.dfms_file_exists(uuid)")
    op.execute("DROP FUNCTION public.dfms_share(uuid, boolean)")
    op.execute("DROP FUNCTION public.dfms_actor()")
