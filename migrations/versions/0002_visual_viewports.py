"""visual_viewports: the viewports the browser phase actually rendered

Revision ID: 0002_visual_viewports
Revises: 0001_baseline

The column is added through two routes: this migration, and the additive shim in
app/main.py that runs at startup on databases created before alembic existed. So
both directions check first instead of assuming the column is absent (or
present): a migration that fails on a database which already has the column
would block every deploy of a working app.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_visual_viewports"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

TABLE = "crawl_runs"
COLUMN = "visual_viewports"


def _has_column(bind) -> bool:
    return COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        return
    op.add_column(TABLE, sa.Column(COLUMN, sa.String(60), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column(TABLE, COLUMN)
