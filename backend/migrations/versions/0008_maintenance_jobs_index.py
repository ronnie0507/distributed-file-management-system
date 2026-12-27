"""Index bounded periodic maintenance by job type, version and state."""

from alembic import op


revision = "0008_maintenance_jobs_index"
down_revision = "0007_legacy_upload_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.create_index(
                "idx_replication_jobs_type_version_status", "replication_jobs",
                ["job_type", "version_id", "status"], postgresql_concurrently=True,
            )
    else:
        op.create_index(
            "idx_replication_jobs_type_version_status", "replication_jobs",
            ["job_type", "version_id", "status"],
        )


def downgrade() -> None:
    op.drop_index("idx_replication_jobs_type_version_status", table_name="replication_jobs")
