"""Add folders, user_stars, permission expiry, and file purge/folder columns.

Revision ID: 0004_phase7_workspace_features
Revises: 0003_phase6_auth_sessions
"""

from alembic import op
import sqlalchemy as sa


revision = "0004_phase7_workspace_features"
down_revision = "0003_phase6_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "folders",
        sa.Column("folder_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["folders.folder_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("folder_id"),
    )
    op.create_index(
        "idx_folders_owner_parent",
        "folders",
        ["owner_id", "parent_id"],
    )

    op.add_column("files", sa.Column("folder_id", sa.Uuid(), nullable=True))
    op.add_column(
        "files",
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_files_folder_id",
        "files",
        "folders",
        ["folder_id"],
        ["folder_id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_files_folder_id", "files", ["folder_id"])

    op.create_table(
        "user_stars",
        sa.Column("star_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.file_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("star_id"),
        sa.UniqueConstraint("user_id", "file_id", name="uq_user_star_user_file"),
    )
    op.create_index("idx_user_stars_user_id", "user_stars", ["user_id"])

    op.add_column(
        "permissions",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("permissions", "expires_at")
    op.drop_index("idx_user_stars_user_id", table_name="user_stars")
    op.drop_table("user_stars")
    op.drop_index("idx_files_folder_id", table_name="files")
    op.drop_constraint("fk_files_folder_id", "files", type_="foreignkey")
    op.drop_column("files", "purged_at")
    op.drop_column("files", "folder_id")
    op.drop_index("idx_folders_owner_parent", table_name="folders")
    op.drop_table("folders")
