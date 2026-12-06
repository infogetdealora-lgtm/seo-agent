"""baseline: the schema as the app created it before alembic existed

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-06

The app builds its tables from SQLAlchemy metadata at startup (Base.metadata.
create_all in app/main.py), so the schema already exists in every environment.
This revision records that starting point and changes nothing; it exists so the
next change has a parent to hang from.

Rollback: downgrade() is empty on purpose - dropping the baseline would drop the
whole schema, and a rollback that destroys the database is not a rollback. The
way back from a baseline is a restore, which is why the first real migration is
the one that must carry a working downgrade.
"""
revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
