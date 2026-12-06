"""keyword_volume: Bing Keyword Research numbers, one row per term and week

Revision ID: 0005_keyword_volume
Revises: 0004_sitemap_images

Every number the UI shows has to name its source, so the source is stored with
the number instead of being assumed by the template. Downgrade drops the table;
nothing else references it, so a rollback is safe.
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_keyword_volume"
down_revision = "0004_sitemap_images"
branch_labels = None
depends_on = None

TABLE = "keyword_volume"


def _has_table(bind) -> bool:
    return sa.inspect(bind).has_table(TABLE)


def upgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("term", sa.String(500), nullable=False),
        sa.Column("country", sa.String(8), server_default=""),
        sa.Column("language", sa.String(20), server_default=""),
        sa.Column("week", sa.DateTime, nullable=True),
        sa.Column("impressions", sa.Integer, server_default="0"),
        sa.Column("broad", sa.Integer, server_default="0"),
        sa.Column("source", sa.String(40), server_default="Bing"),
        sa.Column("fetched_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_keyword_volume_project_id", TABLE, ["project_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind):
        op.drop_table(TABLE)
