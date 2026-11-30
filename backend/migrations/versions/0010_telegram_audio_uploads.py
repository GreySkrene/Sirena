"""Persist reusable Telegram audio file handles without retaining local paths."""

from alembic import op
import sqlalchemy as sa


revision = "0010_telegram_audio_uploads"
down_revision = "0009_telegram_interactions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_audio_uploads",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("asset_id", sa.String(length=36), nullable=False),
        sa.Column("telegram_file_id", sa.String(length=256), nullable=False),
        sa.Column("telegram_file_unique_id", sa.String(length=256), nullable=True),
        sa.Column("derived_size_bytes", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("derived_size_bytes > 0 AND derived_size_bytes <= 50000000", name="ck_telegram_audio_upload_size"),
        sa.ForeignKeyConstraint(["asset_id"], ["assets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("cache_key"),
        sa.UniqueConstraint("telegram_file_id"),
    )
    op.create_index("ix_telegram_audio_uploads_asset", "telegram_audio_uploads", ["asset_id"])


def downgrade() -> None:
    op.drop_index("ix_telegram_audio_uploads_asset", table_name="telegram_audio_uploads")
    op.drop_table("telegram_audio_uploads")
