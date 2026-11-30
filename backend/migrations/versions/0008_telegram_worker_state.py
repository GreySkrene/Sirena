"""Persist redacted local Telegram worker operational state."""

from alembic import op
import sqlalchemy as sa


revision = "0008_telegram_worker_state"
down_revision = "0007_telegram_pairing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_worker_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="stopped"),
        sa.Column("last_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=256), nullable=True),
        sa.Column("last_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_telegram_worker_state_singleton"),
        sa.CheckConstraint("state IN ('stopped', 'starting', 'running', 'stopping', 'error')", name="ck_telegram_worker_state_status"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("telegram_worker_state")
