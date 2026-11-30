"""Persist opaque Telegram Daily 10 controls and note association state."""

from alembic import op
import sqlalchemy as sa


revision = "0009_telegram_interactions"
down_revision = "0008_telegram_worker_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_daily_cards",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("pairing_id", sa.String(length=36), nullable=False),
        sa.Column("organize_batch_id", sa.String(length=36), nullable=False),
        sa.Column("daily_date", sa.String(length=10), nullable=False),
        sa.Column("generation_id", sa.String(length=36), nullable=False),
        sa.Column("expected_annotation_revision", sa.Integer(), nullable=False),
        sa.Column("telegram_message_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note_pending_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organize_batch_id"], ["organize_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pairing_id"], ["telegram_chat_pairings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pairing_id", "organize_batch_id", "generation_id", name="uq_telegram_daily_card_delivery"),
    )
    op.create_index("ix_telegram_daily_cards_pairing_message", "telegram_daily_cards", ["pairing_id", "telegram_message_id"])
    op.create_index("ix_telegram_daily_cards_pairing_note", "telegram_daily_cards", ["pairing_id", "note_pending_until"])
    op.create_table(
        "telegram_callback_actions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("card_id", sa.String(length=36), nullable=False),
        sa.Column("action_kind", sa.String(length=24), nullable=False),
        sa.Column("action_value", sa.Integer(), nullable=True),
        sa.Column("expected_annotation_revision", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.String(length=32), nullable=True),
        sa.CheckConstraint("action_kind IN ('rating', 'type_toggle', 'background', 'complete', 'add_note')", name="ck_telegram_callback_action_kind"),
        sa.ForeignKeyConstraint(["card_id"], ["telegram_daily_cards.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_telegram_callback_actions_card", "telegram_callback_actions", ["card_id"])


def downgrade() -> None:
    op.drop_index("ix_telegram_callback_actions_card", table_name="telegram_callback_actions")
    op.drop_table("telegram_callback_actions")
    op.drop_index("ix_telegram_daily_cards_pairing_note", table_name="telegram_daily_cards")
    op.drop_index("ix_telegram_daily_cards_pairing_message", table_name="telegram_daily_cards")
    op.drop_table("telegram_daily_cards")
