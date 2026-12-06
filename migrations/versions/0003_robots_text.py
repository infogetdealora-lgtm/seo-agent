"""robots_text: the robots.txt the crawl read (R85)

Revision ID: 0003_robots_text
Revises: 0002_visual_viewports

Additive and idempotent for the same reason as 0002: the startup shim in
app/main.py adds this column too, so the migration must not fail on a database
that already has it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_robots_text"
down_revision = "0002_visual_viewports"
branch_labels = None
depends_on = None

TABLE = "crawl_runs"
COLUMN = "robots_text"


def _has_column(bind) -> bool:
    return COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        return
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column(TABLE, COLUMN)
