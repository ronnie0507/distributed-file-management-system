"""Persist upload progress independently of visible file metadata."""

from alembic import op
import sqlalchemy as sa

revision = "0005_resumable_uploads"
down_revision = "0004_phase7_workspace_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("suspended_at", sa.DateTime(timezone=True)))
    op.create_table(
        "upload_sessions",
        sa.Column("upload_id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("node_id", sa.Uuid(), sa.ForeignKey("storage_nodes.node_id"), nullable=False),
        sa.Column("folder_id", sa.Uuid(), sa.ForeignKey("folders.folder_id")),
        sa.Column("target_file_id", sa.Uuid(), sa.ForeignKey("files.file_id")),
        sa.Column("expected_version", sa.Integer()),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("part_checksums", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("size_bytes > 0", name="upload_sessions_size_check"),
    )
    op.create_index("idx_upload_sessions_cleanup", "upload_sessions", ["state", "updated_at"])


def downgrade() -> None:
    op.drop_table("upload_sessions")
    op.drop_column("users", "suspended_at")
