"""aeo: questions, answers, scores and claims for the AEO audit layer

Revision ID: 0006_aeo
Revises: 0005_keyword_volume

Four tables, one per stage of the method (OpenAEO, MIT). Downgrade drops them in
reverse order; nothing else references them, so a rollback is safe.
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_aeo"
down_revision = "0005_keyword_volume"
branch_labels = None
depends_on = None

TABLES = ("aeo_claims", "aeo_scores", "aeo_answers", "aeo_questions")


def _has_table(bind, name) -> bool:
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind, "aeo_questions"):
        op.create_table(
            "aeo_questions",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("project_id", sa.Integer, nullable=False, index=True),
            sa.Column("qid", sa.String(60), nullable=False, index=True),
            sa.Column("text", sa.Text, nullable=False),
            sa.Column("kind", sa.String(20), server_default="best"),
            sa.Column("branded", sa.Boolean, server_default=sa.false()),
            sa.Column("locale", sa.String(5), server_default="ar"),
            sa.Column("created_at", sa.DateTime),
        )
    if not _has_table(bind, "aeo_answers"):
        op.create_table(
            "aeo_answers",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("project_id", sa.Integer, nullable=False, index=True),
            sa.Column("run_id", sa.String(40), index=True),
            sa.Column("question_id", sa.Integer, nullable=False, index=True),
            sa.Column("sample", sa.Integer, server_default="0"),
            sa.Column("provider", sa.String(40), server_default=""),
            sa.Column("model", sa.String(80), server_default=""),
            sa.Column("text", sa.Text),
            sa.Column("empty", sa.Boolean, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime, index=True),
        )
    if not _has_table(bind, "aeo_scores"):
        op.create_table(
            "aeo_scores",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("project_id", sa.Integer, nullable=False, index=True),
            sa.Column("run_id", sa.String(40), index=True),
            sa.Column("answer_id", sa.Integer, nullable=False, index=True),
            sa.Column("mentioned", sa.Boolean, server_default=sa.false()),
            sa.Column("cited", sa.Boolean, server_default=sa.false()),
            sa.Column("recommended", sa.Boolean, server_default=sa.false()),
            sa.Column("position", sa.Integer),
            sa.Column("evidence", sa.Text),
            sa.Column("competitors", sa.JSON),
            sa.Column("nobody", sa.Boolean, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime, index=True),
        )
    if not _has_table(bind, "aeo_claims"):
        op.create_table(
            "aeo_claims",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("project_id", sa.Integer, nullable=False, index=True),
            sa.Column("run_id", sa.String(40), index=True),
            sa.Column("answer_id", sa.Integer, index=True, server_default="0"),
            sa.Column("claim", sa.Text),
            sa.Column("matched", sa.Boolean, server_default=sa.false()),
            sa.Column("source_url", sa.String(600), server_default=""),
            sa.Column("detail", sa.String(400), server_default=""),
            sa.Column("created_at", sa.DateTime),
        )


def downgrade() -> None:
    bind = op.get_bind()
    for name in TABLES:
        if _has_table(bind, name):
            op.drop_table(name)
