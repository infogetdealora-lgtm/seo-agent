"""sitemap_images: the <image:loc> entries the sitemaps carried (R10)

Revision ID: 0004_sitemap_images
Revises: 0003_robots_text

Additive and idempotent, same as 0002 and 0003: the startup shim adds it too.
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_sitemap_images"
down_revision = "0003_robots_text"
branch_labels = None
depends_on = None

TABLE = "crawl_runs"
COLUMN = "sitemap_images"


def _has_column(bind) -> bool:
    return COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        return
    op.add_column(TABLE, sa.Column(COLUMN, sa.Integer(), server_default="0", nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column(TABLE, COLUMN)
