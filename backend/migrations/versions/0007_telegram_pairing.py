"""Add local Telegram pairing and long-poll idempotency state.

Bot credentials remain in ignored local configuration, never in this schema.
"""

from alembic import op
import sqlalchemy as sa


revision = "0007_telegram_pairing"
down_revision = "0006_source_playlist_styles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_pairing_codes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("code_digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_digest"),
    )
    op.create_table(
        "telegram_chat_pairings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_update_id", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'approved', 'revoked')", name="ck_telegram_chat_pairing_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chat_id"),
        sa.UniqueConstraint("source_update_id"),
    )
    op.create_index("ix_telegram_chat_pairings_status", "telegram_chat_pairings", ["status"])
    op.create_table(
        "telegram_update_receipts",
        sa.Column("update_id", sa.Integer(), nullable=False),
        sa.Column("disposition", sa.String(length=32), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("update_id"),
    )


def downgrade() -> None:
    op.drop_table("telegram_update_receipts")
    op.drop_index("ix_telegram_chat_pairings_status", table_name="telegram_chat_pairings")
    op.drop_table("telegram_chat_pairings")
    op.drop_table("telegram_pairing_codes")
