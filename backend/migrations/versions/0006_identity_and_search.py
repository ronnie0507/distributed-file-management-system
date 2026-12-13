"""Bind identities and add a file edit clock and owner-scoped lookup indexes."""

from alembic import op
import sqlalchemy as sa

revision = "0006_identity_and_search"
down_revision = "0005_resumable_uploads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("firebase_uid", sa.String(128)))
    op.create_unique_constraint("uq_users_firebase_uid", "users", ["firebase_uid"])
    op.add_column("files", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.create_index("idx_files_owner_digest", "files", ["owner_id", "checksum"])
    op.create_index("idx_files_folder_created", "files", ["owner_id", "folder_id", "created_at"])
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX idx_files_name_search ON files USING gin (filename gin_trgm_ops)")


def downgrade() -> None:
    op.drop_index("idx_files_name_search", table_name="files")
    op.drop_index("idx_files_folder_created", table_name="files")
    op.drop_index("idx_files_owner_digest", table_name="files")
    op.drop_column("files", "revision")
    op.drop_constraint("uq_users_firebase_uid", "users", type_="unique")
    op.drop_column("users", "firebase_uid")
