"""rem: one row per competitor teardown collected by REM

Revision ID: 0007_rem
Revises: 0006_aeo

Additive and idempotent, like 0006: the table is created only if it is not
there, so a database that already has it (a dev machine, a re-run) is fine.
Downgrade drops it; nothing references it, so a rollback is safe.
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_rem"
down_revision = "0006_aeo"
branch_labels = None
depends_on = None


def _has_table(bind, name) -> bool:
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "rem_runs"):
        return
    op.create_table(
        "rem_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("domain", sa.String(253), nullable=False),
        sa.Column("status", sa.String(20), server_default="running"),
        sa.Column("bundle", sa.JSON),
        sa.Column("scorecard", sa.JSON),
        sa.Column("evidence_count", sa.Integer, server_default="0"),
        sa.Column("unknown_count", sa.Integer, server_default="0"),
        sa.Column("harness", sa.String(40), server_default=""),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime),
        sa.Column("finished_at", sa.DateTime),
    )
    op.create_index("ix_rem_runs_project_id", "rem_runs", ["project_id"])
    op.create_index("ix_rem_runs_created_at", "rem_runs", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "rem_runs"):
        op.drop_table("rem_runs")
