"""Add user-owned generation annotations and revision audit events.

Imported ``generation_types`` rows remain immutable source provenance.  The
override table is deliberately separate so a user can hide a seeded type
without deleting the playlist-derived observation that established it.
"""

from alembic import op
import sqlalchemy as sa


revision = "0002_generation_annotations"
down_revision = "0001_initial_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "generations",
        sa.Column("annotation_revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_table(
        "generation_type_overrides",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("type_value", sa.Integer(), nullable=False),
        sa.Column("included", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("type_value >= 0 AND type_value <= 5", name="ck_generation_type_override_value"),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("generation_id", "type_value", name="uq_generation_type_override"),
    )
    op.create_table(
        "annotation_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("before_state", sa.JSON(), nullable=False),
        sa.Column("after_state", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("generation_id", "revision", name="uq_annotation_event_generation_revision"),
    )


def downgrade() -> None:
    op.drop_table("annotation_events")
    op.drop_table("generation_type_overrides")
    with op.batch_alter_table("generations") as batch_op:
        batch_op.drop_column("annotation_revision")
