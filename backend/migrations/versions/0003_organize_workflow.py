"""Add user tags, richer annotation audit facts, and persisted Organize batches.

All additions are application-owned catalog state.  No media source table or
filesystem operation is altered by this migration.
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_organize_workflow"
down_revision = "0002_generation_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("annotation_events") as batch_op:
        batch_op.add_column(sa.Column("action", sa.String(length=16), nullable=False, server_default=sa.text("'edit'")))
        batch_op.add_column(sa.Column("undone_revision", sa.Integer(), nullable=True))

    op.create_table(
        "generation_user_tags",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("kind IN ('style', 'mood', 'issue')", name="ck_generation_user_tag_kind"),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("generation_id", "kind", "value", name="uq_generation_user_tag"),
    )
    op.create_index(
        "uq_generation_user_primary_style",
        "generation_user_tags",
        ["generation_id"],
        unique=True,
        sqlite_where=sa.text("is_primary = 1"),
    )
    op.create_table(
        "organize_batches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("requested_size", sa.Integer(), nullable=False),
        sa.Column("filters", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("mode IN ('discovery', 'cleanup', 'rediscovery', 'balanced', 'focused')", name="ck_organize_batch_mode"),
        sa.CheckConstraint("requested_size >= 5 AND requested_size <= 15", name="ck_organize_batch_size"),
        sa.CheckConstraint("status IN ('active', 'completed')", name="ck_organize_batch_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "organize_batch_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("organize_batch_id", sa.String(length=36), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("position >= 0", name="ck_organize_batch_item_position"),
        sa.CheckConstraint("state IN ('pending', 'completed', 'skipped')", name="ck_organize_batch_item_state"),
        sa.ForeignKeyConstraint(["organize_batch_id"], ["organize_batches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organize_batch_id", "generation_id", name="uq_organize_batch_generation"),
        sa.UniqueConstraint("organize_batch_id", "position", name="uq_organize_batch_position"),
    )


def downgrade() -> None:
    op.drop_table("organize_batch_items")
    op.drop_table("organize_batches")
    op.drop_index("uq_generation_user_primary_style", table_name="generation_user_tags")
    op.drop_table("generation_user_tags")
    with op.batch_alter_table("annotation_events") as batch_op:
        batch_op.drop_column("undone_revision")
        batch_op.drop_column("action")
