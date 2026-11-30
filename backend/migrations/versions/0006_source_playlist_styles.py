"""Add provenance-preserving local default styles for source playlists.

These assignments live solely in Sirena's catalog.  They do not modify the
imported source playlist, its folder, or any media file.
"""

from alembic import op
import sqlalchemy as sa


revision = "0006_source_playlist_styles"
down_revision = "0005_generation_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "source_playlists",
        sa.Column("style_revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_table(
        "source_playlist_styles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("source_playlist_id", sa.String(length=36), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False, server_default="manual"),
        sa.Column("provenance", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["source_playlist_id"], ["source_playlists.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_playlist_id", "value", name="uq_source_playlist_style"),
    )


def downgrade() -> None:
    op.drop_table("source_playlist_styles")
    op.drop_column("source_playlists", "style_revision")
