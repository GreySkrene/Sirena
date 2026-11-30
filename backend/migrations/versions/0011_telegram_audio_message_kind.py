"""Distinguish audio captions and scope cached file IDs to a bot token."""

from alembic import op
import sqlalchemy as sa


revision = "0011_telegram_audio_message_kind"
down_revision = "0010_telegram_audio_uploads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "telegram_daily_cards",
        sa.Column("telegram_message_kind", sa.String(length=16), nullable=False, server_default=sa.text("'text'")),
    )
    op.add_column(
        "telegram_audio_uploads",
        sa.Column("bot_token_fingerprint", sa.String(length=64), nullable=False, server_default=sa.text("'legacy'")),
    )


def downgrade() -> None:
    op.drop_column("telegram_audio_uploads", "bot_token_fingerprint")
    op.drop_column("telegram_daily_cards", "telegram_message_kind")
