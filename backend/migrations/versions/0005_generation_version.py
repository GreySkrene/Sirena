"""Add evidence-aware Suno version fields to generations.

Manual corrections are application-owned catalog metadata. Future inference can
reuse the source, confidence, and explanation columns without changing media.
"""

from alembic import op
import sqlalchemy as sa


revision = "0005_generation_version"
down_revision = "0004_logical_collections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("generations", sa.Column("suno_version", sa.String(length=32), nullable=True))
    op.add_column("generations", sa.Column("version_source", sa.String(length=32), nullable=True))
    op.add_column("generations", sa.Column("version_confidence", sa.String(length=32), nullable=True))
    op.add_column("generations", sa.Column("version_explanation", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("generations", "version_explanation")
    op.drop_column("generations", "version_confidence")
    op.drop_column("generations", "version_source")
    op.drop_column("generations", "suno_version")
