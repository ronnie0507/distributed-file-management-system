"""Persist actor-scoped idempotency for the legacy upload endpoint."""

from alembic import op
import sqlalchemy as sa


revision = "0007_legacy_upload_requests"
down_revision = "0006_identity_and_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "legacy_upload_requests",
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("key_digest", sa.String(64), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("actor_id", "key_digest"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.file_id"], ondelete="SET NULL", deferrable=True, initially="DEFERRED",
        ),
    )
    op.create_index("idx_legacy_upload_requests_file_id", "legacy_upload_requests", ["file_id"])


def downgrade() -> None:
    op.drop_table("legacy_upload_requests")
